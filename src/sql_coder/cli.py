import argparse
import json
import io
import os
from pathlib import Path
import sys
import traceback
import yaml
from filelock import Timeout as LockTimeout
from .config import RuntimeConfig
from .providers import canonical_provider
from .errors import ContractError, DatabaseError, ModelError
from .core.sql_coder_contracts import CoderError
from .core.sql_coder_engine import CoderCancelled
from .store import identity, dumps
from .serialization import json_default
from .files import publish_text
from .i18n import i18n


COMMANDS=("scan","chat","run","resume","regenerate","status","cancel","debug","history","restore","import","export","recover","memory show","memory forget")


def parser():
    root=argparse.ArgumentParser(prog="coder",description="Independent local SQL Coder")
    root.add_argument("--version",action="version",version="sql-coder-cli 0.2.0")
    commands=root.add_subparsers(dest="command")
    common=argparse.ArgumentParser(add_help=False)
    common.add_argument("--config")
    common.add_argument("--workspace")
    common.add_argument("--format",choices=("text","json","jsonl"),default="json")
    def command(name):
        return commands.add_parser(name,parents=[common])
    p=command("scan")
    p.add_argument("--output",required=True)
    p.add_argument("--database")
    p.add_argument("--schema",action="append")
    p.add_argument("--table",action="append")
    p.add_argument("--sample-rows",type=int,default=None)
    p.add_argument("--enrich",action="store_true")
    p.add_argument("--overwrite",action="store_true")
    for name in ("run","chat"):
        p=command(name)
        if name=="chat":p.set_defaults(format="text")
        if name=="run":
            p.add_argument("instruction",nargs="?")
            p.add_argument("--request")
        p.add_argument("--window",required=name=="chat")
        p.add_argument("--semantic")
        p.add_argument("--mode",choices=("ordinary","plan"))
        p.add_argument("--coding-profile",choices=("general","sp"))
        p.add_argument("--language",choices=("chinese","english"))
    p=command("resume")
    p.add_argument("--request",required=True)
    p=command("regenerate")
    p.add_argument("--window",required=True)
    p.add_argument("--request")
    action=p.add_mutually_exclusive_group()
    action.add_argument("--blank",action="store_true",help="wipe the window without re-running its first question")
    action.add_argument("--question",help="question for the rerun; defaults to this window's first question")
    p.add_argument("--keep-memory",action="store_true",help="keep the business definitions this window wrote")
    p=command("status")
    selector=p.add_mutually_exclusive_group(required=True)
    selector.add_argument("--run")
    selector.add_argument("--session")
    p.add_argument("--events",action="store_true")
    p.add_argument("--after-sequence",type=int,default=0)
    p.add_argument("--limit",type=int,default=100)
    p=command("cancel")
    p.add_argument("--run",required=True)
    p=command("debug")
    selector=p.add_mutually_exclusive_group(required=True)
    selector.add_argument("--sql-file")
    selector.add_argument("--session")
    p.add_argument("--semantic")
    p.add_argument("--sql-version",type=int)
    selector=p.add_mutually_exclusive_group()
    selector.add_argument("--cte",action="append")
    selector.add_argument("--branch",type=int,action="append")
    selector.add_argument("--range")
    selector.add_argument("--main",action="store_true")
    p.add_argument("--list-segments",action="store_true")
    p.add_argument("--preview",action="store_true")
    p.add_argument("--results",choices=("last","all"),default="last")
    p.add_argument("--params")
    p.add_argument("--row-limit",type=int)
    p.add_argument("--timeout-seconds",type=float)
    p=command("history")
    p.add_argument("--session",required=True)
    p.add_argument("--kind",choices=("sql","plan"),default="sql")
    p.add_argument("--version",type=int)
    p=command("restore")
    p.add_argument("--session",required=True)
    p.add_argument("--kind",choices=("sql","plan"),required=True)
    p.add_argument("--version",type=int,required=True)
    p=command("import")
    p.add_argument("--session",required=True)
    p.add_argument("--kind",choices=("sql","semantic"),required=True)
    p.add_argument("--input",required=True)
    p=command("export")
    selector=p.add_mutually_exclusive_group(required=True)
    selector.add_argument("--artifact")
    selector.add_argument("--record")
    p.add_argument("--output",required=True)
    p.add_argument("--overwrite",action="store_true")
    p.add_argument("--newline",choices=("lf","crlf"),default="lf")
    p=command("recover")
    selector=p.add_mutually_exclusive_group(required=True)
    selector.add_argument("--run")
    selector.add_argument("--memory-index",action="store_true")
    p=commands.add_parser("memory")
    sub=p.add_subparsers(dest="memory_command",required=True)
    p=sub.add_parser("show",parents=[common])
    p.add_argument("--id")
    p.add_argument("--database")
    p.add_argument("--type",choices=("daily","definition","preference","data_experience","troubleshooting","constraint","artifact"))
    p.add_argument("--query")
    selector=p.add_mutually_exclusive_group()
    selector.add_argument("--history",action="store_true")
    selector.add_argument("--revision")
    p.add_argument("--as-of")
    p.add_argument("--known-at")
    p.add_argument("--date-from")
    p.add_argument("--date-to")
    p.add_argument("--supports",action="store_true")
    p=sub.add_parser("forget",parents=[common])
    p.add_argument("--database")
    selector=p.add_mutually_exclusive_group(required=True)
    selector.add_argument("--id")
    selector.add_argument("--request")
    return root


