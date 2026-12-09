"""Task-end summaries, durable business definitions and project-scoped user preferences."""
from datetime import datetime
from .memory_ledger import MemoryLedger, compact
from .memory_content import summarize_turn_system
from . import model_schemas as schemas
from .memory_changes import project, scope_regions, replay, checked_date, digest, reference
from zoneinfo import ZoneInfo
import os
import json
import logging
import threading
import time
from filelock import Timeout as LockTimeout
import yaml
from .store import now, identity, dumps, SessionRepository
from .errors import ContractError
from .memory_content import RECENT_TURNS
from .i18n import i18n

from .memory_time import interval, instant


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
    _workers = {}
    _worker_lock = threading.Lock()

    def __init__(self, workspace, config):
        self.workspace, self.config = workspace, config
        self.enabled = config.memory["enabled"]
        self.timezone = ZoneInfo(config.memory["timezone"])
        self.ledger = MemoryLedger(workspace, self.timezone)

    def language(self, session=None):
        """Session language first (the page selection), then the runtime config; English default."""
        raw = (session or {}).get("language") or (self.config.data.get("runtime") or {}).get("language") or "english"
        return i18n.normalize_lang(raw)

    def session_language(self, turn):
        """The language the task-end files are read in: the job's value, unless the page switched.

        The job copies the language when the task ends, but the page can switch while the worker
        is still queued; the file is read later, so the session's current choice wins.
        """
        session = self.workspace.find("session", turn.get("session_id") or "") or {}
        return self.language({"language": session["language"]}) if session.get("language") else None

    @staticmethod
    def text(lang):
        keys = ("sep", "clarify", "clarify_answered", "clarify_pending", "plan",
                "plan_pending", "pending_review", "sql", "definitions", "updated")
        return {key: i18n.t("memory_event_" + key, lang) for key in keys}

    def scope(self, database=None):
        """Scope for one database; without one it stays project-wide (every database).

        A single-database config is unambiguous, so it keeps the source_id: resolve() needs the
        complete scope to match a record, and only the multi-database listing is scope-less.
        """
        memory = self.config.memory
        scope = {"project_id": memory["project_id"], "actor_id": memory["actor_id"]}
        if database is None and len(self.config.databases) == 1:
            database = next(iter(self.config.databases))
        if database is not None:
            scope["source_id"] = self.config.database(database)["source_id"]
        return scope

    @staticmethod
    def visible(row, scope):
        return all(scope.get(k) == v for k, v in row.get("scope", {}).items() if k in scope)

    def legacy(self, scope):
        return [{**r, "legacy_unreviewed": True} for kind in ("memory", "artifact")
                for r in self.workspace.rows(kind) if self.visible(r, scope)]

    def records(self, scope, known_at=None, as_of=None):
        if "source_id" not in scope:
            return [row for name in self.config.databases for row in self.records(self.scope(name), known_at, as_of)]
        state = self.ledger.state(scope)
        legacy = [r for r in self.legacy(scope) if r["logical_id"] not in state["forgotten"]]
        legacy = replay(legacy, state["batches"], known_at)
        revisions = self.ledger.entries(scope, history=True)
        latest = {}
        day = as_of or datetime.now(self.timezone).date().isoformat()
        for row in sorted(revisions, key=lambda r: r["revision"]):
            if row["type"] != "definition" or known_at and instant(row["recorded_at"]) > instant(known_at):
                continue
            if row["deleted"] or interval(row)[0] <= day < interval(row)[1]:
                latest[row["id"]] = row
        topics = {r["logical_id"] for r in latest.values() if not r.get("applies_to")}
        return [r for r in legacy if r["logical_id"] not in topics] + [r for r in latest.values() if not r["deleted"]]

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
        previous = self.workspace.find("turn", operation.get("turn_id", ""))
        if previous and previous.get("status") in ("pending", "running", "interrupted"):
            turn = previous
            turn["run_ids"] = list(dict.fromkeys([*turn["run_ids"], run["id"]]))
            turn.update(run_id=run["id"], status="running", updated_at=run["started_at"])
        else:
            session = self.workspace.get("session", run["session_id"])
            turn = {"id": identity("turn"), "session_id": session["id"],
                    "window_id": session["window_id"], "scope": session["scope"],
                    "task_id": run["operation_id"], "run_id": run["id"], "run_ids": [run["id"]],
                    "submission_key": ("resume:" + request["submission_id"] if "submission_id" in request
                                       else "run:" + request["request_id"]),
                    "started_at": run["started_at"], "status": "running",
                    "user_input": request.get("instruction", (previous or {}).get("user_input", "")),
                    "previous_turn_id": (previous or {}).get("id"), "messages": []}
        message = request.get("instruction")
        if request.get("answers"):
            message = dumps({"answers": request["answers"]})
        if request.get("action") in ("approve_plan", "cancel_pending"):
            message = dumps({"action": request["action"], "plan_version": request.get("plan_version")})
        if message:
            turn.setdefault("messages", []).append({"id": f"{turn['id']}:{run['id']}",
                                                    "text": message, "run_id": run["id"], "time": run["started_at"]})
        operation["turn_id"] = turn["id"]
        run["turn_id"] = turn["id"]
        with self.workspace.transaction() as db:
            self.workspace.put("operation", operation["id"], operation, db)
            self.workspace.put("turn", turn["id"], turn, db)
            self.workspace.put("run", run["id"], run, db)
        return turn

    def snapshot(self, *, as_of=None, known_at=None, scope=None, date_from=None, date_to=None, topics=None):
        if not self.enabled:
            return []
        if bool(date_from) != bool(date_to) or as_of and date_from:
            raise ContractError("Choose a date or a complete business interval")
        if date_from and checked_date(date_from) >= checked_date(date_to):
            raise ContractError("Empty business interval")
        day = checked_date(as_of) if as_of else None if date_from else datetime.now(self.timezone).date().isoformat()
        if date_from:
            revisions = self.ledger.entries(scope or self.scope(), history=True) + self.records(scope or self.scope(), known_at)
            points = sorted({date_from, date_to} | {value for row in revisions
                            for value in (row.get("valid_from"), row.get("valid_to"))
                            if value and date_from < value < date_to})
            return [{**row, "effective_from": first, "effective_to": last}
                    for first, last in zip(points, points[1:])
                    for row in self.snapshot(as_of=first, known_at=known_at, scope=scope, topics=topics)]
        records = self.records(scope or self.scope(), known_at, as_of=day)
        legacy = [r for r in records if r.get("version") != 3]
        rows = scope_regions(project([r for r in legacy if topics is None or r["logical_id"] in topics],
                                     start=date_from, end=date_to, day=day), scope)
        rows = [r for r in rows if not day or interval(r)[0] <= day < interval(r)[1]]
        rows.extend(r for r in records if r.get("version") == 3
                    and (topics is None or r["logical_id"] in topics)
                    and (r.get("validity_unknown") or not day or interval(r)[0] <= day < interval(r)[1]))
        return rows

    def index(self, scope):
        return [compact(r) for r in project(self.records(scope))]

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
        text = text or MemoryCoordinator.text("english")
        if kind.startswith("clarification."):
            state = text["clarify_answered"] if kind.endswith("resolved") else text["clarify_pending"]
            line = text["clarify"].format(id=p["checkpoint_id"], state=state)
        elif kind.startswith("plan."):
            status = p.get("status") or "pending_review"
            # Events written before the status became canonical still carry the Chinese label.
            status = text.get(status, text["plan_pending"] if status == i18n.t("memory_event_plan_pending", "chinese") else status)
            line = text["plan"].format(ref=p["plan_ref"], status=status)
        elif kind == "work_record.committed":
            line = text["sql"].format(ref=p["revision"]["reference_id"])
        else:
            refs = [r["record_id"] for r in p["items"][:2]]
            line = text["definitions"].format(batch=p["batch_ref"], refs=", ".join(refs), count=len(p["items"]))
        if len(line) > 100:
            line = f"{kind}{text['sep']}{event['run_id']}:{event['sequence']}"
        return line

    def turn_index(self, window, exclude=None, scope=None, before=None):
        scope = scope or self.scope()
        turns = [t for t in self.workspace.rows("turn") if t["window_id"] == window and self.visible(t, scope)
                 and not t.get("forgotten") and t["id"] != exclude
                 and (before is None or t["started_at"] < before)]
        events = self.workspace.rows("event")
        text = self.text(self.language())
        result = []
        for turn in sorted(turns, key=lambda t: t["started_at"])[-RECENT_TURNS:]:
            row = {"turn_ref": turn["id"], "submission_ref": turn["submission_key"],
                   "user_input": turn.get("user_input", ""), "messages": turn.get("messages", [])}
            # Keep the selected labels alongside option IDs, even before daily is archived.
            clarifications = [e["payload"] for e in events if e["run_id"] in turn["run_ids"]
                              and e["type"] == "clarification.resolved"]
            if clarifications:
                row["clarifications"] = clarifications
            summary = self.workspace.find("task_summary", turn["id"])
            if summary:
                row.update(summary_ref=summary["id"], summary=summary["summary"])
                result.append(row)
                continue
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

    def prepare(self, turn_id, instruction=None, model=None):
        # Off means off: stored memory is not read into the prompt either. Without this guard
        # "disabled" still leaked every saved definition into the next task.
        if not self.enabled:
            turn = self.workspace.find("turn", turn_id) or {}
            return {"definitions": [], "legacy_index": [], "query_constraints": [], "preferences": [],
                    "recent_unarchived": [], "current_task_messages": turn.get("messages", [])}
        turn = self.workspace.get("turn", turn_id)
        scope = turn["scope"]
        pending = []
        for other in self.workspace.rows("turn"):
            other_scope = other.get("scope", {})
            if other.get("forgotten") or any(other_scope.get(k) != scope[k] for k in ("project_id", "actor_id", "source_id")):
                continue
            job = self.workspace.find("memory_job", other["id"])
            if other["id"] != turn_id and other.get("status") in ("completed", "partial", "failed", "cancelled") \
                    and (not job or job["status"] != "done"):
                pending.append({"turn_ref": other["id"], "scope": other_scope,
                                "messages": other.get("messages", []), "status": other["status"],
                                "ended_at": other.get("ended_at"),
                                "events": self.task_events(other)})
        # Read pending sources first. If a worker commits during this read, either these sources
        # or the subsequently read committed records cover its task.
        snapshot = self.snapshot(scope=scope)
        definitions = [compact(row) for row in snapshot if row.get("version") == 3]
        legacy_index = [{"id": row["id"], "topic": row["logical_id"], "legacy_unreviewed": True}
                        for row in snapshot if row.get("version") != 3]
        preferences = self.ledger.entries(scope)
        preferences = [row for row in preferences if row["type"] == "preference" and not row["deleted"]]
        return {"definitions": definitions, "legacy_index": legacy_index, "query_constraints": [], "preferences": preferences,
                "recent_unarchived": pending, "current_task_messages": turn.get("messages", [])}

    def daily_records(self, scope):
        rows = [row for row in self.workspace.rows("task_summary") if self.visible(row, scope)]
        present = {row["id"] for row in rows}
        for row in self.workspace.rows("daily_append"):
            if row["id"] in present or "summary" not in row:
                continue
            run = self.workspace.find("run", row.get("run_id", ""))
            session = self.workspace.find("session", (run or {}).get("session_id", ""))
            if session and self.visible(session, scope):
                rows.append({**row, "scope": session["scope"]})
        return rows

    def search(self, scope, query="", kind=None):
        if not isinstance(query, str) or kind not in (None, "definition", "preference", "daily"):
            raise ContractError("Use a text query and kind definition, preference or daily")
        rows = []
        if kind in (None, "definition"):
            rows.extend(self.records(scope))
        if kind in (None, "preference"):
            rows.extend(r for r in self.ledger.entries(scope) if r["type"] == "preference" and not r["deleted"])
        if kind in (None, "daily"):
            rows.extend(self.daily_records(scope))
        words = query.casefold().split()
        return sorted((r for r in rows if not words or any(w in dumps(r).casefold() for w in words)),
                      key=lambda r: sum(w in dumps(r).casefold() for w in words), reverse=True)[:20]

    def read(self, scope, reference):
        if not isinstance(reference, str):
            raise ContractError("Use a supplied memory reference string")
        current = [r for r in self.ledger.entries(scope) if r["id"] == reference]
        rows = current or (self.records(scope) + self.daily_records(scope))
        matched = [r for r in rows if r["id"] == reference and self.visible(r, scope) and not r.get("deleted")]
        if not matched:
            raise ContractError("Unknown memory reference; search for available records", reference=reference)
        return matched

    def task_events(self, turn):
        runs = set(turn["run_ids"])
        result = []
        responses = {}
        for event in self.workspace.rows("event"):
            if event["run_id"] not in runs:
                continue
            payload = event["payload"]
            if event["type"] == "message.delta":
                key = payload["message_id"]
                responses[key] = responses.get(key, "") + payload.get("text", "")
            if event["type"] == "message.end" and not payload.get("temporary"):
                result.append({"type": "assistant_response", "text": responses.get(payload["message_id"], "")})
            if not (self.logs(event) or event["type"] in ("run.finished", "run.failed")):
                continue
            payload = event["payload"]
            if event["type"] == "work_record.committed":
                revision = payload["revision"]
                payload = {"reference": revision["reference_id"],
                           "verification_status": payload.get("verification_status", "unverified"),
                           "change": revision.get("change_metadata", {})}
            result.append({"id": f"{event['run_id']}:{event['sequence']}",
                           "type": event["type"], "time": event["time"], "data": payload})
        return result

    def enqueue_summary(self, turn_id, *, recent_context=None, memory_context=None):
        if not self.enabled:
            return None
        with self.workspace.transaction() as db:
            turn = self.workspace.get("turn", turn_id, db)
            if turn.get("forgotten") or turn.get("status") not in ("completed", "partial", "failed", "cancelled"):
                return None
            job = self.workspace.find("memory_job", turn_id, db)
            if job is None:
                session = self.workspace.get("session", turn["session_id"], db)
                job = {"id": turn_id, "status": "pending", "turn": turn,
                       "recent_context": (recent_context if recent_context is not None else
                                          self.turn_index(turn["window_id"], exclude=turn_id,
                                                          scope=turn["scope"], before=turn["started_at"])),
                       "memory_context": memory_context or {},
                       "events": self.task_events(turn), "semantic": session["semantic"],
                       "language": self.language(session), "created_at": now(), "attempts": 0}
                self.workspace.put("memory_job", turn_id, job, db)
        return job

    def start_worker(self, model_factory):
        if not self.enabled:
            return
        key = str(self.workspace.root)
        with self._worker_lock:
            previous = self._workers.get(key)
            if previous and previous.is_alive():
                return
            worker = threading.Thread(target=self._run_worker, args=(model_factory,),
                                      name="sql-memory-summary", daemon=True)
            self._workers[key] = worker
            worker.start()

    def _run_worker(self, model_factory):
        acquired = False
        try:
            acquired = self.process_pending_summaries(model_factory)
        finally:
            with self._worker_lock:
                if self._workers.get(str(self.workspace.root)) is threading.current_thread():
                    self._workers.pop(str(self.workspace.root), None)
            # An enqueue during inference may have arrived after the worker's task snapshot.
            if acquired and any(job["status"] == "pending" and not job.get("last_error")
                   for job in self.workspace.rows("memory_job")):
                self.start_worker(model_factory)

    def status(self, window_id):
        """The latest archiving job of this window, not of its latest task.

        A task whose summary is still queued is not an archiving in progress; reporting that as
        "pending" made the page show a memory state for every unfinished turn. Once a job has
        completed it keeps saying so until the next turn ends and a new job is dispatched.
        """
        turns = {r["id"]: r for r in self.workspace.rows("turn")
                 if r.get("window_id") == window_id and not r.get("forgotten")}
        jobs = [job for job in self.workspace.rows("memory_job") if job.get("id") in turns]
        latest = max(jobs, key=lambda job: job.get("created_at") or "", default={})
        return {"enabled": self.enabled,
                "status": "deferred" if latest.get("last_error") else latest.get("status", "idle")}

    @classmethod
    def drain_workers(cls, timeout=60):
        deadline = time.monotonic() + timeout
        with cls._worker_lock:
            workers = list(cls._workers.values())
        for worker in workers:
            worker.join(max(0, deadline - time.monotonic()))

    def process_pending_summaries(self, model_factory):
        if not self.enabled:
            return
        try:
            # The process lock is released by the OS on exit. A running receipt can then resume.
            with self.workspace.lock("memory-worker"):
                try:
                    self.publish_summaries()
                except OSError as failure:
                    logging.getLogger(__name__).warning("Memory files awaiting publication: %s", failure)
                while True:
                    job = next((r for r in self.workspace.rows("memory_job")
                                if r["status"] != "done" and r.get("retry_after", 0) <= time.time()), None)
                    if job is None:
                        break
                    try:
                        error = job.get("last_error")
                        output = job.get("last_output")
                        job.update(status="running", attempts=job["attempts"] + 1)
                        job.pop("last_error", None)
                        self.workspace.put("memory_job", job["id"], job)
                        # The page shows memory only while it is being archived: the job starting
                        # is that moment, so it is announced instead of waited for by polling.
                        self.workspace.event(job["turn"]["run_id"], "memory.updated",
                            {"job_ref": job["id"], "status": "running", "turn_id": job["turn"]["id"]})
                        model = model_factory()
                        for attempt in range(2):
                            turn = job["turn"]
                            records = self.ledger.entries(turn["scope"])
                            sources = self.summary_sources(job, records)
                            payload = {"messages": turn.get("messages", []), "events": job["events"],
                                       "source_messages": sources,
                                       "recent_context": job.get("recent_context", []),
                                       "memory_context": job.get("memory_context", {}),
                                       "outcome": turn["status"], "task_goal": turn.get("user_input"),
                                       "previous_task": turn.get("previous_turn_id"), "task_ended_at": turn["ended_at"], "semantic": job["semantic"],
                                       "existing_records": records,
                                       "language": job["language"]}
                            if error:
                                payload.update(previous_output=output, correction=error)
                            # Every saved string follows the session's language switch; the job keeps
                            # the normalized value, so the model reads the name, not "chinese".
                            output = model.json(summarize_turn_system(job["language"] or self.language(turn)), payload,
                                                "memory.summarize_task", schema=schemas.SUMMARIZE_TURN)
                            try:
                                self.apply_summary(job, output, sources=sources)
                                break
                            except ContractError as failure:
                                error = dumps({"error": str(failure), **failure.details})
                                if attempt == 1:
                                    raise
                        self.publish_summaries()
                    except Exception as failure:
                        latest = self.workspace.get("memory_job", job["id"])
                        if latest["status"] != "done":
                            latest.update(status="pending", last_error=str(failure), last_output=output, retry_after=time.time() + 30)
                            self.workspace.put("memory_job", job["id"], latest)
                        logging.getLogger(__name__).warning("Memory summary deferred: %s", failure)
            return True
        except Exception as failure:
            logging.getLogger(__name__).debug("Memory worker deferred: %s", failure)
            return False

    @staticmethod
    def summary_sources(job, records=()):
        """Use the same original user messages shown to the summary model."""
        context = job.get("memory_context", {})
        tasks = [*job.get("recent_context", []), *context.get("recent_unarchived", []), job["turn"]]
        messages = {m["id"]: m for task in tasks for m in task.get("messages", [])}
        # Existing records expose their original sources to the model as well.
        for row in [*records, *context.get("preferences", []), *context.get("retrieved", [])]:
            for message in row.get("sources", []):
                messages.setdefault(message["id"], message)
        return list(messages.values())

    def apply_summary(self, job, output, *, sources=None):
        if not isinstance(output, dict) or not isinstance(output.get("daily_entry"), str) or not output["daily_entry"].strip():
            raise ContractError("Return a nonempty daily_entry string")
        turn = job["turn"]
        with self.workspace.transaction() as db:
            current = self.workspace.get("memory_job", job["id"], db)
            saved_turn = self.workspace.get("turn", turn["id"], db)
            if current["status"] == "done" or saved_turn.get("forgotten"):
                return
            # Locking is limited to validation and commit; inference runs outside this transaction.
            if sources is None:
                sources = self.summary_sources(job, self.ledger.entries(turn["scope"]))
            updates = self.ledger.apply(output, turn, sources, db)
            clock = datetime.fromisoformat(turn["ended_at"]).astimezone(self.timezone)
            summary = {"id": turn["id"], "turn_id": turn["id"], "scope": turn["scope"],
                       "window_id": turn["window_id"], "run_id": turn["run_id"],
                       "day": clock.date().isoformat(), "time": turn["ended_at"],
                       "summary": output["daily_entry"], "source_refs": [m["id"] for m in turn.get("messages", [])],
                       "path": daily_path(turn["scope"]["source_id"], self.window_label(turn["window_id"]), clock.date().isoformat()),
                       "appended": False}
            self.workspace.put("task_summary", turn["id"], summary, db)
            current.update(status="done", output=output, completed_at=now(),
                           written=[row["id"] for row in updates])
            # Same channel as the start, so the line can go from "archiving" to "saved" without
            # the page having to poll for a job it can no longer see the dispatch of.
            self.workspace.event(job["turn"]["run_id"], "memory.updated",
                {"job_ref": job["id"], "status": "done", "turn_id": job["turn"]["id"]}, db=db)
            current.pop("last_error", None)
            current.pop("last_output", None)
            current.pop("retry_after", None)
            self.workspace.put("memory_job", job["id"], current, db)

    def publish_summaries(self):
        # The files of this batch follow the task's language, not whatever the session happens to
        # be set to now; a later page-level rebuild picks up the current choice.
        lang = None
        for summary in self.workspace.rows("task_summary"):
            if not summary.get("appended"):
                turn = self.workspace.find("turn", summary.get("turn_id") or "") or {}
                lang = lang or self.session_language(turn)
                with self.workspace.lock("daily").acquire(timeout=10):
                    self.append_daily(summary, lang)
                    self.workspace.put("task_summary", summary["id"], summary)
        pending = [r["id"] for r in self.workspace.rows("outbox")
                   if not r["done"] and r["path"].startswith("memory/records/")]
        if pending:
            self.workspace.flush(write_ids=pending)
        # The summary's language leads; an older file only fills in when no summary was processed.
        for source in self.config.databases:
            file_lang = lang or self.file_language(source)
            self.summary(source, file_lang)
            self.write_preferences(source, file_lang)

    def file_language(self, source):
        """The language this database's files are already written in, or None when there is none.

        A rebuild that happens without a summary behind it (purge, import, forget) must not flip
        an existing file to the config default just because that is today's `language()`.
        """
        path = self.workspace.internal_path(summary_path(source))
        text = path.read_text(encoding="utf-8") if path.exists() else ""
        for lang in ("chinese", "english"):
            if i18n.t("memory_definitions_title", lang, source=source) in text:
                return lang
        return None

    def preferences_of(self, source):
        return [r for r in self.ledger.entries(self.scope(source))
                if r["type"] == "preference" and not r["deleted"]]

    def write_preferences(self, source, lang=None):
        """Rebuild memory/<database>/preferences.md: one file per database, same as its definitions."""
        if not self.enabled:
            return None
        preferences = self.preferences_of(source)
        path = f"memory/{source}/preferences.md"
        text = i18n.t("memory_preferences_title", lang or self.language(), source=source) + "\n\n"
        text += "\n".join(f"- {r['definition']}" for r in preferences)
        target = self.workspace.internal_path(path)
        if not target.exists() or target.read_text(encoding="utf-8") != text:
            write_id = self.workspace.queue_file(None, path, text)
            self.workspace.flush(write_ids=[write_id])
        return path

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
        run = self.workspace.get("run", run_id)
        summary = self.workspace.find("task_summary", run.get("turn_id", ""))
        return summary["path"] if summary else None

    def recover(self, run_id=None, model_factory=None):
        for batch in self.workspace.rows("memory_batch"):
            if not run_id or batch["run_id"] == run_id:
                self.complete_batch(batch)
        for turn in self.workspace.rows("turn"):
            if not run_id or run_id in turn.get("run_ids", []):
                self.enqueue_summary(turn["id"])
        if model_factory:
            self.process_pending_summaries(model_factory)
        else:
            self.publish_summaries()

    def summary(self, database, lang=None):
        """Rebuild memory/<database>/memory.md: this database's current definitions in one file."""
        if not self.enabled:
            return None
        scope = self.scope(database)
        records = self.snapshot(scope=scope)
        lang = lang or self.language()
        lines = [i18n.t("memory_definitions_title", lang, source=database), ""]
        for record in records:
            collection, logical = record["collection"], record["logical_id"]
            label = i18n.t("memory_constraint_label" if collection == "artifact" else "memory_definition_label", lang)
            valid = record.get("valid_from", "")
            if record.get("valid_to"):
                valid = f"{valid} ~ {record['valid_to']}"
            lines += [f"## {label}｜{logical}",
                      f"{i18n.t('memory_definition_prefix', lang)} {record.get('definition', '')}",
                      i18n.t("memory_valid_line", lang, prefix=i18n.t("memory_valid_prefix", lang),
                             valid=valid or i18n.t("memory_unbounded", lang),
                             basis=record.get("time_basis") or i18n.t("memory_unspecified", lang)),
                      i18n.t("memory_revision_line", lang, prefix=i18n.t("memory_revision_prefix", lang),
                             revision=record.get("revision", 1), recorded_at=record.get("recorded_at", ""),
                             origin=self.origin_label(record, lang)),
                      ""]
        if len(lines) == 2:
            lines.append(i18n.t("memory_empty_definitions", lang))
        relative = summary_path(database)
        with self.workspace.lock("summary"):
            for pending in self.workspace.rows("outbox"):
                if pending["path"] == relative and not pending["done"]:
                    self.workspace.delete("outbox", pending["id"])
            content = "\n".join(lines)
            path = self.workspace.internal_path(relative)
            if path.exists() and path.read_text(encoding="utf-8") == content:
                return relative
            write_id = self.workspace.queue_file(None, relative, content)
            self.workspace.flush(write_ids=[write_id])
        return relative

    @staticmethod
    def origin_label(record, lang="english"):
        if record.get("origin") == "manual":
            return i18n.t("memory_origin_manual", lang)
        window = record.get("origin_window_id")
        return (i18n.t("memory_origin_window", lang, window=window) if window else
                i18n.t("memory_origin_conversation", lang))

    # ── files the person edits ──────────────────────────────────────────────
    PREFERENCE_LIMIT = 300
    KINDS = ("preferences", "memory")

    def file_path(self, source, kind):
        if kind not in self.KINDS:
            raise ContractError(i18n.t("memory_unknown_file", self.language()))
        return f"memory/{source}/preferences.md" if kind == "preferences" else summary_path(source)

    def read_file(self, source, kind):
        """Return the file as the person sees it, plus the version their edit is based on."""
        if source not in self.config.databases:
            raise ContractError(i18n.t("memory_unknown_database", self.language()), reference=source)
        path = self.workspace.internal_path(self.file_path(source, kind))
        text = path.read_text(encoding="utf-8") if path.exists() else ""
        return {"source_id": source, "kind": kind, "text": text,
                "version": digest(text)[:12], "issues": self.check_file(kind, text),
                "format": self.file_format()}

    def save_file(self, source, kind, text, version):
        """A hand-written file is final: persist it, then let the renderer fill the blanks back in."""
        if source not in self.config.databases:
            raise ContractError(i18n.t("memory_unknown_database", self.language()), reference=source)
        current = self.read_file(source, kind)
        if version and version != current["version"]:
            raise ContractError(i18n.t("memory_file_stale", self.language()), code="MEMORY_FILE_STALE")
        issues = self.check_file(kind, text)
        if issues:
            raise ContractError(issues[0]["message"])
        if kind == "preferences":
            self.save_preferences(source, text)
        else:
            self.save_definitions(source, text)
        self.publish_summaries()
        return self.read_file(source, kind)

    def file_format(self):
        """Share both supported file spellings with the editor and persistence parser."""
        languages = ("english", "chinese")
        return {"heading_separator": "｜",
                "empty_definitions": [i18n.t("memory_empty_definitions", lang) for lang in languages],
                "heading_labels": [i18n.t("memory_" + kind + "_label", lang)
                                   for lang in languages for kind in ("definition", "constraint")],
                "field_prefixes": {field: [i18n.t("memory_" + field + "_prefix", lang)
                                          for lang in languages]
                                   for field in ("definition", "valid", "revision")},
                "field_labels": {field: i18n.t("memory_" + field + "_prefix", self.language())[2:].rstrip("：:")
                                 for field in ("definition", "valid", "revision")}}

    def check_file(self, kind, text):
        """Validate localized files using the same spellings exposed to the editor."""
        issues = []
        lang = self.language()
        def issue(position, key, **values):
            issues.append({"line": position, "message": i18n.t("memory_err_" + key, lang, **values)})
        if kind == "preferences":
            seen = {}
            for number, raw in enumerate(text.split("\n"), 1):
                line = raw.strip()
                if not line or line.startswith("#"):
                    continue
                if not line.startswith("- "):
                    issue(number, "prefix")
                    continue
                body = line[2:].strip()
                if not body:
                    issue(number, "empty")
                elif len(body) > self.PREFERENCE_LIMIT:
                    issue(number, "long", limit=self.PREFERENCE_LIMIT)
                elif body in seen:
                    issue(number, "dup", line=seen[body])
                else:
                    seen[body] = number
            return issues
        format = self.file_format()
        section, names, fields = None, {}, set()
        def close():
            if section and "definition" not in fields:
                issue(section[1], "no_def", name=section[0], prefix=i18n.t("memory_definition_prefix", lang))
        for number, raw in enumerate(text.split("\n"), 1):
            line = raw.strip()
            if (not line or (line.startswith("#") and not line.startswith("## "))
                    or line in [i18n.t("memory_empty_definitions", language) for language in ("english", "chinese")]):
                continue
            if line.startswith("## "):
                close()
                parts = [part.strip() for part in line[3:].split(format["heading_separator"])]
                if len(parts) != 2 or not all(parts):
                    issue(number, "heading", label=i18n.t("memory_definition_label", lang))
                    section, fields = None, set()
                    continue
                if parts[0] not in format["heading_labels"]:
                    issue(number, "type", definition=i18n.t("memory_definition_label", lang),
                          constraint=i18n.t("memory_constraint_label", lang))
                if parts[1] in names:
                    issue(number, "name", name=parts[1], line=names[parts[1]])
                names[parts[1]] = number
                section, fields = (parts[1], number), set()
                continue
            if not section:
                issue(number, "outside")
                continue
            field, prefix = next(((field, prefix) for field, prefixes in format["field_prefixes"].items()
                                  for prefix in prefixes if line.startswith(prefix)), (None, None))
            label = format["field_labels"].get(field)
            if field is None:
                issue(number, "field", fields=", ".join(i18n.t("memory_" + field + "_prefix", lang)
                                                       for field in format["field_prefixes"]))
            elif field in fields:
                issue(number, "twice", field=label)
            elif not line[len(prefix):].strip():
                issue(number, "blank", field=label)
            else:
                fields.add(field)
        close()
        return sorted(issues, key=lambda item: item["line"])

    def save_preferences(self, source, text):
        scope = self.scope(source)
        wanted = [line.strip()[2:].strip() for line in text.split("\n")
                  if line.strip().startswith("- ") and line.strip()[2:].strip()]
        existing = {r["definition"]: r for r in self.preferences_of(source)}
        items = [{"reference": row["id"], "topic": body, "content": body}
                 for body, row in existing.items() if body in wanted]
        items += [{"topic": body, "content": body}
                  for body in wanted if body not in existing]
        items += [{"reference": row["id"], "topic": row["logical_id"], "content": None}
                  for body, row in existing.items() if body not in wanted]
        if items:
            self.ledger.write_manual(scope, "preference", items)
        return items

    def save_definitions(self, source, text):
        """Only the definition text is editable; the dates and the revision history stay."""
        scope = self.scope(source)
        current = {row["logical_id"]: row for row in self.snapshot(scope=scope)}
        sections = self.parse_definitions(text)
        items = []
        for section in sections:
            row = current.get(section["topic"])
            items.append({"reference": row["id"] if row else None, "topic": section["topic"],
                          "content": section["definition"],
                          "applies_to": (row or {}).get("applies_to"),
                          "valid_from": (row or {}).get("valid_from"),
                          "valid_to": (row or {}).get("valid_to")})
        items += [{"reference": row["id"], "topic": row["logical_id"], "content": None}
                  for topic, row in current.items() if topic not in {s["topic"] for s in sections}]
        if items:
            self.ledger.write_manual(scope, "definition", items)
            self._pause_auto_update(scope, [item["topic"] for item in items])
        return items

    def parse_definitions(self, text):
        sections, current = [], None
        format = self.file_format()
        for raw in text.split("\n"):
            line = raw.strip()
            if line.startswith("## "):
                name = line[3:].split(format["heading_separator"])[-1].strip()
                current = {"topic": name, "definition": ""}
                sections.append(current)
            elif current is not None:
                prefix = next((prefix for prefix in format["field_prefixes"]["definition"]
                               if line.startswith(prefix)), None)
                if prefix:
                    current["definition"] = line[len(prefix):].strip()
        return sections

    def _pause_auto_update(self, scope, topics):
        """A hand-written entry is final: the background summarizer must not rewrite it."""
        with self.workspace.transaction() as db:
            state = self.ledger.state(scope, db)
            for topic in topics:
                if topic and topic not in state["forgotten"]:
                    state["forgotten"].append(topic)
            self.ledger.save(state, db)
        self.ledger.publish(scope)

    @classmethod
    def daily_event(cls, event):
        # Asking a question is not a completed clarification.
        return cls.logs(event) and event["type"] != "clarification.requested"

    def record_event(self, event, model_factory=None):
        """Compatibility entry point: event delivery never initiates a model summary."""
        return None

    def append_daily(self, entry, lang=None):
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
        purged = []
        changed_databases = set()
        with self.workspace.lock("memory").acquire(timeout=10):
            for manifest in self.workspace.rows("lt_partition"):
                state = self.ledger.state(manifest["scope"])
                purged.extend(self.ledger.purge(state, window_id))
                changed_databases.add(state["scope"]["source_id"])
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
        for database in changed_databases | {record.get("scope", {}).get("source_id") for record in targets}:
            if database in self.config.databases:
                self.summary(database)
        return {"status": "completed", "purged": sorted(ids.union(purged))}

    def change_history(self, scope, known_at=None):
        """Expose the original statements and patches at the requested knowledge cutoff."""
        if "source_id" not in scope:
            return [r for name in self.config.databases for r in self.change_history(self.scope(name), known_at)]
        state = self.ledger.state(scope)
        history = {r["id"]:dict(r) for r in self.legacy(scope) if r["logical_id"] not in state["forgotten"]
                   and (not known_at or instant(r["recorded_at"]) <= instant(known_at))}
        for batch in state["batches"]:
            if known_at and instant(batch["recorded_at"]) > instant(known_at):
                continue
            for change in batch["changes"]:
                target = history.get(change.get("target"), {})
                row = {**target, **change, "id":reference(batch,change), "recorded_at":batch["recorded_at"],
                       "scope":{**batch["scope"], **change.get("scope",target.get("scope",{}))}}
                row.setdefault("type","definition")
                row.setdefault("collection","artifact" if row["type"] == "constraint" else "memory")
                row["source_refs"] = [change["source"]]
                row["revision"] = 1 + sum(r["logical_id"] == row.get("logical_id") and r["scope"] == row["scope"]
                                          for r in history.values())
                if row.get("logical_id"):
                    history[row["id"]] = row
        return list(history.values())

    def supports_for(self, records, known_at=None, scope=None):
        scope = scope or self.scope()
        ids = {r["id"] for r in records}
        result = [r for r in self.workspace.rows("memory_support")
                if self.visible(r, scope) and r["target_id"] in ids
                and (not known_at or instant(r["recorded_at"]) <= instant(known_at))]

        for record in records:
            result.extend({"source": message["id"], "target": record["id"], "quote": message["text"]}
                          for message in record.get("sources", []))
        for manifest in self.workspace.rows("lt_partition"):
            if not self.visible(manifest,scope):
                continue
            state = self.ledger.state(manifest["scope"])
            for key, raw in state["sources"].items():
                if raw["status"] == "canceled" or known_at and instant(raw["time"]) > instant(known_at):
                    continue
                result.extend({"source":key,**e} for e in raw.get("evidence",[]) if e["target"] in ids)
        return result

    def show(self, reference=None, *, query=None, kind=None, history=False, revision=None, as_of=None, known_at=None,
             date_from=None, date_to=None, include_supports=False, database=None):
        if include_supports and not reference:
            raise ContractError("Support lookup requires a memory reference")
        scope = self.scope(database)
        if not self.enabled:
            return []
        if kind in ("daily", "preference"):
            records = (self.daily_records(scope) if kind == "daily"
                       else self.ledger.entries(scope, history=history or revision is not None))
            records = [r for r in records if self.visible(r, scope)
                       and (kind != "preference" or r["type"] == "preference" and not r["deleted"])]
            return [r for r in records if (not reference or r["id"] == reference)
                    and (revision is None or str(r.get("revision")) == str(revision))
                    and (not known_at or instant(r.get("recorded_at", r.get("time"))) <= instant(known_at))
                    and (not query or query.casefold() in dumps(r).casefold())]
        records = (self.change_history(scope,known_at) + [r for r in self.ledger.entries(scope, history=True)
                    if r["type"] == "definition" and not r["deleted"]
                    and (not known_at or instant(r["recorded_at"]) <= instant(known_at))]
                   if history or revision is not None else self.records(scope,known_at))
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
                    if logical:
                        active = self.snapshot(scope=scope, topics={logical})
                        result = active[0] if len(active) == 1 else active
                    else:
                        result = matched[0]
        if result is None:
            if not (as_of or known_at or date_from or history or revision or kind in ("daily", "turn")):
                records = self.snapshot(scope=scope)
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
        with self.workspace.lock("memory").acquire(timeout=10):
            self.ledger.restore()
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
        for path in self.workspace.internal_path("memory/records").rglob("*.json"):
            record = json.loads(path.read_text(encoding="utf-8"))
            if record.get("version") == 3:
                existing = self.workspace.find("memory_record", record["id"])
                if not existing or existing["revision"] <= record["revision"]:
                    self.workspace.put("memory_record", record["id"], record)
                self.workspace.put("memory_revision", f"{record['id']}@{record['revision']}", record)
        for database in self.config.databases:
            self.summary(database)
        return {"status": "completed", "indexed": len(records)}

    def forget(self, reference, database=None):
        record = self.workspace.find("memory_record", reference)
        if record and self.visible(record, self.scope(database)):
            with self.workspace.transaction() as db:
                record.update(deleted=True, definition=None, source_refs=[], sources=[], revision=record["revision"] + 1,
                              recorded_at=now())
                self.workspace.put("memory_record", reference, record, db)
                for old in self.ledger.entries(self.scope(database), history=True):
                    if old["id"] == reference:
                        old.update(deleted=True, definition=None, source_refs=[], sources=[])
                        self.workspace.put("memory_revision", f"{reference}@{old['revision']}", old, db)
                        self.workspace.queue_file(None, f"memory/records/{reference}/{old['revision']}.json",
                                                  json.dumps(old, ensure_ascii=False), db=db)
                self.workspace.put("memory_revision", f"{reference}@{record['revision']}", record, db)
                self.workspace.queue_file(None, f"memory/records/{reference}/{record['revision']}.json", json.dumps(record, ensure_ascii=False), db=db)
            self.publish_summaries()
            return {"status": "completed", "forgotten": [reference]}
        with self.workspace.lock("memory").acquire(timeout=10):
            scope = self.scope(database)
            if "source_id" not in scope:
                raise ContractError("Choose a database for forget")
            records = self.change_history(scope)
            targets = {r["id"] for r in records if r["id"] == reference or r.get("logical_id") == reference}
            if not targets:
                raise ContractError("Memory reference not found")
            topics = {r["logical_id"] for r in records if r["id"] in targets}
            state = self.ledger.state(scope)
            erased_sources = set()
            for topic in topics:
                sources, erased = self.ledger.forget(state, topic, targets)
                erased_sources.update(sources)
                targets.update(erased)
            supports = self.workspace.rows("memory_support")
            source_turns = {source for r in records if r["id"] in targets for source in r.get("source_refs", [])}
            source_turns.update(source for r in supports if r["target_id"] in targets for source in r.get("source_refs", []))
            while True:
                derived = {r["id"] for r in records if targets.intersection(r.get("source_refs", []))}
                if derived <= targets:
                    break
                targets.update(derived)
            databases = {r["scope"].get("source_id") for r in records if r["id"] in targets}
            source_turns.update(erased_sources)
            for r in records:
                if r["id"] not in targets:
                    continue
                self.workspace.put("forgotten", r["id"], {"id": r["id"], "time": now()})
                if r.get("path"):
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
                            r.get("id") for name in ("definitions","query_constraints") for r in turn["prepare_output"].get(name, []))):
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
        return {"status": "partial", "database": scope["source_id"], "forgotten": sorted(targets),
                "outside_managed_memory": ["append-only daily summaries", "original runtime audit and historical SQL", "external copies and backups"]}

    def answer(self, window_id, texts, model_factory):
        raise ContractError("Submit a new explicit memory request in the conversation", code="MEMORY_REQUEST_REQUIRED")
