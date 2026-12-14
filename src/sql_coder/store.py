from contextlib import contextmanager
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
import difflib
import json
import os
import sqlite3
import threading
import uuid
import yaml
from filelock import FileLock
from .errors import ContractError
from .serialization import json_default
from .sqlite_utils import sqlite_connect
from .core.sql_coder_history import build_change_metadata, sql_version, change_version


def now():
    return datetime.now(timezone.utc).isoformat()


def identity(prefix):
    return prefix + "_" + uuid.uuid4().hex


def dumps(value, indent=None):
    return json.dumps(value, ensure_ascii=False, indent=indent, default=json_default)


class Workspace:
    def __init__(self, directory):
        self.root = Path(directory).resolve()
        (self.root / "state").mkdir(parents=True, exist_ok=True)
        self.path = self.root / "state/runtime.sqlite"
        self._mutex = threading.RLock()
        with self.transaction() as db:
            db.execute("PRAGMA journal_mode=WAL")
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version not in (0, 1, 2, 3, 4):
                raise ContractError("Unsupported workspace storage version", version=version)
            db.execute("CREATE TABLE IF NOT EXISTS records(kind TEXT NOT NULL, id TEXT NOT NULL, data TEXT NOT NULL, PRIMARY KEY(kind,id))")
            if version == 1:
                self._migrate_v2(db)
            if version in (1, 2, 3):
                for key, value in db.execute("SELECT id,data FROM records WHERE kind='turn'").fetchall():
                    turn = json.loads(value)
                    for field in ("finish_input", "finish_output", "finish_revision", "finished", "questions_applied"):
                        turn.pop(field, None)
                    self.put("turn", key, turn, db)
                for key, value in db.execute("SELECT id,data FROM records WHERE kind='run'").fetchall():
                    run = json.loads(value)
                    run.pop("memory_status", None)
                    self.put("run", key, run, db)
            db.execute("PRAGMA user_version=4")

    def _migrate_v2(self, db):
        """Classify legacy files once; do not rewrite SQL or invent confirmed rules."""
        destinations = {}
        revisions = {json.loads(value)["id"]: json.loads(value) for (value,) in
                     db.execute("SELECT data FROM records WHERE kind='revision'").fetchall()}
        for key, value in db.execute("SELECT id,data FROM records WHERE kind='artifact'").fetchall():
            row = json.loads(value)
            destination = "work_record" if row["kind"] in ("sql", "plan", "debug") else "memory"
            destinations[key] = destination
            old_memory = self.find("memory", key, db)
            if old_memory:
                row = {**old_memory, "path": row["path"]}
                row.setdefault("source_refs", [])
            if destination == "work_record":
                if row["kind"] == "debug":
                    debug = json.loads(self.internal_path(row["path"]).read_text(encoding="utf-8"))
                    row["session_id"] = debug["session_id"]
                elif key in revisions:
                    row.update({k: revisions[key].get(k) for k in ("session_id", "run_id", "version")})
            row["collection"] = destination
            row["format_version"] = 2
            self.put(destination, key, row, db)
            self.put("reference", key, {"id": key, "collection": destination, "path": row["path"]}, db)
        db.execute("DELETE FROM records WHERE kind='artifact'")
        for key, value in db.execute("SELECT id,data FROM records WHERE kind='forgotten'").fetchall():
            row = json.loads(value)
            row["id"] = key
            row.pop("artifact_id", None)
            self.put("forgotten", key, row, db)
        for key, value in db.execute("SELECT id,data FROM records WHERE kind IN ('revision','outbox')").fetchall():
            row = json.loads(value)
            if "artifact_id" in row:
                ref = row.pop("artifact_id")
                row["record_id"] = ref
                if "done" in row:
                    row["registry"] = destinations.get(ref, "work_record" if row["kind"] in ("sql", "plan", "debug") else None)
                    if ref and row["kind"] in ("decision", "definition", "preference"):
                        record = yaml.safe_load(row["content"].split("---\n", 2)[1])
                        row["registry"] = "memory"
                        row["metadata"] = {**record, "path": row["path"], "collection": row["registry"],
                                           "source_refs": []}
                    elif ref and row["kind"] in ("sql", "plan", "debug"):
                        row["metadata"]["run_id"] = row["run_id"]
                        if row["kind"] == "debug":
                            row["metadata"]["session_id"] = json.loads(row["content"])["session_id"]
                kind = "outbox" if "done" in row else "revision"
                self.put(kind, key, row, db)
        for key, value in db.execute("SELECT id,data FROM records WHERE kind='submission'").fetchall():
            row = json.loads(value)
            if row.get("response"):
                response = row["response"]
                response["work_records"] = response.pop("artifacts", [])
                response["artifacts"] = []
                response["version"] = 2
                self.put("submission", key, row, db)
        self.put("migration", "storage_v2", {"version": 2, "time": now(),
                 "legacy_paths_preserved": True, "references": destinations}, db)

    @contextmanager
    def transaction(self):
        with self._mutex:
            db = sqlite_connect(self.path, timeout=5)
            try:
                with db:
                    yield db
            finally:
                db.close()

    def lock(self, name):
        self.internal_path("state/locks").mkdir(exist_ok=True)
        return FileLock(self.internal_path(f"state/locks/{name}.lock"), timeout=0)

    def internal_path(self, relative):
        path = (self.root / relative).resolve()
        if not path.is_relative_to(self.root):
            raise ContractError("Managed path must stay in workspace")
        return path

    def put(self, kind, key, data, db=None):
        if db is None:
            with self.transaction() as db:
                self.put(kind, key, data, db)
        else:
            db.execute("INSERT INTO records VALUES(?,?,?) ON CONFLICT(kind,id) DO UPDATE SET data=excluded.data", (kind,key,dumps(data)))
        return data

    def find(self, kind, key, db=None):
        if db is None:
            with self.transaction() as db:
                return self.find(kind, key, db)
        row = db.execute("SELECT data FROM records WHERE kind=? AND id=?", (kind,key)).fetchone()
        return json.loads(row[0]) if row else None

    def get(self, kind, key, db=None):
        value = self.find(kind, key, db)
        if value is None:
            raise ContractError(f"Unknown {kind}: {key}", code="REFERENCE_NOT_FOUND")
        return value

    def rows(self, kind):
        with self.transaction() as db:
            return [json.loads(row[0]) for row in db.execute("SELECT data FROM records WHERE kind=? ORDER BY rowid", (kind,))]

    def delete(self, kind, key):
        with self.transaction() as db:
            db.execute("DELETE FROM records WHERE kind=? AND id=?", (kind,key))

    def event(self, run_id, kind, payload, db=None):
        if db is None:
            with self.transaction() as connection:
                return self.event(run_id, kind, payload, db=connection)
        run = self.get("run", run_id, db)
        sequence = run.get("sequence", 0) + 1
        run["sequence"] = sequence
        self.put("run", run_id, run, db)
        event = {"version": 1, "run_id": run_id, "session_id": run["session_id"], "sequence": sequence,
                 "type": kind, "time": now(), "payload": payload}
        self.put("event", f"{run_id}:{sequence:010d}", event, db)
        return event

    def events(self, run_id, after=0, limit=100):
        return [e for e in self.rows("event") if e["run_id"]==run_id and e["sequence"]>after][:limit]

    def queue_file(self, run_id, relative, content, *, record_id=None, registry=None, kind="file", metadata=None, db=None):
        key = identity("write")
        self.put("outbox",key,{"id":key,"run_id":run_id,"path":relative,"content":content,"done":False,
                               "record_id":record_id,"registry":registry,"kind":kind,"metadata":metadata or {}},db)
        return key

    def flush(self, run_id=None, *, write_ids=None):
        applied=[]
        for item in self.rows("outbox"):
            if item["done"] or run_id is not None and item["run_id"]!=run_id:
                continue
            if write_ids is not None and item["id"] not in write_ids:
                continue
            path = self.internal_path(item["path"])
            if item["content"] is None:
                path.unlink(missing_ok=True)
            else:
                path.parent.mkdir(parents=True,exist_ok=True)
                temporary = path.with_name(path.name+"."+uuid.uuid4().hex+".tmp")
                with temporary.open("w",encoding="utf-8",newline="") as output:
                    output.write(item["content"])
                    output.flush()
                    os.fsync(output.fileno())
                os.replace(temporary,path)
            with self.transaction() as db:
                item["done"]=True
                self.put("outbox",item["id"],item,db)
                if item.get("registry"):
                    self.put(item["registry"],item["record_id"],{"id":item["record_id"],"kind":item["kind"],
                             "path":item["path"],"collection":item["registry"],**item["metadata"]},db)
                    self.put("reference",item["record_id"],{"id":item["record_id"],"collection":item["registry"],"path":item["path"]},db)
            applied.append(item["path"])
        return applied


