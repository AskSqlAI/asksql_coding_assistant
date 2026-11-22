from __future__ import annotations

from typing import Any, Dict, List, Optional

from .base import BaseExecutionHook


class ExecutionHookRegistry:
    def __init__(self, hooks: List[BaseExecutionHook]):
        if len({hook.hook_type for hook in hooks}) != len(hooks):
            raise ValueError("duplicate hook type")
        self._hooks = hooks
        self._hook_map = {hook.hook_type: hook for hook in hooks}

    @property
    def has_hooks(self) -> bool:
        return bool(self._hooks)

    @property
    def has_before_hooks(self):
        return any(hook.trigger == "before_tool" for hook in self._hooks)

    def match(self, tool_name: str, args: Dict[str, Any], context: Dict[str, Any]) -> Optional[BaseExecutionHook]:
        return self._select([hook for hook in self._hooks if hook.should_interrupt(tool_name, args, context)])

    def match_after(self, tool_name, args, observation, context):
        return self._select([hook for hook in self._hooks
                             if hook.should_interrupt_after(tool_name, args, observation, context)])

    @staticmethod
    def _select(matches):
        if not matches:
            return None
        matches.sort(key=lambda hook: hook.priority, reverse=True)
        if len(matches) > 1 and matches[0].priority == matches[1].priority:
            raise ValueError("multiple hooks matched with equal priority")
        return matches[0]

    def get(self, hook_type: str) -> Optional[BaseExecutionHook]:
        return self._hook_map.get(str(hook_type or "").strip())


