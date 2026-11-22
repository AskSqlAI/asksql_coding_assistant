"""Operation-based memory and synchronous business-log regressions."""
from contextlib import closing, redirect_stdout
from copy import deepcopy
from datetime import datetime
from io import StringIO
import json
import os
import sqlite3
import unittest
from unittest.mock import patch
import test_standalone_integration_20261116 as fixtures
from sql_coder import CoderApplication
from sql_coder.errors import ContractError
from sql_coder.memory import markdown, MemoryCoordinator
from sql_coder.memory_time import resolve
from sql_coder.store import Workspace, now


class MemoryModel(fixtures.ScriptedModel):
    def __init__(self, steps=None, prepare=None, daily=None):
        super().__init__(steps if steps is not None else [fixtures.action("reply", instruction="说明结果")])
        self.prepare_result = prepare
        self.daily_result = daily
        self.inputs = []

    def json(self, system, payload, *args):
        self.inputs.append((system, deepcopy(payload)))
        if system.startswith("Select relevant business") and self.prepare_result is not None:
            self.calls += 1
            return self.prepare_result(payload) if callable(self.prepare_result) else deepcopy(self.prepare_result)
        if system.startswith("Distill this completed user interaction") and self.daily_result is not None:
            self.calls += 1
            return self.daily_result(payload) if callable(self.daily_result) else deepcopy(self.daily_result)
        return super().json(system, payload)


def definition(**extra):
    return {"logical_id":"gmv", "type":"definition", "definition":"GMV = 总价", "scope":{}, **extra}


def add(**extra):
    return {"op":"add", "collection":"memory", "record":definition(**extra)}


def seed(app, **extra):
    row = {**definition(), "id":"gmv_old", "collection":"memory", "recorded_at":"2020-01-01T00:00:00+00:00",
           "scope":app.config.scope(), "revision":1, "action":"add", "valid_from":None, "valid_to":None, **extra}
    app.memory.publish(None, row, row["collection"], f"memory/entries/{row['id']}.md")
    return app.workspace.get(row["collection"],row["id"])


