from dataclasses import dataclass
from typing import Optional, Dict, Any
@dataclass
class Step:
    """
    One step of agent execution.

    Attributes:
        thought: the agent's reasoning for this step
        action: the operation to run (tool name and parameters); None means no operation
        observation: what the execution returned
        retry_count: how many times the current action has been retried
        error_reason: the failure reason extracted from the observation
    """
    thought: str
    action: Optional[Dict[str, Any]]
    observation: Optional[str] = None
    retry_count: int = 0  # retries already spent on the current action
    error_reason: Optional[str] = None  # failure reason extracted from the observation
    completion_message_md: str = ""  # user-facing task completion note (Markdown)

    def extract_error_reason(self) -> str:
        """Return the failure reason carried by a structured error observation.

        Tool failures reach the agent as ``{"status": "error", "error": ...}``; the planner only
        needs to know whether a step failed, so no free-text parsing of observations is done here.
        """
        if isinstance(self.observation, dict) and self.observation.get("status") == "error":
            return str(self.observation.get("error") or "tool failed")
        return ""
