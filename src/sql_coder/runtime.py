import asyncio
from contextlib import contextmanager, ExitStack
from dataclasses import asdict, fields
from pathlib import Path
from types import SimpleNamespace
import json
import logging
import os
import sqlite3
from .store import Workspace, SessionRepository, identity, now, dumps
from .config import RuntimeConfig
from .semantic import SemanticCatalog
from .memory import MemoryCoordinator
from .model import ModelClient
from .database import DatabaseAdapter, readonly_query
from .control import CancellationToken
from .errors import ContractError
from .core.sql_coder_engine import CoderContext, CoderAgentSession, CoderCancelled, latest_uncommitted_draft
from .core.sql_coder_contracts import CoderError, normalize_coder_answers, merge_confirmed
from .core.sql_coder_hooks import build_coder_hook_registry
from .core.sql_coder_profiles import resolve_target
from .agent.step import Step
from .agent.progress import AgentProgressError
from .debug import build_targets
from .i18n import i18n
from .segments import scan_sql_segments

logger = logging.getLogger(__name__)


def read_text(path):
    with Path(path).open(encoding="utf-8",newline="") as stream:
        return stream.read()


def window_name(value, language="english"):
    if value is None:
        return i18n.t("window_unnamed", language)
    if not isinstance(value,str) or not value:
        raise ContractError("Window name must be a nonempty single directory name")
    if value in (".","..") or any(c in value for c in '/\\:*?"<>|') or any(ord(c)<32 for c in value):
        raise ContractError("Window name must be a nonempty single directory name")
    if len(value.encode("utf-8"))>120:
        raise ContractError("Window name is too long")
    return value


