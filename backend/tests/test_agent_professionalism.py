"""How the agent continues conversations, reports results and shows progress."""

import unittest
from unittest.mock import patch

from agent import core
from agent.reveal import progress_timeline


def _action(tool, status="success", verified=True, **tool_input):
    return {
        "type": "action", "tool_name": tool, "status": status, "input": tool_input,
        "result": {"verified": verified},
    }


class PlanRepliesTests(unittest.TestCase):
    def _task_waiting_on_plan(self):
        task = core.AgentTask("Clean the Sales sheet and build a dashboard.")
        task.awaiting_approval = True
        task.is_done = True
        return task

    def test_any_wording_of_approval_continues_the_original_request(self):
        task = self._task_waiting_on_plan()
        task.resume("proceed with executing this plan")

        self.assertFalse(task.awaiting_approval)
        self.assertEqual("Clean the Sales sheet and build a dashboard.", task.instruction)
        self.assertIn("Clean the Sales sheet and build a dashboard.", task.messages[-1]["content"])
        self.assertIn("proceed with executing this plan", task.messages[-1]["content"])

    def test_hold_reply_does_not_approve(self):
        self.assertTrue(core._is_hold_reply("no, wait"))
        self.assertTrue(core._is_hold_reply("Don't do it yet"))
        self.assertFalse(core._is_hold_reply("ok go ahead"))
        self.assertFalse(core._is_hold_reply("nothing to change, proceed"))

    def test_resume_clears_progress_counters_from_the_previous_turn(self):
        task = self._task_waiting_on_plan()
        task._turns_without_progress = 9
        task._progress_nudged = True
        task.resume("confirm")

        self.assertEqual(0, task._turns_without_progress)
        self.assertFalse(task._progress_nudged)

    def test_recognises_a_reply_that_waits_for_the_go_ahead(self):
        self.assertTrue(core._asks_for_go_ahead("Please reply Confirm so I can proceed."))
        self.assertTrue(core._asks_for_go_ahead("Shall I proceed with the dashboard"))
        self.assertTrue(core._asks_for_go_ahead("Which sheet holds the sales data?"))
        self.assertFalse(core._asks_for_go_ahead("The dashboard is ready on the Dashboard sheet."))


class FinalAnswerTests(unittest.TestCase):
    def test_failure_fixed_by_a_later_attempt_is_not_reported(self):
        task = core.AgentTask("Make a chart")
        task.structured_steps = [
            _action("create_chart", status="failed", verified=False, sheet_name="Dashboard", title="Sales"),
            _action("create_chart", sheet_name="Dashboard", title="Sales"),
        ]
        self.assertEqual([], core._unresolved_actions(task))
        self.assertEqual("Chart added.", core._build_final_response_reality_check(task, "Chart added."))

    def test_unconfirmed_items_are_named_plainly_under_the_summary(self):
        task = core.AgentTask("Make a dashboard")
        task.structured_steps = [
            _action("write_table", sheet_name="Data"),
            _action("create_chart", status="failed", verified=False, sheet_name="Dashboard", title="Top 10"),
        ]
        final = core._build_final_response_reality_check(task, "The dashboard is ready.")

        self.assertTrue(final.startswith("INCOMPLETE:"))
        self.assertIn("The dashboard is ready.", final)
        self.assertIn("Still needs attention", final)
        self.assertIn("\u201cTop 10\u201d on the Dashboard sheet", final)
        self.assertNotIn("an Excel action", final)

    def test_attention_lists_merge_instead_of_repeating(self):
        once = core._with_attention_list("Done.", ["first item"])
        twice = core._with_attention_list(once, ["second item"])

        self.assertEqual(1, twice.count("Still needs attention"))
        self.assertIn("- First item", twice)
        self.assertIn("- Second item", twice)


