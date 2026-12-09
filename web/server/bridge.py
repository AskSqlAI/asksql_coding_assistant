"""Local bridge: exposes the existing SQL Coder SDK to the browser.

Nothing under src/sql_coder is modified. This process only instantiates
CoderApplication and forwards calls + events, translating the SDK's
{type, payload} event rows into the flat event shape the web UI consumes.
"""

import argparse
import contextlib
import hashlib
import json
import os
import queue
import sys
import tempfile
import threading
import traceback
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs, unquote

WEB_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = WEB_DIR.parent
sys.path.insert(0, str(REPO_ROOT / "src"))

import yaml
import settings_store as settings
from sql_coder.config import RuntimeConfig
from sql_coder.errors import ContractError
from sql_coder.runtime import CoderApplication
from sql_coder.store import SessionRepository

RUN_LOCK = threading.Lock()


#: Written when the bridge starts without a configuration file. Everything the interface edits —
#: model, connections, semantic files, memory — is filled in from the browser, so a fresh clone
#: needs no template and no placeholder to replace.
BOOTSTRAP = """# Created by the web bridge on first start. Edit it here or in the interface; the interface
# rewrites this file when you save a setting, dropping comments.
version: 1
runtime:
  workspace: ./content
llm: {}
databases: {}
memory:
  enabled: false
"""


def ensure_config(path):
    """Create an empty configuration instead of refusing to start.

    The old flow required copying a template and replacing eight placeholders before the bridge
    would run, which made the browser — the place those values are actually entered — unreachable
    until the file was already right.
    """
    path = Path(path)
    if path.exists():
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(BOOTSTRAP, encoding="utf-8")


