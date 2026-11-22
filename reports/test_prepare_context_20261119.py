"""Read-only prepare and bounded recent business context regressions."""
import unittest
from unittest.mock import patch
import test_standalone_integration_20261116 as fixtures
from test_memory_module_20261118 import MemoryModel, seed
from sql_coder import CoderApplication


class PrepareContextTests(unittest.TestCase):
    setUp=fixtures.Integration.setUp
    tearDown=fixtures.Integration.tearDown
    request=fixtures.Integration.request

    def test_prepare_has_four_inputs_and_recent_three_raw_submissions(self):
        app=CoderApplication(self.config,model=MemoryModel())
        first=app.run(self.request())
        for i in range(5):
            app.model=MemoryModel()
            app.run(self.request(request_id=f"older-{i}",session_id=first["session_id"],instruction=f"  历史问题{i}\n"))
        app.model=MemoryModel(prepare={"definitions":[],"query_constraints":[],"memory_changes":[{}],"questions":[{}]})
        instruction="  当前问题？\n"
        result=app.run(self.request(request_id="followup",session_id=first["session_id"],instruction=instruction))
        prepared=next(p for s,p in app.model.inputs if s.startswith("Select relevant business"))
        planner=next(p for s,p in app.model.inputs if "decision planner" in s)
        self.assertEqual(set(prepared),{"user_question","longterm","artifact","daily"})
        self.assertEqual(prepared["user_question"],instruction)
        self.assertEqual([t["user_input"] for t in prepared["daily"]],[f"  历史问题{i}\n" for i in range(2,5)])
        self.assertEqual(planner["recent_context"],prepared["daily"])
        self.assertNotIn("conversation",planner)
        self.assertEqual(result["status"],"completed")
        self.assertEqual(app.workspace.rows("memory"),[])

    def test_historical_versions_constraints_and_null_dates_reach_planner(self):
        app=CoderApplication(self.config,model=MemoryModel())
        seed(app,id="old",valid_from="2020-01-01",valid_to="2020-07-01")
        seed(app,id="new",valid_from="2020-07-01",valid_to=None,definition="GMV = 净额")
        seed(app,id="rule",logical_id="exclude_refunds",collection="artifact",type="constraint",definition="不包含退款订单")
        app.run(self.request(instruction="对比2020年上下半年GMV"))
        planner=next(p for s,p in app.model.inputs if "decision planner" in s)
        self.assertEqual(len(planner["memory_context"]["business_memory"]),2)
        self.assertEqual(planner["memory_context"]["business_memory"][0]["valid_to"],"2020-07-01")
        self.assertIsNone(planner["memory_context"]["query_constraints"][0]["valid_from"])

    def test_prepare_never_reads_work_files(self):
        app=CoderApplication(self.config,model=MemoryModel(fixtures.generation_steps()))
        first=app.run(self.request())
        app.model=MemoryModel()
        with patch("pathlib.Path.read_text",side_effect=AssertionError("Unexpected work file read")):
            app.run(self.request(request_id="followup",session_id=first["session_id"]))


if __name__=="__main__":
    unittest.main(verbosity=2)
