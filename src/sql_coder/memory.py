"""Read-only selection, operation-based memory and append-only model daily summaries."""
from datetime import datetime
from zoneinfo import ZoneInfo
import os
import yaml
from .store import now, identity, dumps, SessionRepository
from .errors import ContractError
from .memory_content import PREPARE, RECENT_TURNS, DAILY_DISTILL
from .i18n import i18n

# Memory files are read by the person who selected the language, so the summaries and labels
# follow that choice instead of the language the model happens to answer in. English is the default.
MEMORY_TEXT = {
    "english": {
        "sep": ": ",
        "clarify": "Clarification {id}: {state}",
        "clarify_answered": "answered",
        "clarify_pending": "waiting",
        "plan": "Plan {ref}: {status}",
        "plan_pending": "pending review",
        "pending_review": "pending review",
        "sql": "SQL {ref}: saved, not executed or verified",
        "definitions": "Definitions {batch}: {refs}, {count} item(s)",
        "updated": "Definition {collection} entry {logical} ({record}, {op}) updated",
        "labels": {"user_question": "User question", "user_clarification": "Clarification",
                   "confirmed_definitions": "Confirmed definitions", "feedback": "User feedback",
                   "final_result": "Result", "sql_modifications": "SQL changes"},
    },
    "chinese": {
        "sep": "：",
        "clarify": "澄清 {id}：{state}",
        "clarify_answered": "已回答",
        "clarify_pending": "待回答",
        "plan": "计划 {ref}：{status}",
        "plan_pending": "待审核",
        "pending_review": "待审核",
        "sql": "SQL {ref}：已保存，未执行验证",
        "definitions": "口径 {batch}：{refs}，共 {count} 项",
        "updated": "口径已更新 {collection} 条目 {logical}（{record}，{op}）",
        "labels": {"user_question": "用户问题", "user_clarification": "用户澄清",
                   "confirmed_definitions": "确认口径", "feedback": "用户反馈",
                   "final_result": "结果总结", "sql_modifications": "SQL 修改"},
    },
}
from .memory_time import resolve, instant


def markdown(record):
    return "---\n" + yaml.safe_dump(record, allow_unicode=True, sort_keys=False) + "---\n\n" + record.get("definition", record.get("title", record["id"])) + "\n"


def daily_path(source_id, window, day):
    return f"memory/{source_id}/{window}/{day[:10]}.md"


def record_path(source_id, window, day, key):
    """One memory record: database / file (window) / time (day) / result."""
    return f"memory/{source_id}/{window}/{day}/{key}.md"


def summary_path(source_id):
    return f"memory/{source_id}/memory.md"