class AttachedFileTests(unittest.TestCase):
    def test_attached_file_open_in_excel_is_used(self):
        task = core.AgentTask("Clean it", workbook_name="Sales.xlsx")
        books = [{"workbook_name": "Sales.xlsx", "excel_app_pid": 42, "file_path": "C:/Sales.xlsx"}]
        with patch("skills.excel_shared.list_open_workbooks", return_value=books):
            self.assertTrue(core._resolve_named_workbook(task))

        self.assertEqual("Sales.xlsx", task.workbook_name)
        self.assertEqual(42, task.excel_app_pid)
        self.assertIsNone(task.attached_file_name)

    def test_attached_file_not_open_is_located_before_any_workbook_tool(self):
        task = core.AgentTask("Clean it", workbook_name="Sales.xlsx")
        with patch("skills.excel_shared.list_open_workbooks", return_value=[]):
            self.assertTrue(core._resolve_named_workbook(task))

        self.assertIsNone(task.workbook_name)
        self.assertEqual("Sales.xlsx", task.attached_file_name)
        self.assertTrue(task.workbook_choice_pending)
        self.assertIn("find_local_files", core._workbook_choice_context(task))


class TimelineTests(unittest.TestCase):
    def test_notes_and_steps_interleave_and_retries_collapse(self):
        steps = [
            {"type": "reasoning", "text": "Found 14 duplicate rows. Removing them now."},
            _action("remove_duplicates", status="failed", verified=False, sheet_name="Data"),
            _action("remove_duplicates", sheet_name="Data"),
            {"type": "reasoning", "text": "All done: the data is clean."},
        ]
        timeline = progress_timeline(steps, is_done=True)

        self.assertEqual(
            [("note", "Found 14 duplicate rows. Removing them now."),
             ("step", "Removed duplicate rows \u00b7 Data")],
            [(entry["kind"], entry["text"]) for entry in timeline],
        )
        self.assertEqual("done", timeline[-1]["status"])

    def test_latest_note_shows_while_running(self):
        steps = [{"type": "reasoning", "text": "Building the monthly summary next."}]
        self.assertEqual("note", progress_timeline(steps, is_done=False)[-1]["kind"])


if __name__ == "__main__":
    unittest.main()


class PlanInsteadOfWorkScenarioTests(unittest.TestCase):
    """The agent answered a clear request with a plan and "reply Confirm"."""

    def test_plan_reply_is_pushed_to_work_then_kept_as_the_same_conversation(self):
        import config
        from agent import providers
        from skills import excel_shared

        plan = "Proposed plan: clean the data, then build the dashboard. Please reply Confirm so I can proceed."
        calls = []

        def fake_turn(task, _system_prompt):
            calls.append([m.get("content") for m in task.messages if isinstance(m, dict)])
            return [], [plan], "end_turn"

        task = core.AgentTask("Clean the data in Sales.xlsx and build a dashboard.")
        books = [{"workbook_name": "Sales.xlsx", "excel_app_pid": 1, "blank": False, "sheets": []}]
        with patch("agent.core._route_needs_workbook", return_value=True), \
                patch.object(config, "VISUAL_ONLY_MODE", False), \
                patch.object(config, "ENABLE_TASK_PLANNER", False), \
                patch.object(excel_shared, "list_open_workbooks", return_value=books), \
                patch.object(providers, "active_provider_name", return_value="openai"), \
                patch.object(providers, "call_openai", side_effect=fake_turn):
            core.run_task(task)

        self.assertEqual(2, len(calls), "one push to start working, then stop on the question")
        self.assertIn("do not propose a plan", str(calls[1][-1]))
        self.assertTrue(task.awaiting_answer)
        self.assertEqual("awaiting_approval", core.get_task_completion_status(task))
        self.assertFalse(task.final_response.startswith("INCOMPLETE"))

        task.resume("proceed with executing this plan")
        self.assertEqual("Clean the data in Sales.xlsx and build a dashboard.", task.instruction)
        self.assertIn("proceed with executing this plan", task.messages[-1]["content"])