def load_semantics():
    """source_id -> semantic file. The file names its own database; nothing is guessed.

    Both the repository root (hand-maintained files) and content/semantic (what the settings page
    generates) are scanned. Scanning only the root was why every database looked "no semantic
    file" on the page while the YAML sat in content/semantic.
    """
    mapping = {}
    paths = [*sorted(REPO_ROOT.glob("*.yaml")),
             *sorted((REPO_ROOT / "content" / "semantic").glob("*.yaml"))]
    for path in paths:
        try:
            document = yaml.safe_load(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(document, dict) or "semantic_model" not in document:
            continue
        name = (document.get("semantic_model") or {}).get("name")
        if name:
            mapping[name] = str(path)
    return mapping


class Bridge:
    def __init__(self, config_path):
        self.config_path = Path(config_path).resolve()
        ensure_config(self.config_path)
        self.config = RuntimeConfig.load(self.config_path)
        self.app = CoderApplication(self.config)
        self.semantics = load_semantics()
        self.semantic_lock = threading.Lock()
        # One scan at a time per source: two writers on the same YAML produce a file that is
        # neither scan's output.
        self.scan_locks = {}

    # ── workspaces ────────────────────────────────────────────────────────────
    def databases(self):
        rows = []
        for name in self.config.databases:
            # A soft-deleted connection keeps its data for existing workspaces but must not be
            # offered for new ones.
            if self.config.database(name).get("disabled"):
                continue
            binding = self.config.binding(name)
            rows.append({
                "source_id": name,
                "dialect": binding.get("dialect"),
                "database": binding.get("database"),
                "host": binding.get("host"),
                "label": binding.get("database") or name,
                "has_semantic": name in self.semantics,
            })
        return rows

    # ── settings: model service and connections ───────────────────────────────
    def _rel(self, path):
        try:
            return str(Path(path).relative_to(REPO_ROOT))
        except ValueError:
            return str(path)

    @contextlib.contextmanager
    def _config_lock(self):
        """Hold the run lock while the config is replaced.

        A run reads the config it started with; swapping the application underneath a live run
        would mix two databases in one conversation. Refusing with 409 is honest — the user can
        retry in a moment.
        """
        if not RUN_LOCK.acquire(blocking=False):
            raise settings.SettingsError("A task is running; save after it finishes", code="RUN_IN_PROGRESS", status=409)
        try:
            yield
        finally:
            RUN_LOCK.release()

    def _reload_locked(self):
        self.config = RuntimeConfig.load(self.config_path)
        self.app = CoderApplication(self.config)
        self.semantics = load_semantics()

    def settings_view(self):
        document = settings.read_document(self.config_path)
        return {"llm": settings.llm_view(document), "memory": settings.memory_view(document),
                "config": self._rel(self.config_path)}

    def save_settings(self, payload):
        body = payload or {}
        with self._config_lock():
            document = settings.read_document(self.config_path)
            llm = settings.update_llm(document, body.get("llm") or (body if "memory" not in body else {}))
            memory = settings.memory_view(document)
            if "memory" in body:
                memory = settings.update_memory(document, body["memory"])
            settings.write_document(self.config_path, document)
            self._reload_locked()
        return {"llm": llm, "memory": memory}

    def test_llm(self, payload):
        """Test what the form currently shows, not what the file currently stores.

        The provider decides the address, so a test that copies only model/base_url keeps the
        stored provider and sends the new model to the old vendor — "I picked OpenAI and the error
        came from DeepSeek". Mirror update_llm: the chosen provider owns the URL, and a custom one
        reads the field from the form.
        """
        document = settings.read_document(self.config_path)
        llm = dict(document.get("llm") or {})
        body = (payload or {}).get("llm") or payload or {}
        provider = str(body.get("provider") or "").strip()
        if provider:
            llm["provider"] = provider
            if provider != "generic":
                llm.pop("base_url", None)
        if body.get("base_url"):
            llm["base_url"] = body["base_url"]
        if body.get("model"):
            llm["model"] = body["model"]
        if body.get("api_key"):
            llm["api_key"] = body["api_key"]
        return settings.test_llm(llm, self.config_path.parent)

    def _semantic_summary(self, source_id):
        path = self.semantics.get(source_id)
        if not path:
            return {"exists": False}
        try:
            model = (yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}).get("semantic_model") or {}
        except Exception:
            return {"exists": True, "file": self._rel(path), "tables": 0, "generated_at": ""}
        generated = model.get("generated") or {}
        return {"exists": True, "file": self._rel(path),
                "tables": len(model.get("tables") or {}),
                "generated_at": generated.get("at") or ""}

    def connections(self):
        document = settings.read_document(self.config_path)
        # Disabled rows are hidden on purpose: the page has no status column, and a row that looks
        # identical but can no longer be used would be a trap.
        return [settings.connection_view(entry, self._semantic_summary(name))
                for name, entry in settings.connection_entries(document).items()
                if not entry.get("disabled")]

    def _absolute_path(self, payload):
        """A relative SQLite path typed in the browser is relative to the repository, and the
        config file resolves paths against its own directory — storing it unresolved would point
        at a file that does not exist."""
        payload = dict(payload or {})
        if payload.get("path") and not Path(payload["path"]).is_absolute():
            payload["path"] = str((REPO_ROOT / payload["path"]).resolve())
        return payload

    def save_connection(self, payload, source_id=None):
        payload = self._absolute_path(payload)
        with self._config_lock():
            document = settings.read_document(self.config_path)
            view, _ = settings.upsert_connection(document, payload, source_id)
            settings.write_document(self.config_path, document)
            self._reload_locked()
        return {**view, "semantic": self._semantic_summary(view["source_id"])}

    def delete_connection(self, source_id):
        with self._config_lock():
            document = settings.read_document(self.config_path)
            entry = settings.connection_entries(document).get(source_id)
            if entry is None:
                raise settings.SettingsError("Connection not found", code="CONNECTION_NOT_FOUND", status=404)
            used = self.sessions_using(source_id)
            if used:
                # Historical workspaces point at this source_id; removing it would make them
                # unopenable. Disabling keeps them working and hides it from new ones.
                entry["disabled"] = True
                document.setdefault("databases", {})[source_id] = entry
                settings.write_document(self.config_path, document)
                self._reload_locked()
                return {"deleted": False, "disabled": True, "used_by": used}
            settings.remove_connection(document, source_id)
            settings.write_document(self.config_path, document)
            self._reload_locked()
        return {"deleted": True, "disabled": False, "used_by": 0}

    def sessions_using(self, source_id):
        count = 0
        for session in self.app.workspace.rows("session"):
            scope = session.get("scope") or {}
            if scope.get("source_id") == source_id:
                count += 1
        return count

    def test_connection(self, source_id=None, payload=None):
        document = settings.read_document(self.config_path)
        if source_id:
            entry = settings.connection_entries(document).get(source_id)
            if entry is None:
                raise settings.SettingsError("Connection not found", code="CONNECTION_NOT_FOUND", status=404)
        else:
            payload = self._absolute_path(payload)
            stored = (settings.connection_entries(document).get(payload.get("source_id"))
                      if payload.get("source_id") else None)
            # Editing a connection does not send the stored password back to the browser; a test
            # that leaves it blank must still use it, otherwise every edit-time test fails with a
            # configuration error instead of testing the real credentials.
            entry = settings.normalize_connection(payload, existing=stored or None)
        return settings.test_database(entry, REPO_ROOT)

    # ── semantic files ───────────────────────────────────────────────────────
    def memory_files(self):
        """Every configured database with its two editable files; the editor switches between them."""
        return [{"source_id": name, "dialect": self.config.databases[name].get("dialect"),
                 "preferences": self.memory_read(name, "preferences"),
                 "memory": self.memory_read(name, "memory")}
                for name in self.config.databases]

    def memory_read(self, source_id, kind):
        try:
            return self.app.memory.read_file(source_id, kind)
        except ContractError as error:
            raise settings.SettingsError(str(error), code="MEMORY_FILE_INVALID", status=404)

    def memory_save(self, source_id, kind, payload):
        body = payload or {}
        text, version = body.get("text"), body.get("version")
        if not isinstance(text, str):
            raise settings.SettingsError("Send the file text", code="MEMORY_FILE_INVALID")
        try:
            return self.app.memory.save_file(source_id, kind, text, version)
        except ContractError as error:
            # A version mismatch is the only way two browser tabs can disagree; answer 409 so the
            # editor reloads instead of silently overwriting the other tab's edit.
            code = "MEMORY_FILE_STALE" if error.code == "MEMORY_FILE_STALE" else "MEMORY_FILE_INVALID"
            raise settings.SettingsError(str(error), code=code, status=409 if code == "MEMORY_FILE_STALE" else 400)

    def semantic_files(self):
        """Only files that belong to a configured connection.

        The repository ships a sample semantic file, and earlier runs leave files behind when a
        connection is removed. Neither belongs to a data subject the user can select, and listing
        them made a fresh install open the structure window on someone else's sample schema.
        """
        return [{"source_id": name, **self._semantic_summary(name), "file": self._rel(path),
                 "connected": True}
                for name, path in self.semantics.items() if name in self.config.databases]

    def _semantic_model(self, source_id):
        path = self.semantics.get(source_id)
        if not path:
            raise settings.SettingsError("Semantic file not found", code="SEMANTIC_NOT_FOUND", status=404)
        document = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
        return Path(path), document.get("semantic_model") or {}

    def semantic_raw(self, source_id):
        path, _ = self._semantic_model(source_id)
        return {"source_id": source_id, "file": self._rel(path),
                "content": path.read_text(encoding="utf-8")}

    def semantic_structure(self, source_id):
        """Read the YAML, never the database.

        This page answers "what does the model see", and the file is exactly that. Connecting to
        the database would add three failure modes and could show a schema the model never reads.
        """
        path, model = self._semantic_model(source_id)
        tables = []
        for key, table in (model.get("tables") or {}).items():
            context = table.get("ai_context") or {}
            columns = []
            for field in table.get("fields") or []:
                field_context = field.get("ai_context") or {}
                columns.append({
                    "name": str(field.get("name") or "").split(".")[-1],
                    "type": field.get("type") or "",
                    "description": field_context.get("description") or field.get("comment") or "",
                })
            tables.append({
                "name": str(table.get("name") or key).split(".")[-1],
                "comment": context.get("description") or table.get("comment") or "",
                "columns": columns,
            })
        generated = model.get("generated") or {}
        return {"source_id": source_id, "file": self._rel(path),
                "generated_at": generated.get("at") or "", "tables": tables}

    def semantic_rows(self, source_id, table, limit=10):
        """First rows of one table, for the structure page.

        The table name is resolved against the semantic file first: the SQL text is built by
        quoting an identifier we already trust, never by pasting what the browser sent.
        """
        from sql_coder.database import DatabaseAdapter

        _, model = self._semantic_model(source_id)
        wanted = str(table or "").strip()
        full = None
        for key, entry in (model.get("tables") or {}).items():
            name = str(entry.get("name") or key)
            if name == wanted or name.split(".")[-1] == wanted:
                full = name
                break
        if not full:
            raise settings.SettingsError("Table is not present in the semantic file", code="TABLE_NOT_FOUND", status=404)
        try:
            count = max(1, min(int(limit or 10), 50))
        except (TypeError, ValueError):
            count = 10
        adapter = DatabaseAdapter(self.config, database=source_id)
        quoted = ".".join(adapter.quote_identifier(part) for part in full.split("."))
        result = adapter.query(f"SELECT * FROM {quoted}", row_limit=count)
        return {"table": wanted, "full_name": full, "columns": result["columns"],
                "rows": result["rows"], "returned": result["returned"],
                "truncated": result["truncated"], "elapsed_ms": result["elapsed_ms"]}

    def scan_semantic(self, source_id, body, write):
        from sql_coder.scanner import scan

        lock = self.scan_locks.setdefault(source_id, threading.Lock())
        if not lock.acquire(blocking=False):
            write({"type": "scan.error", "error_code": "SCAN_IN_PROGRESS",
                   "message": "This connection is being scanned; try again shortly"})
            return
        try:
            entry = settings.connection_entries(settings.read_document(self.config_path)).get(source_id)
            if entry is None:
                write({"type": "scan.error", "error_code": "CONNECTION_NOT_FOUND", "message": "Connection not found"})
                return
            body = body or {}
            document = scan(self.config, database=source_id,
                            tables=body.get("tables") or None,
                            sample_rows=body.get("sample_rows"),
                            progress=lambda step, done, total: write(
                                {"type": "scan.step", "step": step, "done": done, "total": total}))
            model = document.setdefault("semantic_model", {})
            names = sorted(model.get("tables") or {})
            stamp = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
            model["generated"] = {
                "at": stamp,
                "tables": len(names),
                "schema_hash": "sha256:" + hashlib.sha256("\n".join(names).encode("utf-8")).hexdigest(),
                "tool": "scan",
            }
            target = REPO_ROOT / "content" / "semantic" / f"{source_id}.yaml"
            target.parent.mkdir(parents=True, exist_ok=True)
            temporary = target.with_suffix(".yaml.tmp")
            temporary.write_text(yaml.safe_dump(document, allow_unicode=True, sort_keys=False),
                                 encoding="utf-8")
            os.replace(temporary, target)
            self.semantics = load_semantics()
            write({"type": "scan.done", "source_id": source_id, "file": self._rel(target),
                   "tables": len(names), "generated_at": stamp,
                   "bytes": target.stat().st_size})
        except settings.SettingsError as error:
            write({"type": "scan.error", "error_code": error.code, "message": str(error)})
        except Exception as error:  # noqa: BLE001 — the scan failure is the payload
            write({"type": "scan.error", "error_code": "SCAN_FAILED", "message": str(error)[:400]})
        finally:
            lock.release()

    def windows(self):
        return sorted(self.app.workspace.rows("window"), key=lambda w: w["created_at"], reverse=True)

    def window(self, window_id):
        for item in self.windows():
            if item["id"] == window_id:
                return item
        raise KeyError(window_id)

    def detail(self, window_id):
        window = self.window(window_id)
        session = self.app.workspace.get("session", window["session_id"])
        versions = session.get("versions") or {}
        sql_version = versions.get("sql", 0)
        repository = SessionRepository(self.app.workspace, session["id"])
        content = repository.revision("sql", sql_version)["content"] if sql_version else ""
        pending = session.get("pending")
        phase = self.phase(session, pending)
        active = next((run for run in self.app.workspace.rows("run")
                       if run["session_id"] == session["id"] and run["status"] == "running"
                       and run.get("operation_kind") == "coder"), None)
        return {
            "id": window["id"],
            "name": window["name"],
            "session_id": session["id"],
            "source_id": session["binding"]["source_id"],
            "dialect": session["binding"]["dialect"],
            "mode": session.get("mode", "ordinary"),
            "coding_profile": session.get("coding_profile", "general"),
            "language": session.get("language"),
            "sql_version": sql_version,
            "sql": {"kind": "sql", "version": sql_version, "content": content},
            "messages": self.messages(session),
            "pending": pending,
            "phase": phase,
            "active_run_id": active["id"] if active else "",
            "last_change": self.last_change(repository, sql_version),
            # Prefills the regenerate dialog with the first question; empty for imported windows.
            "origin": session.get("origin") or {},
            "created_at": window["created_at"],
            "updated_at": self.updated_at(window, session, repository),
            "steps": self.steps(session),
            "memory": self.app.memory.status(window_id),
        }

    def updated_at(self, window, session, repository):
        stamps = [window["created_at"]]
        revisions = repository.revisions("sql")
        if revisions:
            stamps.append(revisions[-1]["created_at"])
        for run in self.app.workspace.rows("run"):
            if run["session_id"] == session["id"] and run.get("ended_at"):
                stamps.append(run["ended_at"])
        return max(stamps)

    def run_ids(self, session_id):
        runs = [run for run in self.app.workspace.rows("run")
                if run["session_id"] == session_id and run.get("operation_kind") == "coder"]
        return [run["id"] for run in sorted(runs, key=lambda r: (r.get("started_at") or "", r["id"]))]

    def event_index(self, session_id):
        """Single pass over the event table: each run's first instruction, message bodies with
        their temporary flag, and the steps recorded per run."""
        instructions, messages, steps = {}, {}, {}
        reasoning = {}
        mine = set(self.run_ids(session_id))
        for event in sorted(self.app.workspace.rows("event"), key=lambda e: e.get("sequence") or 0):
            payload = event.get("payload") or {}
            run_id = event.get("run_id") or ""
            if run_id not in mine:
                continue
            kind = event["type"]
            if kind == "run.started":
                instructions[run_id] = payload.get("instruction", "")
            elif kind == "message.start":
                messages.setdefault(payload["message_id"], {"text": "", "run_id": run_id, "temporary": None})
            elif kind == "message.delta":
                entry = messages.setdefault(payload["message_id"], {"text": "", "run_id": run_id, "temporary": None})
                entry["text"] += payload.get("text", "")
            elif kind == "message.end":
                entry = messages.setdefault(payload["message_id"], {"text": "", "run_id": run_id, "temporary": None})
                entry["temporary"] = bool(payload.get("temporary"))
            elif kind == "tool.started":
                steps.setdefault(run_id, []).append(
                    {"kind": "tool", "message_id": f"{run_id}:tool:{event.get('id', payload.get('tool_name'))}",
                     "tool_name": payload.get("tool_name", ""), "text": ""})
            elif kind == "reasoning.start":
                reasoning[payload["message_id"]] = {"text": "", "run_id": run_id, "seq": event.get("sequence") or 0}
            elif kind == "reasoning.delta":
                entry = reasoning.setdefault(payload["message_id"], {"text": "", "run_id": run_id,
                                                                     "seq": event.get("sequence") or 0})
                entry["text"] += payload.get("text", "")
        for message_id, entry in reasoning.items():
            if not entry["text"].strip():
                continue
            steps.setdefault(entry["run_id"], []).append(
                {"kind": "reasoning", "message_id": message_id, "text": entry["text"], "opened": False})
        return instructions, messages, steps

    def messages(self, session):
        conversation = list(session.get("conversation") or [])
        run_ids = self.run_ids(session["id"])
        instructions, events, _ = self.event_index(session["id"])
        by_instruction = {run_id: (instructions.get(run_id) or "").strip() for run_id in run_ids}
        out, cursor = [], 0
        for index, item in enumerate(conversation):
            role = item.get("role", "assistant")
            content = item.get("content", "")
            if role == "user":
                # Align runs by the exact instruction first and advance from there; matching loosely
                # would shift every later round after a failed one.
                matched = next((run_id for run_id in run_ids[cursor:]
                                if by_instruction.get(run_id) == content.strip()), None)
                if matched:
                    cursor = run_ids.index(matched) + 1
                else:
                    cursor = min(cursor + 1, len(run_ids))
                out.append({"role": "user", "message_id": f"h{index}",
                            "run_id": matched or "", "content": content, "ended": True})
                continue
            run_id = run_ids[cursor - 1] if cursor else ""
            entry = next((value for value in events.values()
                          if value["text"].strip() == content.strip() and value["run_id"] == run_id), None)
            if entry is None:
                entry = next((value for value in events.values()
                              if value["text"].strip() == content.strip()), None)
            out.append({"role": "assistant", "message_id": f"h{index}",
                        "run_id": entry["run_id"] if entry else run_id,
                        "content": content, "ended": True,
                        "temporary": bool(entry and entry["temporary"])})
        return out

    def steps(self, session):
        _, _, steps = self.event_index(session["id"])
        return steps

    def last_change(self, repository, sql_version):
        if sql_version < 1:
            return None
        current = repository.revision("sql", sql_version)
        metadata = current.get("change_metadata") or {}
        if metadata.get("origin") in ("import", "restore"):
            return None
        previous = repository.revision("sql", sql_version - 1) if sql_version > 1 else None
        return {"base_version": sql_version - 1,
                "base_content": previous["content"] if previous else "",
                "summary": metadata.get("summary", "")}

    def phase(self, session, pending):
        if pending:
            return ("awaiting_plan_review" if pending.get("hook_type") == "coder_plan_review"
                    else "awaiting_clarification")
        if session.get("mode") == "plan":
            # The engine records where it actually is. Deriving "planning" from the mode alone
            # kept finished Plan runs showing Planning on the page forever.
            declared = (session.get("context") or {}).get("phase")
            if declared:
                return declared
            return "implementing" if (session.get("versions") or {}).get("plan") else "planning"
        return "ordinary"

    def create(self, body):
        name = (body.get("name") or "").strip()
        source_id = body.get("source_id")
        if not name:
            raise settings.SettingsError("Name is required", code="NAME_REQUIRED")
        if not source_id:
            raise settings.SettingsError("Select a data subject", code="SUBJECT_REQUIRED")
        semantic = self.semantics.get(source_id)
        if not semantic:
            raise settings.SettingsError(f"Database {source_id} has no semantic file", code="SEMANTIC_NOT_FOUND", status=404)
        payload = {"semantic_file": semantic, "window_name": name,
                   "mode": body.get("mode") or "ordinary", "coding_profile": "general"}
        if body.get("language"):
            payload["language"] = body["language"]
        with self.semantic_lock:
            session = self.app.new_session(payload)
        return self.detail(session["window_id"])

    def save_sql(self, window_id, body):
        window = self.window(window_id)
        content = body.get("content") or ""
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".sql",
                                         delete=False, newline="") as handle:
            handle.write(content)
            path = handle.name
        try:
            result = self.app.import_file(window["session_id"], "sql", path)
        finally:
            Path(path).unlink(missing_ok=True)
        detail = self.detail(window_id)
        detail["saved_version"] = result.get("version")
        return detail

    def delete(self, window_id):
        window = self.window(window_id)
        session_id = window["session_id"]
        with self.app.workspace.lock(session_id):
            for run in self.app.workspace.rows("run"):
                if run["session_id"] == session_id and run["status"] == "running":
                    raise settings.SettingsError("The workspace is running; stop it before deleting", code="RUN_IN_PROGRESS", status=409)
            with self.app.workspace.transaction() as db:
                doomed = []
                for kind, key, data in db.execute("SELECT kind,id,data FROM records").fetchall():
                    try:
                        payload = json.loads(data)
                    except Exception:
                        continue
                    if not isinstance(payload, dict):
                        continue
                    if payload.get("session_id") == session_id or (
                            kind == "window" and payload.get("id") == window_id):
                        doomed.append((kind, key))
                for kind, key in doomed:
                    db.execute("DELETE FROM records WHERE kind=? AND id=?", (kind, key))
                db.execute("DELETE FROM records WHERE kind=? AND id=?", ("window", window_id))
                db.execute("DELETE FROM records WHERE kind=? AND id=?", ("session", session_id))
            for path in list(self.app.workspace.internal_path("records").rglob(f"*{session_id}*")):
                if path.is_file():
                    path.unlink(missing_ok=True)
        return {"status": "completed", "window_id": window_id}

    def revisions(self, window_id, kind, version):
        window = self.window(window_id)
        repository = SessionRepository(self.app.workspace, window["session_id"])
        if version:
            return [repository.revision(kind, int(version))]
        return [repository.index(row) for row in reversed(repository.revisions(kind))]

    def debug(self, window_id, body):
        window = self.window(window_id)
        session = self.app.workspace.get("session", window["session_id"])
        version = body.get("base_sql_version") or (session.get("versions") or {}).get("sql") or 0
        target = body.get("target") or {}
        selection = None
        if target.get("end", 0) > target.get("start", 0):
            repository = SessionRepository(self.app.workspace, session["id"])
            sql = repository.revision("sql", version)["content"] if version else ""
            start = line_column(sql, int(target["start"]))
            end = line_column(sql, int(target["end"]))
            selection = f"{start}-{end}"
        evidence = self.app.debug(session_id=session["id"], sql_version=version or None,
                                  selection=selection, main=selection is None)
        targets = {item["name"]: item["sql"] for item in evidence.get("targets", [])}
        for item in evidence.get("results", []):
            item["sql"] = targets.get(item["target"], "")
        return {"evidence": {"id": evidence["id"], "status": evidence["status"],
                             "sql_version": evidence.get("sql_version"),
                             "start": target.get("start", 0), "end": target.get("end", 0)},
                "result": evidence}

    # ── runs ──────────────────────────────────────────────────────────────────
    def answer_memory(self, window_id, body):
        """Store the answer to a memory question without starting a new conversation turn."""
        detail = self.detail(window_id)
        texts = body.get("texts") or ([body["text"]] if body.get("text") else [])
        from sql_coder.model import ModelClient
        result = self.app.memory.answer(detail["id"], texts, lambda: ModelClient(self.config))
        return {"ok": True, **result}

    def stream(self, window_id, body, write):
        window = self.window(window_id)
        session = self.app.workspace.get("session", window["session_id"])
        pending = session.get("pending")
        request, mode = self.build_request(session, pending, body)
        self._run_and_stream(request, session, write, mode=mode)

    def regenerate(self, window_id, body, write):
        """Wipe the window, then stream the rerun — or just report the empty window.

        The reset itself is synchronous and returns the request to run, so the rerun shares the
        one execution path (and therefore the same events) as any other message.
        """
        action = body.get("action") or "rerun"
        outcome = self.app.regenerate(window_id, action=action, question=body.get("question"))
        session = self.app.workspace.get("session", outcome["session_id"])
        write({"type": "run.reset", "sequence": 1, "window_id": window_id,
               "action": action, "deleted": outcome["deleted"]})
        if not outcome["request"]:
            write({"type": "run.completed", "sequence": 2, "status": "completed",
                   "pending": None, "phase": self.phase(session, None), "sql_version": 0})
            return
        self._run_and_stream(outcome["request"], session, write, start=1)

    def _run_and_stream(self, request, session, write, mode="run", start=0):
        events = queue.Queue()
        finished = threading.Event()
        result = {}

        def sink(event):
            events.put(("event", event))

        def worker():
            try:
                with RUN_LOCK:
                    response = self.app.resume(request) if mode == "resume" else self.app.run(request)
                result["response"] = response
            except BaseException as error:  # surfaced to the client, never swallowed
                result["error"] = error
                traceback.print_exc()
            finally:
                finished.set()

        self.app.event_sink = sink
        thread = threading.Thread(target=worker, daemon=True)
        thread.start()
        sequence = start
        while True:
            try:
                _, event = events.get(timeout=0.2)
            except queue.Empty:
                if finished.is_set() and events.empty():
                    break
                continue
            flat = self.flatten(event, session)
            if flat is None:
                continue
            sequence += 1
            flat["sequence"] = sequence
            write(flat)
        if "error" in result:
            # The code is part of the event: the page renders `coder_err_<code>`, and without it a
            # failed run can only show the raw exception text.
            failure = result["error"]
            write({"type": "run.failed", "sequence": sequence + 1,
                   "error": str(failure),
                   "error_code": str(getattr(failure, "code", "") or "")})
            return
        response = result.get("response") or {}
        checkpoint = response.get("checkpoint")
        if checkpoint:
            write({"type": "hook.required", "sequence": sequence + 1, "run_id": response.get("run_id", ""),
                   "checkpoint": checkpoint, "phase": self.phase(session, checkpoint)})
            sequence += 1
        kind = ("run.waiting" if checkpoint else
                "run.partial" if response.get("status") == "partial" else
                "run.cancelled" if response.get("status") == "cancelled" else "run.completed")
        write({"type": kind, "sequence": sequence + 1, "run_id": response.get("run_id", ""),
               "pending": checkpoint, "phase": self.phase(session, checkpoint),
               "status": response.get("status"),
               "sql_version": response.get("sql_version"),
               "memory": self.app.memory.status(session["window_id"]),
               "error": response.get("error", ""), "error_code": response.get("error_code", "")})

    def persist_options(self, session, body):
        mode = body.get("mode")
        profile = body.get("coding_profile")
        if not mode and not profile:
            return
        with self.app.workspace.lock(session["id"]):
            session = self.app.workspace.get("session", session["id"])
            if mode and mode != session.get("mode"):
                # Execution reads the mode from the persisted context; drop that context when
                # nothing is pending so the next round rebuilds under the new mode (current_sql
                # is recovered from its version number).
                session["mode"] = mode
                if not session.get("pending"):
                    session["context"] = None
            if profile and profile != session.get("coding_profile"):
                session["coding_profile"] = profile
            language = body.get("language")
            if language and language != session.get("language"):
                session["language"] = language
            self.app.workspace.put("session", session["id"], session)

    def build_request(self, session, pending, body):
        content = (body.get("content") or "").strip()
        if not pending:
            self.persist_options(session, body)
        if pending:
            action = body.get("hook_action") or ("answer" if body.get("clarification_answers") else "")
            if action == "cancel_pending":
                return ({"action": "cancel_pending", "submission_id": new_id("submission"),
                         "session_id": session["id"], "checkpoint_id": pending["hook_id"]}, "resume")
            if action == "approve_plan":
                return ({"action": "approve_plan", "submission_id": new_id("submission"),
                         "session_id": session["id"], "checkpoint_id": pending["hook_id"],
                         "plan_version": pending["plan_version"]}, "resume")
            if action == "revise_plan":
                return ({"action": "revise_plan", "submission_id": new_id("submission"),
                         "session_id": session["id"], "checkpoint_id": pending["hook_id"],
                         "instruction": content}, "resume")
            if action == "answer":
                return ({"action": "answer", "submission_id": new_id("submission"),
                         "session_id": session["id"], "checkpoint_id": pending["hook_id"],
                         "answers": body.get("clarification_answers") or []}, "resume")
            raise settings.SettingsError("A decision is pending; answer or cancel it first", code="PENDING_DECISION", status=409)
        request = {"request_id": new_id("request"), "session_id": session["id"],
                   "instruction": content, "request_intent": body.get("request_intent") or "auto"}
        for key in ("mode", "coding_profile"):
            if body.get(key):
                request[key] = body[key]
        return (request, "run")

    def flatten(self, event, session):
        kind = event["type"]
        payload = event.get("payload") or {}
        base = {"run_id": event["run_id"], "backend_type": kind}
        if kind == "message.start":
            return {**base, "type": "message.start", "message_id": payload["message_id"]}
        if kind == "message.delta":
            return {**base, "type": "message.delta", "message_id": payload["message_id"],
                    "text": payload.get("text", "")}
        if kind == "message.end":
            return {**base, "type": "message.end", "message_id": payload["message_id"],
                    "artifact": payload.get("artifact"), "temporary": bool(payload.get("temporary"))}
        if kind == "message.questions":
            return {**base, "type": "message.questions", "message_id": payload["message_id"],
                    "questions": payload.get("questions") or [],
                    "options": payload.get("options") or []}
        if kind == "message.work_record":
            record = payload.get("work_record") or {}
            return {**base, "type": "message.artifact", "message_id": payload["message_id"],
                    "artifact": {"kind": record.get("kind", "sql"), "version": record.get("version")}}
        if kind == "work_record.committed":
            revision = payload.get("revision") or {}
            return {**base, "type": "artifact.committed",
                    "revision": {"kind": revision.get("kind"), "version": revision.get("version")}}
        if kind == "reasoning.start":
            return {**base, "type": "reasoning.start", "message_id": payload.get("message_id")}
        if kind == "reasoning.delta":
            return {**base, "type": "reasoning.delta", "message_id": payload.get("message_id"),
                    "text": payload.get("text", "")}
        if kind == "reasoning.end":
            return {**base, "type": "reasoning.end", "message_id": payload.get("message_id"),
                    "chars": payload.get("chars", 0)}
        if kind == "tool.started":
            return {**base, "type": "tool.status", "text": "",
                    "tool_name": payload.get("tool_name", "")}
        if kind == "tool.finished":
            return None
        if kind == "memory.updated":
            # Archiving is dispatched after the receipt, so this is the only live signal the page
            # gets that memory work has actually started (or finished) rather than just waiting.
            return {**base, "type": "memory.status", "status": payload.get("status", "")}
        if kind == "run.started":
            return {**base, "type": "run.started", "mode": session.get("mode", "ordinary"),
                    "coding_profile": session.get("coding_profile", "general"),
                    "phase": "planning" if session.get("mode") == "plan" else "ordinary"}
        if kind == "plan.published":
            return {**base, "type": "plan.published", "plan_ref": payload.get("plan_ref"),
                    "version": payload.get("version")}
        if kind == "clarification.resolved":
            return {**base, "type": "hook.resolved", "hook_id": payload.get("checkpoint_id")}
        return None


