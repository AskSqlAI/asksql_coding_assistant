import json
import time
from openai import OpenAI, OpenAIError
from .agent.json_repair import MAX_DECISION_CHARS, close_unbalanced_json, strip_fence
from .core.sql_coder_contracts import CoderError
from .errors import ContractError, ModelError
from .serialization import json_default

# Chat Completions is the only protocol, but the two families that use it put the reasoning
# switch in different places on the same call: DeepSeek reads `extra_body.thinking`, OpenAI
# reads `reasoning_effort` on its reasoning models. Messages, `stream`, JSON mode and the delta
# shape are shared, so one request builder covers both.
PROVIDERS = ("deepseek", "openai")
THINKING_EFFORTS = ("low", "medium", "high")
DEFAULT_THINKING_EFFORT = "high"


def _effort(value):
    effort = str(value or "").strip().lower()
    if effort not in THINKING_EFFORTS:
        raise ContractError("llm.thinking_effort must be low, medium or high", value=effort)
    return effort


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
                repaired = close_unbalanced_json(raw_text)
                if repaired is None:
                    reason = f"invalid JSON: {error}"
                    break
                try:
                    result = json.loads(repaired)
                except (json.JSONDecodeError, ValueError, TypeError) as repaired_error:
                    reason = f"invalid JSON: {repaired_error}"
                    break
                continue
            continue
        break
    if not isinstance(result, dict):
        raise ValueError(reason)
    return result


class ModelClient:
    """User-configured Chat Completions transport over the OpenAI SDK; no request retries."""
    def __init__(self, config, token=None, log=None):
        self.config, self.token, self.log = config, token, log
        self.values = config.require("llm","protocol","base_url","model")
        if self.values["protocol"] != "chat_completions":
            raise ContractError("Only chat_completions is implemented")
        self.model = str(self.values["model"])
        self.base_url = str(self.values["base_url"]).rstrip("/")
        self.provider = self._provider()
        self.reasoning = self._provider_reasons()
        self.timeout = self.values.get("timeout_seconds", 120)
        self.thinking_effort = _effort(self.values.get("thinking_effort") or DEFAULT_THINKING_EFFORT)

    def _provider(self):
        declared = str(self.values.get("provider") or "").strip().lower()
        if declared:
            if declared not in PROVIDERS:
                raise ContractError("llm.provider must be deepseek or openai", value=declared)
            return declared
        # Undeclared configs are identified by URL/model name; existing runtime.yaml files carry
        # no provider field and must keep working unchanged.
        identity = (self.base_url + " " + self.model).lower()
        return "deepseek" if "deepseek" in identity else "openai"

    def _provider_reasons(self):
        if self.provider == "deepseek":
            return True
        return self.model.lower().startswith(("gpt-5","o1","o3","o4"))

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
        if output_type == "json_object":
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
            raise CoderError("The model returned a decision that could not be parsed",
                             code="MODEL_DECISION_INVALID",
                             params={"chars": len(text), "error": str(error),
                                     "head": text[:200], "tail": text[-120:]}) from error

    def generate(self, contract, schema):
        from .core.sql_coder_contracts import extract_generated_sql
        text = "".join(self.stream("Generate a complete read-only SQL query in the supplied dialect. "
                                  "Use only the supplied schema, confirmed business definitions and upstream SQL. "
                                  "Do not execute SQL. Return one SQL code block.",
                                  {"contract": contract, "schema": schema}, tag="generate"))
        return extract_generated_sql({"sql": text, "status": "success"})