def request_file(path):
    from .runtime import read_text
    value=json.loads(sys.stdin.read() if path=="-" else read_text(path))
    if not isinstance(value,dict):
        raise ContractError("Request must be one JSON object")
    return value


LLM_ENV={"CODER_LLM_PROVIDER":"provider","CODER_LLM_MODEL":"model",
         "CODER_LLM_BASE_URL":"base_url","CODER_LLM_API_KEY":"api_key"}

def apply_llm_env(config):
    """Let the model service be pointed at a provider without editing the YAML.

    A declared provider owns the base URL, so an inherited `base_url` from the file (possibly for a
    different vendor) is dropped unless CODER_LLM_BASE_URL asks for one explicitly.
    """
    llm=config.data.setdefault("llm",{})
    provider=canonical_provider(os.environ.get("CODER_LLM_PROVIDER"))
    if provider and provider!="generic" and not os.environ.get("CODER_LLM_BASE_URL"):
        llm.pop("base_url",None)
    for name,key in LLM_ENV.items():
        value=os.environ.get(name)
        if value:
            llm[key]=value
    return config

def configuration(args, required=False):
    path=args.config or os.environ.get("CODER_CONFIG")
    if path:
        config=apply_llm_env(RuntimeConfig.load(path))
        if args.workspace:
            config.data["runtime"]["workspace"]=str(Path(args.workspace).resolve())
        return config
    if required:
        raise ContractError("Provide --config or CODER_CONFIG")
    if not args.workspace:
        raise ContractError("Provide --workspace or runtime config")
    return None


