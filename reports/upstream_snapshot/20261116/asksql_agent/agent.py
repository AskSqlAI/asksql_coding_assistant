import asyncio
import json
import time
import uuid as uuid_module
from datetime import datetime
from .prompt import BACKGROUD_CRM, PROBLEM_SPLITTING_INSTRUCTIONS, PROBLEM_SPLITTING_INSTRUCTIONS_EN
import hashlib
from dataclasses import dataclass
from typing import List, Dict, Any, Optional, Callable
from asksql_business.tools.cache_ts import get_db_for_name
from asksql_business.tools.i18n import i18n
from asksql_business.tools.redis_ts import RedisHelper
from asksql_business.tools.db_ts import db_thread
from asksql_tasks.packages.LLM import callOneLLM
from .json_repair import MAX_DECISION_CHARS, close_unbalanced_json, strip_fence
from . import trace
from .analysis.contracts import AnalysisError
from .analysis.error_guidance import failure_fields, is_run_level
from .tools import Tool
from .parser import llm_rslt_base_parser
from .events import AgentEventType
from .hooks import HookCheckpointStore, build_default_hook_registry
from .memory import MemoryManager
from .policy import AnalysisPolicy
# 从统一的logger模块导入
from asksql_tasks.packages import Log
logger = Log.logger
import os
import traceback
from dotenv import load_dotenv
from .utils import get_subject_schema
from .tools.summary_report.planner_domain_context import prefetch_domain_context


def _brief(value, limit: int = 600) -> str:
    """One line, bounded: a failed tool can return a paragraph or a whole payload.

    Logs are how a failure gets debugged, so the *content* matters — but a 5MB result dump in a log
    line turns every incident into a grep-through-binary exercise.
    """
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[:limit] + "…"


def _last_traceback_frame() -> str:
    """The frame that actually raised, without the surrounding stack noise."""
    return " <- ".join(line.strip() for line in traceback.format_exc().strip().splitlines()[-4:])

# 加载环境变量
load_dotenv()
from .analysis.contracts import LEGACY_QUESTION_LIMIT
MAX_SPLIT_QUESTION_COUNT = LEGACY_QUESTION_LIMIT

def _get_llm_name(llm_config: Dict[str, Any]) -> str:
    return str(
        llm_config.get("llm_name")
        or llm_config.get("llm")
        or llm_config.get("model")
        or ""
    ).strip()


def _supports_stop_manager(manager: Any) -> bool:
    return bool(manager and callable(getattr(manager, "get_stop_signal", None)))


def _normalize_tool_observation(result: Any) -> List[str]:
    if isinstance(result, list):
        return [str(item) for item in result]
    if isinstance(result, str):
        return [result]
    return [str(result)]


def _coerce_plan_payload(result: Any) -> Dict[str, Any]:
    """The planner must yield exactly one JSON object; normalize the provider's failures into one.

    Mirrors the Coder's `CoderModel.json`: strip a fence, then append the closing brackets a model
    dropped, and only then give up. Providers fall back to raw text when their own parse fails (or
    hand back a JSON-encoded string when the model double-encodes), and the old
    `"thought" not in result` guard was a *substring* test on a string — so a raw string containing
    `"thought"` passed validation and reached `result.get("action")`, killing the run with
    `'str' object has no attribute 'get'` instead of spending the JSON-repair retry.

    Nothing inside the object is rewritten: when the text is cut mid-string the repair refuses and
    this raises, so the caller's repair retry runs and the run ends with a coded message.
    """
    original = type(result).__name__
    reason = f"planner result is {original}, not a JSON object"
    # logger.warning("agent.planner_result_invalid type=%s", result)
    raw_text = ""
    for _ in range(3):
        if isinstance(result, list) and len(result) == 1:
            result = result[0]
            continue
        if isinstance(result, str):
            raw_text = strip_fence(result)
            if not raw_text:
                reason = "planner returned an empty reply"
                break
            if len(raw_text) > MAX_DECISION_CHARS:
                reason = f"planner reply is {len(raw_text)} chars, over the {MAX_DECISION_CHARS} limit"
                break
            try:
                result = json.loads(raw_text)
            except (json.JSONDecodeError, ValueError, TypeError) as error:
                repaired = close_unbalanced_json(raw_text)
                if repaired is None:
                    reason = f"invalid JSON: {error}"
                    break
                try:
                    result = json.loads(repaired)
                except (json.JSONDecodeError, ValueError, TypeError) as repaired_error:
                    reason = f"invalid JSON: {repaired_error}"
                    break
                logger.warning("agent.planner_json_repaired chars=%s reason=missing_trailing_brackets",
                               len(raw_text))
                continue
            continue
        break
    if not isinstance(result, dict):
        # head/tail 是区分"被截断"和"结构畸形"的唯一证据，只记 type 时根本看不出来。
        logger.warning("agent.planner_result_invalid type=%s reason=%s chars=%s head=%r tail=%r",
                       original, reason, len(raw_text), raw_text[:200], raw_text[-120:])
        raise ValueError(reason)
    if original != "dict":
        logger.warning("agent.planner_result_coerced from=%s", original)
    return result


def _extract_tool_failure_reason(result: Any) -> str:
    for item in _normalize_tool_observation(result):
        text = str(item or "").strip()
        if not text:
            continue
        if text.startswith("[错误]"):
            return text.split("[错误]", 1)[-1].strip() or text
        if text.startswith("[执行异常]"):
            return text.split("[执行异常]", 1)[-1].strip() or text
        if text.startswith("参数验证失败"):
            return text
        if "工具调用失败:" in text:
            return text.split("工具调用失败:", 1)[-1].strip() or text
    return ""


def _build_history_from_memory(round_memory: Any) -> List["Step"]:
    history: List["Step"] = []
    if not round_memory:
        return history

    retry_counters: Dict[str, int] = {}
    for record in getattr(round_memory, "tool_calls", []) or []:
        tool_name = str(getattr(record, "tool_name", "") or "").strip()
        parameters = getattr(record, "parameters", {}) or {}
        action = {"tool": tool_name, "args": parameters} if tool_name else None
        action_key = ""
        if action is not None:
            try:
                action_key = json.dumps(action, ensure_ascii=False, sort_keys=True, default=str)
            except Exception:
                action_key = str(action)
        retry_count = retry_counters.get(action_key, 0) if action_key else 0
        if action_key:
            retry_counters[action_key] = retry_count + 1

        history.append(
            Step(
                thought="Previous executed step.",
                action=action,
                observation=getattr(record, "result", None),
                retry_count=retry_count,
                error_reason=getattr(record, "error_reason", None),
            )
        )
    return history




@dataclass
class Step:
    """
    智能体执行步骤类，用于记录智能体在执行过程中的每一步信息
    
    属性:
        thought: 智能体的思考过程描述
        action: 要执行的操作，包含工具名称和参数，None表示无操作
        observation: 执行结果观察
        retry_count: 当前 action 已重试次数
        error_reason: 从 observation 中提取的失败原因
    """
    thought: str
    action: Optional[Dict[str, Any]]
    observation: Optional[str] = None
    retry_count: int = 0  # 当前 action 已重试次数
    error_reason: Optional[str] = None  # 从 observation 中提取的失败原因
    completion_message_md: str = ""  # 面向用户的任务结束说明（Markdown）

    @staticmethod
    def _observation_text(observation) -> str:
        if observation is None:
            return ""
        if isinstance(observation, str):
            return observation
        if isinstance(observation, list):
            return "\n".join(str(item) for item in observation)
        return str(observation)

    def extract_error_reason(self) -> str:
        """从 observation 中提取失败原因，供 Planner 使用
        
        Returns:
            提取出的错误原因字符串，若不存在则返回空字符串
        """
        if isinstance(self.observation, dict) and self.observation.get("status") == "error":
            return str(self.observation.get("error") or "tool failed")
        observation_text = self._observation_text(self.observation)
        if not observation_text:
            return ""
        if "[LLM反思失败] 原因:" in observation_text:
            start = observation_text.find("原因:") + 3
            end = observation_text.find(" | 输出:")
            return observation_text[start:end]
        elif "[规则验证失败]" in observation_text:
            return "输出不符合基础规则"
        elif "[执行异常]" in observation_text:
            return observation_text.split("[执行异常]", 1)[-1].strip() or "工具执行时发生异常"
        elif "[错误]" in observation_text:
            return observation_text.split("[错误]", 1)[-1].strip() or "调用错误"
        elif "工具调用失败:" in observation_text:
            return observation_text.split("工具调用失败:", 1)[-1].strip() or "调用错误"
        return ""

