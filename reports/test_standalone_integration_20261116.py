"""Behavioral regressions for migration boundaries; no live credentials required."""
from pathlib import Path
from contextlib import closing
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch
import unittest
import yaml
from sql_coder import RuntimeConfig, CoderApplication
from sql_coder.scanner import scan
from sql_coder.database import DatabaseAdapter
from sql_coder.debug import build_targets
from sql_coder.errors import ContractError, DatabaseError
from sql_coder.store import SessionRepository

ROOT=Path(__file__).resolve().parents[1]


def action(tool, **args):
    return {"summary":"fixture action","action":{"tool":tool,"args":args}}


class ScriptedModel:
    def __init__(self, steps, changes=None):
        self.steps=list(steps)
        if changes:
            operations=[{"op":"add","collection":"memory","record":{
                **{k:v for k,v in change.items() if k not in ("id","action")},"logical_id":change["id"]}} for change in changes]
            self.steps.insert(0,action("update_memory",operations=operations))
        self.calls=0

    def json(self, system, payload, *args):
        self.calls+=1
        if system.startswith("Select relevant business"):
            return {"definitions": [r for r in payload["longterm"] + payload["artifact"] if r["type"] == "definition"],
                    "query_constraints": [r for r in payload["artifact"] if r["type"] == "constraint"]}
        if system.startswith("Distill this completed user interaction"):
            return {"daily_entry":{"final_result":"模型生成的业务摘要。"}}
        return self.steps.pop(0)

    def stream(self, system, payload, **kwargs):
        self.calls+=1
        text="```sql\nSELECT SUM(amount) AS total FROM main.orders\n```" if "complete SQL" in system else "完成。"
        yield ("content",text) if kwargs.get("yield_reasoning") else text

    def generate(self, contract, schema):
        self.calls+=1
        return "SELECT SUM(amount) AS total FROM main.orders"


def generation_steps():
    return [action("read_schema"),action("generate_sql",question="统计总额",node_id="q1"),
            action("commit_sql_revision",reference_id="q1"),action("reply",instruction="说明结果")]