class MemoryTests(unittest.TestCase):
    def setUp(self):
        fixtures.Integration.setUp(self)
    tearDown = fixtures.Integration.tearDown
    request = fixtures.Integration.request

    def app(self, model):
        return CoderApplication(self.config,model=model)

    def test_sql_logs_synchronously_without_finish_and_plain_reply_has_no_daily(self):
        app=self.app(MemoryModel(fixtures.generation_steps()))
        first=app.run(self.request())
        path=app.workspace.internal_path(first["daily"])
        self.assertIn("模型生成的业务摘要。",path.read_text(encoding="utf-8"))
        self.assertNotIn("SELECT",path.read_text(encoding="utf-8"))
        calls=app.model.calls
        self.assertEqual(app.run(self.request()),first)
        self.assertEqual(app.model.calls,calls)
        self.assertEqual(sum(system.startswith("Distill this completed") for system,_ in app.model.inputs),1)
        app.model=MemoryModel()
        second=app.run(self.request(request_id="plain"))
        self.assertIsNone(second["daily"])
        self.assertFalse((self.config.workspace/"evidence").exists())

    def test_modify_add_closes_old_file_and_refreshes_generation_context(self):
        model=MemoryModel([fixtures.action("update_memory",operations=[
            {"op":"modify","collection":"memory","target_id":"gmv_old","changes":{"valid_to":"2026-11-01"}},
            add(definition="GMV = 总价 - 退款额",valid_from="2026-11-01")]),*fixtures.generation_steps()])
        app=self.app(model)
        old=seed(app)
        captured={}
        def generate(contract,schema):
            captured.update(deepcopy(schema))
            return "SELECT SUM(amount) AS total FROM main.orders"
        model.generate=generate
        result=app.run(self.request(instruction="从11月起GMV扣退款"))
        updated=app.workspace.get("memory","gmv_old")
        self.assertEqual(updated["path"],old["path"])
        self.assertIsNone(updated["valid_from"])
        self.assertEqual(updated["valid_to"],"2026-11-01")
        self.assertEqual(len(app.workspace.rows("memory")),2)
        self.assertIn("GMV = 总价 - 退款额",[r["definition"] for r in captured["business_memory"]])
        self.assertIn("valid_to: '2026-11-01'",app.workspace.internal_path(old["path"]).read_text(encoding="utf-8"))
        log=app.workspace.internal_path(result["daily"]).read_text(encoding="utf-8")
        self.assertIn("口径已更新 memory 条目 gmv",log)
        self.assertNotIn("GMV =",log)
        app.memory.reindex()
        self.assertEqual(app.workspace.get("memory","gmv_old")["valid_to"],"2026-11-01")

    def test_add_default_and_post_commit_write_remain_available(self):
        model=MemoryModel([*fixtures.generation_steps()[:-1],fixtures.action("update_memory",operations=[add()]),
                           fixtures.action("reply",instruction="完成")])
        app=self.app(model)
        result=app.run(self.request())
        row=app.workspace.rows("memory")[0]
        clock=datetime.fromisoformat(app.workspace.get("run",result["run_id"])["started_at"]).astimezone(app.memory.timezone)
        self.assertEqual(row["valid_from"],clock.date().replace(year=clock.year-10).isoformat())
        self.assertIsNone(row["valid_to"])
        self.assertEqual(result["sql_version"],1)
        app.model=MemoryModel([fixtures.action("update_memory",operations=[
            {"op":"modify","collection":"memory","target_id":row["id"],"changes":{"definition":"GMV = 含税总价"}}]),
            fixtures.action("reply",instruction="已修改")])
        app.run(self.request(request_id="edit",session_id=result["session_id"]))
        self.assertEqual(len(app.workspace.rows("memory")),1)
        self.assertEqual(app.workspace.get("memory",row["id"])["valid_from"],row["valid_from"])

    def test_plan_pause_then_resume_can_write_memory_and_clarification_logs_are_real(self):
        graph={"nodes":[{"id":"q1","title":"总额","question":"统计总额","kind":"query","depends_on":[],"keywords":[]}]}
        app=self.app(MemoryModel([fixtures.action("publish_plan",graph=graph)]))
        first=app.run(self.request(mode="plan",instruction="以后GMV统一扣退款"))
        self.assertEqual(first["status"],"pending")
        self.assertEqual(app.workspace.rows("memory"),[])
        summary=next(p for s,p in app.model.inputs if s.startswith("Distill this completed user interaction"))
        self.assertEqual(summary["activity"][0]["data"]["status"],"待审核")
        app.model=MemoryModel([fixtures.action("update_memory",operations=[add(definition="GMV = 总价 - 退款额")]),
                              fixtures.action("reply",instruction="已记录")])
        app.resume({"submission_id":"approve","session_id":first["session_id"],"checkpoint_id":first["checkpoint"]["hook_id"],
                    "action":"approve_plan","plan_version":1})
        system,payload=next((s,p) for s,p in app.model.inputs if "decision planner" in s)
        self.assertIn("previous stage",system)
        self.assertEqual(payload["recent_context"][0]["user_input"],"以后GMV统一扣退款")
        self.assertEqual(len(app.workspace.rows("memory")),1)
        question={"id":"q","title":"统计期间？","options":[{"id":"year","label":"最近一年"},{"id":"month","label":"最近一月"}]}
        app.model=MemoryModel([fixtures.action("request_clarification",questions=[question])])
        second=app.run(self.request(request_id="clarify"))
        app.model=MemoryModel()
        answer=app.resume({"submission_id":"answer","session_id":second["session_id"],"checkpoint_id":second["checkpoint"]["hook_id"],
            "action":"answer","answers":[{"question_id":"q","answer_type":"manual","text":"  近一年，不查城市  "}]})
        text=app.workspace.internal_path(answer["daily"]).read_text(encoding="utf-8")
        self.assertIn("模型生成的业务摘要。",text)
        summary=next(p for s,p in app.model.inputs if s.startswith("Distill this completed user interaction"))
        self.assertEqual(summary["activity"][0]["type"],"clarification.resolved")
        self.assertIn("  近一年，不查城市  ",json.dumps(summary,ensure_ascii=False))
        self.assertEqual(len(app.workspace.rows("memory")),1)

    def test_import_restore_sql_and_both_plan_restore_routes_do_not_log(self):
        graph={"nodes":[{"id":"q1","title":"总额","question":"统计总额","kind":"query","depends_on":[],"keywords":[]}]}
        app=self.app(MemoryModel([fixtures.action("publish_plan",graph=graph)]))
        first=app.run(self.request(mode="plan"))
        app.model=MemoryModel()
        app.resume({"submission_id":"approve","session_id":first["session_id"],"checkpoint_id":first["checkpoint"]["hook_id"],
                    "action":"approve_plan","plan_version":1})
        path=app.workspace.internal_path(first["daily"])
        before=path.read_text(encoding="utf-8")
        app.model=MemoryModel([fixtures.action("restore_revision",kind="plan",version=1)])
        restored=app.run(self.request(request_id="restore-tool",session_id=first["session_id"]))
        self.assertEqual(restored["checkpoint"]["origin"],"restore")
        self.assertIsNone(restored["daily"])
        app.model=MemoryModel()
        app.resume({"submission_id":"approve-restored","session_id":first["session_id"],"checkpoint_id":restored["checkpoint"]["hook_id"],
                    "action":"approve_plan","plan_version":2})
        direct=app.restore(first["session_id"],"plan",1)
        self.assertEqual(direct["checkpoint"]["origin"],"restore")
        self.assertEqual(path.read_text(encoding="utf-8"),before)
        # A separate ordinary window covers direct import/restore and the agent SQL restore path.
        app.model=MemoryModel(fixtures.generation_steps())
        sql=app.run(self.request(request_id="sql"))
        sql_path=app.workspace.internal_path(sql["daily"])
        sql_before=sql_path.read_text(encoding="utf-8")
        source=self.base/"import.sql";source.write_text("SELECT 1",encoding="utf-8")
        app.import_file(sql["session_id"],"sql",source)
        app.restore(sql["session_id"],"sql",1)
        app.model=MemoryModel([fixtures.action("restore_revision",kind="sql",version=1),fixtures.action("reply",instruction="完成")])
        res=app.run(self.request(request_id="sql-restore",session_id=sql["session_id"]))
        self.assertIsNone(res["daily"])
        self.assertEqual(sql_path.read_text(encoding="utf-8"),sql_before)

    def test_partial_memory_files_recover_without_model_or_duplicate_add(self):
        app=self.app(MemoryModel([fixtures.action("update_memory",operations=[
            {"op":"modify","collection":"memory","target_id":"gmv_old","changes":{"valid_to":"2026-11-01"}},
            add(definition="GMV = 净额",valid_from="2026-11-01")])]))
        seed(app)
        replace=os.replace
        def fail_new(source,target):
            if str(target).endswith("_1.md"):
                raise OSError("new file publication failed")
            return replace(source,target)
        with patch("sql_coder.store.os.replace",side_effect=fail_new),self.assertRaises(OSError):
            app.run(self.request())
        run=app.workspace.rows("run")[0];calls=app.model.calls
        app.recover(run["id"])
        self.assertEqual(app.model.calls,calls)
        self.assertEqual(len(app.workspace.rows("memory")),2)
        turn=app.workspace.get("turn",run["turn_id"])
        self.assertEqual(len(turn["prepare_output"]["definitions"]),2)
        context=app.workspace.get("session",run["session_id"])["context"]
        self.assertEqual(len(context["schema"]["business_memory"]),2)
        batch=app.workspace.rows("memory_batch")[0]
        app.memory.complete_batch(batch)
        self.assertEqual(len([e for e in app.workspace.rows("event") if e["type"]=="memory.updated"]),1)
        self.assertIn("口径已更新",app.workspace.internal_path(app.memory.run_daily(run["id"])).read_text(encoding="utf-8"))

    def test_log_failure_preserves_checkpoint_and_recover_uses_cached_summary(self):
        graph={"nodes":[{"id":"q1","title":"总额","question":"统计总额","kind":"query","depends_on":[],"keywords":[]}]}
        app=self.app(MemoryModel([fixtures.action("publish_plan",graph=graph)]))
        with patch.object(app.memory,"append_daily",side_effect=OSError("daily write failed")),self.assertRaises(OSError):
            app.run(self.request(mode="plan"))
        run=app.workspace.rows("run")[0];calls=app.model.calls
        checkpoint=app.workspace.get("session",run["session_id"])["pending"]["hook_id"]
        app.recover(run["id"])
        self.assertEqual(app.model.calls,calls)
        self.assertEqual(app.workspace.get("session",run["session_id"])["pending"]["hook_id"],checkpoint)
        self.assertTrue(app.workspace.internal_path(app.memory.run_daily(run["id"])).exists())

    def test_forget_removes_memory_but_preserves_append_only_daily(self):
        app=self.app(MemoryModel([fixtures.action("update_memory",operations=[add()]),fixtures.action("reply",instruction="完成")]))
        result=app.run(self.request())
        before=app.workspace.internal_path(result["daily"]).read_bytes()
        app.memory.forget("gmv")
        app.recover(memory_index=True)
        app.recover(result["run_id"])
        self.assertEqual(app.workspace.rows("memory"),[])
        self.assertEqual(app.workspace.rows("memory_batch"),[])
        self.assertEqual(before,app.workspace.internal_path(result["daily"]).read_bytes())

    def test_only_four_business_moments_summarize_before_continuing(self):
        question={"id":"q","title":"统计期间？","options":[]}
        graph={"nodes":[{"id":"q1","title":"总额","question":"统计总额","kind":"query","depends_on":[],"keywords":[]}]}
        app=self.app(MemoryModel([fixtures.action("request_clarification",questions=[question])]))
        observed=[]
        def observe(event):
            if event["type"] in ("clarification.resolved","plan.published","plan.reviewed","work_record.committed"):
                # The append has completed at this event, while the run is still running.
                row=app.workspace.get("daily_append",f"{event['run_id']}_{event['sequence']}")
                self.assertTrue(row["appended"])
                self.assertEqual(app.workspace.get("run",event["run_id"])["status"],"running")
                observed.append(event["type"])
        app.event_sink=observe
        first=app.run(self.request(mode="plan"))
        self.assertIsNone(first["daily"])
        self.assertFalse(any(s.startswith("Distill this completed") for s,p in app.model.inputs))
        app.model=MemoryModel([fixtures.action("publish_plan",graph=graph)])
        plan=app.resume({"submission_id":"answer","session_id":first["session_id"],"checkpoint_id":first["checkpoint"]["hook_id"],
                         "action":"answer","answers":[{"question_id":"q","answer_type":"manual","text":"最近一年"}]})
        self.assertEqual(observed,["clarification.resolved","plan.published"])
        self.assertTrue(app.model.inputs[0][0].startswith("Distill this completed"))
        app.model=MemoryModel([fixtures.action("publish_plan",graph=graph)])
        revised=app.resume({"submission_id":"revise","session_id":plan["session_id"],"checkpoint_id":plan["checkpoint"]["hook_id"],
                            "action":"revise_plan","instruction":"改为按实付金额统计"})
        self.assertEqual(observed[-2:],["plan.reviewed","plan.published"])
        app.model=MemoryModel(fixtures.generation_steps())
        approved=app.resume({"submission_id":"approve","session_id":revised["session_id"],"checkpoint_id":revised["checkpoint"]["hook_id"],
                             "action":"approve_plan","plan_version":revised["plan_version"]})
        self.assertEqual(observed[-2:],["plan.reviewed","work_record.committed"])
        app.model=MemoryModel(fixtures.generation_steps())
        app.model.generate=lambda contract,schema: "SELECT SUM(amount) AS total FROM main.orders WHERE amount > 10"
        app.run(self.request(request_id="sql-edit",session_id=approved["session_id"],instruction="只保留金额大于10的订单"))
        self.assertEqual(observed[-1],"work_record.committed")
        summaries=[p for s,p in app.model.inputs if s.startswith("Distill this completed")]
        self.assertEqual(len(summaries),1)
        self.assertIn("amount > 10",summaries[0]["activity"][0]["data"]["sql"])

    def test_date_file_preserves_existing_bytes_and_appends_model_output_once(self):
        app=self.app(MemoryModel(fixtures.generation_steps(),daily={"daily_entry":{"final_result":"第一段模型总结。"}}))
        session=app.new_session(self.request())
        day=datetime.now(app.memory.timezone).date().isoformat()
        window=app.workspace.get("window",session["window_id"])["name"]
        path=app.workspace.internal_path(f"memory/business/{window}/{day}.md")
        path.parent.mkdir(parents=True,exist_ok=True)
        original="# 既有日志\r\n\r\n保留原文。\r\n".encode("utf-8")
        path.write_bytes(original)
        result=app.run(self.request(session_id=session["id"]))
        first=path.read_bytes()
        self.assertTrue(first.startswith(original))
        self.assertEqual(app.workspace.internal_path(result["daily"]),path)
        self.assertIn("第一段模型总结。",first.decode("utf-8"))
        app.model=MemoryModel(fixtures.generation_steps(),daily={"daily_entry":{"final_result":"第二段模型总结。"}})
        second=app.run(self.request(request_id="next",session_id=session["id"],instruction="只统计已支付订单"))
        final=path.read_bytes()
        self.assertTrue(final.startswith(first))
        self.assertEqual(final.decode("utf-8").count("第二段模型总结。"),1)
        summary=next(p for s,p in app.model.inputs if s.startswith("Distill this completed"))
        self.assertEqual(summary["user_input"],"只统计已支付订单")
        self.assertNotIn("第一段模型总结。",json.dumps(summary,ensure_ascii=False))
        # Simulate a crash after the append completed but before its receipt was marked.
        entry=next(r for r in app.workspace.rows("daily_append") if r["run_id"]==second["run_id"])
        entry["appended"]=False
        app.workspace.put("daily_append",entry["id"],entry)
        calls=app.model.calls
        app.recover(second["run_id"])
        app.recover(second["run_id"])
        self.assertEqual(app.model.calls,calls)
        self.assertEqual(path.read_bytes(),final)

    def test_summary_model_failure_recovery_only_retries_summary(self):
        def fail(payload):
            raise RuntimeError("summary model unavailable")
        app=self.app(MemoryModel(fixtures.generation_steps(),daily=fail))
        with self.assertRaises(RuntimeError):
            app.run(self.request())
        run=app.workspace.rows("run")[0]
        revisions=deepcopy(app.workspace.rows("revision"))
        app.model=MemoryModel(steps=[],daily={"daily_entry":{"final_result":"恢复后完成模型总结。"}})
        app.recover(run["id"])
        self.assertEqual(app.model.calls,1)
        self.assertEqual(app.workspace.rows("revision"),revisions)
        self.assertIn("恢复后完成模型总结。",app.workspace.internal_path(app.memory.run_daily(run["id"])).read_text(encoding="utf-8"))


