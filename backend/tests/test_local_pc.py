"""PC file tools: useful on the user's own computer, fenced off everywhere it matters."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import config
from agent import core, providers
from agent.router import route_instruction
from tools import local_pc


class LocalPcTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.home = Path(self._tmp.name).resolve()
        for name in ("Desktop", "Documents", "Downloads"):
            (self.home / name).mkdir()
        self._patches = [
            patch.object(local_pc.Path, "home", return_value=self.home),
            patch.dict(os.environ, {"OneDrive": "", "OneDriveConsumer": "", "XELORA_DATA_DIR": ""}),
        ]
        for item in self._patches:
            item.start()

    def tearDown(self):
        for item in reversed(self._patches):
            item.stop()
        self._tmp.cleanup()

    def write(self, relative, text="x"):
        path = self.home / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path


class ScopeTests(LocalPcTestCase):
    def test_known_folders_and_home_paths_resolve(self):
        self.assertEqual(self.home / "Desktop" / "a.csv", local_pc.resolve_local_path("Desktop/a.csv"))
        self.assertEqual(self.home / "Downloads", local_pc.resolve_local_path("~/Downloads"))

    def test_outside_hidden_and_secret_paths_are_refused(self):
        for raw in ("/etc/passwd", "~/.ssh/id_rsa", "Desktop/.env", "Documents/server.key",
                    "~/AppData/Roaming/x.txt"):
            with self.assertRaises(PermissionError, msg=raw):
                local_pc.resolve_local_path(raw)


class ToolTests(LocalPcTestCase):
    def test_find_by_name_newest_first_and_by_type(self):
        self.write("Desktop/Budget 2024.xlsx")
        self.write("Documents/Finance/budget_2025.xlsx")
        self.write("Downloads/notes.txt")
        self.write("Desktop/~$Budget 2024.xlsx")  # Office lock file
        result = local_pc.find_local_files("budget")
        names = {item["name"] for item in result["matches"]}
        self.assertEqual({"Budget 2024.xlsx", "budget_2025.xlsx"}, names)
        self.assertEqual(["notes.txt"], [m["name"] for m in local_pc.find_local_files(file_types=["txt"])["matches"]])

    def test_list_read_and_save_without_overwriting(self):
        self.write("Documents/report.csv", "a,b\n1,2\n")
        listing = local_pc.list_local_folder("Documents")
        self.assertEqual(["report.csv"], [entry["name"] for entry in listing["entries"]])
        self.assertIn("1,2", local_pc.read_local_file("Documents/report.csv")["content"])

        saved = local_pc.save_local_file("Documents/summary.md", "# Totals")
        self.assertTrue(saved["verified"])
        again = local_pc.save_local_file("Documents/summary.md", "# New")
        self.assertEqual("already_exists", again["status"])
        self.assertEqual("# Totals", (self.home / "Documents/summary.md").read_text())
        self.assertTrue(local_pc.save_local_file("Documents/summary.md", "# New", overwrite=True)["verified"])
        with self.assertRaises(ValueError):
            local_pc.save_local_file("Documents/run.bat", "echo hi")

    def test_copy_move_and_rename(self):
        self.write("Downloads/inv1.pdf")
        local_pc.create_local_folder("Documents/Invoices")
        moved = local_pc.move_local_file("Downloads/inv1.pdf", "Documents/Invoices")
        self.assertTrue(moved["verified"])
        self.assertTrue((self.home / "Documents/Invoices/inv1.pdf").exists())
        copied = local_pc.copy_local_file("Documents/Invoices/inv1.pdf", "Desktop/invoice-copy.pdf")
        self.assertTrue(copied["verified"])
        self.assertEqual("already_exists",
                         local_pc.copy_local_file("Documents/Invoices/inv1.pdf", "Desktop/invoice-copy.pdf")["status"])

    def test_programs_are_never_opened(self):
        self.write("Downloads/setup.exe")
        with self.assertRaises(PermissionError):
            local_pc.open_local_file("Downloads/setup.exe")


class WiringTests(unittest.TestCase):
    def test_tools_are_offered_only_on_the_users_pc(self):
        with patch.object(config, "ENABLE_LOCAL_PC_TOOLS", False):
            self.assertNotIn("find_local_files", {t["name"] for t in providers.build_claude_tools()})
        with patch.object(config, "ENABLE_LOCAL_PC_TOOLS", True):
            names = {t["name"] for t in providers.build_claude_tools()}
            self.assertTrue(set(local_pc.LOCAL_PC_TOOLS) <= names)
            gemini = {d["name"] for d in providers.build_gemini_tools()[0]["function_declarations"]}
            self.assertTrue(set(local_pc.LOCAL_PC_TOOLS) <= gemini)

    def test_disabled_on_a_server_even_if_the_model_asks(self):
        from agent.permissions import decide_action
        from agent.tool_registry import local_pc_tool_spec
        with patch.object(config, "ENABLE_LOCAL_PC_TOOLS", False):
            decision = decide_action(local_pc_tool_spec("read_local_file"), planning_only=False,
                                     tool_input={"path": "Desktop/a.txt"})
        self.assertFalse(decision.allowed)
        self.assertEqual("disabled", decision.status)

    def test_file_requests_do_not_open_excel(self):
        route = route_instruction("organize the invoices in my downloads folder")
        self.assertIn("local_files", route.capabilities())
        self.assertNotIn("excel_skills", route.capabilities())

    def test_excel_starts_on_demand_when_nothing_of_the_users_is_open(self):
        task = core.AgentTask("organise my downloads, then make a summary sheet")
        task.workbook_choice_pending = True
        with patch("skills.excel_shared.list_open_workbooks", return_value=[]), \
                patch.object(core, "_start_new_task_workbook") as start, \
                patch.object(core, "_keep_excel_visible"):
            self.assertIsNone(core._workbook_on_demand(task))
        start.assert_called_once()

    def test_on_demand_shows_the_users_open_workbooks(self):
        task = core.AgentTask("make a summary sheet")
        task.workbook_choice_pending = True
        book = {"workbook_name": "Sales.xlsx", "blank": False, "sheets": [], "sheet_count": 0}
        with patch("skills.excel_shared.list_open_workbooks", return_value=[book]), \
                patch.object(core, "_start_new_task_workbook") as start:
            result = core._workbook_on_demand(task)
        start.assert_not_called()
        self.assertEqual("workbook_not_chosen", result["status"])
        self.assertIn("Sales.xlsx", result["open_workbooks"])


if __name__ == "__main__":
    unittest.main()