def dispatch(args):
    from .runtime import CoderApplication
    from .scanner import scan
    from .semantic import SemanticCatalog
    if args.command=="debug" and args.sql_file and args.list_segments:
        if any((args.preview,args.cte,args.branch,args.range,args.main,args.params)) or any(
                value is not None for value in (args.sql_version,args.row_limit,args.timeout_seconds)):
            raise ContractError("list-segments cannot be combined with targeting or execution options")
        from .runtime import read_text
        from .segments import scan_sql_segments
        return scan_sql_segments(read_text(args.sql_file))
    config=configuration(args,args.command in ("run","resume","chat","regenerate","scan","debug"))
    if args.format=="jsonl" and args.command not in ("run","resume","regenerate","scan","debug","recover"):
        raise ContractError("This command does not support jsonl")
    if args.command=="scan":
        if args.sample_rows is not None and args.sample_rows<0:
            raise ContractError("sample-rows must be nonnegative")
        document=scan(config,database=args.database,schemas=args.schema,tables=args.table,sample_rows=args.sample_rows,enrich=args.enrich)
        path=Path(args.output).resolve()
        publish_text(path,yaml.safe_dump(document,allow_unicode=True,sort_keys=False),overwrite=args.overwrite)
        return {"status":"completed","output":str(path),"tables":len(document["semantic_model"]["tables"])}
    app=CoderApplication(config) if config else CoderApplication.offline(args.workspace)
    if args.format=="jsonl":
        app.event_sink=lambda event:print(dumps(event),flush=True)
    name=args.command
    if name=="chat" and args.format!="text":
        raise ContractError("chat supports text output only")
    if name=="run":
        if args.request:
            if args.instruction is not None or any((args.window,args.semantic,args.mode,args.coding_profile,args.language)):
                raise ContractError("--request cannot be combined with CLI business fields")
            request=request_file(args.request)
        else:
            if args.instruction is None or not args.window:
                raise ContractError("run needs an instruction and --window")
            request={"request_id":identity("request"),"instruction":args.instruction}
            for source,target in (("mode","mode"),
                                  ("coding_profile","coding_profile"),("language","language")):
                value=getattr(args,source)
                if value is not None:
                    request[target]=value
            existing=app.window_session_by_name(args.window)
            if existing:
                request["session_id"]=existing["id"]
                if args.semantic:
                    # A session is bound to one database for its whole life. Ignoring a semantic
                    # file that names another database would keep answering against the old one
                    # while the caller believes it switched, so this is a hard stop.
                    declared=SemanticCatalog.from_file(Path(args.semantic).resolve())
                    bound=app.workspace.get("session",existing["id"])["binding"]["source_id"]
                    if declared.source_id!=bound:
                        raise ContractError("Semantic file belongs to another database",
                                            declared=declared.source_id,expected=bound)
                    print(i18n.t("coder_window_semantic_ignored",args.language or "chinese",window=args.window),file=sys.stderr)
            elif args.semantic:
                request["semantic_file"]=str(Path(args.semantic).resolve())
                request["window_name"]=args.window
            else:
                raise ContractError(f"Window '{args.window}' does not exist; add --semantic to create it")
        return app.run(request)
    if name=="resume":
        return app.resume(request_file(args.request))
    if name=="regenerate":
        window=app.window_by_name(args.window)
        if window is None:
            raise ContractError(f"Window '{args.window}' does not exist",code="WINDOW_NOT_FOUND")
        body=request_file(args.request) if args.request else {}
        if body and any((args.blank,args.question,args.keep_memory)):
            raise ContractError("--request cannot be combined with --blank/--question/--keep-memory")
        outcome=app.regenerate(window["id"],
            action=body.get("action") or ("blank" if args.blank else "rerun"),
            question=body.get("question") if body else args.question,
            keep_memory=bool(body.get("keep_memory") or args.keep_memory))
        request=outcome.pop("request")
        # A rerun is an ordinary run once the window is clean; the caller starts it here so the
        # CLI keeps one execution path (and one event stream) for both.
        return {**outcome,**app.run(request)} if request else outcome
    if name=="chat":
        return chat(app,args)
    if name=="status":
        return app.status(run_id=args.run,session_id=args.session,events=args.events,after_sequence=args.after_sequence,limit=args.limit)
    if name=="cancel":
        return app.cancel(args.run)
    if name=="debug":
        if args.sql_version is not None and not args.session:
            raise ContractError("sql-version requires session")
        for value in (args.row_limit,args.timeout_seconds):
            if value is not None and value<=0:
                raise ContractError("Resource limits must be positive")
        return app.debug(sql_file=args.sql_file,session_id=args.session,
            semantic_file=str(Path(args.semantic).resolve()) if args.semantic else None,sql_version=args.sql_version,
            list_segments=args.list_segments,preview=args.preview,ctes=args.cte,branches=args.branch,
            selection=args.range,main=args.main,results=args.results,params=request_file(args.params) if args.params else None,
            row_limit=args.row_limit,timeout=args.timeout_seconds)
    if name=="history":
        return app.history(args.session,args.kind,args.version)
    if name=="restore":
        return app.restore(args.session,args.kind,args.version)
    if name=="import":
        return app.import_file(args.session,args.kind,Path(args.input).resolve())
    if name=="export":
        return app.export(args.artifact or args.record,args.output,kind="artifact" if args.artifact else "work_record",
                          overwrite=args.overwrite,newline=args.newline)
    if name=="recover":
        return app.recover(args.run,args.memory_index)
    if name=="memory" and args.memory_command=="show":
        if (args.history or args.revision) and not args.id or args.id and (args.type or args.query):
            raise ContractError("Memory selection options conflict")
        if args.history and (args.as_of or args.known_at or args.date_from or args.date_to):
            raise ContractError("history and point-in-time views are mutually exclusive")
        if args.supports and not args.id:
            raise ContractError("--supports requires --id")
        return app.memory.show(args.id,query=args.query,kind=args.type,history=args.history,database=args.database,
            revision=args.revision,as_of=args.as_of,known_at=args.known_at,date_from=args.date_from,date_to=args.date_to,
            include_supports=args.supports)
    if name=="memory" and args.memory_command=="forget":
        payload = request_file(args.request) if args.request else {"id": args.id}
        return app.memory.forget(payload["id"], database=payload.get("database", args.database))
    raise ContractError("Unknown command")


