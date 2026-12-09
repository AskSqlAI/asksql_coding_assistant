"""Legacy archive recovery and transactional task-summary memory revisions."""
import json
import re

from .errors import ContractError
from .memory_changes import checked_date, digest, reference
from .store import now


class MemoryLedger:
    def __init__(self, workspace, timezone):
        self.ws, self.timezone = workspace, timezone

    @staticmethod
    def partition(scope):
        return {k: scope[k] for k in ("project_id", "source_id")}

    def state(self, scope, db=None):
        if db is None:
            with self.ws.transaction() as conn:
                conn.execute("BEGIN")
                return self.state(scope, conn)
        partition = self.partition(scope)
        manifest = self.ws.find("lt_partition", digest(partition), db) or {
            "scope": partition, "sources": [], "batches": [], "forgotten": []}
        return {"forgotten":[], **manifest, "sources": {key: self.ws.get("lt_source", key, db) for key in manifest["sources"]},
                "batches": [self.ws.get("memory_change", key, db) for key in manifest["batches"]]}

    def save(self, state, db):
        """Queue changed files and publish their ordered manifest last, in the same transaction."""
        key = digest(state["scope"])
        folder = f"memory/changes/{key}"
        manifest = {"scope": state["scope"], "sources": list(state["sources"]),
                    "batches": [b["id"] for b in state["batches"]]}
        if state["forgotten"]:
            manifest["forgotten"] = state["forgotten"]
        previous = self.ws.find("lt_partition", key, db) or {}
        writes = []

        def queue(path, value):
            db.execute("DELETE FROM records WHERE kind='outbox' AND json_extract(data,'$.path')=?", (path,))
            content = None if value is None else json.dumps(value, ensure_ascii=False)
            writes.append(self.ws.queue_file(None, path, content, db=db))

        for index, collection, values in (("sources","lt_source",state["sources"]),
                                          ("batches","memory_change",{b["id"]:b for b in state["batches"]})):
            for ref, value in values.items():
                if self.ws.find(collection, ref, db) != value:
                    self.ws.put(collection, ref, value, db)
                    queue(f"{folder}/{index}/{ref}.json", value)
            for ref in set(previous.get(index, ())) - values.keys():
                db.execute("DELETE FROM records WHERE kind=? AND id=?", (collection, ref))
                queue(f"{folder}/{index}/{ref}.json", None)
        if previous != manifest:
            self.ws.put("lt_partition", key, manifest, db)
            queue(f"{folder}/manifest.json", manifest)
        return writes

    def publish(self, scope=None):
        prefix = "memory/changes/" if scope is None else f"memory/changes/{digest(self.partition(scope))}/"
        pending = [r["id"] for r in self.ws.rows("outbox") if not r["done"] and r["path"].startswith(prefix)]
        if pending:
            self.ws.flush(write_ids=pending)

    def entries(self, scope, *, history=False):
        collection = "memory_revision" if history else "memory_record"
        return [row for row in self.ws.rows(collection)
                if all(scope.get(key) == value for key, value in row["scope"].items())]

    def apply(self, output, turn, messages, db):
        """Validate the complete proposal before committing any of its records."""
        allowed_sources = {message["id"] for message in messages}
        updates = []
        for field, kind in (("definitions", "definition"), ("preferences", "preference")):
            items = output.get(field)
            if not isinstance(items, list):
                raise ContractError(f"{field} must be an array")
            # Preferences are stored per database like definitions: a preference written while
            # working in one database must not leak into another one's prompt.
            scope = self.partition(turn["scope"])
            for item in items:
                if not isinstance(item, dict):
                    raise ContractError("Expected a memory record")
                if "content" not in item:
                    raise ContractError("Each memory record must explicitly include content")
                topic, content = item.get("topic"), item.get("content")
                manual = item.get("origin") == "manual"
                refs = item.get("source_refs")
                if not isinstance(topic, str) or not topic.strip():
                    raise ContractError("A memory topic is required")
                if content is not None and (not isinstance(content, str) or not content.strip()):
                    raise ContractError("Memory content must be nonempty text")
                if manual:
                    # Hand-written entries come from the file editor, not from a user message.
                    refs = []
                    sources, source_time = [], now()
                else:
                    if not isinstance(refs, list) or not refs or any(not isinstance(ref, str) or ref not in allowed_sources for ref in refs):
                        raise ContractError("Use the supplied user message IDs as source_refs",
                                            invalid_source_refs=([ref for ref in refs if not isinstance(ref, str)
                                                                  or ref not in allowed_sources]
                                                                 if isinstance(refs, list) else refs),
                                            allowed_source_refs=sorted(allowed_sources))
                    sources = [message for message in messages if message["id"] in refs]
                    source_time = max(message.get("time", turn["started_at"]) for message in sources)
                key = item.get("reference") or "mem_" + digest([kind, scope, topic.strip().casefold(), item.get("applies_to")])[:24]
                existing = self.ws.find("memory_record", key, db)
                if item.get("reference") and existing is None:
                    raise ContractError("Unknown memory reference", reference=key)
                if existing and (existing["scope"] != scope or existing["type"] != kind):
                    raise ContractError("Memory reference belongs to another scope")
                if existing and existing["definition"] == content and all(existing.get(field) == item.get(field)
                                    for field in ("valid_from", "valid_to", "applies_to")):
                    continue
                if existing and existing.get("source_time", "") > source_time:
                    raise ContractError("A later user task already revised this topic; omit outdated changes")
                if existing and item.get("revision") != existing["revision"]:
                    raise ContractError("Memory revision changed; use the latest supplied record", reference=key)
                if content is None and existing is None:
                    raise ContractError("Deleting a memory requires an existing reference")
                dates = {name: item.get(name) for name in ("valid_from", "valid_to")}
                for value in dates.values():
                    if value is not None:
                        checked_date(value)
                if all(dates.values()) and dates["valid_from"] >= dates["valid_to"]:
                    raise ContractError("Memory validity interval must have positive length")
                applies_to = item.get("applies_to")
                if applies_to is not None and not isinstance(applies_to, str):
                    raise ContractError("applies_to must be text or null")
                record = {"id": key, "type": kind, "scope": scope, "logical_id": topic,
                          "definition": content, "source_refs": refs, "sources": sources,
                          "turn_id": turn["id"],
                          "revision": (existing or {}).get("revision", 0) + 1,
                          "recorded_at": now(), "source_time": source_time, "version": 3, "collection": "memory_record",
                          "deleted": content is None, "applies_to": applies_to,
                          "validity_unknown": dates["valid_from"] is None, **dates}
                if any(row["id"] == key for row in updates):
                    raise ContractError("Return one complete revision per memory reference")
                updates.append(record)
        for record in updates:
            self.store(record, db)
        return updates

    def store(self, record, db):
        key, revision = record["id"], record["revision"]
        self.ws.put("memory_record", key, record, db)
        self.ws.put("memory_revision", f"{key}@{revision}", record, db)
        path = f"memory/records/{key}/{revision}.json"
        self.ws.queue_file(None, path, json.dumps(record, ensure_ascii=False), db=db)

    def write_manual(self, scope, kind, items, db=None):
        """Persist hand-written entries: no model proposal, no source-message authority.

        The file is the source here, so `source_refs` stays empty and the record carries
        `origin: manual`. Omitted validity fields mean "unknown history"; an omitted revision
        starts at 1, which is what a hand-written entry is.
        """
        def write(conn):
            records = []
            for item in items:
                existing = self.ws.find("memory_record", item["reference"], conn) if item.get("reference") else None
                key = item.get("reference") or "mem_" + digest(
                    [kind, scope, item["topic"].strip().casefold(), item.get("applies_to")])[:24]
                record = {"id": key, "type": kind, "scope": scope, "logical_id": item["topic"],
                          "definition": item.get("content"), "source_refs": [], "sources": [],
                          "turn_id": item.get("turn_id"), "origin": "manual",
                          "revision": (existing or {}).get("revision", 0) + 1,
                          "recorded_at": now(), "source_time": now(), "version": 3,
                          "collection": "memory_record", "deleted": item.get("content") is None,
                          "applies_to": item.get("applies_to"),
                          "valid_from": item.get("valid_from"), "valid_to": item.get("valid_to"),
                          "validity_unknown": not item.get("valid_from")}
                self.store(record, conn)
                records.append(record)
            return records
        if db is not None:
            return write(db)
        with self.ws.transaction() as conn:
            return write(conn)

    def restore(self):
        self.publish()
        for path in self.ws.internal_path("memory/changes").glob("*/manifest.json"):
            manifest = json.loads(path.read_text(encoding="utf-8"))
            key = digest(manifest["scope"])
            if path.parent.name != key:
                raise ContractError("Invalid business memory archive partition")
            with self.ws.transaction() as db:
                for field, collection in (("sources","lt_source"),("batches","memory_change")):
                    refs = manifest[field]
                    if not isinstance(refs, list) or len(refs) != len(set(refs)):
                        raise ContractError("Invalid memory manifest")
                    for ref in refs:
                        if not isinstance(ref,str) or not re.fullmatch(r"[A-Za-z0-9_-]+",ref):
                            raise ContractError("Invalid archived memory reference")
                        item = json.loads((path.parent/field/(ref+".json")).read_text(encoding="utf-8"))
                        if field == "batches" and (item["id"] != ref or item["scope"] != manifest["scope"] or
                                any(c["source"] not in manifest["sources"] for c in item["changes"])):
                            raise ContractError("Missing business memory source")
                        existing = self.ws.find(collection,ref,db)
                        if existing is not None and existing != item:
                            raise ContractError("Memory archive differs from committed database")
                        self.ws.put(collection,ref,item,db)
                self.ws.put("lt_partition",key,manifest,db)

    def purge(self, state, window):
        sources = {k for k,s in state["sources"].items() if s.get("window") == window}
        if not sources:
            return []
        changes = [(b,c) for b in state["batches"] for c in b["changes"] if c["source"] in sources and c["op"] != "undo"]
        admin = "undo_" + digest([window, sorted(sources)])[:24]
        stamp = now()
        if admin not in state["sources"]:
            state["sources"][admin] = {"time":stamp, "status":"done","text":"regenerate"}
            if changes:
                state["batches"].append({"id":admin,"scope":state["scope"],"recorded_at":stamp,
                    "changes":[{"op":"undo","target":reference(b,c),"source":admin} for b,c in changes]})
        for k in sources:
            state["sources"][k].update(status="canceled")
            state["sources"][k].pop("evidence", None)
        with self.ws.transaction() as db:
            self.save(state,db)
        self.publish(state["scope"])
        return [reference(b,c) for b,c in changes]

    def forget(self, state, logical, targets):
        removed = set(targets)
        sources = set()
        for batch in state["batches"]:
            keep = []
            for change in batch["changes"]:
                if change.get("logical_id") == logical or change.get("target") in removed:
                    removed.add(reference(batch,change))
                    sources.add(change["source"])
                else:
                    keep.append(change)
            batch["changes"] = keep
        state["batches"] = [b for b in state["batches"] if b["changes"]]
        remaining = {c["source"] for b in state["batches"] for c in b["changes"]}
        for key,s in list(state["sources"].items()):
            if any(e["target"] in removed for e in s.get("evidence", [])):
                sources.add(key)
            if key in sources:
                if key in remaining:
                    s.update(text="[redacted]",status="done")
                    s.pop("context",None)
                    s.pop("evidence",None)
                else:
                    del state["sources"][key]
        if logical not in state["forgotten"]:
            state["forgotten"].append(logical)
        with self.ws.transaction() as db:
            self.save(state,db)
        self.publish(state["scope"])
        return sources, removed


def compact(row):
    return {k:row[k] for k in ("id","logical_id","definition","scope","valid_from","valid_to",
            "time_basis","type","action","recorded_at","exclude_scopes","requires_clarification",
            "revision","applies_to","validity_unknown","source_refs","effective_from","effective_to","legacy_unreviewed") if row.get(k) is not None}
