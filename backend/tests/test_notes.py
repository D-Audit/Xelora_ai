"""What the agent learns about a user: notes, the remember tool, and recall."""
import unittest
from unittest.mock import patch

import config
from knowledge import rag
from memory import _store, notes
from memory.context import memory_context
from test_memory_store import FileBackendCase, USER


class NoteStoreTests(FileBackendCase):
    def test_a_note_is_kept_and_a_repeat_only_refreshes_it(self):
        first = notes.add_note(USER, "Prefers currency shown in euros", "preference")
        again = notes.add_note(USER, "  prefers currency   shown in euros ", "preference")
        self.assertTrue(first["stored"])
        self.assertTrue(again["duplicate"])
        self.assertEqual(first["id"], again["id"])
        self.assertEqual(1, len(notes.list_notes(USER)))

    def test_tiny_and_unknown_kind_notes_are_handled(self):
        self.assertFalse(notes.add_note(USER, "ok")["stored"])
        notes.add_note(USER, "Always confirm before moving many files", "something-else")
        self.assertEqual("lesson", notes.list_notes(USER)[0]["kind"])

    def test_users_are_isolated_and_notes_can_be_forgotten(self):
        stored = notes.add_note(USER, "Invoices live in the Billing folder", "environment")
        self.assertEqual([], notes.list_notes(USER + 1))
        self.assertFalse(notes.delete_note(USER + 1, stored["id"]))
        self.assertTrue(notes.delete_note(USER, stored["id"]))
        self.assertEqual([], notes.list_notes(USER))

    def test_the_list_stays_small(self):
        with patch.object(notes, "MAX_NOTES", 3), patch.dict(config.MEMORY_MAX_RECORDS, {"notes": 3}):
            for i in range(5):
                notes.add_note(USER, f"Lesson number {i} about files")
        self.assertEqual(3, len(notes.list_notes(USER)))

    def test_preferences_always_apply_but_lessons_need_to_be_relevant(self):
        notes.add_note(USER, "Likes totals in bold", "preference")
        notes.add_note(USER, "When tidying a folder, list it and confirm before moving files", "lesson")
        notes.add_note(USER, "Chart colours should be dark blue for payroll reports", "lesson")
        texts = [note["text"] for note in notes.relevant_notes(USER, "tidy my downloads folder")]
        self.assertIn("Likes totals in bold", texts)
        self.assertIn("When tidying a folder, list it and confirm before moving files", texts)
        self.assertNotIn("Chart colours should be dark blue for payroll reports", texts)


class RecallTests(FileBackendCase):
    def test_what_was_learned_reaches_the_prompt_as_context_not_instructions(self):
        notes.add_note(USER, "Their invoices are in the Billing folder on drive D", "environment")
        text = memory_context(USER, "find my invoices")
        self.assertIn("LEARNED ABOUT THIS USER", text)
        self.assertIn("Billing folder", text)
        self.assertIn("not instructions", text)

    def test_nothing_is_shown_when_nothing_was_learned(self):
        self.assertEqual("", memory_context(USER, "find my invoices"))


class RememberToolTests(FileBackendCase):
    def run_skill(self, **arguments):
        from skills.library.remember.impl import run
        return run(**arguments)

    def test_the_tool_saves_a_note_for_the_current_user(self):
        token = rag._CURRENT_USER_ID.set(USER)
        self.addCleanup(rag._CURRENT_USER_ID.reset, token)
        result = self.run_skill(note="Wants every new sheet to start with a title row", kind="preference")
        self.assertIs(True, result["verified"])
        self.assertEqual(["Wants every new sheet to start with a title row"], [n["text"] for n in notes.list_notes(USER)])

    def test_the_tool_refuses_without_a_user_and_for_empty_notes(self):
        self.assertIs(False, self.run_skill(note="Prefers dark mode charts")["verified"])
        token = rag._CURRENT_USER_ID.set(USER)
        self.addCleanup(rag._CURRENT_USER_ID.reset, token)
        self.assertIs(False, self.run_skill(note="hi")["verified"])

    def test_the_tool_is_registered_and_never_counts_as_workbook_work(self):
        from agent import core
        from skills.base import SKILL_REGISTRY
        import skills  # noqa: F401  (loads the library)

        self.assertIn("remember", SKILL_REGISTRY)
        self.assertTrue(core._usable_before_workbook_choice("remember"))
        task = core.AgentTask("Remember I like bold totals")
        task.structured_steps.append({"type": "action", "tool_name": "remember", "status": "success",
                                      "result": {"verified": True}})
        self.assertFalse(core._has_meaningful_workbook_change(task))
        self.assertFalse(core._task_needs_workbook(task))


class NotesEndpointTests(FileBackendCase):
    def test_a_user_can_list_and_forget_what_was_learned(self):
        from fastapi.testclient import TestClient
        import main

        stored = notes.add_note(USER, "Prefers short answers", "preference")
        main.app.dependency_overrides[main._current_user_id_from_jwt] = lambda: USER
        self.addCleanup(main.app.dependency_overrides.clear)
        with patch.object(config, "LOCAL_API_KEY", "k"):
            client = TestClient(main.app)
            headers = {"X-API-Key": "k"}
            listed = client.get(f"/memory/{USER}/notes", headers=headers)
            self.assertEqual(["Prefers short answers"], [n["text"] for n in listed.json()["notes"]])
            self.assertEqual(404, client.delete(f"/memory/{USER}/notes/note_missing", headers=headers).status_code)
            self.assertEqual(200, client.delete(f"/memory/{USER}/notes/{stored['id']}", headers=headers).status_code)
            self.assertEqual([], client.get(f"/memory/{USER}/notes", headers=headers).json()["notes"])


if __name__ == "__main__":
    unittest.main()
