from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Optional

#: Hook types owned by the analysis flow. `run_query` uses them to answer one question: which
#: flow does this resume belong to. Omitting a type here fails silently: the resume does not
#: error out but quietly falls back to the legacy flow (old SQL generation plus summarisation),
#: discarding the reviewed plan and every result already produced. Any new analysis hook must
#: be registered here.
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
