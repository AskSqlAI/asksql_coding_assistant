"""Immutable business changes and business-time projections."""
from collections import defaultdict
from datetime import date
import hashlib
import json

from .errors import ContractError
from .memory_time import instant, interval


def digest(value):
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def reference(batch, change):
    return batch["id"] + ":" + digest(change)


def series(row):
    return row["logical_id"], row.get("type", "definition"), digest({k:v for k,v in row["scope"].items() if k != "actor_id"})


def checked_date(value):
    try:
        parsed = date.fromisoformat(value)
    except (TypeError, ValueError) as exc:
        raise ContractError("Expected an ISO calendar date") from exc
    if parsed.isoformat() != value:
        raise ContractError("Expected an ISO calendar date")
    return value


def checked_fields(item, required, optional=()):
    if not isinstance(item, dict) or not set(required) <= item.keys() or item.keys() - set(required) - set(optional):
        raise ContractError("Invalid memory operation fields")


def checked_scope(value):
    if not isinstance(value, dict) or not value or value.keys() - {"channel", "state"}:
        raise ContractError("Expected a channel or state scope")
    result = {}
    for key, entry in value.items():
        values = entry if isinstance(entry, list) else [entry]
        if not values or any(not isinstance(v, str) or not v.strip() for v in values):
            raise ContractError("Invalid scope value")
        values = sorted(set(values))
        result[key] = values if len(values) > 1 else values[0]
    return result


def validate(op, by_id, day, partition):
    """Only the application attaches provenance and resolves omitted fields."""
    if not isinstance(op, dict) or not isinstance(op.get("op"), str):
        raise ContractError("Expected a memory operation")
    op = dict(op)
    kind = op["op"]
    if kind == "hold":
        checked_fields(op, ("op", "question"))
        if not isinstance(op["question"], str) or not op["question"].strip():
            raise ContractError("Missing clarification question")
        return op
    if kind == "set":
        checked_fields(op, ("op", "logical_id", "definition"),
                       ("scope", "type", "valid_from", "valid_to", "time_basis"))
        if "type" in op and op["type"] != "constraint":
            raise ContractError("Only a constraint needs an explicit type")
        if "scope" in op:
            op["scope"] = checked_scope(op["scope"])
        for key in ("logical_id", "definition", "time_basis"):
            if key in op and (not isinstance(op[key], str) or not op[key].strip()):
                raise ContractError("Empty business field", field=key)
        if "valid_from" not in op:
            # A missing start is information, not something to fill in: defaulting to today
            # asserts the rule never applied earlier and silently rewrites past periods.
            raise ContractError("这条规则从什么时候开始生效？请给出起始日期，或说明是否从现在起。")
        op["valid_from"] = checked_date(op["valid_from"])
        exact = series({**op, "scope": {**partition, **op.get("scope", {})}})
        active = [r for r in project(list(by_id.values())) if series(r) == exact
                  and interval(r)[0] <= op["valid_from"] < interval(r)[1]]
        if any(r.get("requires_clarification") for r in active):
            raise ContractError("Conflicting baseline requires adjudication")
        if len(active) == 1:
            for field in ("time_basis", "valid_to"):
                if active[0].get(field):
                    op.setdefault(field, active[0][field])
        if "valid_to" in op and checked_date(op["valid_to"]) <= op["valid_from"]:
            raise ContractError("Business interval must have positive length")
        return op
    if kind not in ("same", "end", "correct"):
        raise ContractError("Unknown memory operation")
    checked_fields(op, ("op", "target", "changes") if kind == "correct" else ("op", "target"),
                   ("valid_from",) if kind == "end" else ())
    target = by_id.get(op["target"]) if isinstance(op["target"], str) else None
    if not target or (kind != "correct" and target.get("action") == "revoke"):
        raise ContractError("Unknown or inapplicable memory target")
    if kind == "end":
        op["valid_from"] = checked_date(op.get("valid_from", day))
    if kind == "correct":
        patch = op["changes"]
        allowed = {"valid_from"} if target.get("action") == "revoke" else {
            "definition", "time_basis", "valid_from", "valid_to"}
        if not isinstance(patch, dict) or not patch or patch.keys() - allowed:
            raise ContractError("Invalid correction fields")
        for key, val in patch.items():
            if val is None and key in ("valid_to", "time_basis"):
                continue
            if not isinstance(val, str) or not val.strip():
                raise ContractError("Empty correction")
            if key in ("valid_from", "valid_to"):
                checked_date(val)
        start, end = interval({**target, **patch})
        if end <= start:
            raise ContractError("Invalid corrected interval")
    return op


