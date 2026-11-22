from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Optional

#: 分析流程自己的 hook 类型。`run_query` 靠它回答一个问题：这次续跑属于哪条流程。
#: 漏登记的后果很隐蔽——续跑不报错，而是悄悄退回 legacy 流程（旧的 SQL 生成 + 总结），
#: 已经审核过的计划和已经跑出来的结果全部作废。新增分析类 hook 必须加进这里。
HOOK_TYPE_ANALYSIS_PLAN_REVIEW = "analysis_plan_review"
HOOK_TYPE_ANALYSIS_CLARIFICATION = "analysis_clarification"
HOOK_TYPE_ANALYSIS_STEP_REVIEW = "analysis_step_review"
ANALYSIS_HOOK_TYPES = frozenset({HOOK_TYPE_ANALYSIS_PLAN_REVIEW, HOOK_TYPE_ANALYSIS_CLARIFICATION,
                                 HOOK_TYPE_ANALYSIS_STEP_REVIEW})


@dataclass
class HookMatchResult:
    hook_type: str
    checkpoint: Dict[str, Any]


@dataclass
class HookResolutionResult:
    status: str
    checkpoint: Dict[str, Any]
    resume_payload: Optional[Dict[str, Any]] = None
    message: str = ""
    resume_strategy: str = "direct_tool_resume"


class BaseExecutionHook:
    hook_type = ""
    priority = 0
    trigger = "before_tool"
    max_usage_count: Optional[int] = None

    def should_interrupt(self, tool_name: str, args: Dict[str, Any], context: Dict[str, Any]) -> bool:
        return False

    def should_interrupt_after(self, tool_name, args, observation, context):
        return False

    def build_after_checkpoint(self, tool_name, args, observation, context):
        raise NotImplementedError

    def pending_artifact(self, observation):
        return None

    async def after_persisted(self, checkpoint, observation):
        return None

    def build_checkpoint(self, tool_name: str, args: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
        raise NotImplementedError

    async def resolve_submission(
        self,
        checkpoint: Dict[str, Any],
        submission: Dict[str, Any],
        context: Dict[str, Any],
    ) -> HookResolutionResult:
        raise NotImplementedError