class CoderApplication:
    def __init__(self, config, *, model=None, event_sink=None):
        self.config=config
        self.workspace=Workspace(config.workspace)
        self.memory=MemoryCoordinator(self.workspace,config)
        self.model=model
        self.event_sink=event_sink
        self.workspace.put("workspace","identity",{"databases":{name:config.binding(name)
            for name in config.databases},"memory":{key:config.memory[key]
            for key in ("project_id","actor_id","timezone","enabled")}})

    @classmethod
    def offline(cls, directory):
        path=Path(directory).resolve()
        if not (path/"state/runtime.sqlite").exists():
            raise ContractError("Workspace does not exist")
        workspace=Workspace(path)
        meta=workspace.get("workspace","identity")
        databases=meta.get("databases") or {meta["binding"]["source_id"]:meta["binding"]}
        return cls(RuntimeConfig({"version":1,"databases":databases,"memory":meta["memory"],
                                  "runtime":{"workspace":str(path)}}))

    def input_path(self, path):
        value=Path(path)
        return value.resolve() if value.is_absolute() else self.workspace.internal_path(value)

    def model_sink(self, run_id, turn_id=None):
        # One pretty-printed JSON block per model call, so PREPARE and planner
        # output can be read back next to the run and turn that produced it.
        path=self.workspace.internal_path("state/logs/model_calls.jsonl")
        path.parent.mkdir(parents=True, exist_ok=True)
        def sink(record):
            with path.open("a",encoding="utf-8") as handle:
                handle.write(dumps({"at":now(),"run_id":run_id,"turn_id":turn_id,**record},indent=2)+"\n\n")
        return sink

    def new_session(self, request):
        if "semantic_file" not in request:
            raise ContractError("New session requires semantic_file")
        declared=SemanticCatalog.from_file(self.input_path(request["semantic_file"]))
        # The file names its own database; an undeclared source_id is a config error, not a default.
        binding=self.config.binding(declared.source_id)
        catalog=SemanticCatalog(declared.document,dialect=binding["dialect"])
        runtime=self.config.data["runtime"]
        session=self.persist_identity({"version":1,"semantic":catalog.document,"binding":binding,
               "scope":self.config.scope(catalog.source_id),"versions":{},"context":None,"pending":None,
               "mode":request.get("mode",runtime.get("mode","ordinary")),
               "coding_profile":request.get("coding_profile",runtime.get("coding_profile","general")),
               "language":request.get("language",runtime.get("language","chinese")),"conversation":[]},
            request.get("window_name"))
        # The database owns its memory tree from the first run, even before any definition exists.
        return session

    def persist_identity(self, value, name=None):
        if name is None:
            name=window_name(None, (value or {}).get("language", "english"))
        else:
            name=window_name(name)
            if any(window["name"]==name for window in self.workspace.rows("window")):
                raise ContractError("Window name already exists",value=name)
        window_id=f"{name}_{identity('window').removeprefix('window_')[:6]}"
        key=identity("session")
        value={"id":key,"window_id":window_id,"created_at":now(),**value}
        window={"id":window_id,"name":name,"session_id":key,"created_at":value["created_at"]}
        try:
            with self.workspace.transaction() as db:
                db.execute("INSERT INTO records VALUES(?,?,?)",("window",window_id,dumps(window)))
                self.workspace.put("session",key,value,db)
        except sqlite3.IntegrityError as error:
            raise ContractError("Window identity already exists",value=window_id) from error
        return value

    def window_session(self, window_id):
        window=self.workspace.get("window",window_id)
        session=self.workspace.get("session",window["session_id"])
        self.check_binding(session)
        return session

    def window_by_name(self, name):
        name=window_name(name)
        windows=[w for w in self.workspace.rows("window") if w["name"]==name]
        if not windows:
            return None
        return max(windows,key=lambda w:(w["created_at"],w["id"]))

    def window_session_by_name(self, name):
        window=self.window_by_name(name)
        return self.window_session(window["id"]) if window else None

    def check_binding(self, session):
        name=session["binding"]["source_id"]
        if session["binding"]!=self.config.binding(name) or session["scope"]!=self.config.scope(name):
            raise ContractError("Session datasource or scope changed; start a new session. Credential rotation is allowed.")

    def context(self, session, run_id, instruction):
        if session["context"]:
            values=session["context"]
            values={f.name:values[f.name] for f in fields(CoderContext) if f.name in values}
            values["fallback_notices"]=set(values.get("fallback_notices",[]))
            context=CoderContext(**values)
        else:
            context=CoderContext(source_id=session["scope"]["source_id"],actor_id=session["scope"]["actor_id"],dialect=session["binding"]["dialect"],
                mode=session["mode"],phase="planning" if session["mode"]=="plan" else "idle",
                instruction=instruction,goal=instruction,run_id=run_id)
            version=session["versions"].get("sql",0)
            if version:
                row=SessionRepository(self.workspace,session["id"]).revision("sql",version)
                context.current_sql,context.sql_version=row["content"],version
        context.session_id=session["id"]
        context.run_id=run_id
        context.instruction=instruction
        context.coding_profile=session["coding_profile"]
        context.output_lang=session["language"]
        context.sampling_enabled=self.config.data.get("data_access",{}).get("sampling_enabled",False)
        context.conversation=session["conversation"]
        context.has_sql=bool(context.current_sql)
        # The session owns the clarification budget; a stored context may lag behind it.
        context.clarification_rounds=int(session.get("clarification_rounds") or 0)
        # Per-run scratch: a refusal recorded in an earlier run must not block this one.
        context.pending_implementation={}
        context.compose_notice={}
        # Both describe this turn only. A stored context keeps them for the audit trail of that
        # turn, so a new run must clear them instead of inheriting the last answer.
        context.turn_deliverable=""
        context.reply_verdict=""
        context.target=resolve_target(context.current_sql,context.sql_version,{})
        return context

    def start_run(self, session_id, kind="coder", operation_id=None, db=None):
        if db is None:
            with self.workspace.transaction() as db:
                return self.start_run(session_id,kind,operation_id,db)
        operation_id=operation_id or identity("operation")
        key=identity("run")
        value={"id":key,"version":1,"operation_id":operation_id,"session_id":session_id,"operation_kind":kind,
               "status":"running","pid":os.getpid(),"started_at":now(),"sequence":0,"cancel_requested":False}
        self.workspace.put("run",key,value,db)
        operation=self.workspace.find("operation",operation_id,db) or {"id":operation_id,"session_id":session_id,"kind":kind}
        operation.update(run_id=key,status="running")
        self.workspace.put("operation",operation_id,operation,db)
        return value

    @contextmanager
    def accept_submission(self, receipt_key, request, submission_kind):
        with ExitStack() as ownership:
            with self.workspace.lock("submissions"):
                prior=self.workspace.find("submission",receipt_key)
                if prior:
                    if prior["request"]!=request:
                        raise ContractError("Submission ID already belongs to a different request")
                    session,run=None,None
                else:
                    session=self.workspace.get("session",request["session_id"]) if request.get("session_id") else self.new_session(request)
                    ownership.enter_context(self.workspace.lock(session["id"]))
                    session=self.workspace.get("session",session["id"])
                    self.check_binding(session)
                    if session.get("pending") and submission_kind!="resume" and request.get("request_intent")!="sql_explain":
                        raise ContractError("Session is waiting for a decision; use resume")
                    operation_id=None
                    if submission_kind=="resume":
                        if request["action"]=="continue":
                            operation_id=request["operation_id"]
                            operation=self.workspace.get("operation",operation_id)
                            if operation["session_id"]!=session["id"] or operation["status"] not in ("failed","interrupted","cancelled"):
                                raise ContractError("Operation cannot be continued")
                        else:
                            checkpoint=session.get("pending")
                            if not checkpoint or checkpoint["hook_id"]!=request["checkpoint_id"]:
                                raise ContractError("Checkpoint changed or was consumed")
                            if checkpoint.get("source_run_id"):
                                original=self.workspace.get("run",checkpoint["source_run_id"])
                                if original["operation_kind"]=="coder":
                                    operation_id=original["operation_id"]
                    with self.workspace.transaction() as db:
                        run=self.start_run(session["id"],operation_id=operation_id,db=db)
                        if submission_kind=="resume" and request["action"]!="continue":
                            operation=self.workspace.get("operation",run["operation_id"],db)
                            operation["memory_processed"]=False
                            self.workspace.put("operation",operation["id"],operation,db)
                        self.workspace.put("submission",receipt_key,{"request":request,"session_id":session["id"],"run_id":run["id"]},db)
            yield session,run,prior

    def finish_run(self, run_id, status, **extra):
        with self.workspace.transaction() as db:
            run=self.workspace.get("run",run_id,db)
            run.update(status=status,ended_at=now(),**extra)
            self.workspace.put("run",run_id,run,db)
            operation=self.workspace.get("operation",run["operation_id"],db)
            operation.update(status=status,run_id=run_id)
            self.workspace.put("operation",operation["id"],operation,db)
        if run.get("turn_id"):
            turn=self.workspace.get("turn",run["turn_id"])
            if not turn.get("forgotten"):
                turn.update(status=status, ended_at=run["ended_at"], updated_at=run["ended_at"])
                self.workspace.put("turn",turn["id"],turn)
        return run

    def run(self, request):
        return asyncio.run(self.arun(request))

    async def arun(self, request, *, submission_kind="run", pending=None):
        if submission_kind=="run" and "instruction" not in request:
            raise ContractError("Structured run request requires instruction")
        submission_id=request.get("submission_id" if submission_kind=="resume" else "request_id")
        if not isinstance(submission_id,str) or not submission_id:
            raise ContractError("A nonempty request_id/submission_id is required")
        receipt_key=f"{submission_kind}:{submission_id}"
        with self.accept_submission(receipt_key,request,submission_kind) as (session,run,existing):
            if existing:
                saved_run = self.workspace.get("run", existing["run_id"])
                if saved_run.get("turn_id"):
                    self.memory.enqueue_summary(saved_run["turn_id"])
                    self.memory.start_worker(lambda: self.model or ModelClient(self.config))
                if existing.get("response"):
                    return existing["response"]
                prior=self.workspace.get("run",existing["run_id"])
                return {"status":prior["status"],"session_id":existing["session_id"],"run_id":existing["run_id"],
                        "operation_id":prior["operation_id"],"accepted":True,"error_type":prior.get("error_type"),
                        "window_id":self.workspace.get("session",existing["session_id"])["window_id"]}
            instruction=(session["context"]["instruction"] if request.get("action")=="continue" else request.get("instruction",""))
            if not isinstance(instruction,str):
                raise ContractError("instruction must be a string")
            # The first question is the only thing that survives a reset: regenerate re-asks it
            # after the log and every version are wiped. Later turns must not overwrite it.
            if (submission_kind=="run" and instruction and not session.get("origin")
                    and not session.get("conversation") and not session.get("versions")):
                session["origin"]={"question":instruction,"mode":session.get("mode","ordinary")}
                self.workspace.put("session",session["id"],session)
            run_id=run["id"]
            context=self.context(session,run_id,instruction)
            if request.get("action")!="continue":
                context.committed=False
            if submission_kind=="run" and request.get("action")!="continue":
                # Drafts belong to the turn that wrote them. Carrying last turn's uncommitted
                # drafts into a new question made the delivery guard ask the model to commit
                # work the user had already moved past.
                context.outputs={}
            context.request_intent=request.get("request_intent","auto")
            if context.request_intent not in ("auto","sql_fix","sql_explain"):
                raise ContractError("Unknown request_intent")
            # What the interrupted turn promised the user survives the clarification: the answer
            # to a question must not turn a SQL change into an explanation.
            if pending and pending.get("hook_type")=="coder_clarification":
                context.turn_deliverable=pending.get("turn_deliverable","")
            messages={}
            turn = None
            repository=SessionRepository(self.workspace,session["id"],run_id)
            async def publish(kind,payload):
                # A step the page should show without it being a planner tool call. Written and
                # pushed like any other event, but never fed back into the daily summary.
                event=self.workspace.event(run_id,kind,payload)
                if self.event_sink:
                    result=self.event_sink(event)
                    if hasattr(result,"__await__"):
                        await result

            async def emit(kind,payload):
                event=self.workspace.event(run_id,kind,payload)
                if kind=="message.start":
                    messages[payload["message_id"]]={"role":"assistant","content":""}
                elif kind=="message.delta":
                    messages[payload["message_id"]]["content"]+=payload.get("text","")
                if self.event_sink:
                    result=self.event_sink(event)
                    if hasattr(result,"__await__"):
                        await result
            try:
                if not request.get("session_id"):
                    window=self.workspace.get("window",session["window_id"])
                    await emit("window.created",{"window_id":window["id"],"window_name":window["name"],"session_id":session["id"]})
                turn = self.memory.begin(run, request)
                self.memory.start_worker(lambda: self.model or ModelClient(self.config))
                with CancellationToken(self.workspace,run_id) as token:
                    model=self.model or ModelClient(self.config,token,self.model_sink(run_id,(turn or {}).get("id")))
                    repository.database=DatabaseAdapter(self.config,token,session["binding"]["source_id"])
                    await emit("run.started",{"operation_id":run["operation_id"],"instruction":instruction})
                    if pending and request.get("action")!="continue":
                        action=request["action"]
                        if action=="approve_plan" and request["plan_version"]!=pending["plan_version"]:
                            raise ContractError("Plan version changed")
                        hook=build_coder_hook_registry().get(pending["hook_type"])
                        if hook is None:
                            raise ContractError("Unknown checkpoint hook")
                        mapped={"hook_action":{"answer":"answer","approve_plan":"approve","revise_plan":"revise","cancel_pending":"cancel"}[action]}
                        if action=="answer":mapped["clarification_answers"]=request["answers"]
                        if action=="approve_plan":mapped["plan_hash"]=pending["plan_hash"]
                        resolved=await hook.resolve_submission(pending,mapped,{"instruction":instruction,"phase":context.phase,
                            "confirmed":context.confirmed,"plan":SimpleNamespace(content_hash=context.plan_hash,version=context.plan_version)})
                        payload=resolved.resume_payload or {}
                        for name,value in payload.items():
                            if hasattr(context,name):setattr(context,name,value)
                        instruction=context.instruction
                        if payload.get("approve"):context.execute_plan=True
                        session=repository.session()
                        session["pending"]=None
                        self.workspace.put("session",session["id"],session)
                        repository.save_context(context)
                        context.resume_from_hook={"hook_id": pending["hook_id"], "hook_type": pending["hook_type"]}
                        if resolved.status=="cancelled":
                            await emit("hook.cancelled", {"checkpoint_id":pending["hook_id"]})
                            # A cancelled review used to end silently: the plan stayed on screen
                            # and the user could not tell whether it was still valid.
                            cancelled_id=identity("message")
                            text=i18n.t("coder_msg_plan_cancelled",context.output_lang)
                            await emit("message.start", {"message_id": cancelled_id})
                            await emit("message.delta", {"message_id": cancelled_id, "text": text})
                            await emit("message.end", {"message_id": cancelled_id, "artifact": None,
                                                       "temporary": False})
                            self.finish_run(run_id,"cancelled", execution_status="cancelled")
                            return self.complete_receipt(receipt_key,run,{"status":"cancelled",
                                "sql_version":context.sql_version,"work_records":[],"daily":self.memory.run_daily(run_id),"artifacts":[]})
                        if pending["hook_type"]=="coder_clarification":
                            await emit("clarification.resolved", {"checkpoint_id":pending["hook_id"],
                                "questions":context.clarification["questions"], "answers":context.clarification.get("answers", [])})
                        else:
                            await emit("plan.reviewed", {"plan_ref":f"plan_v{pending['plan_version']}",
                                "checkpoint_id":pending["hook_id"], "status":resolved.status,
                                "origin":pending.get("origin", "generated")})
                    try:
                        memory_context = (await asyncio.to_thread(self.memory.prepare, turn["id"], instruction)
                                          if turn else {})
                    except (ContractError, sqlite3.OperationalError, OSError) as failure:
                        logger.warning("Memory read deferred: %s", failure)
                        memory_context = {"definitions": [], "preferences": [],
                                          "current_task_messages": (turn or {}).get("messages", []),
                                          "diagnostics": [{"status": "error", "error": str(failure),
                                                           "next_action": "Retry memory search if needed; use current user instructions."}]}
                    session=repository.session()
                    snapshot=memory_context.get("definitions", [])
                    constraints=memory_context.get("query_constraints", [])
                    session["memory_refs"]=[r["id"] for r in [*snapshot, *constraints] if r.get("id")]
                    self.workspace.put("session",session["id"],session)
                    catalog=SemanticCatalog(session["semantic"],source_id=session["binding"]["source_id"],dialect=session["binding"]["dialect"])
                    catalog.schema["memory_context"]=memory_context
                    catalog.schema["business_memory"]=snapshot
                    catalog.schema["query_constraints"]=constraints
                    if turn:
                        context.conversation=self.memory.turn_index(turn["window_id"], exclude=turn["id"], scope=turn["scope"])
                    context.schema=catalog.schema
                    context.history_overview=repository.overview()
                    if request.get("input_sql_file"):
                        sql=read_text(self.input_path(request["input_sql_file"]))
                        context.commit_provenance={"origin":"import"}
                        repository.commit_sql(sql,context)
                    agent=CoderAgentSession(context,repository,emit,model,token.is_cancelled,
                                            generator=model.generate,schema_provider=catalog,
                                            memory=self.memory if turn else None)
                    if not self.config.data.get("data_access",{}).get("sampling_enabled",False):
                        agent.tools=[t for t in agent.tools if t.name!="read_sample"]
                        agent.agent.tools.pop("read_sample")
                        agent.planner.tools={t.name:t for t in agent.tools}
                    operation=self.workspace.get("operation",run["operation_id"])
                    agent.agent.history=[Step(**s) for s in operation.get("history",[])]
                    def save_history(history):
                        op=self.workspace.get("operation",run["operation_id"])
                        op["history"]=[asdict(s) for s in history]
                        self.workspace.put("operation",op["id"],op)
                        repository.save_context(context)
                    agent.agent.save_history=save_history
                    completion_exhausted=None
                    try:
                        result=await agent.agent.run(user_question=instruction,on_event=emit,
                            task_id=run_id,chat_id=session["id"],output_lang=context.output_lang)
                    except (CoderError, AgentProgressError) as failure:
                        # The turn refused to end without a delivery one time too many. That is an
                        # outcome of this run, not a crash: the user gets the reason and the SQL
                        # that was kept, exactly like a partial round.
                        if not isinstance(failure, AgentProgressError) and getattr(failure,"code","")!="CODER_COMPLETION_RETRY_EXHAUSTED":
                            raise
                        completion_exhausted=failure
                        result={"completed":False}
                    token.check()
                    # The turn changed the SQL but never committed it. Asking the model again is
                    # what produced "already updated" answers while the editor kept the old
                    # version, so the newest draft is committed here instead — no model call.
                    auto_commit_failed=False
                    auto_commit_error=""
                    if (completion_exhausted is None and not context.committed and context.permits_autocommit()
                            and not result.get("hook_pending")):
                        newest=latest_uncommitted_draft(context)
                        if newest:
                            commit_tool=next((tool for tool in agent.tools
                                              if tool.name=="commit_sql_revision"),None)
                            try:
                                if commit_tool is None:
                                    # Never a user-facing condition: the session always registers
                                    # this tool. Raise so the log carries a traceback instead of a
                                    # silent partial run.
                                    raise RuntimeError("commit_sql_revision tool missing from the coder session")
                                # Through the tool, not the bare method: the step, its arguments and
                                # its result land in the event log like any other commit.
                                await asyncio.wait_for(commit_tool(reference_id=newest[0]),timeout=60)
                            except Exception as failure:  # noqa: BLE001 — keep the draft, report the failure
                                auto_commit_failed=True
                                auto_commit_error=str(failure)
                                logger.exception("Coder auto-commit of draft %s failed",newest[0])
                            else:
                                await agent.message(i18n.t("coder_run_autocommitted",context.output_lang,
                                                           version=context.sql_version))
                    repository.save_context(context)
                    session=repository.session()
                    if request.get("action") != "continue":
                        session["conversation"].append({"role":"user","content":request.get("instruction",instruction)})
                    session["conversation"].extend(messages.values())
                    self.workspace.put("session",session["id"],session)
                    output=None
                    if request.get("output",{}).get("sql_file"):
                        if not context.sql_version:
                            raise ContractError("No SQL revision is available for requested output")
                        output_path=self.input_path(request["output"]["sql_file"])
                        output_path.parent.mkdir(parents=True,exist_ok=True)
                        output=self.export(f"sql_{session['id']}_v{context.sql_version}",output_path, kind="work_record",
                                           overwrite=request["output"].get("overwrite",False))
                    error=error_code=""
                    if result.get("hook_pending"):
                        status="pending"
                    elif completion_exhausted is not None:
                        status,error_code="partial",getattr(completion_exhausted,"code","CODER_COMPLETION_RETRY_EXHAUSTED")
                        error=str(completion_exhausted)
                        await agent.message(error)
                    elif auto_commit_failed:
                        # The turn did produce SQL, but it never became a version: say why
                        # instead of reporting it as "nothing was committed".
                        status,error_code="partial","SQL_AUTOCOMMIT_FAILED"
                        error=i18n.t("coder_run_autocommit_failed",context.output_lang,
                                     reason=auto_commit_error)
                        await agent.message(error)
                    elif context.reply_verdict=="blocked":
                        # A blocker is an answer the user can act on, but it is not a delivery.
                        status,error_code="partial","CODER_BLOCKED"
                    elif context.reply_verdict=="no_change" or (
                            context.reply_verdict and context.deliverable()=="explain"):
                        status="completed"
                    elif not context.committed and context.deliverable()!="explain":
                        # A data request without SQL did not succeed, whether or not the model
                        # produced prose. The old check only failed runs that never called reply,
                        # so "talked instead of delivering" was reported as completed.
                        status,error_code="partial","NO_SQL_COMMITTED"
                        # A round that produced no SQL is a status, not a failure: the explanation
                        # is already in the conversation, and error_code still identifies it.
                        error=""
                    else:
                        status="completed"
                    await emit("run.finished",{"status":status,"sql_version":context.sql_version,
                                               "error":error,"error_code":error_code})
                    response = {"status":status,"checkpoint":result.get("checkpoint"),
                        "sql_version":context.sql_version,"plan_version":context.plan_version,"output":output,
                        "error":error,"error_code":error_code,"auto_commit_failed":auto_commit_failed,
                        "work_records":[r["record_id"] for k in ("sql", "plan") for r in repository.revisions(k)],
                        "memory_refs":session.get("memory_refs",[])}
                    self.finish_run(run_id,status, execution_status=status, response_payload=response)
                    response.update(daily=self.memory.run_daily(run_id),
                        artifacts=[r["id"] for r in self.workspace.rows("artifact") if r.get("turn_id")== (turn or {}).get("id")])
                    return self.complete_receipt(receipt_key,run,response)
            except BaseException as error:
                status="cancelled" if isinstance(error,(CoderCancelled,KeyboardInterrupt)) else "failed"
                repository.save_context(context)
                # The code travels with the failure: without it the event only said "CoderError",
                # so neither the page nor a batch run could tell "decision unparseable" from
                # "generator fell over" — every failure looked the same and none was nameable.
                failure={"status":status,"error_type":type(error).__name__,
                         "error_code":str(getattr(error,"code","") or ""),
                         "error":str(error)[:500]}
                self.finish_run(run_id,status,error_type=type(error).__name__,
                                error_code=failure["error_code"])
                self.workspace.event(run_id,"run.failed",failure)
                error.details = {**getattr(error,"details",{}), "run_id":run_id,"session_id":session["id"],
                                 "window_id":session["window_id"],"sql_version":context.sql_version}
                raise
            finally:
                if turn:
                    try:
                        self.memory.enqueue_summary(turn["id"], recent_context=context.conversation,
                                                    memory_context=context.schema.get("memory_context", {}))
                        self.memory.start_worker(lambda: self.model or ModelClient(
                            self.config, log=self.model_sink(run_id, turn["id"])))
                    except Exception:
                        logger.exception("Task retained for memory recovery", extra={"turn_id": turn["id"]})

    def recover_daily(self, run_id):
        self.memory.recover(run_id, lambda: self.model or ModelClient(self.config))
        return self.memory.run_daily(run_id)

    def complete_receipt(self, key, run, response):
        session=self.workspace.get("session",run["session_id"])
        response={"version":2,"session_id":run["session_id"],"operation_id":run["operation_id"],"run_id":run["id"],**response,
                  "window_id":session["window_id"]}
        turn_id = self.workspace.get("run", run["id"]).get("turn_id")
        job = self.workspace.find("memory_job", turn_id or "")
        response["memory"] = {"status": (job or {}).get("status", "pending" if turn_id and response.get("status") != "pending" else "idle"),
                              "enabled": self.memory.enabled}
        row=self.workspace.get("submission",key)
        row["response"]=response
        self.workspace.put("submission",key,row)
        return response

    def resume(self, request):
        key="resume:"+request["submission_id"]
        if self.workspace.find("submission",key):
            return asyncio.run(self.arun(request,submission_kind="resume"))
        session=self.workspace.get("session",request["session_id"])
        if request["action"]=="continue":
            operation=self.workspace.get("operation",request["operation_id"])
            if operation["session_id"]!=session["id"] or operation["status"] not in ("failed","interrupted","cancelled"):
                raise ContractError("Operation is not stopped or belongs to another session")
            pending=None
        else:
            pending=session.get("pending")
            if pending is None or pending["hook_id"]!=request["checkpoint_id"]:
                raise ContractError("Checkpoint changed or was consumed")
            if pending["hook_type"]=="coder_clarification" and request["action"] not in ("answer","cancel_pending"):
                raise ContractError("Checkpoint requires an answer")
            if pending["hook_type"]=="coder_plan_review" and request["action"] not in ("approve_plan","revise_plan","cancel_pending"):
                raise ContractError("Checkpoint requires a plan review action")
        return asyncio.run(self.arun(request,submission_kind="resume",pending=pending))

    def status(self, *, run_id=None, session_id=None, after_sequence=0, limit=100, events=False):
        if run_id:
            run=self.workspace.get("run",run_id)
            session=self.workspace.get("session",run["session_id"])
            result={**run,"window_id":session["window_id"]}
            if events:
                result["events"]=self.workspace.events(run_id,after_sequence,limit)
            return result
        session=self.workspace.get("session",session_id)
        return {"session_id":session_id,"window_id":session["window_id"],"pending":session["pending"],"versions":session["versions"],
                "runs":[r for r in self.workspace.rows("run") if r["session_id"]==session_id]}

    def cancel(self, run_id):
        with self.workspace.transaction() as db:
            run=self.workspace.get("run",run_id,db)
            if run["status"]!="running":
                raise ContractError("Run is not running")
            run["cancel_requested"]=True
            self.workspace.put("run",run_id,run,db)
        return {"run_id":run_id,"status":"requested"}

    def recover(self, run_id=None, memory_index=False):
        if memory_index:
            return self.memory.reindex()
        run=self.workspace.get("run",run_id)
        with self.workspace.lock(run["session_id"]):
            paths=self.workspace.flush(run_id)
            session=self.workspace.get("session",run["session_id"])
            context=session.get("context")
            events = [e for e in self.workspace.rows("event") if e["run_id"] == run_id]
            if context:
                repository=SessionRepository(self.workspace,run["session_id"],run_id)
                for kind in ("sql","plan"):
                    version=session["versions"].get(kind,0)
                    if not version:
                        continue
                    revision=repository.revision(kind,version)
                    if revision.get("run_id")!=run_id:
                        continue
                    context[kind+"_version"]=version
                    if kind=="sql":
                        # Keep the recorded execute_plan: a plan can be approved and only partly
                        # implemented when the run crashes, and clearing it here would make the
                        # remaining approved nodes look optional on resume.
                        context.update(current_sql=revision["content"],committed=True)
                    else:
                        context.update(plan=revision["graph"],plan_hash=revision["hash"],phase="awaiting_plan_review")
                        if not session.get("pending"):
                            session["pending"]={"hook_id":identity("hook"),"hook_type":"coder_plan_review","status":"pending",
                                "plan_version":version,"plan_hash":revision["hash"],"resume_phase":"planning",
                                "session_id":session["id"],"operation_kind":"coder","origin":revision.get("origin", "generated")}
                    if kind == "sql" and revision["change_metadata"].get("origin") not in ("import", "restore"):
                        if not any(e["type"] == "work_record.committed" and e["payload"]["revision"]["id"] == revision["id"] for e in events):
                            self.workspace.event(run_id,"work_record.committed",{"revision":revision,"verification_status":"unverified"})
                    elif kind == "plan" and revision.get("origin", "generated") != "restore":
                        if not any(e["type"] == "plan.published" and e["payload"]["plan_ref"] == revision["reference_id"] for e in events):
                            self.workspace.event(run_id,"plan.published",{"plan_ref":revision["reference_id"],"version":version,
                                "checkpoint_id":session["pending"]["hook_id"],"origin":revision.get("origin", "generated"),"status":"pending_review"})
                session["context"]=context
                self.workspace.put("session",session["id"],session)
            if run["status"]=="running":
                self.finish_run(run_id,"interrupted")
            self.memory.recover(run_id, lambda: self.model or ModelClient(
                self.config, log=self.model_sink(run_id, run.get("turn_id"))))
            self.memory.reindex()
            if context:
                for batch in self.workspace.rows("memory_batch"):
                    if batch["run_id"] == run_id:
                        session["memory_refs"] = self.memory.refresh_schema(context["schema"], batch["items"])
                        context["last_memory_batch"] = batch["id"]
                self.workspace.put("session",session["id"],session)
            recovered = self.workspace.get("run", run_id)
            if recovered.get("execution_status"):
                self.finish_run(run_id, recovered["execution_status"])
            if recovered.get("response_payload"):
                for receipt in self.workspace.rows("submission"):
                    if receipt["run_id"] == run_id:
                        key = ("resume:" + receipt["request"]["submission_id"] if "submission_id" in receipt["request"]
                               else "run:" + receipt["request"]["request_id"])
                        response = {**recovered["response_payload"], "daily":self.memory.run_daily(run_id), "artifacts":
                            [r["id"] for r in self.workspace.rows("artifact") if r.get("turn_id") == recovered.get("turn_id")]}
                        self.complete_receipt(key, recovered, response)
            return {"status":"completed","run_id":run_id,"window_id":session["window_id"],"repaired_paths":paths,
                    "operation_status":self.workspace.get("run",run_id)["status"]}

    def history(self, session_id, kind="sql", version=None):
        repository=SessionRepository(self.workspace,session_id)
        self.workspace.get("session",session_id)
        return repository.revision(kind,version) if version else [repository.index(r) for r in repository.revisions(kind)]

    def import_file(self, session_id, kind, path):
        with self.workspace.lock(session_id):
            session=self.workspace.get("session",session_id)
            run=self.start_run(session_id,"import")
            repository=SessionRepository(self.workspace,session_id,run["id"])
            context=self.context(session,run["id"],"import")
            if kind=="semantic":
                if session.get("pending"):
                    raise ContractError("Resolve pending decision before replacing semantic context")
                catalog=SemanticCatalog.from_file(path,dialect=session["binding"]["dialect"])
                if catalog.source_id!=session["binding"]["source_id"]:
                    raise ContractError("Imported semantic source_id changed",
                                        declared=catalog.source_id, expected=session["binding"]["source_id"])
                session["semantic"]=catalog.document
                session["semantic_revision"]=session.get("semantic_revision",1)+1
                session["context"]=None
                self.workspace.put("session",session_id,session)
                result={"semantic_revision":session["semantic_revision"]}
            else:
                context.commit_provenance={"origin":"import"}
                result=repository.commit_sql(read_text(path),context)
            self.finish_run(run["id"],"completed")
            self.workspace.event(run["id"],"work_record.imported",{"kind":kind,"version":result.get("version")})
            return result

    def restore(self, session_id, kind, version):
        with self.workspace.lock(session_id):
            session=self.workspace.get("session",session_id)
            run=self.start_run(session_id,"restore")
            repository=SessionRepository(self.workspace,session_id,run["id"])
            context=self.context(session,run["id"],f"restore {kind} v{version}")
            original=repository.revision(kind,version)
            context.commit_provenance={"origin":"restore","source_refs":[original["reference_id"]]}
            result=repository.commit(kind,original["content"],context,original.get("graph"))
            if kind=="sql":
                context.current_sql,context.sql_version=result["content"],result["version"]
                repository.save_context(context)
            else:
                checkpoint={"hook_id":identity("hook"),"hook_type":"coder_plan_review","status":"pending",
                            "plan_version":result["version"],"plan_hash":result["hash"],"resume_phase":"planning","origin":"restore"}
                context.plan,context.plan_version,context.plan_hash=result["graph"],result["version"],result["hash"]
                repository.set_pending(checkpoint,context)
                result["checkpoint"]=checkpoint
            self.finish_run(run["id"],"pending" if kind=="plan" else "completed")
            self.workspace.event(run["id"],"work_record.restored",{"kind":kind,"version":result["version"]})
            return result

    def regenerate(self, window_id, action="rerun", question=None, keep_memory=False):
        """Reset one window to the state before its first question, keeping its identity.

        This is the only way out when the SQL went wrong or the conversation is built on a wrong
        premise: restore can only return to a version that is itself part of the mess, and a new
        window would drop the window's binding, name and memory path. Irreversible on purpose —
        keeping an archive would keep the log the user is trying to escape — so the only guard is
        the confirmation in front of it.

        Returns the request to run (rerun) or None (blank). The caller starts the run, so the
        existing event stream stays the only execution path and this method never holds the session
        lock while a run is starting.
        """
        if action not in {"rerun","blank"}:
            raise ContractError("action must be rerun or blank",code="REGENERATE_ACTION_INVALID")
        window=self.workspace.get("window",window_id)
        session_id=window["session_id"]
        text=str(question or "").strip()
        if len(text)>12000:
            raise ContractError("content must contain 1 to 12000 characters",code="REGENERATE_QUESTION_TOO_LONG")
        with self.workspace.lock(session_id):
            session=self.workspace.get("session",session_id)
            running=[run for run in self.workspace.rows("run")
                     if run["session_id"]==session_id and run["status"]=="running"]
            if running:
                # A crashed run keeps status=running until `coder recover` finishes it; doing pid
                # probing here would be a second, weaker liveness check.
                raise ContractError("An agent is still running; stop it or wait for completion",
                                    code="REGENERATE_RUN_ACTIVE",
                                    run_id=running[-1]["id"],
                                    fix=f"coder cancel --run {running[-1]['id']}")
            origin=session.get("origin") or {}
            turns=[turn for turn in self.workspace.rows("turn") if turn["session_id"]==session_id]
            first_question=str(origin.get("question") or "").strip()
            if not first_question:
                first=next((item for item in session.get("conversation") or [] if item.get("role")=="user"),None)
                first_question=str((first or {}).get("content") or "").strip()
            if not first_question and turns:
                first_question=str(sorted(turns,key=lambda turn:turn["started_at"])[0].get("user_input") or "").strip()
            mode=str(origin.get("mode") or session.get("mode") or "ordinary")
            question=text or first_question
            if action=="rerun" and not question:
                raise ContractError("This workspace has no first question to regenerate",
                                    code="REGENERATE_NO_ORIGIN")
            deleted=self._purge_window(window,session,turns,
                                       {"question":question,"mode":mode} if action=="rerun" else None)
        if action=="blank":
            return {"reset":True,"started":False,"session_id":session_id,"window_id":window_id,
                    "deleted":deleted,"request":None}
        return {"reset":True,"started":True,"session_id":session_id,"window_id":window_id,
                "deleted":deleted,
                "request":{"request_id":identity("request"),"session_id":session_id,
                           "instruction":question,"mode":mode}}

    def _purge_window(self, window, session, turns, origin):
        """Delete the conversation, versions and run bookkeeping of one window, in one transaction.

        Every kind here is read back into a prompt or a UI replay, so leaving one behind makes the
        reset reappear from another direction: `operation.history` feeds the next run's planner
        history, `turn` feeds memory.prepare, `event` feeds the timeline.
        """
        session_id,window_id=session["id"],window["id"]
        run_ids={run["id"] for run in self.workspace.rows("run") if run["session_id"]==session_id}
        revisions=[row for row in self.workspace.rows("revision") if row["session_id"]==session_id]
        messages=len(session.get("conversation") or [])
        doomed,records=[],[]
        with self.workspace.transaction() as db:
            for kind,key,data in db.execute("SELECT kind,id,data FROM records").fetchall():
                if kind not in {"revision","event","run","operation","submission","turn",
                                "daily_append","daily_file","memory_batch","outbox","work_record","memory_job","task_summary"}:
                    continue
                payload=json.loads(data)
                if not isinstance(payload,dict):
                    continue
                if kind == "memory_job" and payload.get("turn", {}).get("window_id") == window_id:
                    doomed.append((kind, key))
                    continue
                if (payload.get("session_id")==session_id or payload.get("run_id") in run_ids
                        or kind=="daily_file" and payload.get("window_id")==window_id):
                    doomed.append((kind,key))
                    if kind=="work_record":
                        records.append(key)
            for kind,key in doomed:
                db.execute("DELETE FROM records WHERE kind=? AND id=?",(kind,key))
            for record_id in records:
                db.execute("DELETE FROM records WHERE kind='reference' AND id=?",(record_id,))
            session=self.workspace.get("session",session_id,db)
            session.update(versions={},conversation=[],context=None,pending=None,memory_refs=[])
            if origin is None:
                session.pop("origin",None)
            else:
                session["origin"]=origin
            self.workspace.put("session",session_id,session,db)
        # Files are derived from the rows; deleting them afterwards can only leave an orphan that
        # nothing indexes, never a row pointing at a missing file.
        for folder in ("records/sql","records/plans"):
            directory=self.workspace.internal_path(folder)
            if directory.is_dir():
                for path in directory.glob(f"*{session_id}*"):
                    path.unlink(missing_ok=True)
        daily=self.workspace.internal_path(f"memory/{session['scope']['source_id']}/{window['name']}")
        if daily.is_dir():
            # Only this window's daily summaries: the <day>/ subdirectories hold long-lived
            # records, which purge_window decides about separately.
            for path in daily.glob("*.md"):
                path.unlink(missing_ok=True)
        return {"revisions":len(revisions),"runs":len(run_ids),"turns":len(turns),"messages":messages}

    def export(self, reference_id, output, *, kind="work_record", overwrite=False, newline="lf"):
        if kind not in ("work_record", "artifact"):
            raise ContractError("Export requires a work_record or artifact reference")
        record=self.workspace.get(kind,reference_id)
        source=self.workspace.internal_path(record["path"])
        content=read_text(source)
        content=content.replace("\r\n","\n")
        if newline=="crlf":
            content=content.replace("\n","\r\n")
        path=Path(output).resolve()
        with path.open("wb" if overwrite else "xb") as target:
            target.write(content.encode("utf-8"))
        return {"status":"completed","reference_id":reference_id,"kind":kind,"path":str(path)}

    def debug(self, *, sql_file=None, session_id=None, semantic_file=None, sql_version=None, list_segments=False,
              preview=False, ctes=None, branches=None, selection=None, main=False, results="last",
              params=None, row_limit=None, timeout=None):
        if bool(sql_file)==bool(session_id):
            raise ContractError("Choose a SQL file or a session")
        if session_id:
            session=self.workspace.get("session",session_id)
            self.check_binding(session)
            binding=session["binding"]
            if semantic_file is not None:
                declared=SemanticCatalog.from_file(self.input_path(semantic_file))
                if declared.source_id!=binding["source_id"]:
                    raise ContractError("Semantic file belongs to another database",
                                        declared=declared.source_id, expected=binding["source_id"])
            version=sql_version or session["versions"].get("sql")
            sql=SessionRepository(self.workspace,session_id).revision("sql",version)["content"]
        else:
            # No session, so the database comes from the semantic file's own source_id; never guessed.
            if semantic_file is None:
                raise ContractError("SQL file debug requires --semantic so its database can be resolved")
            declared=SemanticCatalog.from_file(self.input_path(semantic_file))
            binding=self.config.binding(declared.source_id)
            sql=read_text(sql_file)
            version=None
        if list_segments:
            if any((preview,ctes,branches,selection,main,params,row_limit,timeout)):
                raise ContractError("list-segments cannot be combined with targeting or execution options")
            return scan_sql_segments(sql)
        targets=build_targets(sql,ctes=ctes,branches=branches,selection=selection,main=main,results=results)
        dialect=binding["dialect"]
        for target in targets:
            # MySQL pyformat placeholders are checked after driver binding in
            # DatabaseAdapter, before execution. Preview retains source SQL.
            if dialect != "mysql" or params is None:
                readonly_query(target["sql"],dialect)
        if preview:
            return {"status":"completed","sql_version":version,"targets":targets}
        # Standalone file debug gets its own persistent session without invoking a model.
        if not session_id:
            session=self.persist_identity({"version":1,"versions":{},"pending":None,
                "context":None,"conversation":[],"binding":binding,"scope":self.config.scope(binding["source_id"]),
                "mode":"ordinary","coding_profile":"general","language":"chinese","semantic":None})
            session_id=session["id"]
        evidence={"version":1,"id":identity("debug"),"session_id":session_id,"sql_version":version,"targets":targets,"results":[]}
        with self.workspace.lock(session_id):
            run=self.start_run(session_id,"debug")
            try:
                with CancellationToken(self.workspace,run["id"]) as token:
                    database=DatabaseAdapter(self.config,token,binding["source_id"])
                    for target in targets:
                        result=database.query(target["sql"],params,row_limit=row_limit,timeout=timeout)
                        evidence["results"].append({"target":target["name"],**result})
                        self.workspace.event(run["id"],"debug.result",{"evidence_id":evidence["id"],"target":target["name"],"returned":result["returned"]})
                evidence["status"]="completed"
                self.finish_run(run["id"],"completed")
            except BaseException as error:
                evidence.update(status="failed",partial=bool(evidence["results"]),error_type=type(error).__name__)
                self.finish_run(run["id"],"failed",evidence_id=evidence["id"])
                if hasattr(error,"details"):
                    error.details.update(evidence_id=evidence["id"],partial=evidence["results"],sql_version=version)
                raise
            finally:
                self.workspace.queue_file(run["id"],f"records/debug/{evidence['id']}.json",dumps(evidence),
                    record_id=evidence["id"],registry="work_record",kind="debug",
                    metadata={"session_id":session_id,"run_id":run["id"],"sql_version":version})
                self.workspace.flush(run["id"])
        return evidence
