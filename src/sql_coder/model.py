import json
import time
from openai import OpenAI, OpenAIError
from .agent.json_repair import (MAX_DECISION_CHARS, close_unbalanced_json, strip_fence,
                                trim_extra_closers)
from .core.sql_coder_contracts import CoderError
from .errors import ContractError, ModelError
from .providers import canonical_provider, resolve_base_url
from .serialization import json_default

# Chat Completions is the only protocol, so every vendor below is reached over the same
# transport. `provider` only selects how the reasoning switch is expressed on that call:
# DeepSeek reads `extra_body.thinking`, OpenAI reads `reasoning_effort` on its reasoning models,
# and the remaining vendors are plain Chat Completions endpoints with nothing extra to send.
# Aliases exist because users name the same vendor by product (ark, dashscope) or by company.
PROVIDERS = {
    "openai": "openai",
    "deepseek": "deepseek",
    "kimi": "kimi", "moonshot": "kimi",
    "doubao": "doubao", "ark": "doubao",
    "qwen": "qwen", "dashscope": "qwen",
    "glm": "glm", "zhipu": "glm",
    "minimax": "minimax",
    "hunyuan": "hunyuan", "tencent": "hunyuan",
    "xiaomi": "xiaomi", "mimo": "xiaomi",
    # Self-hosted gateways (vLLM, Ollama, one-api) and any other OpenAI-compatible endpoint.
    "generic": "generic", "openai_compatible": "generic",
}
THINKING_EFFORTS = ("low", "medium", "high")
DEFAULT_THINKING_EFFORT = "high"

# The repair call sees the failed text and the parser error and may only fix structure: a model
# that regenerates the decision would silently replace the planner's reasoning, which is worse
# than failing with a code the caller can act on. Only the wrapper key is prescribed — the text
# being repaired is not always a planner decision (memory preparation uses the same entry point).
REPAIR_INSTRUCTION = (
    "You repair one malformed JSON text. You are given the original text and the parser error. "
    "Fix the structure only: add or drop brackets and commas, escape quotes and newlines, and delete "
    "any prose or second object that follows the JSON. "
    "Never add, remove or rewrite a field, value, SQL statement, question, option or sentence: every "
    "string you return must already appear verbatim in the original text. "
    "Return one JSON object whose outermost key is exactly `repaired_result`; its value is the "
    "repaired content of the original text, keeping the shape and the values the original had. "
    "Add no other key. Output JSON only: no explanation, no code fence."
)


def _effort(value):
    effort = str(value or "").strip().lower()
    if effort not in THINKING_EFFORTS:
        raise ContractError("llm.thinking_effort must be low, medium or high", value=effort)
    return effort


def _is_openai_reasoning(model):
    """OpenAI's reasoning families take `reasoning_effort` and the `developer` role.

    The `-chat` snapshots (`gpt-5.2-chat-latest`) are Chat Completions variants of the same
    family: they keep the `system` role and reject the reasoning switch, so they are excluded.
    """
    name = str(model).lower()
    return name.startswith(("gpt-5", "o1", "o3", "o4")) and "-chat" not in name


def _decoded(text):
    # Logged inputs and answers keep their JSON structure so the file reads the way the model saw
    # it; SQL, prose and malformed JSON stay verbatim.
    try:
        value = json.loads(text)
    except (TypeError, ValueError):
        return text
    return value if isinstance(value, (dict, list)) else text


def _messages(request):
    return [{"role": message["role"], "content": _decoded(message["content"])}
            for message in request["messages"]]


def _coerce_plan_payload(result):
    """The planner must yield exactly one JSON object; normalize the provider's failures into one.

    Strip a fence, then append the closing brackets a model dropped, and only then give up. The
    provider hands back raw text when its own parse fails (or a JSON-encoded string when the model
    double-encodes), so the decision is inspected as a value instead of being trusted as a dict.
    Nothing inside the object is rewritten: when the text is cut mid-string the repair refuses and
    this raises, so the caller reports a coded failure.
    """
    original = type(result).__name__
    reason = f"planner result is {original}, not a JSON object"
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
                result = _decode_decision(raw_text, error)
                if result is None:
                    reason = f"invalid JSON: {error}"
                    break
            continue
        break
    if not isinstance(result, dict):
        raise ValueError(reason)
    return result


def _action_tool(value):
    """The tool an object decides on, or None when it carries no structured action."""
    action = value.get("action") if isinstance(value, dict) else None
    return action.get("tool") if isinstance(action, dict) else None


