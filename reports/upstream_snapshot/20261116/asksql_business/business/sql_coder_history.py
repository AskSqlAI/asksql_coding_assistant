"""Bounded, evidence-based SQL history indexes. No model calls or SQL execution."""
import difflib
import re
from datetime import date

from django.db.models import Q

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


class SqlHistoryReader:
    def __init__(self, workspace_id, user_id=None):
        from asksql_business.models import SqlCoderRevision
        self.query = SqlCoderRevision.objects.filter(workspace_id=workspace_id, kind="sql", workspace__is_deleted=False)
        if user_id is not None:
            self.query = self.query.filter(workspace__owner_user_id=user_id)

    def overview(self):
        query = self.query.defer("content", "graph", "diff")
        items = list(query.order_by('-version')[:6])
        first = query.order_by('version').first()
        generated = query.filter(change_metadata__producer="coder").exclude(
            change_metadata__origin="restore").order_by('version').first()
        # A newly indexed revision cannot establish the first generation if older
        # legacy entries have no reliable producer information.
        if generated and query.filter(version__lt=generated.version, change_metadata={}).exclude(
                instruction="import").exists():
            generated = None
        return {"recent_changes": [revision_index(item) for item in items[:5]], "has_more": len(items) > 5,
                "first_ref": f"sql_v{first.version}" if first else None,
                "first_generated_ref": f"sql_v{generated.version}" if generated else None,
                "generated_origin_known": generated is not None}

    def search(self, query="", cursor=None, limit=5, date_from=None, date_to=None, topics=None, objects=None):
        """Search by explicit parameters only.

        Dates and clause/object filters arrive as structured tool arguments resolved by the
        model; the server never parses localized words out of ``query``. Language-neutral
        substring matching on the recorded instruction/index remains as a fallback.
        """
        if not isinstance(query, str) or len(query) > 500:
            raise CoderError("History query must be text of at most 500 characters", code="HISTORY_QUERY_INVALID")
        limit = positive_int(limit, "limit", 20)
        items = self.query
        try:
            start = date.fromisoformat(date_from) if date_from is not None else None
            end = date.fromisoformat(date_to) if date_to is not None else None
        except (ValueError, TypeError) as exc:
            raise CoderError("History dates must be YYYY-MM-DD", code="HISTORY_DATE_INVALID") from exc
        if start and end and start > end:
            raise CoderError("Invalid history date range", code="HISTORY_DATE_RANGE_INVALID")
        if start:
            items = items.filter(created_at__date__gte=start)
        if end:
            items = items.filter(created_at__date__lte=end)
        if cursor is not None:
            items = items.filter(version__lt=positive_int(cursor, "cursor"))
        terms = [query.strip()] if query.strip() else []
        for values in (topics, objects):
            if isinstance(values, list):
                terms += [str(value).strip()[:80] for value in values if isinstance(value, str) and value.strip()]
        terms = list(dict.fromkeys(terms))[:40]
        if terms:
            match = Q()
            for token in terms:
                match |= Q(instruction__icontains=token) | Q(change_metadata__search_text__icontains=token)
                # Legacy revisions have no index; server-side fallback, still return metadata only.
                match |= Q(change_metadata={}, content__icontains=token)
            items = items.filter(match)
        rows = list(items.defer("content", "graph", "diff").order_by('-version')[:limit + 1])
        return {"items": [revision_index(item) for item in rows[:limit]],
                "next_cursor": rows[limit - 1].version if len(rows) > limit else None,
                "date_from": start.isoformat() if start else None, "date_to": end.isoformat() if end else None,
                "match_basis": "text_candidates",
                "note": "Candidates must be confirmed by reading the actual diff; the summary is not runtime verification"}

    def read(self, reference, scope="full", start_line=None, end_line=None):
        version = sql_version(reference)
        if scope not in {"full", "range"}:
            raise CoderError("scope must be full or range", code="HISTORY_SCOPE_INVALID")
        item = self.query.filter(version=version).first()
        if not item:
            raise CoderError("SQL history does not exist or is outside this workspace", code="SQL_REVISION_NOT_FOUND")
        lines = item.content.splitlines()
        start, end = 1, len(lines)
        if scope == "range":
            start, end = positive_int(start_line, "start_line"), positive_int(end_line, "end_line")
            if end < start or start > len(lines) or end - start >= 200:
                raise CoderError("Invalid read range; at most 200 lines per call", code="HISTORY_RANGE_INVALID")
            end = min(end, len(lines))
        elif start_line is not None or end_line is not None:
            raise CoderError("Line ranges require scope=range", code="HISTORY_RANGE_NEEDS_SCOPE")
        return {**revision_index(item), "sql": item.content if scope == "full" else '\n'.join(lines[start - 1:end]),
                "scope": scope, "full_loaded": scope == "full", "start_line": start, "end_line": end,
                "total_lines": len(lines), "total_chars": len(item.content)}

    def change(self, reference, cursor=0, limit=100):
        version = change_version(reference)
        item = self.query.filter(version=version).first()
        if not item:
            raise CoderError("SQL change does not exist or is outside this workspace", code="SQL_CHANGE_NOT_FOUND")
        previous = self.query.filter(version=item.base_version).first()
        before = previous.content if previous else ""
        try:
            cursor = int(cursor)
        except (ValueError, TypeError) as exc:
            raise CoderError("Invalid diff cursor", code="CHANGE_CURSOR_INVALID") from exc
        if cursor < 0:
            raise CoderError("Invalid diff cursor", code="CHANGE_CURSOR_INVALID")
        limit = positive_int(limit, "limit", 200)
        lines = list(difflib.unified_diff(before.splitlines(), item.content.splitlines(),
            fromfile=f"sql_v{item.base_version}", tofile=f"sql_v{version}", n=3, lineterm=""))
        facts = build_change_metadata(before, item.content, item.instruction)
        selected = lines[cursor:cursor + limit]
        bounded, chars = [], 0
        for line in selected:
            excerpt = line[:2000] + (' ...[long line truncated; use read_sql for the full text]' if len(line) > 2000 else '')
            if chars + len(excerpt) > 12000:
                break
            bounded.append(excerpt)
            chars += len(excerpt) + 1
        truncated = any(len(line) > 2000 for line in selected)
        return {**revision_index(item), "actual_change": {key: value for key, value in facts.items() if key != "search_text"},
                "user_intent": item.instruction,
                "before_ref": f"sql_v{item.base_version}" if previous else None, "after_ref": f"sql_v{version}",
                "diff": '\n'.join(bounded), "diff_lines": len(lines), "diff_truncated": truncated,
                "next_cursor": cursor + len(bounded) if cursor + len(bounded) < len(lines) else None,
                "reason_basis": "The user only stated intent at the time; unrecorded reasons must be labelled as inference"}
