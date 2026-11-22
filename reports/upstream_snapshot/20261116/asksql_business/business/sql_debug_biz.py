# -*-coding:utf-8-*-
"""
SQL Debug module.

Locate the span selected by the user inside a SQL statement, rewrite it into a
standalone runnable query and execute it against the subject connection.

Supported selection targets:
  - one or several CTE intermediate tables   -> WITH <deps+target> SELECT * FROM <target>
  - a single UNION branch                    -> run that branch alone
  - a normal query / the main query          -> run it as-is
Non-SELECT raw selections are rejected (debug is read-only).
"""

import asyncio
import json
import os
import threading
import time
import traceback
import uuid

from django.db import close_old_connections
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from asksql_business.tools import cache_ts
from asksql_business.tools import conn_ts
from asksql_configs.configs_common.log_config_cs import log_config
from asksql_tasks.sql_process.sql_statements import scan_sql_statements as _scan_batch_statements

logger = log_config.get_log()

_SQL_DEBUG_VERSION_TTL = 6 * 60 * 60

# Depth-0 keywords, longest first so "union all" wins over "union".
_TOP_KEYWORDS = ("union all", "union", "except", "intersect", "with", "select", "as")
_UNION_KEYWORDS = ("union all", "union", "except", "intersect")

# Dialects without CTE support fall back to derived-table inlining.
_NON_CTE_DIALECTS = {"mysql-57", "mysql57", "mysql_5.7", "5.7"}

_FORBIDDEN_START_WORDS = (
    "insert", "update", "delete", "create", "drop", "alter", "truncate",
    "replace", "declare", "begin", "call", "exec", "grant", "revoke",
    "merge", "grant", "use", "show", "set",
)

_TASK_JSON_RUNTIME_KEYS = (
    "socket_data",
    "CURRENT_TEMPLATE",
    "TABLE_TEMPLATE",
    "CHART_CONFIG",
    "IS_CHECK_PERM",
    "PERMISSION_DICT",
)


def _init_revise_bucket():
    return {
        "question": None,
        "sql_res": None,
        "sql_code": None,
    }


def _normalize_revise_cache(all_revise):
    if isinstance(all_revise, dict) and "default" in all_revise and "chunks" in all_revise:
        return all_revise
    normalized = {"default": _init_revise_bucket(), "chunks": {}}
    if isinstance(all_revise, list):
        for item in all_revise:
            revise_type = item.get("revise_type")
            if revise_type in normalized["default"]:
                normalized["default"][revise_type] = item.get("revise_id")
    return normalized


def _get_revise_bucket(space_id, sql_chunk_id):
    all_revise = cache_ts.get_cache_for_json(
        name_space=cache_ts.NAMESPACE.get("revise_data"),
        key=space_id,
        use="redis",
    )
    revise_cache = _normalize_revise_cache(all_revise)
    if sql_chunk_id:
        bucket = revise_cache.get("chunks", {}).get(sql_chunk_id)
        if isinstance(bucket, dict):
            return bucket
    return revise_cache.get("default") or _init_revise_bucket()


def _is_word_char(ch):
    return ch.isalnum() or ch == "_"


def _scan_events(sql):
    """Scan sql char by char ignoring strings/comments; emit depth-0 events.

    Events: {'type': 'kw', 'kw': ..., 'pos': ..., 'end': ...}
            {'type': 'comma', 'pos': ...}
            {'type': 'paren', 'sub': 'open'|'close', 'pos': ..., 'depth': ...}
    """
    events = []
    depth = 0
    n = len(sql)
    i = 0
    in_single = in_double = in_backtick = False
    in_line_comment = in_block_comment = False
    lower = sql.lower()
    while i < n:
        ch = sql[i]
        nxt = sql[i + 1] if i + 1 < n else ""
        if in_line_comment:
            if ch == "\n":
                in_line_comment = False
            i += 1
            continue
        if in_block_comment:
            if ch == "*" and nxt == "/":
                in_block_comment = False
                i += 2
                continue
            i += 1
            continue
        if in_single:
            if ch == "\\":
                i += 2
                continue
            if ch == "'":
                in_single = False
            i += 1
            continue
        if in_double:
            if ch == "\\":
                i += 2
                continue
            if ch == '"':
                in_double = False
            i += 1
            continue
        if in_backtick:
            if ch == "`":
                in_backtick = False
            i += 1
            continue
        if ch == "-" and nxt == "-":
            in_line_comment = True
            i += 2
            continue
        if ch == "/" and nxt == "*":
            in_block_comment = True
            i += 2
            continue
        if ch == "'":
            in_single = True
            i += 1
            continue
        if ch == '"':
            in_double = True
            i += 1
            continue
        if ch == "`":
            in_backtick = True
            i += 1
            continue
        if ch == "(":
            events.append({"type": "paren", "sub": "open", "pos": i, "depth": depth})
            depth += 1
            i += 1
            continue
        if ch == ")":
            depth -= 1
            events.append({"type": "paren", "sub": "close", "pos": i, "depth": depth})
            i += 1
            continue
        if depth == 0:
            if ch == ",":
                events.append({"type": "comma", "pos": i})
                i += 1
                continue
            matched = False
            for kw in _TOP_KEYWORDS:
                if lower.startswith(kw, i):
                    before = sql[i - 1] if i > 0 else " "
                    after_end = i + len(kw)
                    after = sql[after_end] if after_end < n else " "
                    if _is_word_char(before) or _is_word_char(after):
                        continue
                    events.append({"type": "kw", "kw": kw, "pos": i, "end": after_end})
                    i = after_end
                    matched = True
                    break
            if matched:
                continue
        i += 1
    return events


def _has_sql_token(text):
    """Return True if text contains anything besides whitespace/comments."""
    n = len(text)
    i = 0
    in_line_comment = in_block_comment = False
    while i < n:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if in_line_comment:
            if ch == "\n":
                in_line_comment = False
            i += 1
            continue
        if in_block_comment:
            if ch == "*" and nxt == "/":
                in_block_comment = False
                i += 2
                continue
            i += 1
            continue
        if ch == "-" and nxt == "-":
            in_line_comment = True
            i += 2
            continue
        if ch == "/" and nxt == "*":
            in_block_comment = True
            i += 2
            continue
        if not ch.isspace():
            return True
        i += 1
    return False


def _match_close_paren(events, open_index):
    """Given index of an open-paren event, return index of its matching close event."""
    counter = 0
    for j in range(open_index, len(events)):
        ev = events[j]
        if ev["type"] != "paren":
            continue
        if ev["sub"] == "open":
            counter += 1
        else:
            counter -= 1
            if counter == 0:
                return j
    return -1


def _find_cte_references(text, cte_map):
    """Return the set of cte names referenced in text (word-boundary, strings/comments ignored)."""
    names = list(cte_map.keys())
    if not names or not text:
        return []
    n = len(text)
    i = 0
    in_single = in_double = in_backtick = False
    in_line_comment = in_block_comment = False
    lower = text.lower()
    hits = set()
    while i < n:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if in_line_comment:
            if ch == "\n":
                in_line_comment = False
            i += 1
            continue
        if in_block_comment:
            if ch == "*" and nxt == "/":
                in_block_comment = False
                i += 2
                continue
            i += 1
            continue
        if in_single:
            if ch == "\\":
                i += 2
                continue
            if ch == "'":
                in_single = False
            i += 1
            continue
        if in_double:
            if ch == "\\":
                i += 2
                continue
            if ch == '"':
                in_double = False
            i += 1
            continue
        if in_backtick:
            if ch == "`":
                in_backtick = False
            i += 1
            continue
        if ch == "-" and nxt == "-":
            in_line_comment = True
            i += 2
            continue
        if ch == "/" and nxt == "*":
            in_block_comment = True
            i += 2
            continue
        if ch == "'":
            in_single = True
            i += 1
            continue
        if ch == '"':
            in_double = True
            i += 1
            continue
        if ch == "`":
            in_backtick = True
            i += 1
            continue
        for name in names:
            if not lower.startswith(name.lower(), i):
                continue
            before = text[i - 1] if i > 0 else " "
            after_end = i + len(name)
            after = text[after_end] if after_end < n else " "
            if _is_word_char(before) or _is_word_char(after):
                continue
            hits.add(name)
            i = after_end
            break
        else:
            i += 1
    return [name for name in cte_map if name in hits]


