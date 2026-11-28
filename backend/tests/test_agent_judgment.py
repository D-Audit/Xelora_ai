"""The agent acts on requests directly, asks only through ask_user, and keeps prompts lean."""
import json
import unittest
from unittest.mock import patch

from agent import core, openai_responses as oai
from agent.planner import plan_context
from agent.prompts import BASE_SYSTEM_PROMPT_TEMPLATE
from agent.router import availability_context, route_instruction


class ExecutionModeTests(unittest.TestCase):
    def test_requests_start_working_however_they_are_worded(self):
        for instruction in ("I need a sales report from this data",
                            "Can you make a chart of revenue by month?",
                            "Create a budget tracker"):
            task = core.AgentTask(instruction)
            self.assertFalse(task.awaiting_approval, instruction)
            self.assertTrue(task.started_in_execution_mode, instruction)

    def test_an_explicit_request_to_plan_first_is_still_honoured(self):
        task = core.AgentTask("Build a dashboard but plan first and wait for my approval.")
        self.assertTrue(task.awaiting_approval)
        self.assertTrue(task.defer_excel_until_approval)


class AskUserTests(unittest.TestCase):
    def _ask(self, task):
        call = {"name": "ask_user", "id": "c1",
                "arguments": {"question": "Which sheet holds the sales data?", "options": ["Sales", "Orders"]}}
        with patch.object(core.providers, "submit_tool_result") as submit:
            core._stop_for_user_answer(task, call)
        return submit

    def test_question_ends_the_run_and_waits_for_the_user(self):
        task = core.AgentTask("Summarise the sales data")
        submit = self._ask(task)

        self.assertTrue(task.is_done)
        self.assertTrue(task.awaiting_answer)
        self.assertEqual("awaiting_approval", core.get_task_completion_status(task))
        self.assertIn("Which sheet holds the sales data?", task.final_response)
        self.assertIn("- Orders", task.final_response)
        self.assertEqual("asked_user", submit.call_args.args[2]["status"])

    def test_the_reply_continues_the_same_request(self):
        task = core.AgentTask("Summarise the sales data")
        self._ask(task)
        task.resume("Orders")

        self.assertEqual("Summarise the sales data", task.instruction)
        self.assertFalse(task.awaiting_answer)
        self.assertFalse(task.awaiting_approval)
        self.assertFalse(task.is_done)
        self.assertIn("The user answered your question: Orders", task.messages[-1]["content"])

    def test_ask_user_is_offered_to_every_provider(self):
        from agent import providers
        names = {tool["name"] for tool in providers.build_claude_tools()}
        self.assertIn("ask_user", names)
        gemini = {d["name"] for d in providers.build_gemini_tools()[0]["function_declarations"]}
        self.assertIn("ask_user", gemini)


class CompletionTests(unittest.TestCase):
    def _step(self, tool, verified=True):
        return {"type": "action", "tool_name": tool, "status": "success" if verified else "failed",
                "result": {"verified": verified}}

    def test_a_question_answered_from_read_data_is_answered_not_failed(self):
        task = core.AgentTask("What is the total of column C?")
        task.structured_steps = [self._step("inspect_workbook"), self._step("read_range")]
        task.is_done = True
        task.final_response = "The total of column C is 4,210."

        self.assertEqual("answered", core.get_task_completion_status(task))
        self.assertEqual(task.final_response,
                         core._build_final_response_reality_check(task, task.final_response))

    def test_a_structure_look_alone_is_not_an_answer(self):
        task = core.AgentTask("Create a sales dashboard")
        task.structured_steps = [self._step("inspect_workbook")]
        task.is_done = True
        final = core._build_final_response_reality_check(task, "Here is my plan.")
        self.assertTrue(final.startswith("INCOMPLETE:"))


class LeanPromptTests(unittest.TestCase):
    def test_prompt_has_no_plan_and_confirm_stage(self):
        self.assertNotIn("two-stage process", BASE_SYSTEM_PROMPT_TEMPLATE)
        self.assertIn("SHORTCUT GUIDE", BASE_SYSTEM_PROMPT_TEMPLATE)
        self.assertIn("SIZE THE JOB", BASE_SYSTEM_PROMPT_TEMPLATE)
        self.assertIn("ask_user", BASE_SYSTEM_PROMPT_TEMPLATE)

    def test_every_named_shortcut_is_in_the_shortcut_guide(self):
        from vision.excel_shortcuts import EXCEL_SHORTCUTS
        guide = BASE_SYSTEM_PROMPT_TEMPLATE
        # Saving, opening and printing go through skills, not raw keys.
        skipped = {"save", "save_as", "open", "new_workbook", "close_workbook", "print", "go_to",
                   "new_worksheet", "chart_sheet"}
        missing = sorted(name for name in EXCEL_SHORTCUTS if name not in skipped and name not in guide)
        self.assertEqual([], missing)

    def test_generic_checklist_is_not_sent_only_inferred_items(self):
        plan = {"plan": [
            {"id": "subtask_1", "description": "Inspect the active workbook", "is_implicit": False},
            {"id": "implicit_1", "description": "Add a totals row", "is_implicit": True},
        ]}
        text = plan_context(plan)
        self.assertIn("Add a totals row", text)
        self.assertNotIn("Inspect the active workbook", text)
        self.assertEqual("", plan_context({"plan": plan["plan"][:1]}))

    def test_routing_sends_only_unavailable_capabilities(self):
        available = {"codegen": True, "terminal": False, "cua": False, "visual": False,
                     "shortcuts": True, "omniparser": False, "mcp": False}
        self.assertEqual("", availability_context(route_instruction("make a pivot table", available=available)))
        text = availability_context(route_instruction("run the tests in the terminal", available=available))
        self.assertIn("NOT AVAILABLE", text)