def line_column(text, offset):
    offset = max(0, min(offset, len(text)))
    line = text.count("\n", 0, offset) + 1
    column = offset - (text.rfind("\n", 0, offset) + 1) + 1
    return f"{line}:{column}"


def new_id(prefix):
    import uuid
    return f"{prefix}_{uuid.uuid4().hex}"


def make_handler(bridge, dist):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):
            sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

        def read_body(self):
            """Take the request body off the socket once, whatever the route does with it.

            BaseHTTPRequestHandler speaks keep-alive: a route that answers without reading the
            4-byte `{}` the page posts left those bytes at the head of the next request line, which
            the server reported as `Unsupported method ('{}POST')`. Draining here fixes that, but
            the bytes still belong to this request — every handler reads them back from `_body`.
            """
            remaining = int(self.headers.get("Content-Length") or 0)
            chunks = []
            while remaining > 0:
                block = self.rfile.read(min(65536, remaining))
                if not block:
                    self.close_connection = True
                    break
                chunks.append(block)
                remaining -= len(block)
            self._body = b"".join(chunks)

        def body(self):
            data = getattr(self, "_body", b"").decode("utf-8")
            # An empty body is an absent body: several calls post {} and nothing else.
            return json.loads(data) if data.strip() else {}

        def send_json(self, payload, status=200):
            data = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def route(self, method):
            self.read_body()
            parsed = urlparse(self.path)
            # Workspace ids arrive percent-encoded (spaces, non-ASCII names); decode before matching.
            path = unquote(parsed.path)
            query = parse_qs(parsed.query)
            try:
                if not path.startswith("/ask/"):
                    return self.serve_static(path)
                parts = [part for part in path[len("/ask/"):].split("/") if part]
                if parts[:2] == ["sql_coder", "databases"] and method == "GET":
                    return self.send_json(bridge.databases())
                if parts[:2] == ["sql_coder", "settings"]:
                    rest = parts[2:]
                    if not rest and method == "GET":
                        return self.send_json(bridge.settings_view())
                    if not rest and method == "PUT":
                        return self.send_json(bridge.save_settings(self.body()))
                    if rest == ["test"] and method == "POST":
                        return self.send_json(bridge.test_llm(self.body()))
                    return self.send_json({"error": "not found", "path": path}, 404)
                if parts[:2] == ["sql_coder", "memory"] and parts[2:3] == ["files"]:
                    rest = parts[3:]
                    if not rest and method == "GET":
                        return self.send_json(bridge.memory_files())
                    if len(rest) == 2 and method == "GET":
                        return self.send_json(bridge.memory_read(rest[0], rest[1]))
                    if len(rest) == 2 and method == "PUT":
                        return self.send_json(bridge.memory_save(rest[0], rest[1], self.body()))
                    return self.send_json({"error": "not found", "path": path}, 404)
                if parts[:2] == ["sql_coder", "connections"]:
                    rest = parts[2:]
                    if not rest and method == "GET":
                        return self.send_json(bridge.connections())
                    if not rest and method == "POST":
                        return self.send_json(bridge.save_connection(self.body()))
                    if rest == ["test"] and method == "POST":
                        return self.send_json(bridge.test_connection(payload=self.body()))
                    if len(rest) == 1 and method == "PUT":
                        return self.send_json(bridge.save_connection(self.body(), rest[0]))
                    if len(rest) == 1 and method == "DELETE":
                        return self.send_json(bridge.delete_connection(rest[0]))
                    if len(rest) == 2 and rest[1] == "test" and method == "POST":
                        return self.send_json(bridge.test_connection(rest[0]))
                    return self.send_json({"error": "not found", "path": path}, 404)
                if parts[:2] == ["sql_coder", "semantic"]:
                    rest = parts[2:]
                    if not rest and method == "GET":
                        return self.send_json(bridge.semantic_files())
                    if len(rest) == 1 and method == "GET":
                        return self.send_json(bridge.semantic_raw(rest[0]))
                    if len(rest) == 2 and rest[1] == "structure" and method == "GET":
                        return self.send_json(bridge.semantic_structure(rest[0]))
                    if len(rest) == 2 and rest[1] == "rows" and method == "GET":
                        table = (query.get("table") or [""])[0]
                        limit = (query.get("limit") or ["10"])[0]
                        return self.send_json(bridge.semantic_rows(rest[0], table, limit))
                    if len(rest) == 2 and rest[1] == "raw" and method == "GET":
                        return self.send_json(bridge.semantic_raw(rest[0]))
                    if len(rest) == 2 and rest[1] == "scan" and method == "POST":
                        body = self.body()
                        return self.sse(lambda write: bridge.scan_semantic(rest[0], body, write))
                    return self.send_json({"error": "not found", "path": path}, 404)
                if parts[:2] == ["sql_coder", "workspaces"]:
                    if len(parts) == 2 and method == "GET":
                        return self.send_json([bridge.detail(w["id"]) for w in bridge.windows()])
                    if len(parts) == 2 and method == "POST":
                        return self.send_json(bridge.create(self.body()))
                    window_id = parts[2]
                    rest = parts[3:]
                    if not rest and method == "GET":
                        return self.send_json(bridge.detail(window_id))
                    if not rest and method == "DELETE":
                        return self.send_json(bridge.delete(window_id))
                    if rest == ["memory", "answer"] and method == "POST":
                        body = self.body()
                        return self.send_json(bridge.answer_memory(window_id, body))
                    if rest == ["sql"] and method == "PUT":
                        return self.send_json(bridge.save_sql(window_id, self.body()))
                    if rest == ["revisions"] and method == "GET":
                        kind = (query.get("kind") or ["sql"])[0]
                        version = (query.get("version") or [""])[0]
                        return self.send_json(bridge.revisions(window_id, kind, version))
                    if rest == ["debug"] and method == "POST":
                        return self.send_json(bridge.debug(window_id, self.body()))
                    if rest == ["messages"] and method == "POST":
                        return self.stream(window_id, self.body())
                    if rest == ["regenerate"] and method == "POST":
                        return self.stream_regenerate(window_id, self.body())
                    if len(rest) == 3 and rest[0] == "runs" and rest[2] == "cancel":
                        return self.send_json(bridge.app.cancel(rest[1]))
                    if len(rest) == 2 and rest[0] == "runs" and method == "GET":
                        return self.send_json(bridge.app.status(run_id=rest[1]))
                return self.send_json({"error": "not found", "path": path}, 404)
            except settings.SettingsError as error:
                return self.send_json({"error": str(error), "error_code": error.code}, error.status)
            except KeyError as error:
                return self.send_json({"error": f"Workspace not found: {error}"}, 404)
            except Exception as error:
                traceback.print_exc()
                return self.send_json({"error": str(error)}, 400)

        def stream(self, window_id, body):
            self.sse(lambda write: bridge.stream(window_id, body, write))

        def stream_regenerate(self, window_id, body):
            self.sse(lambda write: bridge.regenerate(window_id, body, write))

        def sse(self, run):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            self.end_headers()

            def write(event):
                chunk = f"data: {json.dumps(event, ensure_ascii=False, default=str)}\n\n"
                try:
                    self.wfile.write(chunk.encode("utf-8"))
                    self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError):
                    pass

            # No global lock here: every request owns its socket, and serialising the streams
            # meant one slow scan (minutes on a remote catalog) blocked the chat stream and every
            # other scan behind it.
            run(write)

        def serve_static(self, path):
            if not dist.exists():
                return self.send_json({"error": "The frontend has not been built; run npm run build"}, 404)
            target = (dist / ("index.html" if path in ("/", "") else path.lstrip("/"))).resolve()
            if not str(target).startswith(str(dist.resolve())) or not target.exists():
                target = dist / "index.html"
            data = target.read_bytes()
            suffix = target.suffix.lower()
            types = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
                     ".css": "text/css; charset=utf-8", ".svg": "image/svg+xml", ".ico": "image/x-icon"}
            self.send_response(200)
            self.send_header("Content-Type", types.get(suffix, "application/octet-stream"))
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            self.route("GET")

        def do_POST(self):
            self.route("POST")

        def do_PUT(self):
            self.route("PUT")

        def do_DELETE(self):
            self.route("DELETE")

    return Handler


def main():
    parser = argparse.ArgumentParser(description="SQL Coder web bridge")
    parser.add_argument("--config", default=str(WEB_DIR.parent / "runtime.private.yaml"))
    parser.add_argument("--port", type=int, default=8777)
    parser.add_argument("--host", default="127.0.0.1")
    args = parser.parse_args()
    bridge = Bridge(args.config)
    dist = WEB_DIR / "dist"
    server = ThreadingHTTPServer((args.host, args.port), make_handler(bridge, dist))
    print(f"bridge on http://{args.host}:{args.port}  config={args.config}", flush=True)
    print(f"databases={list(bridge.config.databases)} semantics={list(bridge.semantics)}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