def _parse_cte_body(sql, events, body_start, body_end):
    """Parse CTE definitions located within [body_start, body_end)."""
    cte_segments = []
    # top-level commas inside the with body split cte definitions
    comma_positions = [
        ev["pos"] for ev in events
        if ev["type"] == "comma" and body_start <= ev["pos"] < body_end
    ]
    bounds = [body_start] + comma_positions + [body_end]
    for k in range(len(bounds) - 1):
        chunk_start = bounds[k]
        if k > 0:
            chunk_start = bounds[k] + 1  # skip the separating comma
        chunk_end = bounds[k + 1]
        chunk = sql[chunk_start:chunk_end]
        if not chunk.strip():
            continue
        # find the first depth-0 'as' keyword inside the chunk
        as_ev = None
        for ev in events:
            if ev["type"] == "kw" and ev["kw"] == "as" and chunk_start <= ev["pos"] < chunk_end:
                as_ev = ev
                break
        if as_ev is None:
            continue
        # name part = text before 'as'; strip a trailing column-list group "name (a, b)"
        name_raw = sql[chunk_start:as_ev["pos"]].strip()
        name = name_raw
        open_paren_pos = name_raw.find("(")
        if open_paren_pos >= 0:
            name = name_raw[:open_paren_pos].strip()
        name = name.strip().lstrip()
        if name.lower().startswith("recursive"):
            name = name[9:].strip()
        if not name:
            continue
        # body: first '(' event after the 'as' keyword
        body_open_index = -1
        for idx, ev in enumerate(events):
            if ev["type"] == "paren" and ev["sub"] == "open" and ev["pos"] >= as_ev["end"] and ev["pos"] < chunk_end:
                body_open_index = idx
                break
        if body_open_index < 0:
            continue
        close_index = _match_close_paren(events, body_open_index)
        if close_index < 0:
            continue
        body_start_pos = events[body_open_index]["pos"] + 1
        body_end_pos = events[close_index]["pos"]
        span_start = chunk_start
        span_end = events[close_index]["pos"] + 1
        cte_segments.append({
            "name": name,
            "name_span": [chunk_start, as_ev["pos"]],
            "body_start": body_start_pos,
            "body_end": body_end_pos,
            "span": [span_start, span_end],
            "sql": sql[body_start_pos:body_end_pos],
        })
    return cte_segments


def scan_sql_segments(sql):
    """Analyze the top-level structure of sql into cte/union/main segments with spans."""
    sql = (sql or "").strip()
    events = _scan_events(sql)
    kw_events = [ev for ev in events if ev["type"] == "kw"]

    with_kw = None
    if kw_events and kw_events[0]["kw"] == "with":
        if not _has_sql_token(sql[: kw_events[0]["pos"]]):
            with_kw = kw_events[0]

    # WITH RECURSIVE must be kept when the cte sql is rebuilt
    is_recursive = False
    if with_kw:
        is_recursive = sql[with_kw["end"]:].lstrip()[:9].lower() == "recursive"

    main_select = None
    for ev in kw_events:
        if ev["kw"] == "select" and (with_kw is None or ev["pos"] > with_kw["end"]):
            main_select = ev
            break

    cte_segments = []
    if with_kw and main_select:
        cte_segments = _parse_cte_body(sql, events, with_kw["end"], main_select["pos"])

    main_start = main_select["pos"] if main_select else 0
    main_span = [main_start, len(sql)]

    union_segments = []
    union_kws = [ev for ev in kw_events if ev["kw"] in _UNION_KEYWORDS and ev["pos"] >= main_start]
    if union_kws:
        bounds = [main_start] + [ev["pos"] for ev in union_kws] + [len(sql)]
        for k in range(len(bounds) - 1):
            branch_start = bounds[k]
            branch_end = bounds[k + 1]
            op = union_kws[k]["kw"] if k < len(union_kws) else ""
            union_segments.append({
                "index": k,
                "op": op,
                "span": [branch_start, branch_end],
                "sql": sql[branch_start:branch_end].strip(),
            })

    # compute cte dependencies (references to other ctes inside the cte body)
    cte_map = {c["name"]: c for c in cte_segments}
    for c in cte_segments:
        c["deps"] = [d for d in _find_cte_references(c["sql"], cte_map) if d != c["name"]]

    if with_kw:
        structure_type = "with"
    elif union_segments:
        structure_type = "union"
    else:
        structure_type = "plain"

    return {
        "structure_type": structure_type,
        "cte_segments": cte_segments,
        "union_segments": union_segments,
        "main_span": main_span,
        "is_recursive": is_recursive,
    }


def resolve_debug_target(segments, sel_start, sel_end, sql_len):
    """Map a selection span to the structural target to debug.

    The selected fragment is the test subject: the whole query runs only when
    the selection covers it; a partial selection inside a plain SELECT is
    debugged as-is (raw), otherwise it is rejected.
    """
    sel_start = max(0, int(sel_start))
    sel_end = min(sql_len, int(sel_end))
    if sel_end <= sel_start:
        sel_start, sel_end = 0, sql_len

    ctes = segments["cte_segments"]
    unions = segments["union_segments"]
    main_start = segments["main_span"][0]

    covers_whole = sel_start <= main_start + 1 and sel_end >= sql_len
    touches_main = sel_end > main_start
    cte_hits = [c for c in ctes if c["span"][0] < sel_end and c["span"][1] > sel_start]

    if not touches_main and cte_hits:
        return {"target_type": "cte", "target_names": [c["name"] for c in cte_hits]}

    if touches_main:
        if covers_whole:
            return {"target_type": "main_query"}
        if unions:
            branch_hits = [b for b in unions if b["span"][0] < sel_end and b["span"][1] > sel_start]
            if branch_hits:
                return {"target_type": "union_branch", "target_indexes": [b["index"] for b in branch_hits]}
        # partial selection inside the main query of a WITH statement runs the
        # whole query, because the main query depends on the CTE definitions
        if ctes:
            return {"target_type": "main_query"}
        # partial selection inside a plain SELECT -> debug only the selection
        return {"target_type": "raw", "text": None}

    return {"target_type": "raw", "text": None}


def _cte_dependency_closure(cte_map, names):
    """Return the ordered list of ctes (original order) needed to run target cte(s)."""
    valid = [n for n in names if n in cte_map]
    if not valid:
        return []
    order = {name: idx for idx, name in enumerate(cte_map.keys())}
    visited = set()

    def collect(name):
        if name in visited or name not in cte_map:
            return
        visited.add(name)
        for dep in cte_map[name]["deps"]:
            collect(dep)

    for name in valid:
        collect(name)
    return sorted(visited, key=lambda x: order[x])


def _build_with_sql(cte_map, needed, target_name, select_sql=None, recursive=False):
    defs = ", ".join(f"{name} AS ({cte_map[name]['sql']})" for name in needed)
    if select_sql is None:
        select_sql = f"SELECT * FROM {target_name}"
    # a recursive cte only works when the keyword is kept
    return f"{'WITH RECURSIVE' if recursive else 'WITH'} {defs}\n{select_sql}"


def _replace_table_ref(text, word, replacement):
    """Replace word-boundary occurrences of `word` outside strings/comments.

    Occurrences followed by '.' are kept (e.g. b.column keeps the alias valid).
    """
    n = len(text)
    i = 0
    out = []
    in_single = in_double = in_backtick = False
    in_line_comment = in_block_comment = False
    lower = text.lower()
    wl = word.lower()
    wlen = len(word)
    while i < n:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if in_line_comment:
            out.append(ch)
            if ch == "\n":
                in_line_comment = False
            i += 1
            continue
        if in_block_comment:
            out.append(ch)
            if ch == "*" and nxt == "/":
                in_block_comment = False
                out.append(nxt)
                i += 2
                continue
            i += 1
            continue
        if in_single:
            out.append(ch)
            if ch == "\\":
                if i + 1 < n:
                    out.append(text[i + 1])
                i += 2
                continue
            if ch == "'":
                in_single = False
            i += 1
            continue
        if in_double:
            out.append(ch)
            if ch == "\\":
                if i + 1 < n:
                    out.append(text[i + 1])
                i += 2
                continue
            if ch == '"':
                in_double = False
            i += 1
            continue
        if in_backtick:
            out.append(ch)
            if ch == "`":
                in_backtick = False
            i += 1
            continue
        if ch == "-" and nxt == "-":
            out.append(ch)
            out.append(nxt)
            in_line_comment = True
            i += 2
            continue
        if ch == "/" and nxt == "*":
            out.append(ch)
            out.append(nxt)
            in_block_comment = True
            i += 2
            continue
        if ch == "'":
            in_single = True
            out.append(ch)
            i += 1
            continue
        if ch == '"':
            in_double = True
            out.append(ch)
            i += 1
            continue
        if ch == "`":
            in_backtick = True
            out.append(ch)
            i += 1
            continue
        if lower.startswith(wl, i):
            before = text[i - 1] if i > 0 else " "
            after_end = i + wlen
            after = text[after_end] if after_end < n else " "
            if not _is_word_char(before) and not _is_word_char(after) and after != ".":
                out.append(replacement)
                i = after_end
                continue
        out.append(ch)
        i += 1
    return "".join(out)


def _inline_cte_body(cte_map, name, done):
    """Recursively inline cte dependencies into a cte body (for dialects without CTE)."""
    if name not in cte_map:
        return ""
    if name in done:
        return cte_map[name]["sql"]
    done.add(name)
    body = cte_map[name]["sql"]
    for dep in cte_map[name]["deps"]:
        dep_sql = _inline_cte_body(cte_map, dep, done)
        if dep_sql:
            body = _replace_table_ref(body, dep, f"({dep_sql}) AS {dep}")
    return body