def replay(legacy, batches, known_at=None):
    """Apply corrections at their target's position, not at correction time."""
    cutoff = instant(known_at) if known_at else None
    ordered = sorted(legacy, key=lambda r: (instant(r["recorded_at"]), r.get("revision", 1)))
    rows = {r["id"]: dict(r) for r in ordered if not cutoff or instant(r["recorded_at"]) <= cutoff}
    operations = [(b, c) for b in batches if not cutoff or instant(b["recorded_at"]) <= cutoff
                  for c in b["changes"]]
    undone = {c["target"] for _, c in operations if c["op"] == "undo"}
    for b, c in operations:
        ref = reference(b, c)
        if ref in undone:
            continue
        kind = c["op"]
        if kind == "set":
            row = {k: v for k, v in c.items() if k not in ("source", "op", "scope")}
            row.setdefault("type", "definition")
            row["scope"] = {**b["scope"], **c.get("scope", {})}
        else:
            target = rows.get(c.get("target"))
            if not target:
                continue
            if kind == "correct":
                target.update(c["changes"])
                continue
            if kind != "end":
                continue
            row = {**target, "valid_from": c["valid_from"], "valid_to": None}
        rows[ref] = {**row, "id": ref, "action": "revoke" if kind == "end" else "set",
                     "recorded_at": b["recorded_at"], "revision": 1 + sum(series(r) == series(row) for r in rows.values()),
                     "collection": "artifact" if row["type"] == "constraint" else "memory",
                     "source_refs": [c["source"]]}
    return list(rows.values())


def project(rows, *, start=None, end=None, day=None):
    groups = defaultdict(list)
    for row in rows:
        groups[series(row)].append(row)
    result = []
    for records in groups.values():
        points = sorted({p for r in records for p in interval(r)} | {p for p in (start, end) if p})
        for a, b in zip(points, points[1:]):
            if day and not a <= day < b or start and (a < start or a >= end):
                continue
            active = [r for r in records if interval(r)[0] <= a < interval(r)[1]]
            if not active:
                continue
            candidates = []
            for row in active:
                if row.get("action") == "add" and not row.get("replaces") and any(
                        (old["definition"], old.get("time_basis")) != (row["definition"], row.get("time_basis"))
                        for old in candidates):
                    candidates.append(row)
                else:
                    candidates = [row]
            winner = candidates[-1]
            if winner.get("action") == "revoke":
                continue
            conflict = len(candidates) > 1
            for row in candidates:
                part = {**row, "valid_from": None if a == "0001-01-01" else a,
                        "valid_to": None if b == "9999-12-31" else b}
                if conflict:
                    part["requires_clarification"] = True
                result.append(part)
    return result


def scope_regions(rows, requested=None):
    """Annotate broader rules with the domains covered by narrower rules.

    A concrete filter (e.g. channel=Amazon) can select the narrow rule outright.
    Aggregate reads retain both disjoint regions so a global sum cannot count it twice.
    """
    dims = {"channel", "state"}
    def domain(scope):
        return {k: set(v if isinstance(v, list) else [v]) for k,v in scope.items() if k in dims}
    def subset(a,b):
        return all(k in a and a[k] <= vs for k,vs in b.items())
    def intersects(a,b):
        return all(not a[k].isdisjoint(b[k]) for k in a.keys() & b.keys())
    result = []
    query = domain(requested or {})
    groups = defaultdict(list)
    for r in rows:
        if intersects(query, domain(r["scope"])):
            groups[(r["scope"].get("project_id"),r["scope"].get("source_id"),r["logical_id"],r["type"])].append(r)
    for group in groups.values():
        points = sorted({p for r in group for p in interval(r)})
        for a,b in zip(points,points[1:]):
            active = [(r,domain(r["scope"])) for r in group if interval(r)[0] <= a < interval(r)[1]]
            for row, region in active:
                exclusions = []
                masked = False
                conflict = row.get("requires_clarification",False)
                for other, area in active:
                    if area == region or not intersects(region,area):
                        continue
                    if subset(area,region):
                        if subset(query,area):
                            masked = True
                            break
                        exclusions.append({k: sorted(v) for k,v in area.items()})
                    elif not subset(region,area) and (row["definition"],row.get("time_basis")) != (other["definition"],other.get("time_basis")):
                        conflict = True
                if masked:
                    continue
                out = {**row,"valid_from":None if a=="0001-01-01" else a,"valid_to":None if b=="9999-12-31" else b}
                if exclusions:
                    out["exclude_scopes"] = exclusions
                if conflict:
                    out["requires_clarification"] = True
                result.append(out)
    return result