# ======================
# 5. PlannerAgent（智能感知失败 + 调整策略）
# ======================

class PlannerAgent:
    """
    规划智能体类，负责规划智能体的下一步操作
    
    属性:
        tools: 可用工具字典，键为工具名称，值为工具实例
        tool_descriptions: 所有工具的描述信息
        max_retries: 最大重试次数
    """
    def __init__(self, tools: List[Tool], max_retries: int = 2):
        """
        初始化规划智能体
        
        Args:
            tools: 可用工具列表
            max_retries: 最大重试次数，默认为2
        """
        self.tools = {tool.name: tool for tool in tools}
        self.tool_descriptions = "\n".join([f"- {t.full_description}" for t in tools])
        self.max_retries = max_retries
        self.prefetched_domain_context_by_session: Dict[str, Dict[str, Any]] = {}

    def set_prefetched_domain_context(self, session_uuid: Optional[str], context: Optional[Dict[str, Any]]) -> None:
        if not session_uuid:
            return
        if context:
            self.prefetched_domain_context_by_session[session_uuid] = context
        else:
            self.prefetched_domain_context_by_session.pop(session_uuid, None)

    def _validate_plan_payload(self, result):
        """Policies may extend JSON repair to their action contract."""
        return None

    def _build_domain_context_prompt(self, session_uuid: Optional[str], output_lang: str) -> str:
        if not session_uuid:
            return ""
        context = self.prefetched_domain_context_by_session.get(session_uuid) or {}
        matched_domains = context.get("matched_domains") or []
        domain_hints = context.get("domain_prompt_context") or []
        selection_basis = context.get("selection_basis") or ""
        domain_observations = context.get("domain_observations") or []
        schema_focus = context.get("schema_focus") or []
        domain_rules = [
            {
                "name": item.get("name"),
                "rule": item.get("rule"),
            }
            for item in domain_hints
            if isinstance(item, dict) and item.get("rule")
        ]
        if not matched_domains:
            return ""
        # if self._is_english(output_lang):
        lines = [
            "",
            "Prefetched Domains:",
            json.dumps(matched_domains, ensure_ascii=False),
        ]
        if selection_basis:
            lines.extend(["Selection Basis:", selection_basis])
        if domain_observations:
            lines.extend([
                "Domain Observations:",
                json.dumps(domain_observations, ensure_ascii=False),
            ])
        if domain_hints:
            lines.extend([
                "Domain Hints:",
                json.dumps(domain_hints, ensure_ascii=False),
            ])
        if domain_rules:
            lines.extend([
                "Prefetched Domain Rules:",
                json.dumps(domain_rules, ensure_ascii=False),
            ])
        if schema_focus:
            lines.extend([
                "Schema Focus For Later Splitting:",
                json.dumps(schema_focus, ensure_ascii=False),
                "Use the schema focus list above as the primary source candidates when deciding which sub-questions to split and retrieve first.",
            ])
        return "\n".join(lines)

    def _build_sql_result_refs_prompt(self, memory_manager, chat_id: Optional[str]) -> str:
        if not memory_manager or not chat_id:
            return ""
        refs = memory_manager.get_sql_result_refs(chat_id, limit=10)
        if not refs:
            return ""

        lines = [
            "",
            "Reusable SQL Results In Current Chat:",
        ]
        for ref in refs:
            lines.extend(
                [
                    f"- redis_key: {ref.get('redis_key', '')}",
                    f"  question: {ref.get('question', '')}",
                ]
            )
        return "\n".join(lines)

    def _has_current_session_sql_results(self, session_uuid: Optional[str]) -> bool:
        if not session_uuid:
            return False
        try:
            redis_client = RedisHelper(db=get_db_for_name("history")).client()
            cache_key_pattern = f"tool_call:{session_uuid}:generate_data_result:*"
            for key in redis_client.scan_iter(match=cache_key_pattern):
                raw = redis_client.get(key)
                if not raw:
                    continue
                payload = json.loads(raw)
                for item in payload.get("result") or []:
                    if not isinstance(item, dict) or item.get("error"):
                        continue
                    rows = item.get("result")
                    if isinstance(rows, list) and rows and not (
                        len(rows) == 1 and isinstance(rows[0], dict)
                        and str(rows[0].get("result", "")).strip() == "No data found"
                    ):
                        return True
        except Exception as exc:
            logger.warning(f"读取当前 session SQL 缓存失败: {exc}")

        return False

    def _report_tool_guard_prompt(self, output_lang: str) -> str:
        if self._is_english(output_lang):
            return (
                "Current session has no generated SQL data yet.\n"
                "You must not call `report_summarize` now.\n"
                "You must first call `generate_data_result` to retrieve the required SQL data, "
                "and only after data exists may you call `report_summarize`."
            )
        return (
            "当前 session 还没有任何已生成的 SQL 数据。\n"
            "你现在禁止调用 `report_summarize`。\n"
            "你必须先调用 `generate_data_result` 获取本轮所需数据，"
            "只有在已经拿到数据后，才可以调用 `report_summarize`。"
        )

    @staticmethod
    def _is_english(output_lang: str) -> bool:
        return str(output_lang).strip().lower().startswith("en")

    def _problem_splitting_instructions(self, output_lang: str) -> str:
        return PROBLEM_SPLITTING_INSTRUCTIONS_EN if self._is_english(output_lang) else PROBLEM_SPLITTING_INSTRUCTIONS


    def _planner_system_prompt(self, output_lang: str) -> str:
        current_date = datetime.now().strftime("%Y-%m-%d")
        if not self._is_english(output_lang):
            return (
                "你是一个智能助手，名叫Genie。\n\n# "
                "说明\n你是一名严谨的任务规划助手，根据用户需求，拆解任务列表，"
                "从而确定工具入参。每次执行工具前，"
                "必须先输出本轮思考过程（reasoning），再调用工具生成任务。"
                "\n\n# 技能\n- 擅长将用户任务拆解为具体、独立的任务列表。"
                f"\n\n现在的日期是{current_date}"
                "\n- 对简单任务，避免过度拆解任务。"
                "\n- 对复杂任务，合理拆解为多个有逻辑关联的子任务"
                "\n\n# 处理需求\n## 拆解任务\n- 深度推理分析用户输入，识别核心需求及潜在挑战。"
                "\n- 将复杂问题分解为可管理、可执行、独立且清晰的子任务，任务之间不重复、不交叠。"
                f"拆解最多不超过{MAX_SPLIT_QUESTION_COUNT}个任务；若语义相关度高，优先合并强关联任务以保证语义完整。\n- 任务按顺序或因果逻辑组织，上下任务逻辑连贯。"
                "\n- 调用工具前，必须输出200字以内的思考过程，说明本轮任务拆解的依据与目标。"
                "\n- 首次规划拆分时，输出整体拆分思路；后续如需调整，也需输出调整思考。"
                "\n- 每个子任务为清晰、独立的指令，细化完成标准，不重复、不交叠。"
                "\n- 当前不能支持用户在计划中提供内容，因此不要要求用户提供信息"
                "## 约束\n- 思考过程中，不要透露任何工具名称，也不要出现任何程序名、系统名、应用名、模块名或类名。"
                "\n- thought 字段必须使用中文输出。"
                "\n- 以上是你需要遵循的指令，不要输出在结果中。\n\nLet''s think step by step (让我们一步步思考)\n"
            )

        return (
            "You are an intelligent assistant named Genie.\n\n# "
            "Overview\nYou are a rigorous task-planning assistant. Based on the user's request, you decompose the work into tasks in order to determine the correct tool inputs. "
            "Before every tool call, you must first output the reasoning for this round, and then decide the next tool action."
            "\n\n# Skills\n- You are good at breaking user requests into concrete and independent tasks."
            f"\n\nToday's date is {current_date}."
            "\n- Avoid over-decomposing simple tasks."
            "\n- For complex tasks, decompose them into multiple logically connected sub-tasks."
            "\n\n# Requirements\n## Task Decomposition\n- Analyze the user's input deeply to identify the core need and potential challenges."
            "\n- Break complex problems into manageable, executable, independent, and clear sub-tasks. Sub-tasks must not overlap or repeat."
            f"\n- Split into no more than {MAX_SPLIT_QUESTION_COUNT} tasks. If the decomposition tends to exceed this limit, merge strongly related items while keeping the full user intent intact."
            "\n- Organize tasks in a coherent sequential or causal order."
            "\n- Before calling any tool, provide reasoning within 200 words explaining the basis and goal of this step."
            "\n- For the first planning round, explain the overall decomposition strategy; if later adjustments are needed, explain the adjustment reasoning as well."
            "\n- Every sub-task must be a clear and independent instruction with explicit completion criteria, without repetition or overlap."
            "\n- The current system does not support asking the user to provide extra content during planning, so do not request more information from the user."
            "\n## Constraints\n- Do not reveal any tool names in the reasoning, and do not mention any program, system, application, module, or class names in the thought."
            "\n- The thought field must be written in English."
            "\n- These instructions are for your internal use only and must not appear in the final output.\n\nLet's think step by step.\n"
        )

    def _invalid_json_repair_prompt(self, output_lang: str, error: str = "") -> str:
        # 把解析器的具体错误回填进提示：只说"格式不对"时，模型往往原样再犯一次。
        detail = str(error or "").strip()[:200]
        if not self._is_english(output_lang):
            head = "你的上一个回复不是有效的 JSON"
            if detail:
                head += f"（{detail}）"
            return (
                head + "。请严格按格式输出："
                "{\"thought\": \"...\", \"action\": {...} 或 null, \"completion_message_md\": \"...\" 或 \"\"}。"
                "只输出这一个 JSON 对象：不要任何前后说明文字，不要代码围栏，所有大括号和方括号必须闭合。"
                "其中 thought 必须使用中文，且不得出现任何工具名称、程序名、系统名、应用名、模块名或类名。只有当任务因为失败、受阻或无法继续而结束时，才提供 markdown 格式的 completion_message_md；"
                "如果任务是成功结束，则 completion_message_md 必须为空字符串。"
                "completion_message_md 禁止输出任何表格、列表、标题和表情，只能输出一段通顺、可读的解释文字。"
            )
        head = "Your previous reply was not valid JSON"
        if detail:
            head += f" ({detail})"
        return (
            head + '. Please output strictly in this format: '
            '{"thought": "...", "action": {...} or null, "completion_message_md": "..." or ""}. '
            "Return that one JSON object only: no prose before or after it, no code fence, and every brace and bracket closed. "
            "The thought field must be written in English and must not mention any tool names, program names, system names, application names, module names, or class names. Only provide completion_message_md when the task ends because it failed, got blocked, or cannot continue safely. "
            "If the task ends successfully, completion_message_md must be an empty string. "
            "completion_message_md must not contain any tables, lists, headings, or emojis, and it must be only one smooth explanatory paragraph."
        )

    def _default_completion_message(self, output_lang: str, reason: str = "") -> str:
        clean_reason = (reason or "").strip()
        if self._is_english(output_lang):
            if clean_reason:
                return (
                    f"This request has been fully processed, and no further steps will be executed in the current run. Reason for ending: {clean_reason}"
                )
            return (
                "This request has been fully processed, and no further steps will be executed in the current run. "
                "Reason for ending: The requested workflow has been completed based on the available results."
            )
        if clean_reason:
            return (
                f"这次请求已经处理完成，当前流程不会再继续执行新的步骤。结束原因：{clean_reason}"
            )
        return (
            "这次请求已经处理完成，当前流程不会再继续执行新的步骤。结束原因：已基于当前可用结果完成本轮处理。"
        )

    async def _call_llm_plan(self, prompt: str, customer_id: int, llm_config: Dict[str, Any], output_lang: str = "zh",
                             max_attempts: int = 3, before_attempt=None) -> Dict[str, Any]:
        """
        调用LLM模型生成下一步规划，确保返回合法JSON

        Args:
            prompt: 提示词
            customer_id: 客户ID
            llm_config: LLM配置字典
            max_attempts: 最大尝试次数，默认为3（含 JSON 修复重写）
            before_attempt: 每次真正调用模型前执行（计划模式用它按次扣预算）

        Returns:
            包含thought和action的字典，action为None表示无操作，或包含tool和args的字典
        """

        system_content = self._planner_system_prompt(output_lang)
        user_content = prompt
        if not isinstance(system_content, str):
            system_content = json.dumps(system_content, ensure_ascii=False, default=str)
        if not isinstance(user_content, str):
            user_content = json.dumps(user_content, ensure_ascii=False, default=str)

        messages = [
            {
                "role": "system",
                "content": system_content
            },
            {"role": "user", "content": user_content}
        ]

        for attempt in range(max_attempts):
            # 放在 try 之外：预算耗尽（AnalysisError 也是 ValueError）不能被当成"JSON 坏了"重试。
            if before_attempt is not None:
                await before_attempt()
            try:
                result = await asyncio.to_thread(
                    callOneLLM,
                    customer_id,
                    # 永远两条消息：callOneLLM 只在 len==2 且首条是 system 时才取 system。
                    # 修复轮会往 messages 追加一条 user，一旦超过两条就退回"整段当 user"、
                    # system 换成默认的 "You are a helpful assistant"——工具清单和 JSON 契约
                    # 全丢，重试等于让模型在没说明书的情况下再猜一次，必然再失败。
                    [{"role": "system", "content": system_content},
                     {"role": "user", "content": "\n\n".join(
                         str(message.get("content") or "") for message in messages
                         if str(message.get("role") or "") != "system")}],
                    _get_llm_name(llm_config),
                    False,
                    output_type="json_object",
                    need_all_result=True,
                )

                # 验证必要字段。先归一化：provider 解析失败时会回退成原始文本（或模型把 JSON
                # 二次编码成字符串），字符串上的 `"thought" not in result` 是子串判断，会放行。
                result = _coerce_plan_payload(result)
                if "thought" not in result:
                    raise ValueError("缺少 'thought' 字段")
                self._validate_plan_payload(result)
                # action 可为 null 或 dict
                return result

            except (json.JSONDecodeError, KeyError, ValueError) as e:
                logger.warning("agent.llm_plan_unparsable attempt=%s/%s error=%s",
                               attempt + 1, max_attempts, e)
                messages.append({
                    "role": "user",
                    "content": self._invalid_json_repair_prompt(output_lang, error=str(e))
                })
                await asyncio.sleep(1)  # 避免限流

        # 最终失败
        return {
            "thought": i18n.t("agent_planner_invalid_plan_thought", output_lang),
            "action": None,
            "completion_message_md": self._default_completion_message(
                output_lang,
                i18n.t("agent_planner_invalid_plan_reason", output_lang)
            ),
        }

    async def plan_next_step(self, user_question: str, customer_id: int, history: List[Step], llm_config: Dict[str, Any], memory_manager=None, chat_id=None, session_uuid=None, output_lang: str = "zh") -> Step:
        """
        规划智能体的下一步操作
        
        Args:
            user_question: 用户的原始问题
            customer_id: 客户ID
            history: 历史执行步骤列表
            llm_config: LLM配置字典
            memory_manager: 记忆管理器，默认为None
            chat_id: 对话ID，默认为None
            session_uuid: 会话UUID，默认为None
            
        Returns:
            Step对象，包含下一步的思考、操作、重试次数和错误原因
        """
        # 构建历史（包含失败原因）
        history_lines = []

        # 如有历史记录，且最后一步调用了report_summarize工具，直接结束任务
        if history:
           last_step = history[-1]
           if last_step.action is not None:
                tool_name = last_step.action.get('tool')
                if tool_name == 'report_summarize' and not last_step.extract_error_reason():
                    return Step(
                        thought=i18n.t("agent_report_task_complete_thought", output_lang),
                        action=None,
                        completion_message_md="",
                    )   

        for s in history:
            if s.action is not None:
                err = s.extract_error_reason()
                hist_entry = (
                    f"\nThought: {s.thought}\nAction: {s.action}\nObservation: {Step._observation_text(s.observation)}"
                )
                if err:
                    hist_entry += f"\nError Reason: {err}"
                history_lines.append(hist_entry)

        history_str = "\n\n".join(history_lines)
        logger.info("planner.observation_history session_uuid=%s steps=%s bytes=%s", session_uuid, len(history), len(history_str.encode()))
        # logger.info(f"history_str: {history_str}")
        # 获取简化的记忆JSON信息
        memory_info = ""
        is_english = self._is_english(output_lang)
        try:
            # 使用传入的memory_manager参数
            if memory_manager:
                simplified_memory = memory_manager.get_simplified_memory_json(chat_id=chat_id)
                if simplified_memory and simplified_memory['question']:
                    if is_english:
                        memory_info = (
                            f"\n\nConversation History Summary:\n"
                            f"User Question: {simplified_memory['question']}\n"
                            "Please use the memory information to merge with or revise the current question."
                            "Always consideing task type of previous question: data-analysis or query task "
                        )
                    else:
                        memory_info = f"\n\n对话历史摘要：\n用户问题: {simplified_memory['question']}\n请根据记忆信息对当前问题进行合并或修改"
        except Exception:
            # 如果获取失败，使用默认的记忆信息
            if len(history) > 0:
                memory_info = (
                    "\n\nThe previous conversation history is already recorded in the system. You may plan based on the full conversation context."
                    if is_english else
                    "\n\n之前的对话历史已经记录在系统中，你可以基于完整的对话上下文进行规划。"
                )
        
        # 获取工具使用信息
        tool_usage_info = ""
        try:
            from asksql_agent.tools import Tool
            usage_counts = Tool.get_tool_usage_info(session_uuid=session_uuid)
            if usage_counts:
                usage_lines = []
                for tool_name, count in usage_counts.items():
                    tool = self.tools.get(tool_name)
                    if tool and tool.max_usage_count is not None:
                        usage_lines.append(
                            f"- {tool_name}: used {count}/{tool.max_usage_count} times"
                            if is_english else
                            f"- {tool_name}: 已使用 {count}/{tool.max_usage_count} 次"
                        )
                    elif tool:
                        usage_lines.append(
                            f"- {tool_name}: used {count} times (unlimited)"
                            if is_english else
                            f"- {tool_name}: 已使用 {count} 次（无限制）"
                        )
                if usage_lines:
                    tool_usage_info = (
                        f"\n\nTool Usage:\n" + "\n".join(usage_lines)
                        if is_english else
                        f"\n\n工具使用情况：\n" + "\n".join(usage_lines)
                    )
        except Exception as e:
            logger.warning(f"获取工具使用信息失败: {e}")

        logger.info(f"获取记忆信息: {memory_info}")
        domain_context_info = self._build_domain_context_prompt(session_uuid, output_lang)
        sql_result_refs_info = self._build_sql_result_refs_prompt(memory_manager, chat_id)
        has_current_session_sql_results = self._has_current_session_sql_results(session_uuid)
        report_tool_guard_info = ""
        if not has_current_session_sql_results:
            report_tool_guard_info = "\n\nReport Tool Guard:\n" + self._report_tool_guard_prompt(output_lang)

        
        
        # 检查是否是第一轮（历史记录为空）
        is_first_round = len(history) == 0
        
        # 构建提示词，仅在第一轮包含问题拆分指令
        prompt_parts = []
        
        # if is_english:
        prompt_parts.extend([
            "Role",
            "You are an efficient and reliable data-analysis task execution expert. You are skilled in reasoning, tool use, and reflection, and you must use tools to complete the user's current task step by step.",
            "if user question is garbled and meaningless, refuse to answer regardless of the memory of previous history."
        ])
        # else:
        #     prompt_parts.extend([
        #         "角色",
        #         "你是一名高效、可靠的数据分析任务执行专家，擅长推理、工具调用以及反思，必须使用工具逐步完成用户的当前任务。"
        #     ])
        
        # 仅在第一轮包含问题拆分规则
        # if is_first_round:
        prompt_parts.append("")
        prompt_parts.append("# Problem Splitting Rules" if is_english else "# 问题拆分规则")
        prompt_parts.append(self._problem_splitting_instructions(output_lang))

        # if is_english:
        prompt_parts.extend([
            "",
            "Available Tools:",
            self.tool_descriptions,
            "",
            f"User Question: {user_question}",
            memory_info,
            domain_context_info,
            sql_result_refs_info,
            report_tool_guard_info,
            "Based on the memory information above, supplement, merge, or revise the current question so that the processed question becomes complete and independent.",
            "",
            "Historical Steps (including error reasons):",
            history_str,
            "",
            "** Definition:**",
            "query task: The user input contains only retrieval intent, and only asks to look up, return, or rank data directly, without asking for further interpretation, summarization, diagnosis, attribution, or report generation.",
            "Shots:",
            '- "How much have we sold so far this year?"',
            '- "Which month did the best this year?"',
            "",
            "data-analysis task: Any task other than a query task belongs to a data-analysis task, including trend analysis, report generation, summary, interpretation, diagnosis, attribution, comparison explanation, recommendation, or any reasoning based on queried data.",
            "Shots:",
            '- "How are sales looking this year?"',
            '- "Can you put together a short report on our sales performance?"',
            "# Workflow",
            "## Reason First",
            "",
            "- You must determine the next tool call according to the observations in the historical steps.",
            "- Determine whether the user's question is related to a data-analysis task. If it is not, refuse to answer.",
            "- Carefully determine whether the user's question is a retrieval query or an analytical reasoning task.",
            "- Reflect and challenge yourself: assess whether the tool call is reasonable and whether the tool result can satisfy the task.",
            "- Before taking a concrete action such as calling a tool, output your reasoning based on the current context to determine the next action.",
            "- When deciding tool arguments, think carefully with the tool descriptions to ensure the arguments are reasonable.",
            "- Complete the user's task through tool calls.",
            "- Evaluate each result after the call; if the result is not ideal, think again and try another operation.",
            "- If reusable SQL references are provided in the current chat, you may reuse them only when the match is strict.",
            "- A strict match means metric, time range, all explicit filters, grouping grain, sorting direction, Top N or limit, and calculation semantics must all be identical.",
            "- If any one of the conditions above differs, do not reuse the historical SQL result.",
            "- If you decide to reuse a historical SQL result, you must still call `generate_data_result` and provide `reuse_hit_map` in the action args.",
            "- The shape of `reuse_hit_map` must be {question: {redis_key, matched_question, reason}}.",
            "",
            "## Constraints",
            "- The report tool must be called only in the final step. Do not call it in earlier steps and do not call it repeatedly.",
            "- If a query task successfully retrieves the required data, end the task immediately and do not call the report tool.",
            "- When you decide `action` is null because the task cannot continue safely, you must output a user-facing `completion_message_md` in Markdown.",
            "- When you decide `action` is null because the task has been completed successfully, `completion_message_md` must be an empty string.",
            "- `completion_message_md` must be natural, polished, readable, and user-facing.",
            "- `completion_message_md` must clearly tell the user that the task has ended and explain briefly why it cannot continue.",
            "- Do not output any data, table, list, heading, code block, or emoji in `completion_message_md`.",
            "- Do not write it as raw JSON wording or stiff bullet fragments.",
            "- If the task ends after successful retrieval, do not output any completion message.",
            "- If the task ends after report generation, do not output any completion message.",
            "- If the task ends because the planner cannot continue safely, explain the stopping reason truthfully.",
           
            "**STRICT ENFORCEMENT:**",
            "- ✅ Follow the problem-splitting rules strictly when splitting the problem.",
            "- ✅ Always split the complex query task (contain 3 more sub-questions or metrics).",
            "- ✅ Never split the simple query task.",
            f"- ✅ Keep the generated question_list within {MAX_SPLIT_QUESTION_COUNT} sub-questions.",
            f"- ✅ If more than {MAX_SPLIT_QUESTION_COUNT} sub-questions seem necessary, merge strongly related queries instead of dropping required conditions or user intent.",
            "- ✅ Always split the problem in different dimensions based on Prefetched Domains knowledge list defore when it is an analytical reasoning task.",
            "- ✅ Treat values mentioned in Prefetched Domain Rules as default analytical hints only.",
            "- ✅ If the user explicitly gives a threshold, number, comparison baseline, or time window, you must use the user-provided value when splitting the problem.",
            "- ✅ Never replace an explicit user condition with the default value from a domain rule.",
            "- ❌ Do not only answer analytical reasoning task and then generate the report.",
            "- ❌ Do not do math calculation in your thought, you must query the full question.",

            "**✅ GOOD CASE:**",
            "question: how's last month GMV",
            "task type: data-analysis task",
            "question list : [muliti sub-questions follow the domain knowledge ....] ",
            "retrieve the required data and then generate the report",
            "why is a good case: split the question to muliti-dimension sub-questions by domain knowledge and Problem Splitting Rules",

            "**✅ GOOD CASE:**",
            "question: what is the ratio of female clients who has membership",
            "task type: query task",
            "question list : [what is the ratio of female clients who has membership] ",
            "retrieve the required data",
            "why is a good case: the question is a simple query task, no need to split it.",
            
            "**❌ BAD CASE:**",
            "question: how's last month GMV",
            "task type: data-analysis task",
            "question list : ['last month GMV'] ",
            "retrieve the data and then generate the report",
            "why this is a bad case: the question was not properly split for a data-analysis task",

            "**❌ BAD CASE:**",
            "question: what is the ratio of female clients who has membership",
            "task type: query task",
            "question list : [what is the number of female clients, what is the number of female clients who has membership] ",
            "retrieve the required data",
            "why is a bad case: split the simple query task to two sub-questions, which is unnecessary.",

            "**❌ BAD CASE:**",
            "question: query lbs for 6 bags of Fritos Chili Cheese",
            "task type: query task",
            "question list : [What is the weight per bag of Fritos Chili Cheese?] ",
            "retrieve the required data",
            "why is a bad case: should add condition '6 bags' in the question list",

            "**✅ GOOD CASE:**",
            "domain default rule: price anomaly is more than $30",
            "question: analyze product price anomalies with a $50 threshold",
            "task type: data-analysis task",
            "question list : [which products have price anomalies above $50, how concentrated are those anomalies by category, which products contribute most to the anomaly amount] ",
            "retrieve the required data and then generate the report",
            "why is a good case: the user explicitly gave $50, so the split must use $50 instead of the default $30",

            "**✅ GOOD CASE:**",
            "domain default rule: compare yesterday gmv with the lowest daily gmv during last 30 days",
            "question: check whether yesterday gmv is abnormal compared with the lowest daily gmv in the last 7 days",
            "task type: data-analysis task",
            "question list : [what is yesterday gmv, what is the lowest daily gmv in the last 7 days, what is the gap and anomaly direction] ",
            "retrieve the required data and then generate the report",
            "why is a good case: the user explicitly gave last 7 days, so the split must use 7 days instead of the default 30 days",

            "**❌ BAD CASE:**",
            "domain default rule: price anomaly is more than $30",
            "question: analyze product price anomalies with a $50 threshold",
            "task type: data-analysis task",
            "question list : [which products have price anomalies above $30] ",
            "retrieve the required data and then generate the report",
            "why is a bad case: the planner ignored the explicit user threshold and reverted to the default rule value",

            "**❌ BAD CASE:**",
            "domain default rule: compare yesterday gmv with the lowest daily gmv during last 30 days",
            "question: check whether yesterday gmv is abnormal compared with the lowest daily gmv in the last 7 days",
            "task type: data-analysis task",
            "question list : [what is yesterday gmv, what is the lowest daily gmv in the last 30 days] ",
            "retrieve the required data and then generate the report",
            "why is a bad case: the planner ignored the explicit user time window and reverted to the default rule value",

            
            tool_usage_info,
            "",
            "Rules:",
            f"- If the previous step failed and retry_count < {self.max_retries}, correct the arguments and retry.",
            f"- If it still fails after {self.max_retries} retries, switch methods or acknowledge that the task cannot be completed.",
            "- For data-retrieval errors, allow at most two retries. If both retries fail, skip that sub-problem, continue reasoning, and try to solve the overall user request as completely as possible.",
            "- For analytical reasoning tasks, you must call the report tool at the end to summarize the existing data. Do not end the task directly.",
            "- The thought field must be written in English.",
            "- Never mention any tool name, program name, system name, application name, module name, or class name in the thought field.",
            "- The `completion_message_md` field must be written in the same language as the user's requested output language.",
            "- Output must be strict JSON.",
            "",
            "Please output the next step according to the historical steps:",
            "{",
            '"thought": "Your reasoning. Do not reveal any tool name, program name, system name, application name, module name, or class name in the thought. Keep it within 100 words.",',
            '"action": {"tool": "...", "args": {...}} or null,',
            '"completion_message_md": "Only when action is null because the task failed, got blocked, or cannot continue safely, provide one short user-facing markdown paragraph only, with no table, list, heading, code block, or emoji. If the task ends successfully, output an empty string."',
            "}"
        ])
        
        prompt = "\n".join(prompt_parts).strip()

        # logger.info(f"plan_next_step prompt: {prompt}")
        response = await self._call_llm_plan(prompt, customer_id, llm_config, output_lang=output_lang)
        if isinstance(response, str):
            response = llm_rslt_base_parser(response)
            # response = json.loads(response)
        action = response["action"]
        if (
            action is not None
            and action.get("tool") == "report_summarize"
            and not has_current_session_sql_results
        ):
            logger.warning(
                "planner report hook blocked: session_uuid=%s planned report_summarize before generate_data_result",
                session_uuid,
            )
            repair_prompt = (
                prompt
                + "\n\nPlanner Hook Feedback:\n"
                + self._report_tool_guard_prompt(output_lang)
                + "\nRe-plan now. Return strict JSON only."
            )
            response = await self._call_llm_plan(repair_prompt, customer_id, llm_config, output_lang=output_lang)
            if isinstance(response, str):
                # response = json.loads(response)
                response = llm_rslt_base_parser(response)
            action = response["action"]
        completion_message_md = str(response.get("completion_message_md", "") or "").strip()
        if action is None and not completion_message_md:
            reason = history[-1].extract_error_reason() if history else ""
            completion_message_md = self._default_completion_message(output_lang, reason) if reason else ""
        if action is not None:
            completion_message_md = ""

        # 自动计算 retry_count
        retry_count = 0
        if action is not None:
            for step in reversed(history):
                if step.action == action:
                    retry_count = step.retry_count + 1
                    break

        return Step(
            thought=response["thought"],
            action=action,
            retry_count=retry_count,
            error_reason=history[-1].extract_error_reason() if history else None,
            completion_message_md=completion_message_md,
        )