def clarification(checkpoint,lang):
    print()
    answers=[]
    for index,question in enumerate(checkpoint["questions"],1):
        options=question.get("options",[])
        recommended=next((o for o in options if o["id"]==question.get("recommended_option_id")),None)
        print(f"{index}. {question['title']}")
        if question.get("description"):
            print("   "+question["description"])
        for number,option in enumerate(options,1):
            mark=i18n.t("coder_clarify_recommended",lang) if recommended and option["id"]==recommended["id"] else ""
            print(f"   {number}. {option['label']}{mark}")
        prompt=("coder_clarify_prompt_manual" if not options else
                "coder_clarify_prompt_recommended" if recommended else "coder_clarify_prompt")
        while True:
            raw=input(i18n.t(prompt,lang)).strip()
            if not raw:
                if recommended:
                    answers.append({"question_id":question["id"],"answer_type":"choice","option_id":recommended["id"]})
                    break
                print(i18n.t("coder_clarify_answer_required",lang))
                continue
            chosen=next((o for o in options if o["id"]==raw),None)
            if chosen is None and raw.isdigit() and 1<=int(raw)<=len(options):
                chosen=options[int(raw)-1]
            if chosen:
                answers.append({"question_id":question["id"],"answer_type":"choice","option_id":chosen["id"]})
                break
            if raw.isdigit() and options:
                print(i18n.t("coder_clarify_option_required",lang,count=len(options)))
                continue
            answers.append({"question_id":question["id"],"answer_type":"manual","text":raw})
            break
        print()
    return answers


