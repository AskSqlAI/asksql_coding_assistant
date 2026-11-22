"""Bounded, evidence-based SQL history indexes. No model calls or SQL execution."""
import difflib
import re
from datetime import date


from .sql_coder_contracts import CoderError

TOPICS = {
    "WHERE": "filter conditions", "JOIN": "joins", "GROUP BY": "grouping/aggregation", "HAVING": "aggregate filters",
    "ORDER BY": "ordering", "LIMIT": "row limit", "SELECT": "selected fields", "INSERT": "insert",
    "UPDATE": "update", "DELETE": "delete", "CREATE": "object creation", "ALTER": "object modification",
    "BEGIN": "procedure control", "EXCEPTION": "exception handling", "COMMIT": "transaction", "ROLLBACK": "transaction rollback",
}


def positive_int(value, name, maximum=None):
    if isinstance(value, bool) or not re.fullmatch(r"[1-9]\d*", str(value)):
        raise CoderError(f"{name} must be a positive integer", code="NOT_POSITIVE_INTEGER", params={"field": name})
    result = int(value)
    if maximum and result > maximum:
        raise CoderError(f"{name} exceeds the limit of {maximum}", code="VALUE_OVER_LIMIT", params={"field": name})
    return result


def sql_version(reference):
    match = re.fullmatch(r"sql_v([1-9]\d*)", str(reference))
    if not match:
        raise CoderError("Invalid SQL reference; expected sql_vN in this workspace", code="SQL_REFERENCE_INVALID")
    return int(match[1])


def change_version(reference):
    match = re.fullmatch(r"change_sql_v([1-9]\d*)", str(reference))
    if not match:
        raise CoderError("Invalid change reference; expected change_sql_vN in this workspace",
                         code="CHANGE_REFERENCE_INVALID")
    return int(match[1])


def _clauses(sql):
    # Textual evidence only: tolerate vendor scripts without pretending to parse SQL semantics.
    text = re.sub(r"--[^\n]*|/\*[\s\S]*?\*/", " ", sql)
    masked = re.sub(r"'(?:''|[^'])*'", lambda match: " " * len(match.group()), text)
    pattern = r"\b(" + "|".join(TOPICS) + r")\b"
    matches = list(re.finditer(pattern, masked, re.I))
    clauses = {}
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        key = re.sub(r"\s+", " ", match.group().upper())
        clauses.setdefault(key, []).append(re.sub(r"\s+", " ", text[match.start():end]).strip())
    return clauses


def build_change_metadata(before, after, instruction, provenance=None):
    old, new = _clauses(before), _clauses(after)
    changed = [key for key in TOPICS if old.get(key) != new.get(key)]
    hints = [f"{'added' if key not in old else 'removed' if key not in new else 'changed'} {TOPICS[key]} text"
             for key in changed]
    diff = list(difflib.unified_diff(before.splitlines(), after.splitlines(), n=0, lineterm=""))
    additions = sum(line.startswith('+') and not line.startswith('+++') for line in diff)
    deletions = sum(line.startswith('-') and not line.startswith('---') for line in diff)
    summary = "; ".join(hints[:5]) or "SQL text changed"
    changed_text = " ".join(line[1:] for line in diff if line[:1] in {'+', '-'} and line[:3] not in {'+++', '---'})
    objects = list(dict.fromkeys(re.findall(
        r"\b(?:FROM|JOIN|UPDATE|INTO|TABLE|PROCEDURE|FUNCTION)\s+([\w.`\[\]\"]+)", changed_text, re.I)))[:20]
    identifiers = list(dict.fromkeys(re.findall(r"\b[A-Za-z_][\w.]*\b",
        re.sub(r"'(?:''|[^'])*'", " ", changed_text))))[:40]
    metadata = {"schema_version": 1, "summary": summary[:400], "summary_basis": "text_diff",
                "topics": [TOPICS[key] for key in changed], "keywords": changed,
                "objects": objects, "identifiers": identifiers, "added_lines": additions, "removed_lines": deletions}
    metadata.update(provenance or {})
    metadata["search_text"] = " ".join([summary, str(instruction)[:1200], str(metadata.get("task_goal", ""))[:400], *changed,
                                         *metadata["topics"], *objects, *identifiers])[:2400]
    return metadata


def revision_index(item):
    metadata = item.change_metadata or {}
    return {"id": item.id, "kind": item.kind, "version": item.version, "base_version": item.base_version,
            "reference_id": f"{item.kind}_v{item.version}", "hash": item.content_hash,
            "change_ref": f"change_sql_v{item.version}" if item.kind == "sql" else None,
            "instruction": item.instruction[:400], "created_at": item.created_at.isoformat(),
            "task_goal": metadata.get("task_goal", "")[:400],
            "summary": metadata.get("summary") or "Historical commit; read the actual change on demand",
            "summary_basis": metadata.get("summary_basis", "unavailable"),
            "origin": metadata.get("origin", "import" if item.instruction == "import" else "legacy_unknown"),
            "topics": metadata.get("topics", []), "objects": metadata.get("objects", []),
            "identifiers": metadata.get("identifiers", []),
            "source_refs": metadata.get("source_refs", []), "run_id": metadata.get("run_id", "")}


