"""Business-time intervals resolved at a knowledge-time cutoff; source revisions stay immutable."""
from datetime import date, datetime, timezone
from .errors import ContractError


def interval(record):
    valid_from, valid_to = record.get("valid_from"), record.get("valid_to")
    return valid_from or "0001-01-01", valid_to or "9999-12-31"


def instant(value):
    value = datetime.fromisoformat(value)
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def resolve(records, scope, known_at, *, as_of=None, date_from=None, date_to=None):
    if bool(date_from) != bool(date_to) or as_of and date_from:
        raise ContractError("Choose as_of or a complete [date_from,date_to) business interval")
    for value in (as_of, date_from, date_to):
        if value:
            date.fromisoformat(value)
    if date_from and date_from >= date_to:
        raise ContractError("Business interval must have positive length")
    groups = {}
    for record in records:
        if instant(record["recorded_at"]) > instant(known_at) or any(scope.get(k) != v for k, v in record.get("scope", {}).items()):
            continue
        bounds = interval(record)
        if bounds:
            groups.setdefault(record["logical_id"], []).append((record, bounds))
    output = []
    for group in groups.values():
        points = sorted({p for _, bounds in group for p in bounds} | ({date_from, date_to} if date_from else set()))
        for start, end in zip(points, points[1:]):
            if as_of and not start <= as_of < end or date_from and not (date_from <= start < date_to):
                continue
            active = [r for r, (first, last) in group if first <= start < last]
            # The most recent revision within each exact scope supersedes earlier statements
            # only on the overlapping interval. A narrow exception never erases other scopes.
            latest = {}
            for r in sorted(active, key=lambda r: (instant(r["recorded_at"]), r["revision"])):
                key = (r.get("collection", "memory"), tuple(sorted(r.get("scope", {}).items())))
                prior = latest.get(key, [])
                if prior and r.get("action") == "add" and not r.get("replaces") and any(
                        (p["definition"], p.get("time_basis")) != (r["definition"], r.get("time_basis")) for p in prior):
                    latest[key] = prior + [r]
                else:
                    latest[key] = [r]
            candidates = [r for items in latest.values() for r in items]
            active = candidates
            formal = [r for r in active if r.get("collection") == "artifact"]
            if formal:
                active = [r for r in active if r.get("collection") == "artifact" or not any(
                    r.get("scope") == f.get("scope") and (instant(r["recorded_at"]) <= instant(f["recorded_at"]) or
                    r["definition"] == f["definition"]) for f in formal)]
            active = [r for r in active if not any(set(r.get("scope", {}).items()) < set(other.get("scope", {}).items()) for other in active)]
            # A revoked narrow rule masks its previous version but lets a broader rule resume.
            if active and all(r.get("action") == "revoke" for r in active):
                broader = [r for r in candidates if r not in active and r.get("action") != "revoke"]
                active = [r for r in broader if not any(set(r.get("scope", {}).items()) < set(o.get("scope", {}).items()) for o in broader)]
            active = [r for r in active if r.get("action") != "revoke"]
            conflict = len({(r["definition"], r.get("time_basis")) for r in active}) > 1
            for r in active:
                selected = {**r, "effective_from": start, "effective_to": end}
                if conflict:
                    selected["requires_clarification"] = True
                previous = next((p for p in reversed(output) if p["id"] == r["id"]), None)
                if previous and previous["effective_to"] == start and previous.get("requires_clarification", False) == conflict:
                    previous["effective_to"] = end
                else:
                    output.append(selected)
    return output
