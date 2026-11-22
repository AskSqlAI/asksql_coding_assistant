"""Plan and SQL generation for the management-only SQL Coder.

No function in this module opens a user database connection or executes SQL.
"""

from __future__ import annotations

import copy
import re
from typing import Any

from asksql_business.tools.i18n import i18n


class CoderError(ValueError):
    """Domain error with a stable machine code so the message can be localized.

    ``message`` remains a human fallback; ``code`` is the language-neutral contract
    the frontend maps to a localized string. No caller may branch on the message text.
    """

    def __init__(self, message: str = "", code: str = "", params=None):
        super().__init__(message)
        self.code = code or "CODER_ERROR"
        self.params = params or {}


def confirmed_entry(value):
    """Normalize one confirmed fact into a stable, language-agnostic entry."""
    if isinstance(value, dict):
        return {"question_id": str(value.get("question_id") or value.get("id") or ""),
                "question": str(value.get("question") or value.get("title") or "")[:1000],
                "answer": str(value.get("answer") or value.get("answer_text") or value.get("value") or "")[:1000]}
    return str(value)[:1000]


def merge_confirmed(existing, incoming):
    """Union confirmed facts, de-duplicating structured answers by question_id.

    Deliberately never matches localized text: structured entries are keyed by
    ``question_id`` and free-form facts by their own value.
    """
    result, keys = [], set()
    for value in [*(existing or []), *(incoming or [])]:
        entry = confirmed_entry(value)
        if isinstance(entry, dict):
            key = ("q", entry["question_id"] or entry["question"])
        else:
            if not entry:
                continue
            key = ("t", entry)
        if key in keys:
            continue
        keys.add(key)
        result.append(entry)
    return result[-30:]