def _build_inline_sql(cte_map, name):
    done = set()
    body = _inline_cte_body(cte_map, name, done)
    return f"SELECT * FROM ({body}) AS debug_result"


def _supports_cte(db_type):
    d = str(db_type or "").lower().strip()
    if not d:
        return True
    return d not in _NON_CTE_DIALECTS


def _is_select_statement(text):
    head = (text or "").strip().lstrip().lower()
    if not head:
        return False
    # skip leading comments / 'with'
    for word in _FORBIDDEN_START_WORDS:
        if head.startswith(word) and (len(head) == len(word) or not _is_word_char(head[len(word)])):
            return False
    return True


def _to_parse_sql_type(db_type):
    """Map a connection/db_type hint to the sql_parse dialect name."""
    d = str(db_type or "").lower().strip()
    if d in ("mssql", "sql_server", "tsql"):
        return "TSQL"
    return "MySQL"


def _resolve_customer_id(subject_id):
    if not subject_id:
        return 0
    try:
        from asksql_business import models
        q = models.DDSubjects.objects.filter(id=int(subject_id)).first()
        if q:
            return q.customer_id
    except Exception:
        pass
    return 0


def _space_chunk_key(space_id, sql_chunk_id=None):
    return f"{space_id}_{sql_chunk_id}" if sql_chunk_id else str(space_id or "")


def _sql_debug_version_key(space_id, sql_chunk_id=None):
    space = str(space_id or "").strip()
    chunk = str(sql_chunk_id or "").strip() or "default"
    return f"{space}:{chunk}"


def _get_sql_debug_versions(space_id, sql_chunk_id=None):
    key = _sql_debug_version_key(space_id, sql_chunk_id)
    payload = cache_ts.get_cache_for_json(
        name_space=cache_ts.NAMESPACE.get("sql_debug_version"),
        key=key,
        use="redis",
    )
    if isinstance(payload, dict):
        versions = payload.get("versions")
        if isinstance(versions, list):
            return versions
    if isinstance(payload, list):
        return payload
    return []


def _set_sql_debug_versions(space_id, sql_chunk_id, versions):
    key = _sql_debug_version_key(space_id, sql_chunk_id)
    payload = {"versions": versions or []}
    cache_ts.set_cache_for_json(
        name_space=cache_ts.NAMESPACE.get("sql_debug_version"),
        key=key,
        value=payload,
        time_out=_SQL_DEBUG_VERSION_TTL,
        use="redis",
    )


def _clear_sql_debug_versions(space_id, sql_chunk_id=None):
    cache_ts.del_cache(
        name_space=cache_ts.NAMESPACE.get("sql_debug_version"),
        key=_sql_debug_version_key(space_id, sql_chunk_id),
        use="redis",
    )