def chat(app,args):
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise ContractError("chat requires a TTY; use run/resume")
    lang=args.language or "chinese"
    window=None
    session=None
    pending=None
    existing=app.window_session_by_name(args.window)
    if existing:
        session=existing["id"]
        pending=existing.get("pending")
        window=existing["window_id"]
        if args.semantic:
            print(i18n.t("coder_window_semantic_ignored",lang,window=args.window))
        print(f"window: {window}")
    elif not args.semantic:
        raise ContractError(f"Window '{args.window}' does not exist; add --semantic to create it")
    def sink(event):
        nonlocal window
        if event["type"]=="message.delta":
            print(event["payload"].get("text",""),end="",flush=True)
        elif event["type"]=="window.created":
            window=event["payload"]["window_id"]
            print(f"window: {window}")
    app.event_sink=sink
    def resolve(response):
        nonlocal session
        session=response["session_id"]
        while response["status"]=="pending":
            checkpoint=response["checkpoint"]
            reply={"submission_id":identity("submission"),"session_id":session,"checkpoint_id":checkpoint["hook_id"]}
            if checkpoint["hook_type"]=="coder_plan_review":
                lang=checkpoint.get("output_lang") or args.language or "chinese"
                while True:
                    choice=input(i18n.t("coder_clarify_prompt_recommended",lang)).strip()
                    if choice in ("","1"):
                        reply.update(action="approve_plan",plan_version=checkpoint["plan_version"])
                        break
                    if choice=="2":
                        instruction=input(i18n.t("coder_plan_review_instruction",lang)).strip()
                        if instruction:
                            reply.update(action="revise_plan",instruction=instruction)
                            break
                        print(i18n.t("coder_plan_review_instruction_required",lang))
                        continue
                    print(i18n.t("coder_clarify_option_required",lang,count=2))
            else:
                answers=clarification(checkpoint,checkpoint.get("output_lang") or args.language or "chinese")
                reply.update(action="answer",answers=answers)
            response=app.resume(reply)
        return session
    try:
        if pending:
            resolve({"status":"pending","session_id":session,"checkpoint":pending})
        while True:
            text=input("\ncoder> ")
            if text==":quit":
                return {"status":"completed","session_id":session,"window_id":window}
            request={"request_id":identity("request"),"instruction":text}
            if session:
                request["session_id"]=session
            else:
                request["semantic_file"]=str(Path(args.semantic).resolve())
                request["window_name"]=args.window
                for name in ("mode","coding_profile","language"):
                    if getattr(args,name):request[name]=getattr(args,name)
            resolve(app.run(request))
    except EOFError:
        return {"status":"completed","session_id":session,"window_id":window}


def main(argv=None):
    for stream in (sys.stdin,sys.stdout,sys.stderr):
        if isinstance(stream,io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8",errors="strict")
    command_parser=parser()
    args=command_parser.parse_args(argv)
    if not args.command:
        command_parser.print_help()
        return 0
    try:
        result=dispatch(args)
        print(dumps({"type":"result","result":result}) if args.format=="jsonl" else
              json.dumps(result,ensure_ascii=False,indent=2,default=json_default),flush=True)
        if isinstance(result,dict) and result.get("status")=="partial":
            return 5
        if isinstance(result,dict) and result.get("status")=="failed":
            return 1
        if isinstance(result,dict) and result.get("status")=="cancelled":
            return 130
        return 3 if isinstance(result,dict) and (result.get("status") in ("pending","accepted","running") or result.get("checkpoint")) else 0
    except (ContractError,CoderError,LockTimeout,json.JSONDecodeError,yaml.YAMLError) as error:
        traceback.print_exc()
        print(dumps({"status":"failed","error_type":type(error).__name__,"code":getattr(error,"code","INVALID_REQUEST"),"error":str(error)}))
        return 2
    except (ModelError,DatabaseError) as error:
        traceback.print_exc()
        print(dumps({"status":"failed","error_type":type(error).__name__,"error":str(error),"details":getattr(error,"details",{})}))
        return 4
    except OSError as error:
        traceback.print_exc()
        print(dumps({"status":"failed","error_type":type(error).__name__,"error":str(error)}))
        return 5
    except (KeyboardInterrupt,CoderCancelled):
        traceback.print_exc()
        return 130
    finally:
        from .memory import MemoryCoordinator
        MemoryCoordinator.drain_workers()
