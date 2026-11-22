"""Keep analysis cache/observation conventions out of generic tool calls."""
import asyncio

from ...i18n import i18n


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