def normalize_coder_questions(raw):
    """Structured choices for new questions; old string checkpoints remain answerable."""
    if not isinstance(raw, list) or not 1 <= len(raw) <= 5:
        raise CoderError("Clarification requires 1 to 5 questions", code="CLARIFY_QUESTIONS_COUNT_INVALID")
    questions, seen = [], set()
    for index, value in enumerate(raw, 1):
        item = {"title": value} if isinstance(value, str) else value
        if not isinstance(item, dict):
            raise CoderError("Invalid clarification question", code="CLARIFY_QUESTION_INVALID")
        question_id = str(item.get("id") or f"q{index}")
        title = str(item.get("title") or item.get("question") or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", question_id) or question_id in seen:
            raise CoderError("Invalid or duplicate clarification question id", code="CLARIFY_QUESTION_ID_INVALID")
        if not title or len(title) > 1000:
            raise CoderError("Clarification question must be 1 to 1000 characters",
                             code="CLARIFY_QUESTION_TEXT_INVALID")
        seen.add(question_id)
        options, option_ids = [], set()
        raw_options = item.get("options", [])
        if not isinstance(raw_options, list) or len(raw_options) > 6:
            raise CoderError("At most 6 options per question", code="CLARIFY_OPTIONS_TOO_MANY")
        for option_index, value in enumerate(raw_options, 1):
            option = {"label": value} if isinstance(value, str) else value
            if not isinstance(option, dict):
                raise CoderError("Invalid clarification option", code="CLARIFY_OPTION_INVALID")
            option_id = str(option.get("id") or f"option{option_index}")
            label = str(option.get("label") or "").strip()
            if (not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", option_id) or
                    option_id == "__manual__" or option_id in option_ids):
                raise CoderError("Invalid or duplicate clarification option id", code="CLARIFY_OPTION_ID_INVALID")
            if not label or len(label) > 500:
                raise CoderError("Clarification option must be 1 to 500 characters",
                                 code="CLARIFY_OPTION_TEXT_INVALID")
            option_ids.add(option_id)
            options.append({"id": option_id, "label": label, "recommended": bool(option.get("recommended"))})
        if len(options) == 1:
            raise CoderError("Provide at least two meaningful options; open questions may use manual input only",
                             code="CLARIFY_OPTIONS_TOO_FEW")
        recommended = str(item.get("recommended_option_id") or "")
        if recommended and recommended not in option_ids:
            raise CoderError("Recommended option does not exist", code="CLARIFY_RECOMMENDED_MISSING")
        if not recommended:
            recommended = next((option["id"] for option in options if option["recommended"]), "")
        for option in options:
            option["recommended"] = option["id"] == recommended
        questions.append({"id": question_id, "title": title,
            "description": str(item.get("description") or "")[:1000], "options": options,
            "recommended_option_id": recommended, "allow_manual": True, "required": True})
    return questions


def normalize_coder_answers(raw, questions, lang="english"):
    """Resolve choices from the server checkpoint, never trust browser supplied labels."""
    questions = normalize_coder_questions(questions)
    if not isinstance(raw, list) or len(raw) != len(questions):
        raise CoderError("Answer every clarification question", code="CLARIFY_ANSWERS_INCOMPLETE")
    by_id = {question["id"]: question for question in questions}
    answers = {}
    for item in raw:
        if not isinstance(item, dict):
            raise CoderError("Invalid clarification answer", code="CLARIFY_ANSWER_INVALID")
        question_id = item.get("question_id")
        if not isinstance(question_id, str) or question_id not in by_id or question_id in answers:
            raise CoderError("Clarification answer references an unknown or duplicate question",
                             code="CLARIFY_ANSWER_QUESTION_INVALID")
        question = by_id[question_id]
        answer_type = item.get("answer_type")
        option_id = None
        if answer_type == "choice":
            option_id = item.get("option_id")
            option = next((option for option in question["options"] if option["id"] == option_id), None)
            if not option:
                raise CoderError("Selected clarification option does not exist", code="CLARIFY_OPTION_NOT_FOUND")
            answer_text = option["label"]
        elif answer_type == "manual":
            if not isinstance(item.get("text"), str):
                raise CoderError("Manual answer must be text", code="CLARIFY_MANUAL_NOT_TEXT")
            answer_text = item["text"].strip()
            if not answer_text or len(answer_text) > 1000:
                raise CoderError("Manual answer must be 1 to 1000 characters", code="CLARIFY_MANUAL_TEXT_INVALID")
        else:
            raise CoderError("Choose an option or provide manual input", code="CLARIFY_ANSWER_TYPE_INVALID")
        answers[question_id] = {"question_id": question_id, "question": question["title"],
            "answer_type": answer_type, "option_id": option_id, "answer_text": answer_text}
    ordered = [answers[question["id"]] for question in questions]
    header = i18n.t("coder_clarification_supplement_header", lang)
    label = i18n.t("coder_clarification_answer_label", lang)
    text = header + "\n\n" + "\n\n".join(
        f"{index}. {item['question']}\n{label}: {item['answer_text']}" for index, item in enumerate(ordered, 1))
    return ordered, text


def normalize_graph(raw: dict[str, Any]) -> dict[str, Any]:
    nodes = raw.get("nodes") if isinstance(raw, dict) else None
    if not isinstance(nodes, list) or not 1 <= len(nodes) <= 20:
        raise CoderError("plan must contain 1 to 20 nodes", code="PLAN_NODES_COUNT_INVALID")
    normalized: list[dict[str, Any]] = []
    ids: set[str] = set()
    for index, item in enumerate(nodes):
        if not isinstance(item, dict):
            raise CoderError("invalid plan node", code="PLAN_NODE_INVALID")
        node_id = str(item.get("id") or item.get("node_id") or f"n{index + 1}").strip()
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,39}", node_id) or node_id in ids:
            raise CoderError("duplicate or invalid plan node id", code="PLAN_NODE_ID_INVALID")
        ids.add(node_id)
        deps = item.get("depends_on") or []
        if not isinstance(deps, list):
            raise CoderError("depends_on must be a list", code="PLAN_DEPENDS_ON_INVALID")
        # The plan node's declared type is the single authority for what must be generated.
        # It therefore has to be explicit: silently defaulting to "model" would exempt the
        # node from the SP query-completeness rule. `type` is accepted as a synonym of `kind`.
        kind = str(item.get("kind") or item.get("type") or "").strip().lower()
        if kind not in {"query", "model"}:
            raise CoderError("every plan node needs an explicit kind/type of query or model",
                             code="PLAN_NODE_KIND_INVALID")
        keywords = item.get("keywords") or []
        if not isinstance(keywords, list):
            raise CoderError("keywords must be a list", code="PLAN_KEYWORDS_INVALID")
        normalized.append({
            "id": node_id,
            "title": str(item.get("title") or item.get("intent") or "").strip()[:300],
            "question": str(item.get("question") or item.get("intent") or "").strip()[:4000],
            "kind": kind,
            "depends_on": [str(dep).strip() for dep in deps],
            "keywords": [str(value).upper()[:40] for value in keywords if isinstance(value, str)][:12],
            "inputs": str(item.get("inputs") or "")[:1000],
            "outputs": str(item.get("outputs") or "")[:1000],
        })
        if not normalized[-1]["title"] or not normalized[-1]["question"]:
            raise CoderError("plan node needs title and question", code="PLAN_NODE_TEXT_MISSING")
    edges = [
        {"from": dep, "to": node["id"], "type": "depends_on"}
        for node in normalized for dep in node["depends_on"]
    ]
    for edge in raw.get("edges") or []:
        if not isinstance(edge, dict):
            raise CoderError("invalid plan edge", code="PLAN_EDGE_INVALID")
        source, target = str(edge.get("from") or ""), str(edge.get("to") or "")
        relation = str(edge.get("type") or "depends_on")
        if source not in ids or target not in ids or relation not in {
            "depends_on", "calls", "reads_from", "writes_to", "produces"
        }:
            raise CoderError("invalid plan edge reference or type", code="PLAN_EDGE_REFERENCE_INVALID")
        candidate = {"from": source, "to": target, "type": relation}
        if candidate not in edges:
            edges.append(candidate)
        if relation == "depends_on":
            target_node = next(node for node in normalized if node["id"] == target)
            if source not in target_node["depends_on"]:
                target_node["depends_on"].append(source)
    order = topological_order(normalized)
    return {"nodes": normalized, "edges": edges, "order": order}