# ======================
# 6. 智能体主类（集成重试 + 反思）
# ======================

class SmartAgent:
    """
    智能体主类，集成了规划、工具执行、重试和反思功能
    
    属性:
        planner: 规划智能体实例
        tools: 可用工具字典，键为工具名称，值为工具实例
        max_steps: 最大执行步骤数
        max_retries: 最大重试次数
        memory_manager: 记忆管理器
        report_sql_result_appendix: 报告任务的SQL结果是否作为附录推送
    """
    def __init__(self, tools: List[Tool], max_steps: int = 8, max_retries: int = 2, memory_manager=None,
                 *, planner=None, hook_registry=None, policy=None, hook_checkpoint_store=None):
        """
        初始化智能体主类
        
        Args:
            tools: 可用工具列表
            max_steps: 最大执行步骤数，默认为8
            max_retries: 最大重试次数，默认为2
            memory_manager: 记忆管理器，默认为None（会自动创建）
        """
        self.planner = planner if planner is not None else PlannerAgent(tools, max_retries=max_retries)
        self.policy = policy if policy is not None else AnalysisPolicy()
        self.tools = {tool.name: tool for tool in tools}
        self.max_steps = max_steps
        self.max_retries = max_retries
        # 使用外部传入的memory_manager，如果没有传入则创建新的实例
        from .memory import MemoryManager
        self.memory_manager = memory_manager if memory_manager is not None else MemoryManager(max_rounds=5)
        self.report_sql_result_appendix = False
        self.hook_registry = hook_registry if hook_registry is not None else build_default_hook_registry()
        self.hook_checkpoint_store = hook_checkpoint_store if hook_checkpoint_store is not None else HookCheckpointStore()

    async def _prefetch_domain_context(
        self,
        user_question: str,
        llm_config: Dict[str, Any],
        session_uuid: str,
        conversation_history: str,
        customer_id: int | None = None,
        subject_id: int | None = None,
        max_prompt_bytes: int | None = None,
    ) -> None:
        try:
            subject_schema_payload = (
                await asyncio.to_thread(db_thread, get_subject_schema, customer_id, subject_id)
                if customer_id and subject_id
                else {}
            )
            # logger.info(f"subject_schema_payload: {subject_schema_payload}")
            context = await prefetch_domain_context(
                question=user_question,
                conversation_history=conversation_history,
                llm_config=llm_config,
                customer_id=customer_id or 0,
                subject_schema=subject_schema_payload,
                limit=2,
                max_prompt_bytes=max_prompt_bytes,
            )
            self.planner.set_prefetched_domain_context(session_uuid, context)
            # logger.info(
            #     "smart_agent.prefetch_domain_context.done session_uuid=%s matched_domains=%s schema_focus_count=%s",
            #     session_uuid,
            #     context.get("matched_domains", []),
            #     len(context.get("schema_focus", [])),
            # )
        except Exception as exc:
            if max_prompt_bytes is not None:
                raise
            logger.error(f"planner domain prefetch failed: {exc}")
            self.planner.set_prefetched_domain_context(session_uuid, {})

    async def _execute_tool(self, tool_name: str, args: Dict[str, Any], 
                           on_event: Optional[Callable] = None, 
                           user_question: Optional[str] = None, 
                           llm_config: Optional[Dict[str, Any]] = None,
                           customer_id: Optional[int] = None,
                           user_id: Optional[int] = None,
                           user_token: Optional[str] = None,
                           subject_id: Optional[int] = None,
                           task_id: Optional[str] = None,
                           session_uuid: Optional[str] = None,
                           chat_id: Optional[str] = None,
                           output_lang: str = "zh",
                           manager=None) -> str:
        """执行工具并返回结果
        
        Args:
            tool_name: 工具名称
            args: 工具参数
            on_event: 事件回调函数
            user_question: 用户问题，用于safe_call
            llm_config: LLM配置，用于safe_call
            customer_id: 客户ID，用于safe_call
            user_id: 用户ID，用于safe_call
            user_token: 用户令牌，用于safe_call
            subject_id: 主题ID，用于safe_call
            task_id: 任务ID，用于safe_call
            session_uuid: 会话UUID，用于标识当前会话并传递给工具进行缓存
            manager: 连接管理器实例，用于获取停止信号
            
        Returns:
            工具执行结果
        """
        try:
            # 查找工具
            if tool_name not in self.tools:
                error_msg = i18n.t("agent_unknown_tool", output_lang, tool_name=tool_name)
                if on_event:
                    await on_event(AgentEventType.ERROR, {
                        "message": error_msg
                    })
                # 记录工具调用失败
                self.memory_manager.record_tool_call(
                    tool_name=tool_name,
                    parameters=args,
                    result=error_msg,
                    success=False,
                    error_reason=i18n.t("agent_unknown_tool_reason", output_lang)
                )
                return error_msg
            
            tool = self.tools[tool_name]
            self.policy.before_tool(tool_name, args)
            # 发送工具执行开始事件
            if on_event:
                await on_event(AgentEventType.TOOL_EXECUTION_START, {
                    "tool_name": tool_name,
                    "params": args
                })
            
            # 调用工具的safe_call方法，确保正确传入session_uuid参数
            result = await tool.safe_call(
                task_description=user_question,
                llm_config=llm_config,
                on_event=on_event,
                customer_id=customer_id,
                user_id=user_id,
                user_token=user_token,
                subject_id=subject_id,
                task_id=task_id,
                session_uuid=session_uuid,  # 确保session_uuid参数被正确传递给工具
                chat_id=chat_id,
                output_lang=output_lang,
                manager=manager,  # 传递manager参数给工具
                **self.policy.tool_context(self, session_uuid),
                **args
            )
            
            
            normalized_result = result if self.policy.structured_results else _normalize_tool_observation(result)
            failure_reason = (str(result.get("error") or "tool failed")
                              if isinstance(result, dict) and result.get("status") == "error"
                              else _extract_tool_failure_reason(normalized_result))
            is_failed_result = bool(failure_reason)

            # 失败结果要回流给 planner，而不是按成功写入记忆
            if is_failed_result:
                failed_code = result.get("code") if isinstance(result, dict) else None
                failed_params = result.get("params") if isinstance(result, dict) else None
                failed_params = failed_params if isinstance(failed_params, dict) else {}
                error_type = result.get("error_type") if isinstance(result, dict) else None
                if not failed_code and failure_reason:
                    # 无稳定码的失败（工具内部异常被 safe_call 包了一层）：把原因与异常类型带上，
                    # 否则日志与 reason 里只剩一句 "The step failed."，等于没信息。
                    failed_params = {**failed_params, "error": str(failure_reason)[:400]}
                    if error_type:
                        failed_params["error_type"] = str(error_type)
                guidance = failure_fields(failed_code, failed_params)
                # 后台必须能还原一次失败：只留 code 时，"哪个组、因为什么、模型打算怎么修"
                # 全在事件流里，服务端日志查不到。结构化一行，方便 grep 与按 tool 聚合。
                logger.warning(
                    "tool.failed tool=%s run=%s code=%s type=%s params=%s error=%s reason=%s fix=%s",
                    tool_name, task_id, failed_code, error_type, _brief(failed_params, 800),
                    _brief(failure_reason, 500), _brief(guidance.get("reason"), 600),
                    _brief(guidance.get("fix"), 300))
                if is_run_level(failed_code):
                    # 运行级错误（运行被替换/过期/存储不可用）：模型改不了，重试只会空转。
                    # 直接终止本轮，由 run_query 用 i18n 文案告诉用户发生了什么。
                    logger.warning("tool.failed_run_level tool=%s run=%s code=%s params=%s",
                                   tool_name, task_id, failed_code, _brief(failed_params, 800))
                    raise AnalysisError(failed_code, **failed_params)
                # 工具自己已经把这条失败写进过程时间线（如整组查询失败发了 GROUP_COMPLETED），
                # 这里再发一次就是同一失败两条事件——由工具声明 reported，不再补发。
                already_reported = isinstance(result, dict) and bool(result.get("reported"))
                if on_event and not already_reported:
                    await on_event(AgentEventType.TOOL_EXECUTION_ERROR, {
                        "tool_name": tool_name,
                        "error": failure_reason,
                        "code": failed_code,
                        "params": failed_params,
                    })
                self.memory_manager.record_tool_call(
                    tool_name=tool_name,
                    parameters=args,
                    result=normalized_result,
                    success=False,
                    error_reason=failure_reason
                )
                # 只带 code 时模型不知道该改哪：把原因和下一步动作一起回给它
                if isinstance(normalized_result, dict):
                    normalized_result = {**normalized_result, **guidance}
                return normalized_result
                
            # 发送工具执行结果事件
            if on_event:
                if not self.policy.suppress_result(tool_name):
                    await on_event(AgentEventType.TOOL_EXECUTION_RESULT, {
                        "tool_name": tool_name,
                        "result": normalized_result
                    })
            # 记录工具调用成功
            self.memory_manager.record_tool_call(
                tool_name=tool_name,
                parameters=args,
                result=normalized_result,
                success=True
            )
                
            # logger.info("执行结果")
            # logger.info(result)
                
            return normalized_result
                
        except Exception as e:
            failure_code = getattr(e, "code", None)
            timeout_completion = (failure_code == "ANALYSIS_STOPPED"
                and getattr(e, "params", {}).get("why") == "timeout"
                and getattr(self.policy, "store", None) is not None)
            if timeout_completion:
                await asyncio.to_thread(self.policy.store.update, lambda state: state.update(
                    completion_reason={"code": failure_code, "why": "timeout"}))
            # 未编码的异常（JSONDecodeError、KeyError、provider 返回 None 后崩在 .get 上）最难查：
            # 事件里只有一句 str(e)，连是哪个工具、哪一行抛的都没有。
            logger.warning(
                "tool.exception tool=%s run=%s code=%s type=%s message=%s args=%s frame=%s",
                tool_name, task_id, failure_code, type(e).__name__, _brief(str(e), 800),
                _brief(args, 400), _brief(_last_traceback_frame(), 500))
            if is_run_level(failure_code) and not timeout_completion:
                # 运行级错误不回流给模型：它没有可改的地方，重试只是把同一句失败再说一遍。
                raise
            error_msg = f"[执行异常] {str(e)}"
            # 发送工具执行错误事件
            if on_event:
                await on_event(AgentEventType.TOOL_EXECUTION_ERROR, {
                    "tool_name": tool_name,
                    "error": str(e), "code": failure_code, "params": getattr(e, "params", {}),
                })
            # 记录工具调用失败
            self.memory_manager.record_tool_call(
                tool_name=tool_name,
                parameters=args,
                result=error_msg,
                success=False,
                error_reason=str(e)
            )
            if not self.policy.structured_results:
                return error_msg
            # 稳定码必须保留：策略门禁（工具在当前阶段不可用、参数覆盖可信上下文、需先 replan）
            # 就走这条路返回，丢掉 code 后模型只能读一句英文，前端也无法本地化。
            failure = {"status": "error", "error": str(e)}
            code = getattr(e, "code", None)
            if code:
                failure["code"] = str(code)
            params = getattr(e, "params", None)
            params = params if isinstance(params, dict) else {}
            if params:
                failure["params"] = params
            failure.update(failure_fields(code, params))
            return failure

    async def _load_subject_schema_context(self, customer_id: Optional[int], subject_id: Optional[int]) -> Dict[str, Any]:
        if not customer_id or not subject_id:
            return {}
        try:
            return await asyncio.to_thread(db_thread, get_subject_schema, customer_id, subject_id)
        except Exception as exc:
            logger.warning(f"hook subject schema load failed: {exc}")
            return {}

    async def _maybe_interrupt_with_hook(
        self,
        *,
        tool_name: str,
        args: Dict[str, Any],
        context: Dict[str, Any],
        on_event: Optional[Callable],
    ) -> Optional[Dict[str, Any]]:
        hook = await asyncio.to_thread(self.hook_registry.match, tool_name, args, context)
        if not hook:
            return None
        session_uuid = str(context.get("session_uuid") or "")
        if hook.max_usage_count is not None:
            used = await asyncio.to_thread(
                db_thread, self.hook_checkpoint_store.get_usage_count, session_uuid, hook.hook_type
            )
            if used >= hook.max_usage_count:
                logger.info(
                    "hook usage limit reached: hook_type=%s session_uuid=%s used=%s/%s",
                    hook.hook_type, session_uuid, used, hook.max_usage_count,
                )
                raise RuntimeError("人工确认次数达到上限，请调整问题后重试")
        checkpoint = await asyncio.to_thread(hook.build_checkpoint, tool_name, args, context)
        saved_checkpoint = await asyncio.to_thread(db_thread, self.hook_checkpoint_store.save, checkpoint)
        if not saved_checkpoint:
            raise RuntimeError("等待点保存失败，运行已停止")
        if hook.max_usage_count is not None:
            await asyncio.to_thread(
                db_thread, self.hook_checkpoint_store.increment_usage, session_uuid, hook.hook_type
            )
        if on_event:
            await on_event(AgentEventType.HOOK_REQUIRED, saved_checkpoint)
        return saved_checkpoint

    async def _interrupt_after_tool(self, tool_name, args, observation, context, on_event):
        hook = self.hook_registry.match_after(tool_name, args, observation, context)
        if hook is None:
            return None
        checkpoint = hook.build_after_checkpoint(tool_name, args, observation, context)
        saved = await asyncio.to_thread(db_thread, self.hook_checkpoint_store.create_pending, checkpoint,
                                       hook.pending_artifact(observation))
        if not saved:
            raise RuntimeError("等待点保存失败，运行已停止")
        await hook.after_persisted(saved, observation)
        if on_event:
            await on_event(AgentEventType.HOOK_REQUIRED, saved)
        return saved

    async def run(self, customer_id: int, user_id: int, subject_id: int, task_id: str, user_question: str, llm_config: Dict[str, Any], user_token: str, output_lang: str = "zh",
            on_event: Optional[Callable] = None, session_uuid: Optional[str] = None, chat_id: Optional[str] = None, manager=None,
            resume_from_hook: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """
        运行智能体处理用户问题的主方法，协调整个智能体执行流程
        
        Args:
            customer_id: 客户ID
            user_id: 用户ID
            subject_id: 科目ID
            task_id: 任务ID
            user_question: 用户问题文本
            llm_config: LLM配置字典，包含模型等配置信息
            user_token: 用户令牌
            on_event: 事件回调函数，用于通知各种智能体事件，默认为None
            session_uuid: 会话UUID，用于标识当前会话并缓存工具调用结果，默认为None
            chat_id: 对话ID，默认为None
            manager: 连接管理器实例，用于实时获取停止信号，默认为None
            
        Returns:
            包含处理结果的字典，包含user_question、steps、final_answer和session_uuid字段
        """
        # 确保有session_uuid，如果没有提供则生成一个新的
        if not session_uuid:
            session_uuid = str(uuid_module.uuid4())
            logger.info(f"为请求生成新的会话UUID: {session_uuid}")
        
        # 如果没有提供chat_id，可以使用session_uuid或生成一个基于task_id的ID
        if not chat_id:
            chat_id = session_uuid or f"chat_{task_id}"

        previous_conversation_history = ""
        try:
            simplified_memory = self.memory_manager.get_simplified_memory_json(chat_id=chat_id)
            previous_conversation_history = (simplified_memory or {}).get("question", "")
        except Exception as exc:
            logger.warning(f"planner domain prefetch memory read failed: {exc}")
        
        resume_strategy = (resume_from_hook or {}).get("resume_strategy", "direct_tool_resume")
        if resume_strategy not in {"direct_tool_resume", "next_planner_step"}:
            raise ValueError("unsupported hook resume strategy")
        is_resuming_from_hook = bool(resume_from_hook)
        if is_resuming_from_hook:
            resumed_memory = self.memory_manager.resume_round(chat_id=chat_id, round_id=task_id)
            if resumed_memory is None:
                self.memory_manager.start_new_round(round_id=task_id, chat_id=chat_id, user_question=user_question)
        else:
            # 开始新的对话轮次，创建记忆
            self.memory_manager.start_new_round(round_id=task_id, chat_id=chat_id, user_question=user_question)
        await self.policy.prefetch(self,
            user_question=user_question,
            llm_config=llm_config,
            session_uuid=session_uuid,
            conversation_history=previous_conversation_history,
            customer_id=customer_id,
            subject_id=subject_id,
        )
        
        history: List[Step] = _build_history_from_memory(self.memory_manager.get_current_memory())
        steps_output = []
        resume_action = (resume_from_hook or {}).get("action") if is_resuming_from_hook and resume_strategy == "direct_tool_resume" else None
        skip_hook_once = bool(resume_action)
        subject_schema_payload: Optional[Dict[str, Any]] = None


        for step_idx in range(self.max_steps):
            # 检查是否收到停止信号
            # 优先使用manager获取最新的stop signal，然后再检查传入的stop_signal
            # 使用to_thread包装同步调用，避免阻塞事件循环
            if _supports_stop_manager(manager):
                current_stop_signal = await asyncio.to_thread(manager.get_stop_signal, task_id)
            else:
                current_stop_signal = None
            if current_stop_signal and current_stop_signal.is_set():
                if getattr(self.policy, "store", None) is not None:
                    await asyncio.to_thread(self.policy.store.cancel)
                logger.info(f"执行被截断，任务ID: {task_id}")
                # 发送执行被截断事件
                if on_event:
                    await on_event(AgentEventType.EXECUTION_STOPPED, {
                        "task_id": task_id,
                        "step": step_idx
                    })
                # 返回已执行的步骤结果
                return {
                    "user_question": user_question,
                    "steps": steps_output,
                    "final_answer": i18n.t("agent_execution_stopped", output_lang),
                    "session_uuid": session_uuid,
                    "stopped": True
                }
            
            before_step = getattr(self.policy, "before_step", None)
            if before_step:
                await before_step()
            if step_idx == 0 and resume_action and not getattr(self.policy, "completion_only", False):
                current_step = Step(
                    thought=str(
                        (resume_from_hook or {}).get("thought")
                        or i18n.t("agent_hook_resume_default_thought", output_lang)
                    ),
                    action=resume_action,
                )
            else:
                current_step = await self.planner.plan_next_step(
                    user_question,
                    customer_id,
                    history,
                    llm_config,
                    self.memory_manager,
                    chat_id=chat_id,
                    session_uuid=session_uuid,
                    output_lang=output_lang,
                )
            steps_output.append({
                "step": step_idx + 1,
                "thought": current_step.thought,
                "action": current_step.action,
                "retry_count": current_step.retry_count
            })

            # 发送思考事件
            if on_event and current_step.thought:
                await on_event(AgentEventType.THOUGHT, {
                    "content": current_step.thought,
                    "step": step_idx + 1
                })

            logger.info("agent.planned_action task_id=%s step=%s tool=%s", task_id, step_idx + 1,
                        (current_step.action or {}).get("tool"))
            if trace.enabled():
                # 决策要能复盘：只记工具名时，"它为什么选了这一步"永远查不出来。
                logger.info("agent.planner_step task_id=%s step=%s retry=%s thought=%s "
                            "action=%s completion=%s", task_id, step_idx + 1, current_step.retry_count,
                            trace.text(current_step.thought, 1200),
                            trace.text(current_step.action, 1500),
                            trace.text(current_step.completion_message_md, 800))
            if current_step.action is None:
                if on_event and current_step.completion_message_md:
                    await on_event(AgentEventType.COMPLETION_MESSAGE, {
                        "content": current_step.completion_message_md
                    })
                if on_event:
                    await on_event(AgentEventType.THOUGHT_COMPLETED, {})
                await self.policy.complete(self, on_event, session_uuid, chat_id)

                return {
                    "user_question": user_question,
                    "steps": steps_output,
                    "final_answer": current_step.completion_message_md or i18n.t("agent_task_finished", output_lang),
                    "session_uuid": session_uuid    
                }

            # 检查是否超过最大重试次数
            if current_step.retry_count > self.max_retries:
                hook_context = {"task_id": task_id}
                tool_name = current_step.action["tool"]
                obs = f"[放弃] 工具 {current_step.action['tool']} 已重试 {self.max_retries} 次仍失败。"
                # 记录失败的工具调用
                self.memory_manager.record_tool_call(
                    tool_name=current_step.action['tool'],
                    parameters=current_step.action['args'],
                    result=obs,
                    success=False,
                    error_reason=f"超过最大重试次数 ({self.max_retries})")
            else:
                tool_name = current_step.action["tool"]
                args = current_step.action["args"]
                # 前钩子与后钩子必须看到同一份上下文：after 钩子（步骤审核）要按 scope 建 store，
                # 只给 task_id 时 `production_store(scope, run_id)` 直接缺参数。
                hook_context = {
                    "task_id": task_id,
                    "chat_id": chat_id,
                    "session_uuid": session_uuid,
                    "user_question": user_question,
                    "planner_thought": current_step.thought,
                    "llm_config": llm_config,
                    "chat_history_summary": previous_conversation_history,
                    "schema_context": subject_schema_payload,
                    "domain_context": self.policy.tool_context(self, session_uuid).get("prefetched_domain_context") or {},
                    "customer_id": customer_id,
                    "user_id": user_id,
                    "subject_id": subject_id,
                    "output_lang": output_lang,
                }

                guarded_observation = None
                if self.policy.progress_guard:
                    guarded_observation = self.policy.progress_guard.before_action(
                        current_step.action, self.policy.progress_state(), current_step.retry_count)

                if guarded_observation is not None:
                    obs = guarded_observation
                    skip_hook_once = False
                else:
                    if not skip_hook_once:
                        if subject_schema_payload is None and self.hook_registry.has_before_hooks:
                            subject_schema_payload = await self._load_subject_schema_context(customer_id, subject_id)
                            hook_context["schema_context"] = subject_schema_payload
                        checkpoint = await self._maybe_interrupt_with_hook(
                            tool_name=tool_name,
                            args=args,
                            context=hook_context,
                            on_event=on_event,
                        )
                        if checkpoint:
                            return {
                                "user_question": user_question,
                                "steps": steps_output,
                                "final_answer": "",
                                "session_uuid": session_uuid,
                                "hook_pending": True,
                                "hook_id": checkpoint.get("hook_id"),
                            }
                    else:
                        skip_hook_once = False

                    # 发送工具调用事件
                    if on_event:
                        self.policy.on_action(self, tool_name)

                        await on_event(AgentEventType.TOOL_CALL, {
                            "tool_name": tool_name,
                            "tool_params": args
                        })

                    # 执行工具并获取结果
                    obs = await self._execute_tool(tool_name, args, on_event=on_event, user_question=user_question, llm_config=llm_config,
                                                 customer_id=customer_id, user_id=user_id, subject_id=subject_id, task_id=task_id,
                                                 user_token=user_token, session_uuid=session_uuid, chat_id=chat_id, output_lang=output_lang, manager=manager)
            if self.policy.progress_guard:
                obs = self.policy.progress_guard.observe(current_step.action, obs, self.policy.progress_state())
            current_step.observation = obs
            logger.info(
                "agent.step_observation task_id=%s step=%s tool=%s observation=%s",
                task_id,
                step_idx + 1,
                tool_name,
                Step._observation_text(obs) if not self.policy.structured_results else "structured result",
            )
            if trace.enabled():
                # 工具结果要能复盘：结构化结果只有一句 "structured result" 时，
                # "这一组到底返回了什么、给了什么下一步"全靠猜。
                summary = obs if not isinstance(obs, dict) else {
                    key: obs.get(key) for key in
                    ("status", "code", "reported", "analysis_status", "next", "artifact", "groups")
                    if key in obs}
                logger.info("agent.tool_result task_id=%s step=%s tool=%s summary=%s result=%s",
                            task_id, step_idx + 1, tool_name, trace.text(summary, 800),
                            trace.text(obs, trace.limit()))
            history.append(current_step)
            steps_output[-1]["observation"] = obs

            if on_event and not self.policy.suppress_result(tool_name):
                await on_event(AgentEventType.TOOL_RESULT, {
                                "tool_name": tool_name,
                                "observation": obs
                            })
            checkpoint = await self._interrupt_after_tool(tool_name, current_step.action.get("args", {}),
                                                         obs, hook_context, on_event)
            if checkpoint:
                return {"user_question": user_question, "steps": steps_output,
                        "final_answer": "", "session_uuid": session_uuid,
                        "hook_pending": True, "hook_id": checkpoint.get("hook_id"),
                        "checkpoint": checkpoint}
            if self.policy.is_terminal_result(tool_name, obs):
                if on_event:
                    await on_event(AgentEventType.THOUGHT_COMPLETED, {})
                await self.policy.complete(self, on_event, session_uuid, chat_id)
                return {"user_question": user_question, "steps": steps_output,
                        "final_answer": i18n.t("agent_task_finished", output_lang),
                        "session_uuid": session_uuid, "completed": True}

        # # 构建超时情况下的最终答案
        # final_result = {
        #     "summary": "任务超时未完成",
        #     "session_uuid": session_uuid
        # }
        
        # # 尝试从Redis获取缓存的工具调用结果
        # try:
        #     redis_client = get_redis_client()
        #     if redis_client:
        #         pattern = f"tool_call:{session_uuid}:*"
        #         cached_results = []
                
        #         for key in redis_client.scan_iter(match=pattern):
        #             try:
        #                 tool_name = key.split(":")[-1]
        #                 cached_data = redis_client.get(key)
        #                 if cached_data:
        #                     cached_results.append({
        #                         "tool_name": tool_name,
        #                         "tool_result": json.loads(cached_data)
        #                     })
        #             except Exception as e:
        #                 logger.error(f"获取缓存结果时出错，键={key}: {e}")
                
        #         if cached_results:
        #             final_result["cached_tool_results"] = cached_results
        #             final_result["summary"] = f"任务超时未完成，但已收集到{len(cached_results)}个工具调用结果"
        # except Exception as e:
        #     logger.error(f"获取最终缓存结果时出错: {e}")
        
        # # 记录最终结果（任务超时）
        # self.memory_manager.record_final_answer(final_result)
        
        final_answer = i18n.t("agent_task_timeout", output_lang)
        if getattr(self.policy, "store", None) is not None:
            from .analysis.completion import evidence_completion
            state = await asyncio.to_thread(self.policy.store.summary)
            final_answer = evidence_completion(state, output_lang)
            await asyncio.to_thread(self.policy.store.mark_answer_sent)
            if on_event:
                await on_event(AgentEventType.COMPLETION_MESSAGE, {"content": final_answer})
            await self.policy.complete(self, on_event, session_uuid, chat_id)
        return {
            "user_question": user_question,
            "steps": steps_output,
            "final_answer": final_answer,
            "session_uuid": session_uuid
        }

    async def _push_all_cached_results(self, on_event: Optional[Callable], session_uuid: str, chat_id: Optional[str] = None, is_report_appendix: bool = False):
        from .analysis_result_publisher import AnalysisResultPublisher

        await AnalysisResultPublisher(self.memory_manager, self._collect_cached_results_sync).publish(
            on_event, session_uuid, chat_id, is_report_appendix
        )

    def _collect_cached_results_sync(self, session_uuid: str) -> Dict[str, Any]:
        """同步收集会话对应的 Redis 缓存结果。"""
        result = {
            "all_cached_results": [],
            "data_completion_payload": None,
        }
        try:
            redis_client = RedisHelper(db=get_db_for_name("history")).client()
            if not redis_client:
                return result

            pattern = f"tool_call:{session_uuid}:*"
            for key in redis_client.scan_iter(match=pattern):
                try:
                    if isinstance(key, bytes):
                        key = key.decode("utf-8", errors="ignore")
                    key_parts = key.split(":")
                    if len(key_parts) < 4:
                        logger.warning(f"跳过不合法的缓存键，键: {key}，会话UUID: {session_uuid}")
                        continue
                    cached_data = redis_client.get(key)
                    if not cached_data:
                        continue
                    if isinstance(cached_data, bytes):
                        cached_data = cached_data.decode("utf-8", errors="ignore")
                    result["all_cached_results"].append({
                        "redis_key": key,
                        "tool_name": key_parts[-2],
                        "tool_result": json.loads(cached_data)
                    })
                except Exception as e:
                    logger.error(f"获取缓存结果时出错，键={key}: {e}")

            data_completion_key = f"report_data_completion:{session_uuid}"
            data_completion_cached = redis_client.get(data_completion_key)
            if data_completion_cached:
                if isinstance(data_completion_cached, bytes):
                    data_completion_cached = data_completion_cached.decode("utf-8", errors="ignore")
                result["data_completion_payload"] = json.loads(data_completion_cached)
        except Exception as e:
            logger.error(f"同步收集缓存结果时出错，会话UUID={session_uuid}: {e}")
        return result

# ======================
# 7. 测试：验证重试 + 智能调整
# ======================