def _safe_int(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _get_task_json_from_cache(space_id, sql_chunk_id):
    cache_key = _space_chunk_key(space_id, sql_chunk_id)
    if not cache_key:
        return None
    return cache_ts.get_cache_for_json(
        name_space=cache_ts.NAMESPACE.get("task_json"),
        key=cache_key,
        use="redis",
    )


def _merge_runtime_task_json_fields(old_task_json, new_task_json):
    merged = dict(new_task_json or {})
    for key in _TASK_JSON_RUNTIME_KEYS:
        if key in old_task_json and key not in merged:
            merged[key] = old_task_json.get(key)
    return merged


def _build_prediction_payload(task_json, subject_id, question, customer_id):
    prediction_enabled = bool(task_json.get("CAN_DO_PREDICTION"))
    if not prediction_enabled:
        return {"is_prediction": False}
    from asksql_business.chat import chat_sync_biz
    from asksql_business.tasks import manager_task

    sql = task_json.get("SQL")
    prediction = chat_sync_biz.get_prediction_data(
        met_data=task_json.get("METRICS_PARAMETERS"),
        column_head=task_json.get("COLUMN_HEAD"),
        subject_id=subject_id,
        sql=sql,
        customer_id=customer_id,
        question=question,
    )
    # mirror the main-chat prediction gate: only allow prediction when the
    # rebuilt fetch SQL actually executes without error
    if prediction.get("is_prediction"):
        executable = False
        try:
            executable = manager_task.check_prediction_executable_for_task(
                sql_template={
                    "SQL": sql,
                    "METRICS_PARAMETERS": task_json.get("METRICS_PARAMETERS"),
                    "COLUMN_HEAD": task_json.get("COLUMN_HEAD"),
                    "QUESTION": question,
                },
                customer_id=customer_id,
                subject_id=subject_id,
                pre_type=prediction.get("pre_type"),
                pre_data=prediction.get("pre_data"),
                dimension_list=None,
                user_id=0,
            )
        except Exception as exc:
            logger.warning("sql_debug prediction executable gate failed exc=%s", exc)
        prediction["is_prediction"] = bool(executable)

    prediction["question"] = question
    prediction["sql"] = sql
    prediction["column_head"] = task_json.get("COLUMN_HEAD") or []
    prediction["subject_id"] = subject_id
    prediction["len_res"] = 0
    return prediction


def _build_review_payload(task_json, question, lang):
    from asksql_business.tasks import sync_task

    return sync_task.check_question_review_status(
        question_id=task_json.get("QUESTION_ID"),
        question=question,
        current_score=task_json.get("SCORE", 0),
        lang=lang or "en",
    )


def _build_saved_result_message(sql_exec_res, sql_chunk_id, space_id, is_penetrate, render_data=None):
    data = dict(sql_exec_res or {})
    data["sql_chunk_id"] = sql_chunk_id
    data["space_id"] = space_id
    res_classify = str(data.get("data_type") or "").lower()
    render_payload = render_data.get("emit_data") if isinstance(render_data, dict) else {}

    if res_classify == "error":
        return {
            "sql_chunk_id": sql_chunk_id,
            "messageType": "error",
            "data": data.get("error") or "sql execution failed",
        }

    if res_classify == "no_data":
        return {
            "sql_chunk_id": sql_chunk_id,
            "messageType": "info",
            "data": data.get("text") or "No data",
        }

    if res_classify == "single":
        data["is_penetrate"] = is_penetrate
        if render_payload:
            data["static"] = True
            data["search_data"] = {
                "single_data": render_payload.get("other_data"),
                "table_data": render_payload.get("table_data") or [],
            }
        return {"sql_chunk_id": sql_chunk_id, "messageType": "singleData", "data": data}

    if res_classify == "form":
        data["is_penetrate"] = is_penetrate
        if render_payload:
            data["static"] = True
            data["search_data"] = {
                "form_data": render_payload.get("other_data") or {},
                "table_data": render_payload.get("table_data") or [],
            }
        return {"sql_chunk_id": sql_chunk_id, "messageType": "formData", "data": data}

    data["is_penetrate"] = is_penetrate
    data["displayType"] = "table"
    data["allowChart"] = res_classify == "chart"
    if render_payload:
        data["static"] = True
        data["search_data"] = {
            "table_data": render_payload.get("table_data") or [],
            "total_lens": render_payload.get("total_lens") or 0,
            "columns": render_payload.get("column_cal_list") or [],
            "data_cal": render_payload.get("data_cal") or [],
            "chart_data": render_payload.get("other_data") if res_classify == "chart" else None,
        }
    return {"sql_chunk_id": sql_chunk_id, "messageType": "visualization", "data": data}


def _build_saved_question_message(task_json, sql_chunk_id, space_id):
    return {
        "sql_chunk_id": sql_chunk_id,
        "messageType": "amendedQuestion",
        "data": {
            "question_id": None,
            "question": task_json.get("QUESTION"),
            "question_sql": task_json.get("SQL"),
            "parameters": task_json.get("PARAMETERS") or [],
            "score": task_json.get("SCORE"),
            "column_type": task_json.get("COLUMN_TYPE") or [],
            "is_send": True,
            "space_id": space_id,
            "sql_chunk_id": sql_chunk_id,
            "column_list": task_json.get("COLUMN_LIST") or [],
        },
    }


def _build_saved_action_message(task_json, sql_chunk_id, space_id, subject_id, question, sql_res_len, lang, customer_id):
    from asksql_business.tasks import sync_task

    sql = task_json.get("SQL") or ""
    met_data = task_json.get("METRICS_PARAMETERS") or {}
    column_head = task_json.get("COLUMN_HEAD") or []
    sql_comment = task_json.get("SQL_COMMENT")
    is_penetrate = bool(task_json.get("CAN_DO_PENETRATE"))
    drill_data = {
        "is_drill": bool(task_json.get("CAN_DO_DRILL_DOWN") and task_json.get("DRILL_DOWN_LIST")),
        "drill_down_list": task_json.get("DRILL_DOWN_LIST") if task_json.get("CAN_DO_DRILL_DOWN") else None,
    }
    analyze_data = sync_task.get_met_data_for_local(
        met_data=met_data,
        question_id=task_json.get("QUESTION_ID"),
        question=question,
        sql=sql,
    )
    prediction_data = _build_prediction_payload(task_json, subject_id, question, customer_id)
    prediction_data["len_res"] = sql_res_len
    review_data = _build_review_payload(task_json, question, lang)
    action_list = []
    if sql:
        action_list.append("sql_code")
    if analyze_data.get("is_analyze"):
        action_list.append("analyze")
    if prediction_data.get("is_prediction"):
        action_list.append("prediction")
    if drill_data.get("is_drill"):
        action_list.append("drill")
    if is_penetrate:
        action_list.append("penetrate")
    if sql_res_len >= 5:
        action_list.append("summary")
    if sql_res_len >= 0:
        action_list.append("review")
        action_list.append("collection")

    return {
        "sql_chunk_id": sql_chunk_id,
        "messageType": "actions",
        "data": {
            "button": action_list,
            "sql_chunk_id": sql_chunk_id,
            "data": {
                "sql_code": {
                    "lang": "sql",
                    "data": sql,
                    "data_comment": sql_comment,
                    "edit": None,
                },
                "accuracy": "accuracy",
                "summary": {
                    "sql": sql,
                    "subject_id": subject_id,
                    "question": question,
                    "met_data": met_data,
                    "column_head": column_head,
                },
                "analyze": {
                    "analyze_type": analyze_data.get("analyze_type"),
                    "question_id": analyze_data.get("question_id"),
                    "question": analyze_data.get("question"),
                    "sql": analyze_data.get("sql"),
                    "met_data": analyze_data.get("met_data"),
                },
                "feedback": "feedback",
                "review": review_data,
                "collection": "collection",
                "prediction": {
                    "pre": prediction_data.get("pre_type"),
                    "id": prediction_data.get("id"),
                    "pre_type": prediction_data.get("pre_type"),
                    "pre_data_list": prediction_data.get("pre_data"),
                    "space_id": space_id,
                    "pre_data": None,
                    "met_data": prediction_data.get("met_data"),
                    "column_head": prediction_data.get("column_head"),
                    "sql": prediction_data.get("sql"),
                    "question": prediction_data.get("question"),
                    "dimension_list": prediction_data.get("dimension_list") or [],
                },
                "drill": drill_data,
            },
        },
    }


def _build_saved_card_payload(task_json, customer_id, space_id, sql_chunk_id, lang):
    from asksql_business.tasks import sql_execute
    from asksql_business.tasks import system_task

    question = (task_json.get("QUESTION") or "").strip()
    subject_id = _safe_int(task_json.get("SUBJECT_ID"))
    sql_exec_bundle = sql_execute.exec_sql_for_websocket_with_render_data(
        sql=task_json.get("SQL"),
        user_expect=system_task.recommend_expect(question),
        customer_id=customer_id,
        met_data=task_json.get("METRICS_PARAMETERS"),
        subject_id=subject_id,
        question=question,
        column_head=task_json.get("COLUMN_HEAD"),
        column_type=task_json.get("COLUMN_TYPE"),
        space_id=space_id,
        sql_chunk_id=sql_chunk_id,
        lang=lang or "en",
    )
    sql_exec_res = sql_exec_bundle.get("summary") if isinstance(sql_exec_bundle, dict) else {}
    render_data = sql_exec_bundle.get("render_data") if isinstance(sql_exec_bundle, dict) else {}
    if sql_exec_res.get("column_head") and not task_json.get("COLUMN_HEAD"):
        task_json["COLUMN_HEAD"] = sql_exec_res.get("column_head")
    result_message = _build_saved_result_message(
        sql_exec_res,
        sql_chunk_id,
        space_id,
        bool(task_json.get("CAN_DO_PENETRATE")),
        render_data=render_data,
    )
    action_message = _build_saved_action_message(
        task_json,
        sql_chunk_id,
        space_id,
        subject_id,
        question,
        _safe_int(sql_exec_res.get("sql_res_len"), -1),
        lang,
        customer_id,
    )
    revise_bucket = _get_revise_bucket(space_id, sql_chunk_id)
    question_message = _build_saved_question_message(task_json, sql_chunk_id, space_id)
    return {
        "space_id": space_id,
        "sql_chunk_id": sql_chunk_id,
        "question": question,
        "render_version": int(time.time() * 1000),
        "target_message_ids": {
            "question": revise_bucket.get("question"),
            "sql_res": revise_bucket.get("sql_res"),
            "sql_code": revise_bucket.get("sql_code"),
        },
        "question_message": question_message,
        "result_message": result_message,
        "action_message": action_message,
    }


def _parse_with_checkSQL(text, customer_id, sql_type, subject_id=0):
    """Parse text with the in-house parser.

    Returns (ParsedSQL, SQLNodeManager) or (None, None) on failure.
    Import order matters: ParsedSQL must be imported before sql_parse to
    avoid a circular import.
    """
    if not (text or "").strip():
        return None, None
    try:
        import asksql_tasks.sql_process.ParsedSQL  # noqa: F401  (import order)
        import asksql_tasks.sql_process.sql_parse
        from asksql_tasks.sql_process.sql_node import SQLNodeManager

        mgr = SQLNodeManager()
        pSQL = asksql_tasks.sql_process.sql_parse.checkSQL(
            customerId=customer_id,
            oSql=text,
            tableList={},
            sqlType=sql_type or "MySQL",
            relatedTables=[],
            defaultDatabase="",
            parent_node=None,
            SQLNode_Manager=mgr,
            subject_id=subject_id or 0,
        )
        return pSQL, mgr
    except Exception:
        logger.error(traceback.format_exc())
        return None, None


def _collect_cte_names(pSQL):
    """Recursively collect every CTE name visible from pSQL (cteList + unionList + subquery)."""
    names = set()
    if not pSQL:
        return names
    for name in (getattr(pSQL, "cteList", None) or {}).keys():
        names.add(str(name).lower())
    for item in getattr(pSQL, "unionList", None) or []:
        if not isinstance(item, str):
            names.update(_collect_cte_names(item))
    for sub in (getattr(pSQL, "subquery", None) or {}).values():
        names.update(_collect_cte_names(sub))
    return names


def _collect_cte_deps(pSQL, global_names):
    """Recursively collect the CTE names referenced by pSQL (tableList + subquery + unionList)."""
    refs = set()
    if not pSQL or not global_names:
        return refs
    for _alias, info in (getattr(pSQL, "tableList", None) or {}).items():
        if isinstance(info, (list, tuple)) and info:
            table_name = str(info[0]).lower()
            if table_name in global_names:
                refs.add(table_name)
    for sub in (getattr(pSQL, "subquery", None) or {}).values():
        refs.update(_collect_cte_deps(sub, global_names))
    for item in getattr(pSQL, "unionList", None) or []:
        if not isinstance(item, str):
            refs.update(_collect_cte_deps(item, global_names))
    return refs


def _rebuild_sql(pSQL, mgr):
    """Rebuild SQL text from the parsed tree via SQLNodeManager.sql_concatenation."""
    if pSQL is None or mgr is None:
        return None
    try:
        sql_list = mgr.sql_concatenation(pSQL)
        if not sql_list:
            return None
        return "".join(sql_list).strip()
    except Exception:
        logger.error(traceback.format_exc())
        return None


def _parse_and_rebuild(text, customer_id, sql_type, subject_id=0):
    """Parse text then rebuild it; returns rebuilt sql or None."""
    pSQL, mgr = _parse_with_checkSQL(text, customer_id, sql_type, subject_id)
    if pSQL is None or mgr is None:
        return None
    return _rebuild_sql(pSQL, mgr)


def _first_word(text):
    """Return the first keyword of a statement (skipping whitespace/comments)."""
    n = len(text or "")
    i = 0
    in_line_comment = in_block_comment = False
    while i < n:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if in_line_comment:
            if ch == "\n":
                in_line_comment = False
            i += 1
            continue
        if in_block_comment:
            if ch == "*" and nxt == "/":
                in_block_comment = False
                i += 2
                continue
            i += 1
            continue
        if ch == "-" and nxt == "-":
            in_line_comment = True
            i += 2
            continue
        if ch == "/" and nxt == "*":
            in_block_comment = True
            i += 2
            continue
        if ch.isspace():
            i += 1
            continue
        break
    word = ""
    while i < n and (text[i].isalnum() or text[i] in "_#"):
        word += text[i]
        i += 1
    return word.lower()


def _validate_readonly_statement(statement):
    """Read-only whitelist: SELECT/WITH queries allowed anywhere; variable
    assignment (DECLARE/SET) and temp-table creation allowed as setup context.

    Returns (allowed, error_message).
    """
    text = (statement or "").strip()
    if not text:
        return True, ""
    head = _first_word(text)
    if head in ("select", "with"):
        return True, ""
    if head in ("declare", "set"):
        return True, ""
    if head == "create":
        if "#" in text and "table" in text.lower():
            return True, ""
        return False, "DDL (CREATE/DROP/ALTER/TRUNCATE) is not allowed in read-only debug"
    if head in ("exec", "execute", "call"):
        return False, "dynamic SQL (EXEC/CALL) is not allowed in read-only debug"
    return False, "only SELECT statements can be debugged"


def _is_setup_context_statement(statement):
    """Return whether a statement should run as setup for batch debug.

    Independent SELECT/WITH queries must not be executed as setup; only
    context-building statements such as variable assignments or temp-table
    creation are preserved.
    """
    text = (statement or "").strip()
    if not text:
        return False
    head = _first_word(text)
    if head in ("declare", "set"):
        return True
    if head == "create" and "#" in text and "table" in text.lower():
        return True
    return False


def _convert_test_vars(text, db_type):
    """Rewrite p_/v_ variable references to @-variables (token scan, no regex).

    Already-prefixed '@p_x'/'@v_x' references are kept untouched.
    """
    d = str(db_type or "").lower().strip()
    if d not in ("mssql", "sql_server", "tsql", "mysql"):
        return text
    out = []
    n = len(text or "")
    i = 0
    while i < n:
        ch = text[i]
        if ch.isalpha() or ch == "_":
            start = i
            while i < n and (text[i].isalnum() or text[i] == "_"):
                i += 1
            token = text[start:i]
            prev = text[start - 1] if start > 0 else ""
            if prev == "@":
                out.append(token)
            elif token.lower().startswith("p_") or token.lower().startswith("v_"):
                out.append("@" + token)
            else:
                out.append(token)
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def build_debug_sql(sql, sel_start, sel_end, db_type="", customer_id=0, subject_id=0, cte_result_mode="last"):
    """Rewrite the selected span into standalone runnable SQL statement(s)."""
    sql = str(sql or "")
    segments = scan_sql_segments(sql)
    target = resolve_debug_target(segments, sel_start, sel_end, len(sql))
    cte_map = {c["name"]: c for c in segments["cte_segments"]}

    debug_type = target["target_type"]
    debug_sql_list = []
    warnings = []
    sql_type = _to_parse_sql_type(db_type)

    if debug_type == "cte":
        target_names = list(target["target_names"] or [])
        if str(cte_result_mode or "last").lower() != "all" and target_names:
            target_names = [target_names[-1]]
        for name in target_names:
            needed = _cte_dependency_closure(cte_map, [name])
            if _supports_cte(db_type):
                composed = _build_with_sql(cte_map, needed, name, recursive=segments.get("is_recursive", False))
                sql_text = composed
            else:
                sql_text = _build_inline_sql(cte_map, name)
                warnings.append("dialect without CTE support, inlined as derived table")
            debug_sql_list.append({"name": name, "sql": sql_text})
    elif debug_type == "union_branch":
        for index in target["target_indexes"]:
            branch = segments["union_segments"][index]
            branch_sql = branch["sql"]
            refs = _find_cte_references(branch_sql, cte_map)
            if refs and _supports_cte(db_type):
                needed = _cte_dependency_closure(cte_map, refs)
                composed = _build_with_sql(cte_map, needed, None, select_sql=branch_sql, recursive=segments.get("is_recursive", False))
                sql_text = _parse_and_rebuild(composed, customer_id, sql_type, subject_id) or composed
            elif refs:
                warnings.append("branch references CTE but dialect has no CTE support; executed as-is")
                sql_text = branch_sql
            else:
                sql_text = _parse_and_rebuild(branch_sql, customer_id, sql_type, subject_id) or branch_sql
            debug_sql_list.append({"name": f"branch_{index + 1}", "sql": sql_text})
    elif debug_type == "main_query":
        if not _is_select_statement(sql):
            warnings.append("only SELECT statements can be debugged")
            return {
                "debug_type": "main_query",
                "debug_sql_list": [],
                "segments": segments,
                "warnings": warnings,
            }
        raw_text = sql[sel_start:sel_end] if 0 <= sel_start <= sel_end <= len(sql) else sql
        raw_text = raw_text.strip()
        full_sql_text = _parse_and_rebuild(sql, customer_id, sql_type, subject_id)
        selected_sql_text = None
        is_partial_selection = 0 <= sel_start < sel_end <= len(sql) and (sel_start > 0 or sel_end < len(sql))
        if is_partial_selection and _first_word(raw_text) in ("select", "with"):
            selected_sql_text = _parse_and_rebuild(raw_text, customer_id, sql_type, subject_id)
        if is_partial_selection and full_sql_text is None and selected_sql_text:
            debug_sql_list.append({"name": "selection", "sql": selected_sql_text})
            warnings.append("full SQL is invalid; executed the selected standalone query instead")
            return {
                "debug_type": "raw",
                "debug_sql_list": debug_sql_list,
                "segments": segments,
                "warnings": warnings,
            }
        debug_sql_list.append({
            "name": "query",
            "sql": full_sql_text or sql,
        })
    else:  # raw
        raw_text = sql[sel_start:sel_end] if 0 <= sel_start <= sel_end <= len(sql) else sql
        raw_text = raw_text.strip()
        head = _first_word(raw_text)
        if head not in ("select", "with"):
            warnings.append("only SELECT statements can be debugged (selection starts with '{0}')".format(head or "empty"))
            return {
                "debug_type": "raw",
                "debug_sql_list": [],
                "segments": segments,
                "warnings": warnings,
            }
        debug_sql_list.append({"name": "selection", "sql": raw_text})

    return {
        "debug_type": debug_type,
        "debug_sql_list": debug_sql_list,
        "segments": segments,
        "warnings": warnings,
    }


def _serialize_value(value):
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value
    if isinstance(value, (list, tuple)):
        return [_serialize_value(v) for v in value]
    if isinstance(value, dict):
        return {str(k): _serialize_value(v) for k, v in value.items()}
    from datetime import datetime, date
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(value, date):
        return value.strftime("%Y-%m-%d")
    return str(value)


def _serialize_segments(segments):
    if not segments:
        return []
    cte_list = [
        {
            "type": "cte",
            "name": c["name"],
            "start": c["span"][0],
            "end": c["span"][1],
            "deps": list(c["deps"]),
        }
        for c in (segments.get("cte_segments") or [])
    ]
    union_list = [
        {"type": "union_branch", "index": b["index"], "op": b["op"], "start": b["span"][0], "end": b["span"][1]}
        for b in (segments.get("union_segments") or [])
    ]
    return cte_list + union_list


def _resolve_subject_id(body):
    from asksql_business import models
    question_id = body.get("question_id")
    question_template_id = body.get("question_template_id")
    if question_id:
        q = models.DDReviewQuestion.objects.filter(id=question_id).first()
        if q:
            return q.subject_id
    if question_template_id:
        q = models.QuestionTemplate.objects.filter(id=question_template_id).first()
        if q:
            return q.subject_id
    return None


def debug_timeout_seconds():
    """Hard deadline for one debug statement.

    The drivers are configured with an hour-long read timeout, so a slow statement outlives the
    request that started it: the caller has already shown a timeout while the backend keeps
    running and holds the connection. This deadline is what actually ends it.
    """
    try:
        return max(1, int(os.environ.get("SQL_DEBUG_TIMEOUT_SECONDS", "60")))
    except (TypeError, ValueError):
        return 60


def _arm_query_deadline(connection, conn_type, subject_id, timeout_seconds):
    """Make the database stop the statement at the deadline.

    Two layers: a server-side cap the database enforces itself (MySQL SELECT), and a timer that
    kills the query by thread id for statements the cap does not cover. The returned timer must be
    cancelled as soon as the statement finishes.
    """
    timeout_ms = max(1, int(timeout_seconds * 1000))
    if conn_type in ("mysql", "mysql-57"):
        try:
            with connection.cursor() as cursor:
                cursor.execute(f"SET SESSION max_execution_time = {timeout_ms}")
        except Exception:
            logger.warning("Could not set max_execution_time for debug", exc_info=True)
    elif conn_type == "oracle" and hasattr(connection, "call_timeout"):
        try:
            connection.call_timeout = timeout_ms
        except Exception:
            logger.warning("Could not set oracle call_timeout for debug", exc_info=True)
    if conn_type not in ("mysql", "mysql-57"):
        return None
    thread_id = conn_ts.get_mysql_thread_id(connection, conn_type)
    if not thread_id:
        return None
    timer = threading.Timer(timeout_seconds, conn_ts.kill_mysql_query, args=(subject_id, thread_id))
    timer.daemon = True
    timer.start()
    return timer


def _is_timeout_error(exc):
    text = str(exc).lower()
    return ("max_execution_time" in text or "interrupted" in text or
            "timed out" in text or "timeout" in text)


def _timeout_error_message(timeout_seconds):
    return f"Query timed out after {timeout_seconds}s and was cancelled"


def _run_cursor(cursor, name, sql_text, row_limit, start_ts, conn_type):
    """Fetch one debug result from an open cursor (shared by single/batch paths)."""
    cursor.execute(sql_text)
    if not cursor.description:
        return {
            "name": name, "debug_sql": sql_text, "columns": [], "table_data": [],
            "total": 0, "truncated": False, "elapsed_ms": int((time.time() - start_ts) * 1000),
            "error": "only SELECT statements can be debugged", "conn_type": conn_type,
        }
    col_names = [str(desc[0]) for desc in cursor.description]
    rows = cursor.fetchmany(row_limit + 1)
    truncated = len(rows) > row_limit
    if truncated:
        rows = rows[:row_limit]
    columns = [{"title": col, "key": col, "width": 180} for col in col_names]
    table_data = [
        dict(zip(col_names, [_serialize_value(v) for v in row]))
        for row in rows
    ]
    return {
        "name": name, "debug_sql": sql_text, "columns": columns,
        "table_data": table_data, "total": len(rows), "truncated": truncated,
        "elapsed_ms": int((time.time() - start_ts) * 1000), "error": None,
        "conn_type": conn_type,
    }


def _execute_debug_sql(subject_id, name, sql_text, row_limit, sql_factory=None):
    """Run one statement on the subject's connection with a hard deadline.

    `sql_factory(conn_type)` may build the statement instead of `sql_text`, because paging syntax
    differs per engine and `conn_type` is only known after the connection is resolved. The Coder's
    read_sample tool uses it; every existing caller passes neither and is unaffected.
    """
    start_ts = time.time()
    conn_type = ""
    try:
        connection, conn_type = conn_ts.get_user_connection(subject_id)
    except Exception as exc:
        logger.error(traceback.format_exc())
        return {
            "name": name, "debug_sql": sql_text, "columns": [], "table_data": [],
            "total": 0, "truncated": False, "elapsed_ms": int((time.time() - start_ts) * 1000),
            "error": f"connection error: {exc}", "conn_type": conn_type, "timeout": False,
        }
    timeout_seconds = debug_timeout_seconds()
    timer = None
    try:
        timer = _arm_query_deadline(connection, conn_type, subject_id, timeout_seconds)
        if sql_factory is not None:
            sql_text = sql_factory(conn_type)
        with connection.cursor() as cursor:
            logger.info(sql_text)
            return _run_cursor(cursor, name, sql_text, row_limit, start_ts, conn_type)
    except Exception as exc:
        logger.error(traceback.format_exc())
        # `timeout` is a structural flag, so callers never have to match the message text to tell
        # "the query was killed at the deadline" apart from "the query is wrong".
        timed_out = _is_timeout_error(exc)
        return {
            "name": name, "debug_sql": sql_text, "columns": [], "table_data": [],
            "total": 0, "truncated": False, "elapsed_ms": int((time.time() - start_ts) * 1000),
            "error": (_timeout_error_message(timeout_seconds) if timed_out else str(exc)),
            "conn_type": conn_type, "timeout": timed_out,
        }
    finally:
        if timer is not None:
            timer.cancel()
        try:
            connection.close()
        except Exception:
            pass


def _execute_batch(subject_id, setup_sqls, target_items, row_limit):
    """Run setup statements then target queries in a single session.

    Setup runs first; any failure returns immediately with the statement index.
    """
    start_ts = time.time()
    conn_type = ""
    debug_sql_text = "\n\n".join(
        [str((item or {}).get("sql") or "").strip() for item in (target_items or []) if str((item or {}).get("sql") or "").strip()]
    )
    try:
        connection, conn_type = conn_ts.get_user_connection(subject_id)
    except Exception as exc:
        logger.error(traceback.format_exc())
        return [{
            "name": "connection", "debug_sql": "", "columns": [], "table_data": [],
            "total": 0, "truncated": False, "elapsed_ms": int((time.time() - start_ts) * 1000),
            "error": f"connection error: {exc}", "conn_type": conn_type,
        }]
    timeout_seconds = debug_timeout_seconds()
    timer = None
    try:
        timer = _arm_query_deadline(connection, conn_type, subject_id, timeout_seconds)
        with connection.cursor() as cursor:
            for i, st in enumerate(setup_sqls):
                if not (st or "").strip():
                    continue
                try:
                    cursor.execute(st)
                except Exception as exc:
                    logger.error(traceback.format_exc())
                    detail = (_timeout_error_message(timeout_seconds) if _is_timeout_error(exc)
                              else f"setup statement #{i + 1} failed: {exc}")
                    return [{
                        "name": f"setup_{i + 1}", "debug_sql": st, "columns": [], "table_data": [],
                        "total": 0, "truncated": False, "elapsed_ms": int((time.time() - start_ts) * 1000),
                        "error": detail, "conn_type": conn_type,
                    }]
            results = []
            for item in target_items:
                results.append(_run_cursor(cursor, item["name"], item["sql"], row_limit, start_ts, conn_type))
            return results
    except Exception as exc:
        logger.error(traceback.format_exc())
        return [{
            "name": "batch", "debug_sql": debug_sql_text, "columns": [], "table_data": [],
            "total": 0, "truncated": False, "elapsed_ms": int((time.time() - start_ts) * 1000),
            "error": (_timeout_error_message(timeout_seconds) if _is_timeout_error(exc) else str(exc)),
            "conn_type": conn_type,
        }]
    finally:
        if timer is not None:
            timer.cancel()
        try:
            connection.close()
        except Exception:
            pass


def build_debug_batch(sql, sel_start, sel_end, db_type="", customer_id=0, subject_id=0, convert_vars=False, cte_result_mode="last"):
    """Locate the target statement for a multi-statement script (SP batch).

    Selection maps to the last touched statement; earlier statements become the
    setup prefix (read-only whitelist enforced). The target statement is then
    debugged through build_debug_sql with offsets mapped into its own text.

    Returns None when the script is not a batch (single statement).
    """
    statements = _scan_batch_statements(sql)
    if len(statements) <= 1:
        return None

    sel_start = max(0, int(sel_start))
    sel_end = min(len(sql), int(sel_end))
    full_text = sel_end <= sel_start

    if full_text:
        target_index = len(statements) - 1
        setup_sqls = [st["sql"] for st in statements[:-1] if _is_setup_context_statement(st["sql"])]
    else:
        hits = [i for i, st in enumerate(statements) if st["start"] < sel_end and st["end"] > sel_start]
        if hits:
            target_index = hits[-1]
        else:
            target_index = next(
                (i for i, st in enumerate(statements) if st["start"] >= sel_start),
                len(statements) - 1,
            )
        setup_sqls = [st["sql"] for st in statements[:target_index] if _is_setup_context_statement(st["sql"])]

    for i, st in enumerate(setup_sqls):
        ok, msg = _validate_readonly_statement(st)
        if not ok:
            return {
                "debug_type": "batch",
                "debug_sql_list": [],
                "segments": None,
                "warnings": [f"setup statement #{i + 1}: {msg}"],
                "batch": True,
                "setup_sqls": setup_sqls,
                "setup_error": msg,
            }

    target_stmt = statements[target_index]["sql"]
    if convert_vars:
        target_stmt = _convert_test_vars(target_stmt, db_type)

    rel_start = max(0, sel_start - statements[target_index]["content_start"])
    rel_end = min(len(target_stmt), sel_end - statements[target_index]["content_start"])
    inner = build_debug_sql(target_stmt, rel_start, rel_end, db_type, customer_id, subject_id, cte_result_mode)

    return {
        "debug_type": "batch",
        "debug_sql_list": inner.get("debug_sql_list") or [],
        "segments": inner.get("segments"),
        "warnings": inner.get("warnings") or [],
        "batch": True,
        "setup_sqls": setup_sqls,
        "setup_error": None,
        "statement_count": len(statements),
        "target_index": target_index,
    }


def sql_debug(**kwargs):
    """API entry: POST /ask/sql/debug"""
    body = kwargs.get("body") or {}
    sql = str(body.get("sql") or "")
    space_id = str(body.get("space_id") or "").strip()
    sql_chunk_id = str(body.get("sql_chunk_id") or "").strip()
    if not sql.strip():
        return {"code": -1, "message": "sql is required", "results": [], "selected_sql": ""}

    # Starting a fresh debug session should drop stale version history for the same SQL block.
    if space_id:
        _clear_sql_debug_versions(space_id, sql_chunk_id)

    sel_start = int(body.get("selection_start") or 0)
    sel_end = int(body.get("selection_end") or len(sql))
    subject_id = body.get("subject_id")
    db_type = body.get("db_type") or ""
    # row_limit = max(1, min(int(body.get("row_limit") or 1000), 10000))
    # Internal callers can request complete evidence within the existing analysis row budget.
    # Never take this limit from the untrusted HTTP body.
    row_limit = max(1, min(int(kwargs.get("result_row_limit", 100)), 10000))
    convert_vars = bool(body.get("convert_vars"))
    cte_result_mode = str(body.get("cte_result_mode") or "last").strip().lower() or "last"

    # selected fragment echoed back regardless of the execution result
    ss, se = sel_start, sel_end
    if se <= ss:
        selected_sql = sql
    else:
        ss = max(0, min(ss, len(sql)))
        se = max(0, min(se, len(sql)))
        selected_sql = sql[ss:se].strip() or sql

    if not subject_id:
        subject_id = _resolve_subject_id(body)
    if not subject_id:
        return {"code": -1, "message": "subject_id is required", "results": [], "selected_sql": selected_sql}

    # prefer the real connection dialect when the frontend does not provide one
    conn_type = ""
    try:
        conn_info = conn_ts.get_conn(db_type="user", subject_id=subject_id)
        conn_type = (conn_info or {}).get("conn_type") or ""
    except Exception:
        pass

    customer_id = _resolve_customer_id(subject_id)
    dialect = db_type or conn_type

    try:
        batch_statements = _scan_batch_statements(sql)
        if len(batch_statements) > 1:
            built = build_debug_batch(sql, sel_start, sel_end, dialect, customer_id, subject_id, convert_vars, cte_result_mode)
        else:
            built = build_debug_sql(sql, sel_start, sel_end, dialect, customer_id, subject_id, cte_result_mode)
    except Exception as exc:
        logger.error(traceback.format_exc())
        return {"code": -1, "message": f"parse error: {exc}", "results": [], "selected_sql": selected_sql}

    if not built or not built.get("debug_sql_list"):
        message = (built.get("warnings") or ["selection cannot be executed"])[0] if built else "selection cannot be executed"
        return {"code": -1, "message": message, "results": [], "selected_sql": selected_sql}

    authorize_sql = kwargs.get("authorize_sql")
    if authorize_sql is not None:
        if built.get("batch"):
            return {"code": -1, "message": "Authorized report debug accepts one query only", "results": [], "selected_sql": selected_sql}
        for item in built["debug_sql_list"]:

            # logger.info(f"SQL permission validation request: {item['sql']}")
            item["sql"] = authorize_sql(item["sql"])

    if built.get("batch"):
        results = _execute_batch(subject_id, built.get("setup_sqls") or [], built["debug_sql_list"], row_limit)
    else:
        results = []
        for item in built["debug_sql_list"]:
            res = _execute_debug_sql(subject_id, item["name"], item["sql"], row_limit)
            conn_type = conn_type or res.get("conn_type") or ""
            results.append(res)

    payload = {
        "code": 0,
        "message": "ok",
        "debug_type": built.get("debug_type"),
        "segments": _serialize_segments(built.get("segments") or {}),
        "warnings": built.get("warnings") or [],
        "conn_type": conn_type,
        "selected_sql": selected_sql,
        "results": results,
    }
    if built.get("batch"):
        payload["batch"] = True
        payload["statement_count"] = built.get("statement_count") or len(batch_statements)
        payload["setup"] = "\n".join(built.get("setup_sqls") or [])
        payload["setup_error"] = built.get("setup_error")
    return payload


def sql_explain(**kwargs):
    """API entry: POST /ask/sql/explain

    Explain a debug SQL fragment through the SQLTaskUI bridge: the schema is
    built from the subject dictionary and the LLM call lives in LLM.py.
    """
    body = kwargs.get("body") or {}
    sql = (body.get("sql") or "").strip()
    sql_fragment = (body.get("sql_fragment") or "").strip() or sql
    question = (body.get("question") or "").strip()
    subject_id = body.get("subject_id")

    if not sql_fragment:
        return {"code": -1, "message": "sql_fragment is required", "explanation": None}
    if not subject_id:
        return {"code": -1, "message": "subject_id is required", "explanation": None}
    try:
        subject_id = int(subject_id)
    except (TypeError, ValueError):
        return {"code": -1, "message": "subject_id is required", "explanation": None}
    try:
        user_id = int(kwargs.get("user_id") or 0)
    except (TypeError, ValueError):
        user_id = 0

    customer_id = int(_resolve_customer_id(subject_id) or 0)

    try:
        from asksql_tasks.packages import SQLTaskUI

        explanation = SQLTaskUI.sql_explain_fragment(
            customer_id, user_id, subject_id, question, sql, sql_fragment
        )
        return {"code": 0, "message": "ok", "sql_fragment": sql_fragment, "explanation": explanation}
    except Exception as exc:
        logger.error(traceback.format_exc())
        return {"code": -1, "message": f"explain error: {exc}", "sql_fragment": sql_fragment, "explanation": None}


def sql_debug_error_check(**kwargs):
    """API entry: POST /ask/sql/debug/error-check"""
    body = kwargs.get("body") or {}
    sql = (body.get("sql") or "").strip()
    error_message = (body.get("error_message") or "").strip()
    subject_id = body.get("subject_id")

    if not sql:
        return {"code": -1, "message": "sql is required", "diagnosis": None}
    if not error_message:
        return {"code": -1, "message": "error_message is required", "diagnosis": None}
    if not subject_id:
        return {"code": -1, "message": "subject_id is required", "diagnosis": None}
    try:
        subject_id = int(subject_id)
    except (TypeError, ValueError):
        return {"code": -1, "message": "subject_id is required", "diagnosis": None}
    try:
        user_id = int(kwargs.get("user_id") or 0)
    except (TypeError, ValueError):
        user_id = 0

    customer_id = int(_resolve_customer_id(subject_id) or 0)

    try:
        from asksql_tasks.packages import SQLTaskUI

        diagnosis = SQLTaskUI.sql_analyze_error(
            customer_id,
            user_id,
            subject_id,
            sql,
            error_message,
        )
        return {
            "code": 0,
            "message": "ok",
            "sql": sql,
            "error_message": error_message,
            "diagnosis": diagnosis,
        }
    except Exception as exc:
        logger.error(traceback.format_exc())
        return {"code": -1, "message": f"error check failed: {exc}", "diagnosis": None}


def sql_debug_context(**kwargs):
    """API entry: POST /ask/sql/debug/context"""
    body = kwargs.get("body") or {}
    space_id = str(body.get("space_id") or "").strip()
    sql_chunk_id = str(body.get("sql_chunk_id") or "").strip()
    if not space_id:
        return {"code": -1, "message": "space_id is required", "context": None}
    if not sql_chunk_id:
        return {"code": -1, "message": "sql_chunk_id is required", "context": None}

    task_json = _get_task_json_from_cache(space_id, sql_chunk_id)
    if not isinstance(task_json, dict):
        return {"code": -1, "message": "sql debug context not found", "context": None}

    subject_id = _safe_int(task_json.get("SUBJECT_ID") or body.get("subject_id"))
    context = {
        "space_id": space_id,
        "sql_chunk_id": sql_chunk_id,
        "subject_id": subject_id,
        "question": (task_json.get("QUESTION") or "").strip(),
        "sql": task_json.get("SQL") or "",
        "column_head": task_json.get("COLUMN_HEAD") or [],
        "column_type": task_json.get("COLUMN_TYPE") or [],
        "metrics_parameters": task_json.get("METRICS_PARAMETERS") or {},
    }
    return {"code": 0, "message": "ok", "context": context}


def sql_debug_save(**kwargs):
    """API entry: POST /ask/sql/debug/save"""
    body = kwargs.get("body") or {}
    sql = (body.get("sql") or "").strip()
    lang = (body.get("language") or kwargs.get("lang") or "en").strip() or "en"
    space_id = str(body.get("space_id") or "").strip()
    sql_chunk_id = str(body.get("sql_chunk_id") or "").strip()
    if not space_id:
        return {"code": -1, "message": "space_id is required", "saved": False}
    if not sql_chunk_id:
        return {"code": -1, "message": "sql_chunk_id is required", "saved": False}
    if not sql:
        return {"code": -1, "message": "sql is required", "saved": False}

    task_json = _get_task_json_from_cache(space_id, sql_chunk_id)
    if not isinstance(task_json, dict):
        return {"code": -1, "message": "sql debug context not found", "saved": False}

    subject_id = _safe_int(task_json.get("SUBJECT_ID") or body.get("subject_id"))
    if not subject_id:
        return {"code": -1, "message": "subject_id is required", "saved": False}

    customer_id = _safe_int(kwargs.get("customer_id")) or _resolve_customer_id(subject_id)
    user_id = _safe_int(kwargs.get("user_id"))
    question = (task_json.get("QUESTION") or body.get("question") or "").strip()

    try:
        from asksql_tasks.packages import SQLTaskUI

        saved_task_json = SQLTaskUI.sql_debug_rebuild_task_json(
            customer_id,
            user_id,
            space_id,
            subject_id,
            question,
            sql,
            task_json,
        )
    except Exception as exc:
        logger.error(traceback.format_exc())
        return {"code": -1, "message": f"save error: {exc}", "saved": False}

    if not isinstance(saved_task_json, dict):
        return {"code": -1, "message": "save error: invalid task_json", "saved": False}

    if str(saved_task_json.get("STATUS") or "").lower() != "ok":
        return {
            "code": -1,
            "message": saved_task_json.get("MESSAGE") or "save failed",
            "saved": False,
            "task_json": saved_task_json,
        }

    merged_task_json = _merge_runtime_task_json_fields(task_json, saved_task_json)
    try:
        render_payload = _build_saved_card_payload(
            merged_task_json,
            customer_id,
            space_id,
            sql_chunk_id,
            lang,
        )
    except Exception:
        logger.error(traceback.format_exc())
        render_payload = None
    cache_ts.set_cache_for_json(
        name_space=cache_ts.NAMESPACE.get("task_json"),
        key=_space_chunk_key(space_id, sql_chunk_id),
        value=merged_task_json,
        time_out=86400,
        use="redis",
    )
    _clear_sql_debug_versions(space_id, sql_chunk_id)
    return {
        "code": 0,
        "message": "ok",
        "saved": True,
        "sql": merged_task_json.get("SQL") or sql,
        "question": merged_task_json.get("QUESTION") or question,
        "task_json": merged_task_json,
        "render_payload": render_payload,
    }


def _build_sse_chunk(payload):
    event_type = str(payload.get("type") or "message").replace("\n", " ").replace("\r", " ")
    return f"event: {event_type}\ndata: {json.dumps(payload, ensure_ascii=False, default=str)}\n\n"


def _parse_stream_request_body(request):
    if not request.body:
        return {}
    try:
        body = json.loads(request.body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return {}
    return body if isinstance(body, dict) else {}


def _get_stream_request_user(request):
    from asksql_business.tools.check_api_ts import get_user_info

    customer_id = request.headers.get("Customer")
    user_token = request.headers.get("token")
    user_info = get_user_info(user_token) if user_token else {}
    return {
        "customer_id": _safe_int(customer_id),
        "user_id": _safe_int(user_info.get("userId")),
        "user_name": user_info.get("userName") or "",
        "user_token": user_token or "",
    }


def _json_transport_error(message, status=400):
    return JsonResponse(
        {"code": status, "message": str(message), "success": False, "data": None},
        status=status,
        json_dumps_params={"ensure_ascii": False},
    )


def _normalize_version_summaries(version_summaries):
    normalized = []
    for item in (version_summaries or []):
        if isinstance(item, dict):
            summary = str(item.get("version_summary") or item.get("summary") or "").strip()
        else:
            summary = str(item or "").strip()
        if summary:
            normalized.append(summary)
    return normalized


def _append_sql_debug_version(space_id, sql_chunk_id, sql, version_summary, source_command="sql fix"):
    versions = _get_sql_debug_versions(space_id, sql_chunk_id)
    version_item = {
        "version_id": str(uuid.uuid4()),
        "sql": str(sql or ""),
        "version_summary": str(version_summary or "").strip(),
        "source_command": str(source_command or "sql fix"),
        "created_at": int(time.time() * 1000),
    }
    versions.append(version_item)
    _set_sql_debug_versions(space_id, sql_chunk_id, versions)
    return version_item, versions


def sql_debug_version_list(**kwargs):
    body = kwargs.get("body") or {}
    space_id = str(body.get("space_id") or "").strip()
    sql_chunk_id = str(body.get("sql_chunk_id") or "").strip()
    if not space_id:
        return {"code": -1, "message": "space_id is required", "versions": []}
    return {
        "code": 0,
        "message": "ok",
        "versions": _get_sql_debug_versions(space_id, sql_chunk_id),
    }


def sql_debug_version_add(**kwargs):
    body = kwargs.get("body") or {}
    space_id = str(body.get("space_id") or "").strip()
    sql_chunk_id = str(body.get("sql_chunk_id") or "").strip()
    sql = str(body.get("sql") or "")
    version_summary = str(body.get("version_summary") or "").strip()
    source_command = str(body.get("source_command") or "sql fix").strip() or "sql fix"
    if not space_id:
        return {"code": -1, "message": "space_id is required", "version": None}
    if not sql:
        return {"code": -1, "message": "sql is required", "version": None}
    version_item, versions = _append_sql_debug_version(
        space_id,
        sql_chunk_id,
        sql,
        version_summary,
        source_command=source_command,
    )
    return {
        "code": 0,
        "message": "ok",
        "version": version_item,
        "versions": versions,
    }


def sql_debug_version_restore(**kwargs):
    body = kwargs.get("body") or {}
    space_id = str(body.get("space_id") or "").strip()
    sql_chunk_id = str(body.get("sql_chunk_id") or "").strip()
    version_id = str(body.get("version_id") or "").strip()
    if not space_id:
        return {"code": -1, "message": "space_id is required", "version": None}
    versions = _get_sql_debug_versions(space_id, sql_chunk_id)
    target = next((item for item in versions if str(item.get("version_id") or "") == version_id), None)
    if not target:
        return {"code": -1, "message": "version not found", "version": None}
    return {
        "code": 0,
        "message": "ok",
        "version": target,
        "sql": target.get("sql") or "",
    }


def sql_debug_version_clear(**kwargs):
    body = kwargs.get("body") or {}
    space_id = str(body.get("space_id") or "").strip()
    sql_chunk_id = str(body.get("sql_chunk_id") or "").strip()
    if not space_id:
        return {"code": -1, "message": "space_id is required", "cleared": False}
    _clear_sql_debug_versions(space_id, sql_chunk_id)
    return {"code": 0, "message": "ok", "cleared": True}


async def _sql_debug_command_stream(body, request_user):
    loop = asyncio.get_running_loop()
    queue = asyncio.Queue()

    def push_payload(payload):
        loop.call_soon_threadsafe(queue.put_nowait, _build_sse_chunk(payload))

    def worker():
        close_old_connections()
        try:
            command = str(body.get("command") or "").strip().lower()
            if command not in ("sql explain", "sql check", "sql fix", "sql clean", "general"):
                raise ValueError("unsupported command")
            subject_id = _safe_int(body.get("subject_id"))
            if not subject_id:
                raise ValueError("subject_id is required")
            full_sql = str(body.get("full_sql") or body.get("sql") or "").strip()
            debug_sql = str(body.get("debug_sql") or body.get("current_debug_sql") or "").strip() or full_sql
            if not full_sql:
                raise ValueError("full_sql is required")
            if command == "sql check" and not str(body.get("error_message") or "").strip():
                raise ValueError("error_message is required")

            mode = str(body.get("mode") or "chat").strip().lower() or "chat"
            question = str(body.get("question") or "").strip()
            comment = str(body.get("comment") or "").strip()
            error_message = str(body.get("error_message") or "").strip()
            llm_check_context = body.get("llm_check_context") if isinstance(body.get("llm_check_context"), dict) else {}
            version_summaries = _normalize_version_summaries(body.get("version_summaries") or [])
            source = str(body.get("source") or "").strip()
            extra_prompt = body.get("extra_prompt") or ""

            push_payload({
                "code": 0,
                "message": "ok",
                "type": "status",
                "data": {"status": "started", "command": command},
            })

            from asksql_tasks.packages import SQLTaskUI

            for event in SQLTaskUI.sql_debug_command_stream(
                int(request_user.get("customer_id") or _resolve_customer_id(subject_id) or 0),
                int(request_user.get("user_id") or 0),
                subject_id,
                command,
                mode,
                question,
                full_sql,
                debug_sql,
                comment=comment,
                error_message=error_message,
                llm_check_context=llm_check_context,
                version_summaries=version_summaries,
                source=source,
                extra_prompt=extra_prompt,
            ):
                if not isinstance(event, dict):
                    continue
                event_type = str(event.get("type") or "")
                if event_type == "delta_markdown":
                    push_payload({
                        "code": 0,
                        "message": "ok",
                        "type": "delta",
                        "data": {
                            "command": command,
                            "delta_markdown": event.get("delta_markdown") or "",
                        },
                    })
                    continue
                if event_type == "done":
                    diff_payload = None
                    if event.get("final_sql"):
                        diff_payload = {
                            "old_sql": full_sql,
                            "new_sql": event.get("final_sql") or "",
                        }
                    push_payload({
                        "code": 0,
                        "message": "ok",
                        "type": "done",
                        "data": {
                            "command": command,
                            "final_markdown": event.get("final_markdown") or "",
                            "final_sql": event.get("final_sql") or "",
                            "version_summary": event.get("version_summary") or "",
                            "diff_payload": diff_payload,
                            "llm_check_context": event.get("llm_check_context") or {},
                        },
                    })
        except Exception as exc:
            logger.error(traceback.format_exc())
            from .report_template_contract import public_error
            push_payload({
                "code": 500,
                "message": public_error(exc) if body.get("source") == "report_template" else str(exc),
                "type": "error",
                "data": None,
            })
        finally:
            loop.call_soon_threadsafe(queue.put_nowait, None)

    task = loop.run_in_executor(None, worker)
    while True:
        chunk = await queue.get()
        if chunk is None:
            break
        yield chunk
    await task


@csrf_exempt
@require_http_methods(["POST"])
def sql_debug_command_stream_view(request):
    try:
        from asksql_business.views.special_view import AsyncStreamingHttpResponse

        body = _parse_stream_request_body(request)
        request_user = _get_stream_request_user(request)
        response = AsyncStreamingHttpResponse(
            _sql_debug_command_stream(body, request_user),
            content_type="text/event-stream",
        )
        response["Cache-Control"] = "no-cache"
        response["X-Accel-Buffering"] = "no"
        return response
    except Exception as exc:
        logger.error(traceback.format_exc())
        return _json_transport_error(str(exc), status=500)
