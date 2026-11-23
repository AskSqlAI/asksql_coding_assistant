"""Local JSON repair for model decisions, shared by the Coder and the analysis planner.

Providers asked for a JSON object still drop the final brace often enough that a strict parse
would fail a large share of runs. Two cheap, non-destructive repairs cover almost all of it:

* strip a ```` ```json ```` fence the model added despite being asked for a bare object;
* append the closing brackets the model dropped at the very end.

Nothing inside the object is ever rewritten. When the text is cut in the middle of a string, or a
bracket does not match, `close_unbalanced_json` gives up instead of guessing — inventing content is
worse than failing with a code the caller can act on.
"""
import json
from typing import Optional

# A decision is a few KB at most; anything near this is a runaway generation, not a decision.
MAX_DECISION_CHARS = 100_000


def strip_fence(text: str) -> str:
    """Remove one leading ```` ```json ```` and one trailing ```` ``` ````."""
    value = str(text or "").strip()
    if value.startswith("```"):
        lines = value.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        return "\n".join(lines).strip()
    return value


def trim_extra_closers(text: str, limit: int = 3) -> Optional[str]:
    """Drop redundant closing brackets a model appended after the object had already closed.

    Providers sometimes end a decision with one or two extra `}`; the object itself is complete,
    so a strict parse reports "Extra data" instead of a truncation. Each candidate is re-parsed in
    full before it is accepted and only a dict is returned, so a fragment that merely happens to
    parse is never mistaken for the decision.
    """
    value = str(text or "").rstrip()
    for _ in range(limit):
        if not value or value[-1] not in "}]":
            return None
        value = value[:-1].rstrip()
        try:
            if isinstance(json.loads(value), dict):
                return value
        except (json.JSONDecodeError, ValueError, TypeError):
            continue
    return None


def close_unbalanced_json(text: str) -> Optional[str]:
    """Append the closing brackets a model dropped at the very end of an otherwise valid object.

    Only trailing brackets are added — nothing inside the object is rewritten — and braces inside
    strings are ignored. Returns None when the text is genuinely cut inside a string or mismatched,
    because guessing there would invent content.
    """
    stack, in_string, escaped = [], False, False
    for char in text or "":
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char in "{[":
            stack.append(char)
        elif char in "}]":
            expected = "{" if char == "}" else "["
            if not stack or stack[-1] != expected:
                return None
            stack.pop()
    if in_string or not stack:
        return None
    return text + "".join("}" if char == "{" else "]" for char in reversed(stack))