class MemoryCoordinator:
    def __init__(self, workspace, config):
        self.workspace, self.config = workspace, config
        self.enabled = config.data["memory"].get("enabled", True)
        self.timezone = ZoneInfo(config.data["memory"]["timezone"])

    def language(self, session=None):
        """Session language first (the page selection), then the runtime config; English default."""
        raw = (session or {}).get("language") or (self.config.data.get("runtime") or {}).get("language") or "english"
        return i18n.normalize_lang(raw)

    def text(self, lang):
        return MEMORY_TEXT[i18n.normalize_lang(lang)]

    def scope(self, database=None):
        """Scope for one database; without one it stays project-wide (every database).

        A single-database config is unambiguous, so it keeps the source_id: resolve() needs the
        complete scope to match a record, and only the multi-database listing is scope-less.
        """
        memory = self.config.data["memory"]
        scope = {"project_id": memory["project_id"], "actor_id": memory["actor_id"]}
        if database is None and len(self.config.databases) == 1:
            database = next(iter(self.config.databases))
        if database is not None:
            scope["source_id"] = self.config.database(database)["source_id"]
        return scope

    @staticmethod
    def visible(row, scope):
        return all(scope.get(k) == v for k, v in row.get("scope", {}).items() if k in scope)

    def records(self, scope):
        return [r for kind in ("memory", "artifact") for r in self.workspace.rows(kind) if self.visible(r, scope)]

    def publish(self, run_id, record, collection, path):
        pending = [o for o in self.workspace.rows("outbox") if o.get("record_id") == record["id"]]
        if pending:
            self.workspace.flush(write_ids=[o["id"] for o in pending])
        elif not self.workspace.find(collection, record["id"]):
            record = {**record, "path": path, "collection": collection, "version": 2}
            write_id = self.workspace.queue_file(run_id, path, markdown(record), record_id=record["id"],
                registry=collection, kind=record["type"], metadata=record)
            self.workspace.flush(write_ids=[write_id])

    def begin(self, run, request):
        if not self.enabled:
            return None
        operation = self.workspace.get("operation", run["operation_id"])
        if request.get("action") == "continue":
            turn = self.workspace.get("turn", operation["turn_id"])
            if turn.get("forgotten"):
                raise ContractError("Cannot continue a forgotten interaction")
            turn["run_ids"].append(run["id"])
            turn.update(run_id=run["id"], status="running")
        else:
            turn_id = identity("turn")
            submission_key = ("resume:" + request["submission_id"] if "submission_id" in request
                              else "run:" + request["request_id"])
            session = self.workspace.get("session", run["session_id"])
            turn = {"id": turn_id, "session_id": run["session_id"],
                "window_id": session["window_id"],
                "scope": session["scope"], "task_id": request.get("task_id", run["session_id"]), "run_id": run["id"],
                "run_ids": [run["id"]], "submission_key": submission_key, "started_at": run["started_at"],
                "status": "running", "user_input": request.get("instruction", "")}
        operation["turn_id"] = turn["id"]
        self.workspace.put("operation", operation["id"], operation)
        self.workspace.put("turn", turn["id"], turn)
        run["turn_id"] = turn["id"]
        self.workspace.put("run", run["id"], run)
        return turn

    def snapshot(self, *, as_of=None, known_at=None, scope=None, date_from=None, date_to=None, topics=None):
        if not self.enabled:
            return []
        if not as_of and not date_from:
            as_of = datetime.now(self.timezone).date().isoformat()
        # resolve() matches every key a record carries, so a database-less listing resolves one
        # scope per database instead of passing a partial scope that would filter everything out.
        scopes = [scope] if scope is not None and scope.get("source_id") else [
            self.scope(name) for name in self.config.databases]
        output = []
        for item in scopes:
            records = self.records(item)
            if topics is not None:
                records = [r for r in records if r["logical_id"] in topics]
            output += resolve(records, item, known_at or now(), as_of=as_of, date_from=date_from, date_to=date_to)
        return output

    def index(self, scope):
        return [{k: r.get(k) for k in ("id", "logical_id", "type", "definition", "scope", "valid_from",
            "valid_to", "time_basis", "recorded_at", "revision", "collection", "action")} for r in self.records(scope)]

    @staticmethod
    def logs(event):
        kind, payload = event["type"], event["payload"]
        if kind == "work_record.committed":
            return payload["revision"].get("change_metadata", {}).get("origin") not in ("import", "restore")
        if kind in ("plan.published", "plan.reviewed"):
            return payload.get("origin") != "restore"
        return kind in ("clarification.requested", "clarification.resolved", "memory.updated")

    @staticmethod
    def event_summary(event, text=None):
        kind, p = event["type"], event["payload"]
        text = text or MEMORY_TEXT["english"]
        if kind.startswith("clarification."):
            state = text["clarify_answered"] if kind.endswith("resolved") else text["clarify_pending"]
            line = text["clarify"].format(id=p["checkpoint_id"], state=state)
        elif kind.startswith("plan."):
            status = p.get("status") or "pending_review"
            # Events written before the status became canonical still carry the Chinese label.
            status = text.get(status, text["plan_pending"] if status == "待审核" else status)
            line = text["plan"].format(ref=p["plan_ref"], status=status)
        elif kind == "work_record.committed":
            line = text["sql"].format(ref=p["revision"]["reference_id"])
        else:
            refs = [r["record_id"] for r in p["items"][:2]]
            line = text["definitions"].format(batch=p["batch_ref"], refs=", ".join(refs), count=len(p["items"]))
        if len(line) > 100:
            line = f"{kind}{text['sep']}{event['run_id']}:{event['sequence']}"
        return line

    def turn_index(self, window, exclude=None, scope=None):
        scope = scope or self.scope()
        turns = [t for t in self.workspace.rows("turn") if t["window_id"] == window and self.visible(t, scope)
                 and not t.get("forgotten") and t["id"] != exclude]
        events = self.workspace.rows("event")
        text = self.text(self.language())
        result = []
        for turn in sorted(turns, key=lambda t: t["started_at"])[-RECENT_TURNS:]:
            row = {"turn_ref": turn["id"], "submission_ref": turn["submission_key"],
                   "user_input": turn.get("user_input", self.workspace.get("submission", turn["submission_key"])["request"].get("instruction", ""))}
            latest = {}
            for event in events:
                if event["run_id"] not in turn["run_ids"] or not self.logs(event):
                    continue
                category = ("sql" if event["type"] == "work_record.committed" else event["type"].split(".")[0])
                latest[category] = self.event_summary(event, text)
            if latest:
                row["events"] = latest
            result.append(row)
        return result

    def prepare(self, turn_id, instruction, model):
        turn = self.workspace.get("turn", turn_id)
        if "prepare_output" not in turn:
            candidates = self.index(turn["scope"])
            longterm = [r for r in candidates if r["collection"] == "memory" and r["type"] == "definition"]
            artifact = [r for r in candidates if r["collection"] == "artifact"]
            output = model.json(PREPARE, {
                "user_question": instruction,
                "longterm": longterm,
                "artifact": artifact,
                "daily": self.turn_index(turn["window_id"], exclude=turn_id, scope=turn["scope"])}, f"memory.prepare {turn_id}")
            supplied = {r["id"] for r in (*longterm, *artifact)}
            turn["prepare_output"] = {k: [r for r in output.get(k, []) if r.get("id") in supplied]
                                      for k in ("definitions", "query_constraints")}
            self.workspace.put("turn", turn_id, turn)
        return turn["prepare_output"]

    def apply(self, run_id, call_id, operations):
        """Apply one tool call in place; a durable receipt makes file recovery replay-free."""
        if not operations:
            raise ContractError("Memory operations must not be empty")
        with self.workspace.lock("memory"):
            batch = self.workspace.find("memory_batch", call_id)
            if batch is None:
                run = self.workspace.get("run", run_id)
                turn = self.workspace.get("turn", run["turn_id"])
                turn_scope = turn["scope"]
                clock = datetime.fromisoformat(run["started_at"]).astimezone(self.timezone)
                first = clock.date()
                day = first.isoformat()
                window = self.workspace.get("window", turn["window_id"])["name"]
                # Calendar subtraction also handles leap-day creation dates.
                default_start = first.replace(year=first.year - 10, day=min(first.day, 28) if first.month == 2 else first.day).isoformat()
                rows, items, writes = {}, [], []
                with self.workspace.transaction() as db:
                    for index, operation in enumerate(operations):
                        collection, op = operation["collection"], operation["op"]
                        if collection not in ("memory", "artifact"):
                            raise ContractError("Invalid memory collection")
                        if op == "modify":
                            key = operation["target_id"]
                            current = rows.get((collection, key)) or self.workspace.get(collection, key, db)
                            fields = {"definition", "scope", "valid_from", "valid_to", "time_basis"}
                            if set(operation["changes"]) - fields:
                                raise ContractError("Invalid memory modification fields")
                            row = {**current, **operation["changes"], "updated_at": now()}
                        elif op == "add":
                            value = operation["record"]
                            key = f"{collection}_{call_id}_{index}"
                            logical = value["logical_id"]
                            if self.workspace.find("forgotten", logical, db):
                                raise ContractError("Explicitly forgotten topic requires a new identity")
                            row = {"id": key, "logical_id": logical, "type": value["type"],
                                   "definition": value["definition"], "scope": value.get("scope", {}),
                                   "valid_from": value.get("valid_from") or default_start,
                                   "valid_to": value.get("valid_to"), "time_basis": value.get("time_basis"),
                                   "recorded_at": now(), "revision": 1, "action": "add", "version": 2,
                                   "collection": collection, "path": record_path(turn_scope["source_id"], window, day, key),
                                   "turn_id": turn["id"], "run_id": run_id,
                                   "origin_window_id": turn["window_id"], "source_refs": [turn["id"]]}
                        else:
                            raise ContractError("Memory operation must be modify or add")
                        # allowed = ("definition",) if collection == "memory" else ("definition", "constraint")
                        # if row["type"] not in allowed or not self.visible(row, turn_scope):
                        #     raise ContractError("Invalid memory type or scope")
                        row["scope"] = {**row.get("scope", {}), **{k: turn_scope[k] for k in ("project_id", "source_id")}}
                        # Who wrote this version last. `origin_window_id` only names the creator, so
                        # an edit from another window is invisible without this field — and
                        # regenerate has to be able to undo exactly what a window wrote.
                        row["last_window_id"] = turn["window_id"]
                        self.workspace.internal_path(row["path"])
                        rows[(collection, key)] = row
                        items.append({"collection": collection, "logical_id": row["logical_id"], "record_id": key, "op": op})
                    for (collection, key), row in rows.items():
                        self.workspace.put(collection, key, row, db)
                        writes.append(self.workspace.queue_file(run_id, row["path"], markdown(row), record_id=key,
                            registry=collection, kind=row["type"], metadata=row, db=db))
                    batch = {"id": call_id, "run_id": run_id, "turn_id": turn["id"], "items": items, "write_ids": writes}
                    self.workspace.put("memory_batch", call_id, batch, db)
            return self.complete_batch(batch)

    def complete_batch(self, batch):
        self.workspace.flush(write_ids=batch["write_ids"])
        turn = self.workspace.get("turn", batch["turn_id"])
        if not turn.get("forgotten"):
            prepared = turn.get("prepare_output", {})
            schema = {"business_memory": prepared.get("definitions", []), "query_constraints": prepared.get("query_constraints", [])}
            self.refresh_schema(schema, batch["items"])
            turn["prepare_output"] = {"definitions": schema["business_memory"], "query_constraints": schema["query_constraints"]}
            self.workspace.put("turn", turn["id"], turn)
        with self.workspace.transaction() as db:
            saved = self.workspace.get("memory_batch", batch["id"], db)
            if "event" not in saved:
                saved["event"] = self.workspace.event(batch["run_id"], "memory.updated",
                    {"batch_ref": batch["id"], "items": batch["items"]}, db=db)
                self.workspace.put("memory_batch", batch["id"], saved, db)
        self.record_event(saved["event"])
        self.summary(turn["scope"]["source_id"])
        return {"status": "success", "batch_ref": batch["id"], "items": batch["items"]}

    def refresh_schema(self, schema, items):
        changed = {item["record_id"] for item in items}
        for field in ("business_memory", "query_constraints"):
            schema[field] = [r for r in schema.get(field, []) if r.get("id") not in changed]
        for collection, record_id in dict.fromkeys((r["collection"], r["record_id"]) for r in items):
            row = self.workspace.get(collection, record_id)
            field = "query_constraints" if row["type"] == "constraint" else "business_memory"
            schema[field].append({k: row.get(k) for k in
                ("id", "logical_id", "type", "definition", "scope", "valid_from", "valid_to", "time_basis")})
        return [r["id"] for field in ("business_memory", "query_constraints") for r in schema[field]]

    def window_label(self, window_id):
        """Window name is the file-name level of the memory tree; the id keeps its short suffix."""
        return self.workspace.get("window", window_id)["name"]

    def run_daily(self, run_id):
        events = [e for e in self.workspace.rows("event") if e["run_id"] == run_id and self.daily_event(e)]
        if not self.enabled or not events:
            return None
        event = events[-1]
        session = self.workspace.get("session", event["session_id"])
        day = datetime.fromisoformat(event["time"]).astimezone(self.timezone).date().isoformat()
        return daily_path(session["scope"]["source_id"], self.window_label(session["window_id"]), day)

    def recover(self, run_id):
        for batch in self.workspace.rows("memory_batch"):
            if batch["run_id"] == run_id:
                self.complete_batch(batch)
    def summary(self, database):
        """Rebuild memory/<database>/memory.md: this database's current definitions in one file."""
        if not self.enabled:
            return None
        scope = self.scope(database)
        latest = {}
        for record in self.records(scope):
            key = (record.get("collection"), record.get("logical_id"))
            if key not in latest or record.get("revision", 0) > latest[key].get("revision", 0):
                latest[key] = record
        lines = [f"# {database} 记忆", ""]
        for (collection, logical), record in sorted(latest.items(), key=lambda item: str(item[0])):
            label = "约束" if collection == "artifact" else "口径"
            valid = record.get("valid_from", "")
            if record.get("valid_to"):
                valid = f"{valid} ~ {record['valid_to']}"
            lines += [f"## {label}｜{logical}",
                      f"- 定义：{record.get('definition', '')}",
                      f"- 有效：{valid or '未限定'}（依据：{record.get('time_basis') or '未指定'}）",
                      f"- 修订：v{record.get('revision', 1)}，记录于 {record.get('recorded_at', '')}，来源窗口 {record.get('origin_window_id', '')}",
                      ""]
        if len(lines) == 2:
            lines.append("_该库暂无长期口径。_")
        relative = summary_path(database)
        with self.workspace.lock("summary"):
            for pending in self.workspace.rows("outbox"):
                if pending["path"] == relative and not pending["done"]:
                    self.workspace.delete("outbox", pending["id"])
            write_id = self.workspace.queue_file(None, relative, "\n".join(lines))
            self.workspace.flush(write_ids=[write_id])
        return relative

    @classmethod
    def daily_event(cls, event):
        # Asking a question is not a completed clarification.
        return cls.logs(event) and event["type"] != "clarification.requested"

    def record_event(self, event, model_factory=None):
        """Summarize at the business event; memory writes append only an audit reference."""
        run_id = event["run_id"]
        if not self.enabled or not self.daily_event(event) or self.workspace.find("forgotten_run", run_id):
            return None
        with self.workspace.lock("daily"):
            key = f"{run_id}_{event['sequence']}"
            row = self.workspace.find("daily_append", key)
            if row and row.get("appended"):
                return row["path"]
            # Resolved before the branch: recovery reaches the summary step with the row already
            # built, and the language must be available on both paths.
            run = self.workspace.get("run", run_id)
            session = self.workspace.get("session", run["session_id"])
            language = self.language(session)
            text = self.text(language)
            if row is None:
                clock = datetime.fromisoformat(event["time"]).astimezone(self.timezone)
                row = {"id":key, "run_id":run_id, "window_id":session["window_id"],
                       "day":clock.date().isoformat(), "time":event["time"],
                       "path":daily_path(session["scope"]["source_id"], self.window_label(session["window_id"]), clock.date().isoformat()),
                       "appended":False}
                payload = event["payload"]
                if event["type"] == "memory.updated":
                    row["summary"] = "\n".join(
                        text["updated"].format(collection=item["collection"], logical=item["logical_id"],
                                               record=item["record_id"], op=item["op"])
                        for item in payload["items"])
                else:
                    turn = self.workspace.get("turn", run["turn_id"]) if run.get("turn_id") else {}
                    context = session.get("context") or {}
                    if event["type"] == "work_record.committed":
                        revision = payload["revision"]
                        payload = {"reference":revision["reference_id"], "sql":revision["content"],
                                   "change":revision.get("change_metadata", {}),
                                   "verification_status":payload["verification_status"]}
                    elif event["type"].startswith("plan."):
                        revision = SessionRepository(self.workspace, session["id"]).revision(
                            "plan", int(payload["plan_ref"].removeprefix("plan_v")))
                        payload = {**payload, "plan":revision["graph"]}
                    row["input"] = {"user_input":turn.get("user_input", ""), "goal":context.get("goal", ""),
                                    "confirmed":context.get("confirmed", []),
                                    "activity":[{"time":event["time"], "type":event["type"], "data":payload}]}
                self.workspace.put("daily_append",key,row)
            if "summary" not in row:
                guide = DAILY_DISTILL + f"\nWrite every field in {i18n.language_name(language)}."
                output = model_factory().json(guide,row["input"],f"daily.distill {row['id']}")
                entry = output["daily_entry"]
                if not isinstance(entry, dict) or any(not isinstance(value, str) for value in entry.values()):
                    raise ContractError("Daily entry fields must be text")
                row["daily_entry"] = entry
                fields = ("user_question", "user_clarification", "confirmed_definitions",
                          "feedback", "final_result", "sql_modifications")
                lines = [f"**{entry['title']}**", ""] if entry.get("title") else []
                lines += [f"- {text['labels'][field]}{text['sep']}{entry[field]}"
                          for field in fields if entry.get(field)]
                row["summary"] = "\n".join(lines)
                if not row["summary"]:
                    raise ContractError("Daily entry must not be empty")
                self.workspace.put("daily_append",row["id"],row)
            self.append_daily(row)
            return row["path"]

    def append_daily(self, entry):
        path = self.workspace.internal_path(entry["path"])
        path.parent.mkdir(parents=True, exist_ok=True)
        # A completion marker permits recovery after fsync but before the receipt update.
        marker = f"<!-- daily_entry={entry['id']} -->"
        existing = path.read_text(encoding="utf-8") if path.exists() else ""
        if marker not in existing:
            clock = datetime.fromisoformat(entry["time"]).astimezone(self.timezone)
            prefix = "\n\n" if existing else f"# {entry['day']}\n\n"
            text = f"{prefix}## {clock:%H:%M}\n\n{entry['summary']}\n\n{marker}\n"
            with path.open("a",encoding="utf-8",newline="") as stream:
                stream.write(text)
                stream.flush()
                os.fsync(stream.fileno())
        entry["appended"] = True
        self.workspace.put("daily_append",entry["id"],entry)
        key = f"{entry['window_id']}:{entry['day']}"
        self.workspace.put("daily_file",key,{"id":key, "window_id":entry["window_id"],
            "day":entry["day"],"path":entry["path"],"version":4})

    def purge_window(self, window_id):
        """Delete every memory record this window added or last edited.

        Regenerate means "this conversation never happened", so a definition it wrote must go:
        leaving it behind lets the wrong premise survive in another medium. Records are removed
        without a `forgotten` tombstone — a tombstone refuses re-adding the same logical_id, which
        is the opposite of starting over. There is no content history to roll back to, so a record
        created elsewhere and edited here disappears rather than reverting; `--keep-memory` is the
        conservative alternative.
        """
        with self.workspace.lock("memory"):
            targets = [record for kind in ("memory", "artifact") for record in self.workspace.rows(kind)
                       if record.get("origin_window_id") == window_id
                       or record.get("last_window_id") == window_id]
            ids = {record["id"] for record in targets}
            for record in targets:
                if record.get("path"):
                    self.workspace.internal_path(record["path"]).unlink(missing_ok=True)
                self.workspace.delete(record["collection"], record["id"])
                self.workspace.delete("reference", record["id"])
            for support in self.workspace.rows("memory_support"):
                if support["target_id"] in ids:
                    self.workspace.internal_path(support["path"]).unlink(missing_ok=True)
                    self.workspace.delete("memory_support", support["id"])
                    self.workspace.delete("reference", support["id"])
            for item in self.workspace.rows("outbox"):
                if item.get("record_id") in ids:
                    self.workspace.delete("outbox", item["id"])
        for database in {record.get("scope", {}).get("source_id") for record in targets}:
            if database in self.config.databases:
                self.summary(database)
        return {"status": "completed", "purged": sorted(ids)}

    def supports_for(self, records, known_at=None, scope=None):
        scope = scope or self.scope()
        ids = {r["id"] for r in records}
        return [r for r in self.workspace.rows("memory_support")
                if self.visible(r, scope) and r["target_id"] in ids
                and (not known_at or instant(r["recorded_at"]) <= instant(known_at))]

    def show(self, reference=None, *, query=None, kind=None, history=False, revision=None, as_of=None, known_at=None,
             date_from=None, date_to=None, include_supports=False, database=None):
        if include_supports and not reference:
            raise ContractError("Support lookup requires a memory reference")
        scope = self.scope(database)
        records = self.records(scope)
        if kind in ("daily", "turn"):
            records = [t for t in self.workspace.rows("turn") if self.visible(t, scope) and not t.get("forgotten") ]
        result = None
        if reference:
            matched = [r for r in records if r["id"] == reference or r.get("logical_id") == reference]
            if not matched:
                row = self.workspace.find("turn", reference)
                matched = [row] if row and self.visible(row, scope) and not row.get("forgotten") else []
            if not matched:
                supports = [r for r in self.workspace.rows("memory_support") if r["id"] == reference and self.visible(r, scope)]
                if not supports:
                    raise ContractError("Memory reference not found")
                result = supports
            else:
                logical = matched[0].get("logical_id")
                records = [r for r in records if r.get("logical_id") == logical] if logical else matched
                if history or revision is not None:
                    result = sorted([r for r in records if revision is None or str(r["revision"]) == str(revision)], key=lambda r: r["revision"])
                elif not (as_of or known_at or date_from):
                    result = max(matched, key=lambda r: r.get("revision", 0))
        if result is None:
            if as_of or known_at or date_from:
                topics = {r["logical_id"] for r in records if "logical_id" in r}
                records = self.snapshot(as_of=as_of, known_at=known_at, date_from=date_from, date_to=date_to,
                                        topics=topics, scope=scope if database is not None else None)
            result = [r for r in records if (not kind or kind == "artifact" and r.get("collection") == "artifact"
                        or r.get("type") == kind or kind in ("daily", "turn") and "submission_key" in r)
                    and (not query or query.casefold() in dumps(r).casefold())]
        if not include_supports:
            return result
        rows = result if isinstance(result, list) else [result]
        return {"records": rows, "supports": self.supports_for(rows, known_at, scope)}

    def reindex(self):
        with self.workspace.lock("memory"):
            forgotten = {r["id"] for r in self.workspace.rows("forgotten")}
            references = {r["path"]: r["collection"] for r in self.workspace.rows("reference")
                          if r.get("collection") in ("memory", "artifact", "memory_support") and r.get("path")}
            # Records live under memory/<database>/<window>/<day>/; memory.md holds no frontmatter
            # and is rebuilt from the record index, so it is never read back.
            for path in self.workspace.internal_path("memory").rglob("*.md"):
                if path.name == "memory.md":
                    continue
                references.setdefault(path.relative_to(self.workspace.root).as_posix(), None)
            records = []
            for path, collection in references.items():
                text = self.workspace.internal_path(path).read_text(encoding="utf-8")
                if not text.startswith("---\n"):
                    continue
                record = yaml.safe_load(text.split("---\n", 2)[1])
                if not isinstance(record, dict) or "id" not in record:
                    continue
                if record.get("version") not in (1, 2):
                    raise ContractError("Unsupported memory format")
                if record["id"] in forgotten or record.get("logical_id") in forgotten:
                    continue
                records.append(({**record, "collection": record.get("collection", collection), "path": path},
                                record.get("collection", collection)))
            with self.workspace.transaction() as db:
                db.execute("DELETE FROM records WHERE kind IN ('memory','artifact','memory_support')")
                for record, collection in records:
                    self.workspace.put(collection, record["id"], record, db)
        for database in self.config.databases:
            self.summary(database)
        return {"status": "completed", "indexed": len(records)}

    def forget(self, reference):
        with self.workspace.lock("memory"):
            scope = self.scope()
            records = self.records(scope)
            targets = {r["id"] for r in records if r["id"] == reference or r.get("logical_id") == reference}
            if not targets:
                raise ContractError("Memory reference not found")
            supports = self.workspace.rows("memory_support")
            source_turns = {source for r in records if r["id"] in targets for source in r.get("source_refs", [])}
            source_turns.update(source for r in supports if r["target_id"] in targets for source in r.get("source_refs", []))
            while True:
                derived = {r["id"] for r in records if targets.intersection(r.get("source_refs", []))}
                if derived <= targets:
                    break
                targets.update(derived)
            databases = {r["scope"].get("source_id") for r in records if r["id"] in targets}
            self.workspace.put("forgotten", reference, {"id": reference, "time": now()})
            for r in records:
                if r["id"] not in targets:
                    continue
                self.workspace.put("forgotten", r["id"], {"id": r["id"], "time": now()})
                self.workspace.internal_path(r["path"]).unlink(missing_ok=True)
                self.workspace.delete(r["collection"], r["id"])
                self.workspace.delete("reference", r["id"])
            for support in self.workspace.rows("memory_support"):
                if support["target_id"] in targets or targets.intersection(support["source_refs"]):
                    self.workspace.internal_path(support["path"]).unlink(missing_ok=True)
                    self.workspace.delete("memory_support", support["id"])
                    self.workspace.delete("reference", support["id"])
            runs = {r["run_id"] for r in records if r["id"] in targets and r.get("run_id")}
            sessions = {r["session_id"] for r in self.workspace.rows("run") if r["id"] in runs}
            windows = {s["id"]: s["window_id"] for s in self.workspace.rows("session")}
            window_source = {s["window_id"]: s["scope"]["source_id"] for s in self.workspace.rows("session")}
            window_names = {w["id"]: w["name"] for w in self.workspace.rows("window")}
            run_sessions = {r["id"]: r["session_id"] for r in self.workspace.rows("run")}
            days = {(windows[run_sessions[e["run_id"]]], datetime.fromisoformat(e["time"]).astimezone(self.timezone).date().isoformat())
                    for e in self.workspace.rows("event") if e["run_id"] in runs}
            for turn in self.workspace.rows("turn"):
                if (turn["id"] in source_turns or targets.intersection(turn.get("published_refs", []))
                        or turn.get("prepare_output") and targets.intersection(
                            r.get("id") for rows in turn["prepare_output"].values() for r in rows)):
                    sessions.add(turn["session_id"])
                    runs.update(turn["run_ids"])
                    if turn.get("day"):
                        days.add((turn["window_id"], turn["day"]))
                    self.workspace.put("turn", turn["id"], {"id": turn["id"], "window_id": turn["window_id"],
                        "started_at": turn["started_at"], "session_id": turn["session_id"], "scope": turn["scope"],
                        "task_id": turn["task_id"], "forgotten": True})
                    for summary in self.workspace.rows("turn_summary"):
                        if summary["turn_id"] == turn["id"]:
                            self.workspace.delete("turn_summary", summary["id"])
            affected = {daily_path(window_source[window], window_names.get(window, window), day)
                        for window, day in days if window in window_source}
            for item in self.workspace.rows("outbox"):
                if item.get("record_id") in targets or item.get("run_id") in runs or item["path"] in affected:
                    self.workspace.delete("outbox", item["id"])
            for batch in self.workspace.rows("memory_batch"):
                if batch["run_id"] in runs or any(i["record_id"] in targets for i in batch["items"]):
                    self.workspace.delete("memory_batch", batch["id"])
            for run_id in runs:
                self.workspace.put("forgotten_run", run_id, {"run_id": run_id})
            for session_id in sessions:
                session = self.workspace.get("session", session_id)
                session.update(conversation=[], memory_refs=[], context=None, pending=None)
                self.workspace.put("session", session_id, session)
            for operation in self.workspace.rows("operation"):
                if operation["session_id"] in sessions:
                    operation["history"] = []
                    self.workspace.put("operation", operation["id"], operation)
        for database in sorted(name for name in databases if name in self.config.databases):
            self.summary(database)
        return {"status": "partial", "forgotten": sorted(targets),
                "outside_managed_memory": ["append-only daily summaries", "original runtime audit and historical SQL", "external copies and backups"]}
