"""Optional progress and cooperative budgets; enabled only by the Coder policy."""
import hashlib
import json
import time


class AgentProgressError(ValueError):
    """Carries a stable code so the UI can localize it.

    ``message`` is an English fallback only; no caller may branch on it. The frontend maps
    ``code`` through ``coder_err_<CODE>``, exactly like every other CoderError.
    """

    def __init__(self, message: str = "", code: str = "", params=None):
        super().__init__(message)
        self.code = code or "AGENT_PROGRESS_ERROR"
        self.params = params or {}


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                    default=str).encode()).hexdigest()


def progress_value(value):
    """Stream message identities change on retries, without changing the SQL result."""
    if isinstance(value, dict):
        return {key: progress_value(item) for key, item in value.items()
                if key not in {"message_id", "progress_warning"}}
    if isinstance(value, (list, tuple)):
        return [progress_value(item) for item in value]
    return value


class ProgressGuard:
    def __init__(self, max_retries=0):
        # The loop's own retry budget. While retries remain the guard stays out of the way,
        # because the engine still owes the model its give-up observation and that soft
        # landing is far more useful than killing the run one step early.
        self.max_retries = max_retries
        self.previous = None
        self.repeated = 0
        self.blocked = None
        self.blocked_detail = {}

    def before_action(self, action, state, retry_count=0):
        key = fingerprint([action, state])
        if self.blocked != key:
            return
        tool = str((action or {}).get("tool") or "")
        detail = self.blocked_detail.get(key) or {}
        # A *failing* action that still has retry budget is left to the loop's own give-up
        # escape hatch: that soft landing tells the model what happened, whereas stopping
        # one step early just kills the run with a generic no-progress error. Repeats that
        # never failed (e.g. re-reading the same schema) are still cut immediately.
        if detail.get("failed") and retry_count <= self.max_retries:
            return
        raise AgentProgressError(
            f"The same action produced no new result and the retry budget of "
            f"{self.max_retries} is exhausted" + (f" (tool: {tool})" if tool else "")
            + (f"; last error: {detail.get('error')}" if detail.get("error") else ""),
            code="AGENT_NO_PROGRESS",
            params={"tool": tool, "retry_limit": self.max_retries,
                    "error_code": detail.get("error_code", ""), "error": detail.get("error", "")})

    def observe(self, action, observation, state):
        signature = fingerprint(progress_value([action, observation, state]))
        self.repeated = self.repeated + 1 if signature == self.previous else 0
        self.previous = signature
        self.blocked = fingerprint([action, state]) if self.repeated else None
        if self.blocked and isinstance(observation, dict):
            self.blocked_detail[self.blocked] = {
                "failed": observation.get("status") == "error" or bool(observation.get("error")),
                "error_code": str(observation.get("code") or ""),
                "error": str(observation.get("error") or "")[:300]}
        if self.repeated and isinstance(observation, dict):
            # Model-facing text stays language-neutral English, like every other
            # observation the planner prompts read.
            return {**observation, "progress_warning":
                    "This action produced no new result. Change the tool or its arguments, "
                    "or finish explicitly; repeating it again stops the run."}
        return observation


class RunBudget:
    def __init__(self, max_calls=100, max_seconds=600):
        self.max_calls, self.max_seconds = max_calls, max_seconds
        self.calls, self.started = 0, time.monotonic()

    def check(self):
        if time.monotonic() - self.started >= self.max_seconds:
            raise AgentProgressError("The run reached its time limit; the current complete SQL was kept.",
                                     code="AGENT_TIME_LIMIT")

    def model_call(self):
        self.check()
        if self.calls >= self.max_calls:
            raise AgentProgressError("The run reached its model call limit; the current complete SQL was kept.",
                                     code="AGENT_CALL_LIMIT")
        self.calls += 1
