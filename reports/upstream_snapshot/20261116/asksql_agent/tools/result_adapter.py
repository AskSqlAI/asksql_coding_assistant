"""Keep analysis cache/observation conventions out of generic tool calls."""
import asyncio

from asksql_business.tools.i18n import i18n


class StructuredResultAdapter:
    async def process(self, tool, result, context):
        return result

    def error(self, tool, error):
        # Keep the stable machine code. The project contract is that callers branch on
        # `code`, never on the message text; dropping it here left the planner with only
        # the (language-dependent) human fallback to reason about the failure.
        # `error_type` is for failures without a code (KeyError, JSONDecodeError, TypeError):
        # without it both the log and the planner see a bare message and cannot tell
        # "the provider returned nothing" from "our code indexed the wrong key".
        result = {"status": "error", "error": str(error), "error_type": type(error).__name__}
        code = getattr(error, "code", None)
        if code:
            result["code"] = str(code)
        params = getattr(error, "params", None)
        if params:
            result["params"] = params
        return result


class AnalysisResultAdapter:
    async def process(self, tool, result, context):
        from .tools import _cache_tool_result_sync, logger
        name = tool.name
        if name == "report_summarize":
            return "报告已成功生成完毕，无需继续调用其他工具，直接结束当前分析任务。"
        session = context.get("session_uuid")
        if session:
            try:
                await asyncio.to_thread(_cache_tool_result_sync, name, session, result)
            except Exception as exc:
                logger.error("工具写入 Redis 缓存时出错: %s, error: %s", name, exc)
        if name == "attribution_analyze" and not isinstance(result, str):
            return "数据已成功取得并缓存，请仔细阅读工具说明并规划下一步。"
        if name == "generate_data_result":
            language = context.get("output_lang", "english")
            failed = [i18n.t("agent_generate_data_result_failed_item", language,
                             question=item.get("question", ""), error=item["error"])
                      for item in result if item.get("error")]
            if failed:
                if len(failed) < len(result):
                    failed.append(i18n.t("agent_generate_data_result_partial_success", language))
                return failed
            return i18n.t("agent_generate_data_result_all_success", language)
        if name == "report_question_template":
            return ("已成功匹配到报告模板并已取得生成报告所需的全部数据，请直接生成报告。" if result
                    else "未匹配到报告模板，请调用意图识别工具，进行后续操作。")
        return result

    def error(self, tool, error):
        if tool.name == "report_summarize":
            return f"[错误] 报告生成失败: {error}"
        return f"[错误] 工具调用失败: {error}"