class SessionRepository:
    def __init__(self, workspace, session_id, run_id=None, database=None):
        self.workspace,self.session_id,self.run_id,self.database=workspace,session_id,run_id,database

    def session(self):
        return self.workspace.get("session",self.session_id)

    def save_context(self, context):
        session=self.session()
        session["context"]=asdict(context)
        session["updated_at"]=now()
        self.workspace.put("session",self.session_id,session)

    def revision(self, kind, version):
        return self.workspace.get("revision",f"{self.session_id}:{kind}:{version}")

    def read_revision(self, kind, version):
        return self.revision(kind,version)

    def revisions(self, kind="sql"):
        return sorted([r for r in self.workspace.rows("revision") if r["session_id"]==self.session_id and r["kind"]==kind],key=lambda r:r["version"])

    def commit(self, kind, content, context, graph=None):
        with self.workspace.transaction() as db:
            session=self.workspace.get("session",self.session_id,db)
            version=session["versions"].get(kind,0)+1
            key=f"{self.session_id}:{kind}:{version}"
            record_id=f"{kind}_{self.session_id}_v{version}"
            previous=self.workspace.find("revision",f"{self.session_id}:{kind}:{version-1}",db)
            meta=build_change_metadata(previous["content"] if previous else "",content,context.instruction,context.commit_provenance) if kind=="sql" else {}
            revision={"id":record_id,"record_id":record_id,"session_id":self.session_id,"kind":kind,
                "version":version,"base_version":version-1,"content":content,"sql":content if kind=="sql" else None,
                "graph":graph,"created_at":now(),"instruction":context.instruction,
                "run_id":self.run_id,
                "reference_id":f"{kind}_v{version}","change_ref":f"change_sql_v{version}" if kind=="sql" else None,
                "hash":f"{kind}_v{version}","change_metadata":meta,"memory_refs":session.get("memory_refs",[])}
            if kind == "plan":
                revision["origin"] = context.commit_provenance.get("origin", "generated")
            self.workspace.put("revision",key,revision,db)
            session["versions"][kind]=version
            # An artifact is progress: the next clarification (if any) starts a new budget.
            session["clarification_rounds"]=0
            self.workspace.put("session",self.session_id,session,db)
            extension="sql" if kind=="sql" else "md"
            folder = "plans" if kind == "plan" else kind
            self.workspace.queue_file(self.run_id,f"records/{folder}/{record_id}.{extension}",content,
                                      record_id=record_id,registry="work_record",kind=kind,
                                      metadata={"version":version,"session_id":self.session_id,"run_id":self.run_id},db=db)
        self.workspace.flush(self.run_id)
        return revision

    def commit_sql(self, sql, context):
        revision=self.commit("sql",sql,context)
        context.current_sql,context.sql_version=sql,revision["version"]
        self.save_context(context)
        return revision

    def wait_clarification(self, questions, context, checkpoint=None):
        checkpoint["questions"]=questions
        saved=self.set_pending(checkpoint,context)
        # One clarification per workspace without an artifact behind it: the counter survives the
        # run, so a resumed run continues the same budget instead of asking again from zero.
        session=self.session()
        session["clarification_rounds"]=int(session.get("clarification_rounds") or 0)+1
        self.workspace.put("session",self.session_id,session)
        return saved

    def set_pending(self, checkpoint, context):
        checkpoint.update(session_id=self.session_id,operation_kind="coder",version=1)
        checkpoint.setdefault("source_run_id",self.run_id)
        session=self.session()
        session["pending"]=checkpoint
        session["context"]=asdict(context)
        self.workspace.put("session",self.session_id,session)
        return checkpoint

    def publish_plan(self, markdown, graph, context, checkpoint=None):
        revision=self.commit("plan",markdown,context,graph)
        context.plan,context.plan_version,context.plan_hash=graph,revision["version"],revision["hash"]
        checkpoint.update(plan_version=revision["version"],plan_hash=revision["hash"])
        saved=self.set_pending(checkpoint,context)
        return {**revision,"checkpoint":saved}

    def mark_replanning(self, context, reason):
        context.phase="planning"
        context.execute_plan=False
        self.save_context(context)

    def sample(self, table, limit):
        return self.database.sample(table,limit)

    def overview(self):
        rows=self.revisions()
        generated=[r for r in rows if r["change_metadata"].get("origin") not in ("import","restore")]
        return {"recent_changes":[self.index(r) for r in reversed(rows[-5:])],"has_more":len(rows)>5,
                "first_ref":rows[0]["reference_id"] if rows else None,
                "first_generated_ref":generated[0]["reference_id"] if generated else None}

    @staticmethod
    def index(row):
        return {**{key:value for key,value in row.items() if key not in ("content","sql","graph")},
                **row["change_metadata"]}

    def search(self, query="", cursor=None, limit=5, date_from=None, date_to=None, topics=None, objects=None):
        rows=[r for r in reversed(self.revisions()) if (cursor is None or r["version"]<int(cursor))
              and (date_from is None or r["created_at"][:10]>=date_from) and (date_to is None or r["created_at"][:10]<=date_to)]
        terms=[query]+(topics or [])+(objects or [])
        if any(terms):
            rows=[r for r in rows if any(term and term.casefold() in dumps(r).casefold() for term in terms)]
        return {"items":[self.index(r) for r in rows[:limit]],"next_cursor":rows[limit-1]["version"] if len(rows)>limit else None}

    def read(self, reference, scope="full", start_line=None, end_line=None):
        row=self.revision("sql",sql_version(reference))
        sql=row["content"]
        if scope=="range":
            sql="\n".join(sql.splitlines()[int(start_line)-1:int(end_line)])
        return {**self.index(row),"sql":sql,"scope":scope,"full_loaded":scope=="full",
                "start_line":start_line,"end_line":end_line}

    def change(self, change_ref, cursor=0, limit=100):
        version=change_version(change_ref)
        row=self.revision("sql",version)
        before=self.revision("sql",version-1)["content"] if version>1 else ""
        lines=list(difflib.unified_diff(before.splitlines(),row["content"].splitlines(),lineterm=""))
        return {**self.index(row),"diff":"\n".join(lines[cursor:cursor+limit]),
                "before_ref":f"sql_v{version-1}" if version>1 else None,"after_ref":f"sql_v{version}",
                "next_cursor":cursor+limit if len(lines)>cursor+limit else None}

    search_sql_history = search
    read_sql = read
    read_sql_change = change
