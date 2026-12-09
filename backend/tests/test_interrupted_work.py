"""A run that was cut off remembers what it was doing, and the user working alongside it does not stop it."""
import json
import os
import unittest
from unittest.mock import patch

os.environ.setdefault("LOCAL_API_KEY", "test-api-key")

from agent.core import (  # noqa: E402
    AgentTask,
    _is_user_busy_failure,
    _run_ended_unfinished,
    build_checkpoint,
    restore_checkpoint,
    update_work_journal,
)


def _action(name, ok=True, **inp):
    return {
        "type": "action", "tool_name": name, "input": inp, "status": "success" if ok else "failed",
        "result": {"verified": ok, **({} if ok else {"error": "boom"})},
    }


def _task_with_work():
    task = AgentTask("Build the Q3 sales report with a chart")
    task.structured_steps = [
        _action("create_sheets", names=["Q3"]),
        _action("inspect_workbook"),
        _action("insert_formula", ok=False, cell="B2"),
    ]
    update_work_journal(task)
    return task


class WorkJournalTests(unittest.TestCase):
    def test_journal_records_edits_and_failures_but_not_plain_reads(self):
        task = _task_with_work()
        self.assertEqual(len(task.work_journal), 2)
        self.assertTrue(task.work_journal[0].startswith("done: create_sheets"))
        self.assertTrue(task.work_journal[1].startswith("NOT VERIFIED: insert_formula"))

    def test_updating_twice_does_not_duplicate_entries(self):
        task = _task_with_work()
        update_work_journal(task)
        self.assertEqual(len(task.work_journal), 2)

    def test_journal_is_bounded(self):
        task = AgentTask("x")
        task.structured_steps = [_action("write_range", cell=f"A{i}") for i in range(200)]
        update_work_journal(task)
        self.assertLessEqual(len(task.work_journal), 60)
        self.assertIn("A199", task.work_journal[-1])


class ResumeAfterInterruptionTests(unittest.TestCase):
    def test_a_run_cut_off_midway_is_unfinished_and_survives_a_restart(self):
        task = _task_with_work()  # not done: the process died here
        saved = json.loads(json.dumps(build_checkpoint(task)))
        self.assertTrue(saved["unfinished"])

        rebuilt = AgentTask("Build the Q3 sales report with a chart")
        rebuilt.is_done = True  # how main._reconstruct_task_from_db leaves a rebuilt task
        restore_checkpoint(rebuilt, saved)
        self.assertTrue(rebuilt.unfinished_work)
        self.assertEqual(rebuilt.work_journal, task.work_journal)

    def test_continue_after_an_interruption_keeps_the_original_request_and_the_work_done(self):
        rebuilt = AgentTask("continue")
        rebuilt.is_done = True
        restore_checkpoint(rebuilt, build_checkpoint(_task_with_work()))
        with patch("agent.core.providers.task_provider", return_value="openai"):
            rebuilt.resume("continue")
        brief = rebuilt.messages[0]["content"]
        self.assertEqual(len(rebuilt.messages), 1)
        self.assertIn("Build the Q3 sales report with a chart", brief)
        self.assertIn("create_sheets", brief)
        self.assertIn("The user now says: continue", brief)
        self.assertEqual(rebuilt.instruction, "Build the Q3 sales report with a chart")
        self.assertFalse(rebuilt.unfinished_work)
        self.assertEqual(rebuilt.work_journal[0][:5], "done:")  # the record carries on, not restarts

    def test_a_finished_task_is_not_treated_as_interrupted(self):
        task = _task_with_work()
        task.is_done = True
        task.final_response = "Done. The report is ready."
        self.assertFalse(_run_ended_unfinished(task))
        self.assertFalse(build_checkpoint(task)["unfinished"])
        with patch("agent.core.providers.task_provider", return_value="openai"):
            task.resume("now make it bold")
        self.assertEqual(task.instruction, "now make it bold")
        self.assertEqual(task.work_journal, [])

    def test_an_incomplete_run_with_work_done_can_be_continued(self):
        task = _task_with_work()
        task.is_done = True
        task.final_response = "INCOMPLETE: I paused here because I wasn't making further progress."
        self.assertTrue(_run_ended_unfinished(task))
        with patch("agent.core.providers.task_provider", return_value="openai"):
            task.resume("continue")
        self.assertIn("Build the Q3 sales report", task.messages[0]["content"])

    def test_a_question_waiting_for_an_answer_is_not_an_interruption(self):
        task = _task_with_work()
        task.is_done = True
        task.awaiting_answer = True
        self.assertFalse(build_checkpoint(task)["unfinished"])


class UserWorkingAlongsideTests(unittest.TestCase):
    def test_a_refused_focus_change_is_recognised_as_the_user_being_busy(self):
        busy = {"verified": False, "error": "Windows did not allow Excel to become the foreground window, "
                                            "usually because the person is using another window right now."}
        self.assertTrue(_is_user_busy_failure(busy))
        self.assertFalse(_is_user_busy_failure({"verified": False, "error": "Cell is protected"}))
        self.assertFalse(_is_user_busy_failure("not a dict"))

    def test_focus_is_retried_before_giving_up(self):
        from vision import ui_control

        calls = []

        def flaky(window):
            calls.append(1)
            return len(calls) == 3  # the user stops typing on the third try

        with patch.object(ui_control, "_activate_excel_window_once", side_effect=flaky), \
                patch.object(ui_control.time, "sleep"):
            self.assertTrue(ui_control._activate_excel_window(object()))
        self.assertEqual(len(calls), 3)

    def test_focus_gives_up_after_a_bounded_number_of_tries(self):
        from vision import ui_control

        with patch.object(ui_control, "_activate_excel_window_once", return_value=False) as once, \
                patch.object(ui_control.time, "sleep"):
            self.assertFalse(ui_control._activate_excel_window(object()))
        self.assertEqual(once.call_count, ui_control._ACTIVATE_ATTEMPTS)


if __name__ == "__main__":
    unittest.main()