class ToolOutputTests(unittest.TestCase):
    def test_oversized_results_are_cut_with_a_note(self):
        item = oai.function_call_output("c1", {"values": ["x" * 50] * 100}, max_chars=500)
        self.assertLess(len(item["output"]), 700)
        self.assertIn("TRUNCATED", item["output"])

    def test_normal_results_are_untouched(self):
        result = {"verified": True, "values": [[1, 2]]}
        self.assertEqual(json.dumps(result), oai.function_call_output("c1", result)["output"])

    def test_requests_carry_a_prompt_cache_key(self):
        payload = oai.base_payload("gpt-test", "sys", [], max_output_tokens=10)
        self.assertTrue(payload.get("prompt_cache_key"))


SALES = {
    "workbook_name": "Q3 Sales.xlsx", "excel_app_pid": 42, "file_path": "C:\\Data\\Q3 Sales.xlsx",
    "active": True, "blank": False, "opened_by_xelora": False, "sheet_count": 1,
    "sheets": [{"sheet_name": "Orders", "empty": False, "rows": 1240, "columns": 9,
                "headers": ["OrderID", "Date", "Region"]}],
}
BLANK = {"workbook_name": "Book1", "excel_app_pid": 42, "file_path": None, "active": False,
         "blank": True, "opened_by_xelora": True, "sheet_count": 1,
         "sheets": [{"sheet_name": "Sheet1", "empty": True}]}


class WorkbookChoiceTests(unittest.TestCase):
    def test_nothing_of_the_users_open_starts_a_new_workbook_without_asking(self):
        task = core.AgentTask("Create a budget tracker")
        with patch("skills.excel_shared.list_open_workbooks", return_value=[BLANK]), \
                patch.object(core, "_start_new_task_workbook") as start:
            self.assertTrue(core._prepare_workbook_choice(task))
        start.assert_called_once()
        self.assertFalse(task.workbook_choice_pending)

    def test_users_open_workbook_makes_the_model_choose_with_what_it_can_see(self):
        task = core.AgentTask("Make a sales dashboard")
        with patch("skills.excel_shared.list_open_workbooks", return_value=[SALES, BLANK]), \
                patch.object(core, "_start_new_task_workbook") as start:
            self.assertTrue(core._prepare_workbook_choice(task))
        start.assert_not_called()
        self.assertTrue(task.workbook_choice_pending)
        context = core._workbook_choice_context(task)
        self.assertIn("'Q3 Sales.xlsx'", context)
        self.assertIn("Orders (1,240 rows x 9 cols; headers: OrderID, Date, Region)", context)
        self.assertIn("Book1", context)

    def test_a_named_file_path_waits_for_open_workbook(self):
        task = core.AgentTask(r"Analyse C:\Data\budget.xlsx")
        with patch("skills.excel_shared.list_open_workbooks", return_value=[]), \
                patch.object(core, "_start_new_task_workbook") as start:
            core._prepare_workbook_choice(task)
        start.assert_not_called()
        self.assertTrue(task.workbook_choice_pending)

    def test_workbook_tools_wait_for_the_choice(self):
        self.assertFalse(core._usable_before_workbook_choice("write_table"))
        self.assertFalse(core._usable_before_workbook_choice("execute_excel_shortcut"))
        for name in ("select_workbook", "ask_user", "open_workbook", "web_search"):
            self.assertTrue(core._usable_before_workbook_choice(name), name)

    def test_choosing_an_open_workbook_binds_it_and_returns_its_structure(self):
        task = core.AgentTask("Make a sales dashboard")
        task.workbook_choice_pending = True
        task.open_workbooks_snapshot = [SALES]

        class Book:
            name = "Q3 Sales.xlsx"
            fullname = "C:\\Data\\Q3 Sales.xlsx"
            class app:
                pid = 42

        state = {"verified": True, "workbook_name": "Q3 Sales.xlsx", "sheet_reports": []}
        with patch("skills.excel_shared.use_open_workbook", return_value=Book()) as use, \
                patch.object(core, "_keep_excel_visible"), \
                patch.object(core, "_detect_excel_version_once", return_value={"verified": False}), \
                patch.object(core, "_inspect_workbook_state_once", return_value=state):
            result = core._select_workbook(task, {"choice": "open", "workbook_name": "Q3 Sales.xlsx"})

        use.assert_called_once_with("Q3 Sales.xlsx", 42)
        self.assertTrue(result["verified"])
        self.assertFalse(task.workbook_choice_pending)
        self.assertFalse(task.owns_new_workbook)
        self.assertEqual("Q3 Sales.xlsx", task.workbook_name)

    def test_a_bad_choice_is_explained(self):
        task = core.AgentTask("x")
        self.assertFalse(core._select_workbook(task, {"choice": "maybe"})["verified"])
        self.assertFalse(core._select_workbook(task, {"choice": "open"})["verified"])

    def test_prompt_explains_how_to_choose(self):
        self.assertIn("WHICH WORKBOOK", BASE_SYSTEM_PROMPT_TEMPLATE)
        self.assertIn("Never mention tool names", BASE_SYSTEM_PROMPT_TEMPLATE)


if __name__ == "__main__":
    unittest.main()