class TimelineTests(unittest.TestCase):
    def record(self, key, start, known, **extra):
        return {"id": key, "logical_id": "sales", "type": "definition", "definition": key,
            "scope": {"project_id": "p"}, "collection": "memory", "revision": int(key[-1]),
            "valid_from": start, "valid_to": None, "recorded_at": known, "time_basis": "支付日", "action": "add", **extra}

    def test_business_change_correction_and_knowledge_time(self):
        records = [self.record("r1", "2026-10-01", "2026-10-01T00:00:00+00:00"),
                   self.record("r2", "2026-11-01", "2026-11-12T00:00:00+00:00", action="supersede"),
                   self.record("r3", "2026-10-01", "2026-11-18T00:00:00+00:00", action="correct")]
        old = resolve(records, {"project_id": "p"}, "2026-11-13T00:00:00+00:00", date_from="2026-10-01", date_to="2026-12-01")
        self.assertEqual([(r["id"], r["effective_from"], r["effective_to"]) for r in old],
                         [("r1", "2026-10-01", "2026-11-01"), ("r2", "2026-11-01", "2026-12-01")])
        corrected = resolve(records, {"project_id": "p"}, "2026-11-19T00:00:00+00:00", date_from="2026-10-01", date_to="2026-12-01")
        self.assertEqual([(r["id"], r["effective_from"], r["effective_to"]) for r in corrected],
                         [("r3", "2026-10-01", "2026-12-01")])
        self.assertIsNone(records[0]["valid_to"])

    def test_scope_exception_unknown_date_and_incomparable_conflict(self):
        records = [self.record("r1", "2026-10-01", "2026-10-01"),
            self.record("r2", "2026-11-01", "2026-11-02", scope={"project_id": "p", "channel": "overseas"}),
            ]
        self.assertEqual(resolve(records, {"project_id": "p"}, "2026-11-20", as_of="2026-11-10")[0]["id"], "r1")
        self.assertEqual(resolve(records, {"project_id": "p", "channel": "overseas"}, "2026-11-20", as_of="2026-11-10")[0]["id"], "r2")
        records.append(self.record("r4", "2026-11-01", "2026-11-04", scope={"project_id": "p", "scenario": "finance"}))
        conflicts = resolve(records, {"project_id": "p", "channel": "overseas", "scenario": "finance"}, "2026-11-20", as_of="2026-11-10")
        self.assertTrue(all(r["requires_clarification"] for r in conflicts))

    def test_unresolved_addition_does_not_win_and_offsets_use_real_time(self):
        records = [self.record("r1", "2026-10-01", "2026-11-01T08:00:00+08:00"),
                   self.record("r2", "2026-10-01", "2026-11-02T00:00:00+00:00")]
        historical = resolve(records, {"project_id": "p"}, "2026-11-01T00:01:00+00:00", as_of="2026-11-01")
        self.assertEqual(historical[0]["id"], "r1")
        ambiguous = resolve(records, {"project_id": "p"}, "2026-11-03", as_of="2026-11-01")
        self.assertTrue(all(r["requires_clarification"] for r in ambiguous))


