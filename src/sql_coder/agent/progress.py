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
        self.previous = None
        self.repeated = 0

    def before_action(self, action, state, retry_count=0):
        # Repeated observations are fed back to the model. RunBudget bounds the whole task.
        return None

    def observe(self, action, observation, state):
        signature = fingerprint(progress_value([action, observation, state]))
        self.repeated = self.repeated + 1 if signature == self.previous else 0
        self.previous = signature
        if self.repeated and isinstance(observation, dict):
            # Model-facing text stays language-neutral English, like every other
            # observation the planner prompts read.
            return {**observation, "progress_warning":
                    "This action produced no new result. Change the tool or its arguments, "
                    "or report the specific remaining obstacle using the evidence."}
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