def topological_order(nodes: list[dict[str, Any]]) -> list[str]:
    from asksql_business.tools.dependency_graph import dependency_order, GraphError
    try:
        return dependency_order(nodes)
    except GraphError as exc:
        message, code = {
            "duplicate": ("duplicate node id", "PLAN_NODE_ID_DUPLICATE"),
            "cycle": ("cyclic subproblem dependency", "PLAN_DEPENDENCY_CYCLE"),
            "unknown": (f"unknown dependency: {exc.node}", "PLAN_DEPENDENCY_UNKNOWN"),
        }[exc.kind]
        raise CoderError(message, code=code) from exc


def extract_generated_sql(raw: Any) -> str:
    if isinstance(raw, list) and not raw:
        raise CoderError("generate_sql returned no SQL", code="GENERATED_SQL_EMPTY")
    result = raw[0] if isinstance(raw, list) and raw else raw
    if isinstance(result, dict):
        status = str(result.get("STATUS") or result.get("status") or "ok").lower()
        if status not in {"ok", "success"}:
            raise CoderError("generate_sql failed", code="GENERATED_SQL_FAILED")
        result = result.get("SQL") or result.get("sql") or result.get("generated_sql") or ""
    sql = str(result or "").strip()
    fenced = re.fullmatch(r"```(?:sql)?\s*\n([\s\S]*?)\n?```", sql, flags=re.I)
    if fenced:
        sql = fenced[1].strip()
    if not sql:
        raise CoderError("generate_sql returned empty SQL", code="GENERATED_SQL_EMPTY")
    if len(sql) > 500000:
        raise CoderError("generate_sql returned oversized SQL", code="GENERATED_SQL_TOO_LARGE")
    return sql


def preserve_unchanged_node_ids(raw: dict[str, Any], previous: dict[str, Any] | None) -> dict[str, Any]:
    """Keep stable IDs when a plan revision leaves a node unchanged."""
    if not previous or not isinstance(raw.get("nodes"), list):
        return raw
    result = copy.deepcopy(raw)
    old_by_content = {
        (str(node.get("title") or "").strip(), str(node.get("question") or "").strip()): node.get("id")
        for node in previous.get("nodes") or [] if isinstance(node, dict)
    }
    remap = {}
    for node in result["nodes"]:
        if not isinstance(node, dict):
            continue
        old_id = old_by_content.get((str(node.get("title") or "").strip(),
                                     str(node.get("question") or "").strip()))
        new_id = node.get("id") or node.get("node_id")
        if old_id and new_id and old_id != new_id:
            remap[str(new_id)] = str(old_id)
    if not remap:
        return result
    existing_ids = {str(node.get("id") or node.get("node_id")) for node in result["nodes"] if isinstance(node, dict)}
    if any(old_id in existing_ids and old_id not in remap for old_id in remap.values()):
        raise CoderError("plan revision reused an unchanged node ID for another node", code="PLAN_NODE_ID_REUSED")
    for node in result["nodes"]:
        if not isinstance(node, dict):
            continue
        node_id = str(node.get("id") or node.get("node_id") or "")
        if node_id in remap:
            node["id"] = remap[node_id]
            node.pop("node_id", None)
        node["depends_on"] = [remap.get(str(dep), str(dep)) for dep in node.get("depends_on") or []]
    for edge in result.get("edges") or []:
        if isinstance(edge, dict):
            edge["from"] = remap.get(str(edge.get("from")), edge.get("from"))
            edge["to"] = remap.get(str(edge.get("to")), edge.get("to"))
    return result



