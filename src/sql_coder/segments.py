"""Extracted from AskSQL sql_debug_biz: lexical spans and CTE dependency closure."""
_TOP_KEYWORDS = ("union all", "union", "except", "intersect", "with", "select", "as")
_UNION_KEYWORDS = ("union all", "union", "except", "intersect")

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