def _decode_decision(raw_text, error):
    """Parse one planner decision, repairing the two shapes models actually return.

    A trailing redundant bracket and an object followed by extra content are both complete
    objects; only the text around them is wrong. Truncated replies keep going through
    `close_unbalanced_json`. Anything still unparsable returns None, so the caller raises
    MODEL_DECISION_INVALID rather than guessing inside the decision.
    """
    trimmed = trim_extra_closers(raw_text)
    if trimmed is not None:
        try:
            return json.loads(trimmed)
        except (json.JSONDecodeError, ValueError, TypeError):
            pass
    if "Extra data" in str(error):
        try:
            value, end = json.JSONDecoder().raw_decode(raw_text)
        except (json.JSONDecodeError, ValueError):
            return None
        # A prefix that carries no decision is a stray summary, not this step's decision.
        if not isinstance(value, dict) or not ("action" in value or "output" in value):
            return None
        leftover = raw_text[end:].strip()
        if leftover and leftover.strip("}],\n\r\t "):
            # A second complete object is ignorable only when it repeats the same decision: the
            # rewrite prompt asks for "the same decision again", and the model sometimes appends it
            # instead of fixing the text. Two *different* decisions are ambiguous, so the text goes
            # back through the repair instead of the first one being chosen silently.
            try:
                repeat, repeat_end = json.JSONDecoder().raw_decode(leftover)
            except (json.JSONDecodeError, ValueError):
                return None
            if not isinstance(repeat, dict) or leftover[repeat_end:].strip("}],\n\r\t "):
                return None
            first, second = _action_tool(value), _action_tool(repeat)
            if first and second and first != second:
                return None
            if not value.get("action") and repeat.get("action"):
                value = repeat
        return value
    repaired = close_unbalanced_json(raw_text)
    if repaired is not None:
        try:
            return json.loads(repaired)
        except (json.JSONDecodeError, ValueError, TypeError):
            pass
    return None