class MigrationTests(unittest.TestCase):
    def test_v3_upgrade_retires_finish_state_and_preserves_daily_history(self):
        fixtures.Integration.setUp(self)
        try:
            app=CoderApplication(self.config,model=MemoryModel())
            result=app.run(fixtures.Integration.request(self))
            turn=app.workspace.rows("turn")[0]
            turn.update(finish_input={"obsolete":"state"},finish_output={"obsolete":"state"},
                        finish_revision=1,finished=True,daily_entry={"final_result":"历史摘要"},day="2026-11-19")
            with app.workspace.transaction() as db:
                app.workspace.put("turn",turn["id"],turn,db)
                db.execute("PRAGMA user_version=3")
            upgraded=Workspace(self.config.workspace).get("turn",turn["id"])
            self.assertEqual(upgraded["daily_entry"],{"final_result":"历史摘要"})
            self.assertFalse({"finish_input","finish_output","finish_revision","finished"} & upgraded.keys())
            self.assertEqual(upgraded["submission_key"],turn["submission_key"])
        finally:
            fixtures.Integration.tearDown(self)

    def test_v1_classification_preserves_sql_and_does_not_create_formal_rules(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory(dir=fixtures.ROOT / "reports/verification_output") as temp:
            root = Path(temp)
            (root / "state").mkdir()
            (root / "artifacts/memory").mkdir(parents=True)
            sql_path = root / "artifacts/query.sql"
            sql_path.write_bytes(b"SELECT 1;\r\n")
            memory = {"version": 1, "id": "old_rule", "type": "definition", "logical_id": "old_sales",
                "definition": "实付", "scope": {}, "revision": 1, "recorded_at": "2026-01-01", "valid_from": "2026-01-01"}
            memory_path = root / "artifacts/memory/old.md"
            memory_path.write_text(markdown(memory), encoding="utf-8")
            with closing(sqlite3.connect(root / "state/runtime.sqlite")) as db:
                db.execute("CREATE TABLE records(kind TEXT,id TEXT,data TEXT,PRIMARY KEY(kind,id))")
                rows = [("artifact", "sql_old_v1", {"id": "sql_old_v1", "kind": "sql", "path": "artifacts/query.sql"}),
                        ("artifact", "old_rule", {"id": "old_rule", "kind": "definition", "path": "artifacts/memory/old.md"}),
                        ("memory", "old_rule", memory),
                        ("outbox", "pending_write", {"id": "pending_write", "run_id": "legacy_run", "done": False,
                            "artifact_id": "pending_rule", "kind": "definition", "metadata": {},
                            "path": "artifacts/memory/pending.md", "content": markdown({**memory,
                                "id": "pending_rule", "logical_id": "pending_sales"})}),
                        ("forgotten", "deleted_rule", {"artifact_id": "deleted_rule", "time": "2026-01-01"}),
                        ("submission", "run:old", {"request": {}, "response": {"version": 1, "artifacts": ["sql_old_v1"]}})]
                db.executemany("INSERT INTO records VALUES(?,?,?)", [(k, i, json.dumps(v)) for k, i, v in rows])
                db.execute("PRAGMA user_version=1")
                db.commit()
            workspace = Workspace(root)
            self.assertEqual(workspace.rows("artifact"), [])
            self.assertEqual(workspace.get("work_record", "sql_old_v1")["path"], "artifacts/query.sql")
            self.assertEqual(workspace.get("memory", "old_rule")["definition"], "实付")
            self.assertEqual(sql_path.read_bytes(), b"SELECT 1;\r\n")
            workspace.flush()
            self.assertEqual(workspace.get("forgotten", "deleted_rule")["id"], "deleted_rule")
            self.assertEqual(workspace.get("submission", "run:old")["response"]["work_records"], ["sql_old_v1"])
            from types import SimpleNamespace
            coordinator = MemoryCoordinator(workspace, SimpleNamespace(
                data={"memory": {"timezone": "UTC", "project_id": "p", "actor_id": "a"}},
                databases={"demo": {"source_id": "demo"}},
                scope=lambda database=None: {"project_id": "p", "actor_id": "a", "source_id": "demo"},
                database=lambda name=None: {"source_id": "demo"}))
            coordinator.reindex()
            self.assertEqual({r["id"] for r in workspace.rows("memory")}, {"old_rule", "pending_rule"})
            self.assertEqual(workspace.rows("artifact"), [])
            self.assertEqual(Workspace(root).rows("migration"), workspace.rows("migration"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
