"""Local bridge: exposes the existing SQL Coder SDK to the browser.

Nothing under src/sql_coder is modified. This process only instantiates
CoderApplication and forwards calls + events, translating the SDK's
{type, payload} event rows into the flat event shape the web UI consumes.
"""

import argparse
import json
import queue
import sys
import tempfile
import threading
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs

WEB_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = WEB_DIR.parent
sys.path.insert(0, str(REPO_ROOT / "src"))

import yaml
from sql_coder.config import RuntimeConfig
from sql_coder.runtime import CoderApplication
from sql_coder.store import SessionRepository

RUN_LOCK = threading.Lock()
STREAM_LOCK = threading.Lock()


def load_semantics():
    """source_id -> semantic file. The file names its own database; nothing is guessed."""
    mapping = {}
    for path in sorted(REPO_ROOT.glob("*.yaml")):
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
        self.config = RuntimeConfig.load(config_path)
        self.app = CoderApplication(self.config)
        self.semantics = load_semantics()
        self.semantic_lock = threading.Lock()

    # ── workspaces ────────────────────────────────────────────────────────────
    def databases(self):
        rows = []
        for name in self.config.databases:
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
        """一次扫描事件表：run 的首条指令、每条消息的正文与 temporary 标记、按 run 的步骤。"""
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
                # 优先按指令原文对齐 run；对不上再顺延，避免失败轮把后续轮次整体挪位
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
        return "planning" if session.get("mode") == "plan" else "ordinary"

    def create(self, body):
        name = (body.get("name") or "").strip()
        source_id = body.get("source_id")
        if not name:
            raise ValueError("请填写名称")
        if not source_id:
            raise ValueError("请选择数据主题")
        semantic = self.semantics.get(source_id)
        if not semantic:
            raise ValueError(f"数据库 {source_id} 没有对应的语义文件")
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
                    raise ValueError("工作区正在运行，先停止再删除")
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
            write({"type": "run.failed", "sequence": sequence + 1,
                   "error": str(result["error"])})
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
               "error": response.get("error", ""), "error_code": response.get("error_code", "")})

    def persist_options(self, session, body):
        mode = body.get("mode")
        profile = body.get("coding_profile")
        if not mode and not profile:
            return
        with self.app.workspace.lock(session["id"]):
            session = self.app.workspace.get("session", session["id"])
            if mode and mode != session.get("mode"):
                # 后端执行时读的是持久化上下文里的 mode；没有待决事项时清空上下文，
                # 让下一轮按新 mode 重新构建（current_sql 由版本号自动恢复）。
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
            raise ValueError("当前存在待处理决定，请先回答或取消")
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

        def body(self):
            length = int(self.headers.get("Content-Length") or 0)
            if not length:
                return {}
            return json.loads(self.rfile.read(length).decode("utf-8"))

        def send_json(self, payload, status=200):
            data = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def route(self, method):
            parsed = urlparse(self.path)
            path = parsed.path
            query = parse_qs(parsed.query)
            try:
                if not path.startswith("/ask/"):
                    return self.serve_static(path)
                parts = [part for part in path[len("/ask/"):].split("/") if part]
                if parts[:2] == ["sql_coder", "databases"] and method == "GET":
                    return self.send_json(bridge.databases())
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
            except KeyError as error:
                return self.send_json({"error": f"工作区不存在：{error}"}, 404)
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

            with STREAM_LOCK:
                run(write)

        def serve_static(self, path):
            if not dist.exists():
                return self.send_json({"error": "前端尚未构建，请运行 npm run dev"}, 404)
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