class Integration(unittest.TestCase):
    def setUp(self):
        output=ROOT/"reports/verification_output"
        output.mkdir(exist_ok=True)
        self.temp=tempfile.TemporaryDirectory(dir=output)
        self.base=Path(self.temp.name)
        self.db=self.base/"business.sqlite"
        with closing(sqlite3.connect(self.db)) as db:
            db.executescript("CREATE TABLE orders(id INTEGER PRIMARY KEY, amount NUMERIC);"
                "CREATE TABLE items(id INTEGER PRIMARY KEY,order_id INTEGER REFERENCES orders(id));"
                "INSERT INTO orders VALUES(1,100),(2,50); INSERT INTO items VALUES(1,1),(2,1);")
            db.commit()
        self.config=RuntimeConfig({"version":1,"database":{"source_id":"business","dialect":"sqlite","driver":"sqlite3","path":str(self.db)},
            "runtime":{"workspace":str(self.base/"work"),"language":"chinese"},
            "memory":{"enabled":True,"project_id":"fixture","actor_id":"tester","timezone":"Asia/Shanghai"},
            "data_access":{"sampling_enabled":False,"max_rows":100,"max_result_bytes":1048576}},self.base)
        self.semantic=self.base/"semantic.yaml"
        self.semantic.write_text(yaml.safe_dump(scan(self.config),allow_unicode=True),encoding="utf-8")

    def tearDown(self):
        self.temp.cleanup()

    def app(self, model):
        return CoderApplication(self.config,model=model)

    def request(self, **extra):
        return {"request_id":"request-1","semantic_file":str(self.semantic),"instruction":"  统计总额  ",**extra}

    def test_generation_persistence_history_restore_export_and_offline_cli(self):
        app=self.app(ScriptedModel(generation_steps()))
        request=self.request()
        result=app.run(request)
        self.assertEqual(result["status"],"completed")
        self.assertEqual(result["sql_version"],1)
        replay=app.run(request)
        self.assertEqual(replay,result)
        repository=SessionRepository(app.workspace,result["session_id"])
        self.assertEqual(len(repository.revisions()),1)
        restored=app.restore(result["session_id"],"sql",1)
        self.assertEqual(restored["version"],2)
        export=self.base/"output.sql"
        app.export(restored["record_id"],export)
        self.assertIn("SUM(amount)",export.read_text(encoding="utf-8"))
        with self.assertRaises(FileExistsError):app.export(restored["record_id"],export)
        process=subprocess.run([sys.executable,"-m","sql_coder","status","--workspace",str(self.config.workspace),"--session",result["session_id"]],capture_output=True,text=True,encoding="utf-8")
        self.assertEqual(process.returncode,0,process.stderr)
        self.assertEqual(json.loads(process.stdout)["versions"]["sql"],2)
        turns=app.memory.show(kind="daily")
        turn=app.memory.show(turns[0]["id"])
        raw=app.workspace.get("submission",turn["submission_key"])["request"]
        self.assertEqual(raw["instruction"],"  统计总额  ")
        self.assertTrue(list((self.config.workspace/"memory/business").rglob("????-??-??.md")))
        self.assertTrue((self.config.workspace/"memory/business/memory.md").exists())

    def test_cte_dependency_union_crlf_and_readonly_execution(self):
        sql="WITH a AS (SELECT * FROM main.orders),\r\nb AS (SELECT SUM(amount) AS total FROM a)\r\nSELECT * FROM b"
        path=self.base/"query.sql"
        path.write_bytes(sql.encode())
        app=self.app(ScriptedModel([]))
        result=app.debug(sql_file=path,semantic_file=str(self.semantic),ctes=["b"])
        self.assertEqual(result["results"][0]["rows"],[{"total":150}])
        preview=app.debug(sql_file=path,semantic_file=str(self.semantic),ctes=["b"],preview=True)
        self.assertIn("a AS",preview["targets"][0]["sql"])
        branches=build_targets("WITH a AS (SELECT 1 n) SELECT n FROM a UNION ALL SELECT 2",branches=[1])
        self.assertIn("WITH a AS",branches[0]["sql"])
        with self.assertRaises(ContractError):DatabaseAdapter(self.config).query("DELETE FROM orders")
        with self.assertRaises(DatabaseError):DatabaseAdapter(self.config).query("SELECT :missing")
        self.assertEqual(DatabaseAdapter(self.config).query("SELECT * FROM orders",row_limit=1)["truncated"],True)

    def test_clarification_resume_and_idempotent_submission_keep_raw_choice(self):
        questions=[{"id":"q1","title":"是否扣退款？","options":[{"id":"yes","label":"扣退款"},{"id":"no","label":"不扣退款"}]}]
        app=self.app(ScriptedModel([action("request_clarification",questions=questions)]))
        pending=app.run(self.request())
        self.assertEqual(pending["status"],"pending")
        app.model=ScriptedModel(generation_steps())
        request={"submission_id":"answer-1","session_id":pending["session_id"],"checkpoint_id":pending["checkpoint"]["hook_id"],
                 "action":"answer","answers":[{"question_id":"q1","answer_type":"manual","text":"  按实付减退款  "}]}
        result=app.resume(request)
        calls=app.model.calls
        self.assertEqual(app.resume(request),result)
        self.assertEqual(app.model.calls,calls)
        turn=app.workspace.rows("turn")[-1]
        request=app.workspace.get("submission",turn["submission_key"])["request"]
        self.assertEqual(request["answers"][0]["text"],"  按实付减退款  ")
        context=app.workspace.get("session",pending["session_id"])["context"]
        self.assertEqual(len(context["clarification"]["questions"][0]["options"]),2)

    def test_plan_review_resume_and_immutable_plan_restore(self):
        graph={"nodes":[{"id":"q1","title":"订单总额","question":"统计订单总额","kind":"query","depends_on":[],"keywords":["SELECT"]}]}
        app=self.app(ScriptedModel([action("publish_plan",graph=graph)]))
        pending=app.run(self.request(mode="plan"))
        self.assertEqual(pending["checkpoint"]["hook_type"],"coder_plan_review")
        app.model=ScriptedModel(generation_steps())
        result=app.resume({"submission_id":"approve-1","session_id":pending["session_id"],"checkpoint_id":pending["checkpoint"]["hook_id"],"action":"approve_plan","plan_version":1})
        self.assertEqual(result["sql_version"],1)
        restored=app.restore(result["session_id"],"plan",1)
        self.assertEqual(restored["version"],2)
        self.assertEqual(restored["checkpoint"]["plan_version"],2)

    def test_business_time_versions_reindex_and_forget(self):
        change={"id":"net_sales","type":"definition","definition":"实付金额","valid_from":"2026-01-01","valid_to":None,"action":"add","scope":{}}
        app=self.app(ScriptedModel(generation_steps(),[change]))
        result=app.run(self.request())
        old=app.workspace.rows("memory")[0]
        app.model=ScriptedModel([action("update_memory",operations=[
            {"op":"modify","collection":"memory","target_id":old["id"],"changes":{"valid_to":"2026-11-01"}},
            {"op":"add","collection":"memory","record":{"logical_id":"net_sales","type":"definition",
                "definition":"实付减退款","valid_from":"2026-11-01","valid_to":None}}]),action("reply",instruction="说明调整")])
        app.run({"request_id":"policy-2","session_id":result["session_id"],"instruction":"从11月1日起销售额扣退款"})
        self.assertEqual(app.memory.snapshot(as_of="2026-10-31")[0]["definition"],"实付金额")
        self.assertEqual(app.memory.snapshot(as_of="2026-11-01")[0]["definition"],"实付减退款")
        app.recover(memory_index=True)
        self.assertEqual(len(app.memory.show("net_sales",history=True)),2)
        app.memory.forget("net_sales")
        app.recover(memory_index=True)
        self.assertEqual(app.memory.snapshot(),[])

    def test_datasource_binding_and_model_failure_are_visible(self):
        app=self.app(ScriptedModel(generation_steps()))
        result=app.run(self.request())
        app.config.data["database"]["path"]=str(self.base/"different.sqlite")
        with self.assertRaises(ContractError):app.run({"request_id":"moved-db","session_id":result["session_id"],"instruction":"继续"})

    def test_cli_subprocess_uses_actual_http_stream_protocol(self):
        steps=generation_steps()
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*unused):pass
            def do_POST(self):
                body=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                system=body["messages"][0]["content"]
                if system.startswith("Select relevant business"):
                    content=json.dumps({"definitions":[],"query_constraints":[]})
                elif system.startswith("Distill this completed user interaction"):
                    content=json.dumps({"daily_entry":{"final_result":"模型生成的业务摘要。"}},ensure_ascii=False)
                elif "decision planner" in system:
                    content=json.dumps(steps.pop(0),ensure_ascii=False)
                elif system.startswith("Generate a complete"):
                    content="```sql\nSELECT SUM(amount) AS total FROM main.orders\n```"
                else:content="完成。"
                if body.get("stream"):
                    data="data: "+json.dumps({"choices":[{"delta":{"content":content},"finish_reason":None}]},ensure_ascii=False)+"\n\n"
                    data+="data: "+json.dumps({"choices":[{"delta":{},"finish_reason":"stop"}]})+"\n\ndata: [DONE]\n\n"
                else:
                    data=json.dumps({"choices":[{"message":{"role":"assistant","content":content},"finish_reason":"stop"}]},ensure_ascii=False)
                encoded=data.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type","text/event-stream" if body.get("stream") else "application/json")
                self.send_header("Content-Length",str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)
        server=ThreadingHTTPServer(("127.0.0.1",0),Handler)
        thread=threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        try:
            self.config.data["llm"]={"protocol":"chat_completions","base_url":f"http://127.0.0.1:{server.server_port}/v1","model":"fixture","api_key":"fixture-secret","timeout_seconds":10}
            config=self.base/"runtime.yaml"
            config.write_text(yaml.safe_dump(self.config.data,allow_unicode=True),encoding="utf-8")
            result=subprocess.run([sys.executable,"-m","sql_coder","run","统计订单总额 🐙","--semantic",str(self.semantic),"--window","cli-test","--config",str(config),"--format","jsonl"],capture_output=True,text=True,encoding="utf-8",timeout=30,env={**os.environ,"PYTHONIOENCODING":"cp1252"})
            self.assertEqual(result.returncode,0,result.stderr)
            events=[json.loads(line) for line in result.stdout.splitlines()]
            self.assertEqual(events[-1]["result"]["sql_version"],1)
            self.assertNotIn("fixture-secret",result.stdout+result.stderr)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def test_multi_target_debug_stops_on_first_error_and_retains_evidence(self):
        app=self.app(ScriptedModel([]))
        path=self.base/"partial.sql"
        path.write_text("WITH a AS (SELECT 1 n), b AS (SELECT * FROM missing_table), c AS (SELECT 3 n) SELECT * FROM a",encoding="utf-8")
        with self.assertRaises(DatabaseError) as raised:
            app.debug(sql_file=path,semantic_file=str(self.semantic),ctes=["a","b","c"],results="all")
        self.assertEqual(len(raised.exception.details["partial"]),1)
        ref=app.workspace.get("work_record",raised.exception.details["evidence_id"])
        evidence=json.loads(app.workspace.internal_path(ref["path"]).read_text(encoding="utf-8"))
        self.assertEqual(evidence["status"],"failed")
        self.assertEqual([r["target"] for r in evidence["results"]],["a"])

    def test_cancel_control_reaches_executing_sqlite_query(self):
        from sql_coder.control import CancellationToken
        from sql_coder.core.sql_coder_engine import CoderCancelled
        app=self.app(ScriptedModel([]))
        session=app.new_session(self.request())
        run=app.start_run(session["id"],"debug")
        def cancel():app.cancel(run["id"])
        timer=threading.Timer(.1,cancel)
        with CancellationToken(app.workspace,run["id"]) as token:
            timer.start()
            with self.assertRaises(CoderCancelled):
                DatabaseAdapter(self.config,token).query("WITH RECURSIVE n(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM n WHERE x<100000000) SELECT SUM(x) FROM n",timeout=10)
            timer.join()

    def test_explicit_recover_repairs_outbox_and_summarizes_without_sql_replay(self):
        app=self.app(ScriptedModel(generation_steps()))
        original=app.workspace.flush
        def failing_sql_write(run_id=None,*,write_ids=None):
            if write_ids is None and any(o["run_id"]==run_id and o["kind"]=="sql" and not o["done"] for o in app.workspace.rows("outbox")):
                raise OSError("fixture output failure")
            return original(run_id,write_ids=write_ids)
        with patch.object(app.workspace,"flush",side_effect=failing_sql_write):
            with self.assertRaises(OSError):app.run(self.request())
        run=app.workspace.rows("run")[0]
        self.assertEqual(run["status"],"failed")
        pending=[o for o in app.workspace.rows("outbox") if o["kind"]=="sql" and not o["done"]]
        self.assertEqual(len(pending),1)
        calls=app.model.calls
        app.recover(run["id"])
        self.assertEqual(app.model.calls,calls+1)
        self.assertEqual(len(SessionRepository(app.workspace,run["session_id"]).revisions()),1)
        self.assertIn("模型生成的业务摘要。",app.workspace.internal_path(app.memory.run_daily(run["id"])).read_text(encoding="utf-8"))
        app.recover(run["id"])
        self.assertEqual(len([e for e in app.workspace.rows("event") if e["type"]=="work_record.committed"]),1)
        app.model=ScriptedModel([action("reply",instruction="说明已保存的SQL")])
        continued=app.resume({"submission_id":"continue-1","session_id":run["session_id"],"operation_id":run["operation_id"],"action":"continue"})
        self.assertEqual(continued["sql_version"],1)

    def test_same_submission_during_active_run_returns_original_acceptance(self):
        entered,released=threading.Event(),threading.Event()
        class BlockingModel(ScriptedModel):
            def json(self,system,payload,*args):
                if system.startswith("Select relevant business"):
                    entered.set()
                    if not released.wait(5):raise TimeoutError("fixture owner was not released")
                return super().json(system,payload)
        app=self.app(BlockingModel(generation_steps()))
        results,errors=[],[]
        request=self.request()
        def owner():
            try:results.append(app.run(request))
            except BaseException as error:errors.append(error)
        thread=threading.Thread(target=owner)
        thread.start()
        try:
            self.assertTrue(entered.wait(5))
            repeated=app.run(request)
            self.assertEqual(repeated["status"],"running")
            self.assertEqual(len(app.workspace.rows("run")),1)
            self.assertEqual(len(app.workspace.rows("session")),1)
        finally:
            released.set()
            thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertEqual(errors,[])
        self.assertEqual(results[0]["run_id"],repeated["run_id"])


if __name__=="__main__":
    unittest.main(verbosity=2)