class ModelClient:
    """User-configured Chat Completions transport over the OpenAI SDK; no request retries."""
    def __init__(self, config, token=None, log=None):
        self.config, self.token, self.log = config, token, log
        # A provider is enough to reach a hosted API: the preset carries the base URL, so a
        # config no longer has to repeat what the vendor documents.
        self.values = config.require("llm","model")
        self.model = str(self.values["model"])
        declared = str(self.values.get("provider") or "").strip().lower()
        base_url = resolve_base_url(canonical_provider(declared) or declared,
                                    self.values.get("base_url"))
        if not base_url:
            raise ContractError("llm.base_url is required when llm.provider is 'generic'",
                                provider=declared or "generic")
        self.base_url = base_url
        self.provider = self._provider()
        self.reasoning = self._provider_reasons()
        self.timeout = self.values.get("timeout_seconds", 120)
        # `json_mode` exists for the gateways that reject `response_format: json_object`; the
        # planner and memory paths already tolerate a plain-text reply through the repair pass.
        self.json_mode = bool(self.values.get("json_mode", True))
        self.thinking_effort = _effort(self.values.get("thinking_effort") or DEFAULT_THINKING_EFFORT)

    def _provider(self):
        declared = str(self.values.get("provider") or "").strip().lower()
        # Aliases (moonshot, ark, custom, ollama...) name the same transport under another label.
        declared = canonical_provider(declared) or declared
        if declared:
            if declared not in PROVIDERS:
                raise ContractError("Unsupported llm.provider",
                                    value=declared, supported=sorted(set(PROVIDERS.values())))
            return PROVIDERS[declared]
        # Undeclared configs are identified by URL/model name; existing runtime.yaml files carry
        # no provider field and must keep working unchanged.
        identity = (self.base_url + " " + self.model).lower()
        if "deepseek" in identity:
            return "deepseek"
        if _is_openai_reasoning(self.model):
            return "openai"
        return "generic"

    def _provider_reasons(self):
        if self.provider == "deepseek":
            return True
        return self.provider == "openai" and _is_openai_reasoning(self.model)

    def _log(self, record):
        # Every model call leaves one raw output record; callers only pass a tag, the sink owns
        # the destination and the run/turn identity.
        if self.log:
            self.log(record)

    def _request(self, system, payload, output_type, thinking, effort):
        prompt = json.dumps(payload, ensure_ascii=False, default=json_default)
        # OpenAI's reasoning models take instructions from `developer`; `system` is rejected there.
        role = "developer" if self.provider == "openai" and self.reasoning else "system"
        request = {"model": self.model, "stream": True,
                   "messages": [{"role": role, "content": system},
                                {"role": "user", "content": prompt}]}
        if output_type == "json_object" and self.json_mode:
            request["response_format"] = {"type": "json_object"}
        if thinking:
            if not self.reasoning:
                raise ContractError("llm.model does not support thinking", model=self.model)
            request["reasoning_effort"] = effort
            if self.provider == "deepseek":
                request["extra_body"] = {"thinking": {"type": "enabled"}}
        elif self.provider == "deepseek":
            # Explicitly off: a DeepSeek endpoint can reason by default, and planner decisions
            # never need it (the trace costs ~3s before the first token).
            request["extra_body"] = {"thinking": {"type": "disabled"}}
        return request

    def _client(self):
        return OpenAI(api_key=self.config.secret("llm","api_key"), base_url=self.base_url,
                      timeout=self.timeout, max_retries=0)

    def stream(self, system, payload, output_type="text", thinking=None,
               yield_reasoning=False, thinking_effort=None, tag="stream"):
        if self.token:
            self.token.check()
        # `thinking=None` means off: planner decisions and JSON calls pass nothing, and they never
        # need a reasoning trace (it costs ~3s before the first token).
        enabled = False if thinking is None else bool(thinking)
        effort = self.thinking_effort if thinking_effort is None else _effort(thinking_effort)
        request = self._request(system, payload, output_type, enabled, effort)
        # The SDK timeout is per read; the deadline keeps one long stream from outliving the
        # configured budget in total.
        deadline = time.monotonic() + self.timeout
        client = self._client()
        try:
            completion = client.chat.completions.create(**request)
        except OpenAIError as error:
            if self.token:
                self.token.check()
            raise ModelError("Configured LLM request failed: " + str(error)) from error
        complete = False
        output = []
        try:
            for chunk in completion:
                if time.monotonic() >= deadline:
                    raise ModelError("Configured LLM request deadline exceeded")
                if self.token:
                    self.token.check()
                choice = chunk.choices[0] if chunk.choices else None
                if choice is None:
                    continue
                if choice.finish_reason in ("length", "content_filter"):
                    raise ModelError("Model stream did not complete normally")
                if choice.finish_reason == "stop":
                    complete = True
                delta = choice.delta
                if delta is None:
                    continue
                # DeepSeek streams its trace on `reasoning_content`; it must never reach the SQL
                # body or the decision parser, so it only leaves on its own channel.
                reasoning = getattr(delta, "reasoning_content", None)
                if yield_reasoning and reasoning:
                    yield ("reasoning", reasoning)
                if delta.content:
                    output.append(delta.content)
                    yield ("content", delta.content) if yield_reasoning else delta.content
            if not complete:
                raise ModelError("Model stream disconnected before completion")
        finally:
            completion.close()
            self._log({"call": "stream", "tag": tag, "model": self.model,
                       "messages": _messages(request),
                       "complete": complete, "output": _decoded("".join(output))})

    def json(self, system, payload, tag="json"):
        request = self._request(system + " Return one JSON object.", payload, "json_object",
                                False, self.thinking_effort)
        request["stream"] = False
        if self.token:
            self.token.check()
        try:
            completion = self._client().chat.completions.create(**request)
        except OpenAIError as error:
            if self.token:
                self.token.check()
            raise ModelError("Configured LLM request failed: " + str(error)) from error
        choice = completion.choices[0] if completion.choices else None
        if choice is None:
            raise ModelError("Model returned no completion choice")
        if choice.finish_reason in ("length", "content_filter"):
            raise ModelError("Model response did not complete normally")
        text = choice.message.content or ""
        self._log({"call": "json", "tag": tag, "model": self.model,
                   "messages": _messages(request), "output": _decoded(text)})
        try:
            return _coerce_plan_payload(text)
        except ValueError as error:
            repaired = self._repair_decision(text, error, tag)
            if repaired is not None:
                return repaired
            raise CoderError("The model returned a decision that could not be parsed",
                             code="MODEL_DECISION_INVALID",
                             params={"chars": len(text), "error": str(error),
                                     "head": text[:200], "tail": text[-120:]}) from error

    def _repair_decision(self, text, error, tag):
        """Ask once for a structural repair of the text that failed to parse.

        The request carries the original text and the parser error, and the instruction forbids
        touching content. The reply is wrapped as {"repaired_result": <repaired value>} so a repair
        can never be mistaken for a fresh decision. Returns None when the reply carries no wrapped
        value, so the caller reports MODEL_DECISION_INVALID instead of retrying again.
        """
        payload = {"parse_error": str(error), "invalid_decision": text}
        request = self._request(REPAIR_INSTRUCTION, payload, "json_object", False,
                                self.thinking_effort)
        request["stream"] = False
        if self.token:
            self.token.check()
        try:
            completion = self._client().chat.completions.create(**request)
        except OpenAIError as failure:
            if self.token:
                self.token.check()
            raise ModelError("Configured LLM request failed: " + str(failure)) from failure
        choice = completion.choices[0] if completion.choices else None
        if choice is None:
            raise ModelError("Model returned no completion choice")
        repaired_text = choice.message.content or ""
        self._log({"call": "json", "tag": f"{tag}:repair", "model": self.model,
                   "messages": _messages(request), "output": _decoded(repaired_text)})
        try:
            value = _coerce_plan_payload(repaired_text)
        except ValueError:
            return None
        # The wrapper is part of the contract: a bare value here means the model ignored the
        # instruction. Only the wrapper key and the dict shape are enforced — the caller's own
        # contract decides which inner keys matter (`action` for the planner, `definitions` for
        # memory preparation), so no field name is assumed here.
        decision = value.get("repaired_result")
        return decision if isinstance(decision, dict) else None

    def generate(self, contract, schema):
        from .core.sql_coder_contracts import extract_generated_sql
        text = "".join(self.stream("Generate a complete read-only SQL query in the supplied dialect. "
                                  "Use only the supplied schema, confirmed business definitions and upstream SQL. "
                                  "Do not execute SQL. Return one SQL code block.",
                                  {"contract": contract, "schema": schema}, tag="generate"))
        return extract_generated_sql({"sql": text, "status": "success"})
