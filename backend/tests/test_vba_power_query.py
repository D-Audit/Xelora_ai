"""VBA and Power Query skills: source checks (pure) and the skills against simulated Excel objects.

The Excel/COM objects are simulated: Windows Excel still needs a release smoke test.
"""
import unittest
from unittest.mock import MagicMock, patch

from skills.office_code import (
    GENERATED_MARKER,
    check_m_source,
    check_vba_source,
    risky_vba_calls,
    table_name_for,
    valid_module_name,
    valid_query_name,
)

GOOD_VBA = """Option Explicit

Sub BuildSummary()
    Dim ws As Worksheet, i As Long
    Set ws = ThisWorkbook.Worksheets("Data")
    With ws
        For i = 2 To 10
            If .Cells(i, 1).Value > 5 Then
                .Cells(i, 2).Value = "High"
            Else
                .Cells(i, 2).Value = "Low"
            End If
        Next i
    End With
End Sub

Function Double(x As Double) As Double
    Double = x * 2
End Function
"""

GOOD_M = """let
    Source = Csv.Document(File.Contents("C:\\Data\\sales.csv"), [Delimiter=",", Encoding=65001]),
    Promoted = Table.PromoteHeaders(Source, [PromoteAllScalars=true])
in
    Promoted"""


class VbaSourceTests(unittest.TestCase):
    def test_valid_macro_passes_and_lists_its_procedures(self):
        result = check_vba_source(GOOD_VBA)
        self.assertTrue(result["ok"], result)
        self.assertEqual(["BuildSummary", "Double"], result["procedures"])
        self.assertIn("\r\n", result["code"])

    def test_unbalanced_blocks_are_caught_before_excel_would_stop_on_them(self):
        broken = {
            "missing End Sub": "Sub A()\n x = 1\n",
            "missing End If": "Sub A()\n If x > 1 Then\n y = 2\nEnd Sub",
            "missing Next": "Sub A()\n For i = 1 To 3\n y = 2\nEnd Sub",
            "missing Loop": "Sub A()\n Do While x < 3\n x = x + 1\nEnd Sub",
            "missing End With": "Sub A()\n With Range(\"A1\")\n .Value = 1\nEnd Sub",
            "missing End Select": "Sub A()\n Select Case x\n Case 1\n y = 1\nEnd Sub",
        }
        for name, code in broken.items():
            with self.subTest(name):
                self.assertFalse(check_vba_source(code)["ok"])

    def test_single_line_if_and_colon_statements_are_not_blocks(self):
        code = "Sub A()\n If x > 1 Then y = 2\n For i = 1 To 3: z = z + i: Next i\nEnd Sub"
        self.assertTrue(check_vba_source(code)["ok"], check_vba_source(code))

    def test_next_with_two_counters_closes_two_loops(self):
        code = "Sub A()\n For i = 1 To 2\n For j = 1 To 2\n x = 1\n Next j, i\nEnd Sub"
        self.assertTrue(check_vba_source(code)["ok"])

    def test_keywords_inside_strings_and_comments_are_ignored(self):
        code = "Sub A()\n ' End Sub If Then For\n x = \"End If For Next\"\nEnd Sub"
        self.assertTrue(check_vba_source(code)["ok"])

    def test_line_continuations_are_joined(self):
        code = "Sub A()\n If x > 1 And _\n y > 2 Then\n z = 1\n End If\nEnd Sub"
        self.assertTrue(check_vba_source(code)["ok"], check_vba_source(code))

    def test_no_procedure_or_empty_code_is_rejected(self):
        self.assertFalse(check_vba_source("")["ok"])
        self.assertFalse(check_vba_source("Option Explicit\nDim x As Long")["ok"])

    def test_dangerous_calls_are_blocked(self):
        for code in (
            'Sub A()\n Shell "cmd /c del *.*"\nEnd Sub',
            'Sub A()\n x = Shell("calc.exe")\nEnd Sub',
            'Sub A()\n CreateObject("WScript.Shell").Run "x"\nEnd Sub',
            'Sub A()\n Kill "C:\\a.txt"\nEnd Sub',
            'Sub A()\n SendKeys "^c"\nEnd Sub',
            'Sub A()\n Set h = CreateObject("MSXML2.XMLHTTP")\nEnd Sub',
            'Private Declare PtrSafe Function Beep Lib "kernel32" (ByVal a As Long) As Long\nSub A()\nEnd Sub',
            'Sub A()\n ThisWorkbook.VBProject.VBComponents.Add 1\nEnd Sub',
        ):
            with self.subTest(code=code):
                result = check_vba_source(code)
                self.assertFalse(result["ok"])
                self.assertTrue(result["blocked"])

    def test_ordinary_names_that_look_like_blocked_words_are_allowed(self):
        code = "Sub A()\n Dim shell As Long\n Dim kill As Long\n shell = 1\n kill = 2\nEnd Sub"
        result = check_vba_source(code)
        self.assertEqual([], result["blocked"])
        self.assertEqual([], risky_vba_calls(code))

    def test_msgbox_is_a_warning_not_a_refusal(self):
        result = check_vba_source('Sub A()\n MsgBox "hi"\nEnd Sub')
        self.assertTrue(result["ok"])
        self.assertTrue(result["warnings"])

    def test_module_names(self):
        self.assertTrue(valid_module_name("Report_Macros"))
        for bad in ("", "1Module", "My Module", "a" * 32, "Mod-ule"):
            self.assertFalse(valid_module_name(bad), bad)


class PowerQuerySourceTests(unittest.TestCase):
    def test_valid_m_passes(self):
        result = check_m_source(GOOD_M)
        self.assertTrue(result["ok"], result)
        self.assertIn("\r\n", result["code"])

    def test_m_must_be_let_in_and_lowercase(self):
        self.assertFalse(check_m_source("")["ok"])
        self.assertFalse(check_m_source("Table.FromRows({})")["ok"])
        self.assertFalse(check_m_source("Let\n Source = 1\nIn\n Source")["ok"])
        self.assertFalse(check_m_source("let\n Source = 1")["ok"])

    def test_unbalanced_brackets_and_unclosed_strings_are_caught(self):
        self.assertFalse(check_m_source('let\n S = Table.FromRows({{1,2}\nin\n S')["ok"])
        self.assertFalse(check_m_source('let\n S = "abc\nin\n S')["ok"])

    def test_comments_and_strings_do_not_confuse_the_check(self):
        code = 'let\n // in the middle ( of nothing\n S = "a (b", /* ) */ T = 1\nin\n S'
        self.assertTrue(check_m_source(code)["ok"], check_m_source(code))

    def test_web_queries_must_name_a_public_address(self):
        no_url = "let\n S = Web.Contents(Address)\nin\n S"
        self.assertFalse(check_m_source(no_url)["ok"])
        private = 'let\n S = Web.Contents("http://127.0.0.1/secret")\nin\n S'
        self.assertFalse(check_m_source(private)["ok"])

    def test_system_folders_are_refused(self):
        code = 'let\n S = Folder.Files("C:\\Windows\\System32")\nin\n S'
        self.assertFalse(check_m_source(code)["ok"])

    def test_names(self):
        self.assertTrue(valid_query_name("Sales Data 2026"))
        for bad in ("", " x", 'a"b', "a" * 81):
            self.assertFalse(valid_query_name(bad), bad)
        self.assertEqual("Sales_Data", table_name_for("Sales Data"))
        self.assertTrue(table_name_for("2026 data").startswith("Q_"))


# ── skills against simulated Excel ──────────────────────────────────────────

class FakeCodeModule:
    def __init__(self, text=""):
        self.text = text

    @property
    def CountOfLines(self):
        return len(self.text.split("\r\n")) if self.text else 0

    CountOfDeclarationLines = 0

    def AddFromString(self, code):
        self.text = (self.text + "\r\n" if self.text else "") + code

    def Lines(self, start, count):
        return "\r\n".join(self.text.split("\r\n")[start - 1:start - 1 + count])

    def _procs(self):
        import re
        out = {}
        lines = self.text.split("\r\n")
        for index, line in enumerate(lines, start=1):
            m = re.match(r"(?i)\s*(?:public\s+|private\s+)?(sub|function)\s+(\w+)", line)
            if m:
                end = next(i for i in range(index, len(lines) + 1) if re.match(r"(?i)\s*end\s+(sub|function)", lines[i - 1]))
                out[m.group(2)] = (index, end - index + 1)
        return out

    def ProcStartLine(self, name, kind):
        return self._procs()[name][0]

    def ProcCountLines(self, name, kind):
        return self._procs()[name][1]

    def ProcBodyLine(self, name, kind):
        return self._procs()[name][0]

    def ProcOfLine(self, line, kind):
        for name, (start, length) in self._procs().items():
            if start <= line < start + length:
                return name
        raise Exception("no procedure")

    def DeleteLines(self, start, count):
        lines = self.text.split("\r\n")
        del lines[start - 1:start - 1 + count]
        self.text = "\r\n".join(lines)


class FakeComponent:
    def __init__(self, name, text="", kind=1):
        self.Name, self.Type, self.CodeModule = name, kind, FakeCodeModule(text)


class FakeVBComponents(list):
    def Add(self, kind):
        component = FakeComponent("Module1", kind=kind)
        self.append(component)
        return component

    def Remove(self, component):
        list.remove(self, component)

    @property
    def Count(self):
        return len(self)


class FakeWorkbook:
    def __init__(self, name="Book.xlsm", components=None):
        self.name = name
        self.api = MagicMock()
        self.api.VBProject.VBComponents = FakeVBComponents(components or [])
        self.api.CodeName = "ThisWorkbook"
        self.api.Path = "C:\\Books"
        self.sheets = []
        self.app = MagicMock()
        self.saved = 0

    def save(self):
        self.saved += 1


def _run(module, workbook, *args, **kwargs):
    with patch.object(module, "get_active_workbook", return_value=workbook):
        return module.run(*args, **kwargs)


class VbaSkillTests(unittest.TestCase):
    def test_create_writes_checks_and_reads_back(self):
        from skills.library.create_vba_macro import impl

        wb = FakeWorkbook()
        result = _run(impl, wb, "Report_Macros", GOOD_VBA)
        self.assertTrue(result["verified"], result)
        self.assertEqual("module_created", result["status"])
        module = wb.api.VBProject.VBComponents[0]
        self.assertEqual("Report_Macros", module.Name)
        self.assertTrue(module.CodeModule.text.startswith(GENERATED_MARKER))
        self.assertEqual(["BuildSummary", "Double"], result["procedures"])

    def test_broken_or_dangerous_code_is_never_written(self):
        from skills.library.create_vba_macro import impl

        wb = FakeWorkbook()
        broken = _run(impl, wb, "M1", "Sub A()\n If x Then\nEnd Sub")
        self.assertEqual("vba_syntax_problem", broken["status"])
        danger = _run(impl, wb, "M1", 'Sub A()\n Shell "x"\nEnd Sub')
        self.assertEqual("vba_blocked", danger["status"])
        self.assertEqual(0, len(wb.api.VBProject.VBComponents))

    def test_a_users_own_module_is_not_overwritten_but_ours_is_replaced(self):
        from skills.library.create_vba_macro import impl

        mine = FakeComponent("Report_Macros", "Sub Mine()\r\nEnd Sub")
        wb = FakeWorkbook(components=[mine])
        refused = _run(impl, wb, "Report_Macros", GOOD_VBA)
        self.assertEqual("module_exists", refused["status"])
        self.assertIs(mine, wb.api.VBProject.VBComponents[0])

        ours = FakeComponent("Report_Macros", GENERATED_MARKER + "\r\nSub Old()\r\nEnd Sub")
        wb = FakeWorkbook(components=[ours])
        done = _run(impl, wb, "Report_Macros", GOOD_VBA)
        self.assertTrue(done["verified"], done)
        self.assertEqual(["Report_Macros"], done["replaced"])

    def test_untrusted_vba_access_is_reported_not_bypassed(self):
        from skills.library.create_vba_macro import impl

        wb = FakeWorkbook()
        type(wb.api).VBProject = property(lambda self: (_ for _ in ()).throw(Exception("no access")))
        self.addCleanup(lambda: delattr(type(wb.api), "VBProject"))
        self.assertEqual("trust_not_enabled", _run(impl, wb, "M1", GOOD_VBA)["status"])

    def test_xlsx_workbook_gets_the_strip_warning(self):
        from skills.library.create_vba_macro import impl

        result = _run(impl, FakeWorkbook(name="Book.xlsx"), "M1", GOOD_VBA)
        self.assertFalse(result["workbook_is_macro_enabled_format"])
        self.assertIn("save_as_macro_enabled", result["verification_note"])

    def test_list_finds_every_procedure(self):
        from skills.library.list_vba_macros import impl

        wb = FakeWorkbook(components=[FakeComponent("M1", "Sub A()\r\nEnd Sub\r\nFunction B()\r\nEnd Function")])
        result = _run(impl, wb)
        self.assertEqual(["A", "B"], [m["name"] for m in result["macros"]])
        self.assertEqual("function", result["macros"][1]["kind"])

    def test_run_macro_unknown_name_lists_real_ones(self):
        from skills.library.run_macro import impl

        wb = FakeWorkbook(components=[FakeComponent("M1", "Sub Real()\r\nEnd Sub")])
        result = _run(impl, wb, "Typo")
        self.assertEqual("macro_not_found", result["status"])
        self.assertIn("M1.Real", result["available_macros"])
        wb.app.macro.assert_not_called()

    def test_run_macro_runs_a_real_one_with_a_qualified_name(self):
        from skills.library.run_macro import impl

        wb = FakeWorkbook(components=[FakeComponent("M1", "Sub Real()\r\nEnd Sub")])
        result = _run(impl, wb, "Real")
        self.assertTrue(result["verified"])
        wb.app.macro.assert_called_once_with("'Book.xlsm'!Real")

    def test_run_macro_asks_before_running_risky_code(self):
        from skills.library.run_macro import impl

        wb = FakeWorkbook(components=[FakeComponent("M1", 'Sub Real()\r\nShell "calc"\r\nEnd Sub')])
        held = _run(impl, wb, "Real")
        self.assertEqual("needs_confirmation", held["status"])
        wb.app.macro.assert_not_called()
        confirmed = _run(impl, wb, "Real", confirmed_by_user=True)
        self.assertTrue(confirmed["verified"])

    def test_run_macro_failure_is_reported_not_raised(self):
        from skills.library.run_macro import impl

        wb = FakeWorkbook(components=[FakeComponent("M1", "Sub Real()\r\nEnd Sub")])
        wb.app.macro.return_value.side_effect = Exception("Run-time error 9")
        result = _run(impl, wb, "Real")
        self.assertEqual("macro_failed", result["status"])
        self.assertFalse(result["verified"])

    def test_button_needs_an_existing_macro_and_is_verified_by_its_wiring(self):
        from skills.library.add_macro_button import impl

        wb = FakeWorkbook(components=[FakeComponent("M1", "Sub Real()\r\nEnd Sub")])
        sheet = MagicMock()
        wb.sheets = MagicMock()
        wb.sheets.__getitem__.return_value = sheet
        missing = _run(impl, wb, "S", "B2", "Go", "Nope")
        self.assertEqual("macro_not_found", missing["status"])
        sheet.api.Buttons.assert_not_called()

        counts = iter([0, 1])
        buttons = MagicMock()
        type(buttons).Count = property(lambda self: next(counts))
        button = MagicMock()
        button.OnAction = "Real"
        buttons.Add.return_value = button
        sheet.api.Buttons.return_value = buttons
        ok = _run(impl, wb, "S", "B2", "Go", "Real")
        self.assertTrue(ok["verified"], ok)

    def test_delete_clears_sheet_modules_and_removes_standard_ones(self):
        from skills.library.delete_vba_macro import impl

        wb = FakeWorkbook(components=[FakeComponent("M1", "Sub A()\r\nEnd Sub"),
                                      FakeComponent("Sheet1", "Sub B()\r\nEnd Sub", kind=100)])
        removed = _run(impl, wb, "M1")
        self.assertEqual("module_deleted", removed["status"])
        self.assertTrue(removed["verified"])
        cleared = _run(impl, wb, "Sheet1")
        self.assertEqual("module_cleared", cleared["status"])
        self.assertTrue(cleared["verified"])
        self.assertEqual(2, wb.saved)

    def test_delete_never_saves_a_workbook_that_has_no_file_yet(self):
        from skills.library.delete_vba_macro import impl

        wb = FakeWorkbook(components=[FakeComponent("M1", "Sub A()\r\nEnd Sub")])
        wb.api.Path = ""
        _run(impl, wb, "M1")
        self.assertEqual(0, wb.saved)


class PowerQuerySkillTests(unittest.TestCase):
    def test_bad_m_code_is_refused_before_touching_excel(self):
        from skills.library.create_power_query import impl

        with patch.object(impl, "get_active_workbook") as get:
            result = impl.run("Sales", "not m code")
        self.assertEqual("m_code_problem", result["status"])
        get.assert_not_called()

    def test_invalid_names_and_modes_are_refused(self):
        from skills.library.create_power_query import impl

        self.assertEqual("invalid_query_name", impl.run('bad"name', GOOD_M)["status"])
        self.assertEqual("invalid_load_to", impl.run("Sales", GOOD_M, load_to="cloud")["status"])

    def test_excel_without_power_query_is_reported(self):
        from skills.library.create_power_query import impl

        wb = MagicMock()
        type(wb.api).Queries = property(lambda self: (_ for _ in ()).throw(Exception("old excel")))
        result = _run(impl, wb, "Sales", GOOD_M)
        self.assertEqual("power_query_unavailable", result["status"])

    def test_connection_only_is_not_claimed_as_proven_to_work(self):
        from skills.library.create_power_query import impl

        queries = MagicMock()
        queries.Count = 0
        wb = MagicMock()
        wb.api.Queries = queries
        with patch.object(impl, "find_query", side_effect=[None, object()]):
            result = _run(impl, wb, "Sales", GOOD_M, load_to="connection_only")
        queries.Add.assert_called_once()
        self.assertEqual("query_created", result["status"])
        self.assertIn("not", result["verification_note"].lower())

    def test_refresh_with_nothing_loaded_says_so(self):
        from skills.library.refresh_power_query import impl

        with patch.object(impl, "query_tables", return_value=[]):
            result = _run(impl, MagicMock(), "Sales")
        self.assertEqual("nothing_to_refresh", result["status"])
        self.assertFalse(result["verified"])

    def test_refresh_reports_row_counts_and_failures(self):
        from skills.library.refresh_power_query import impl

        good = MagicMock()
        good.ListRows.Count = 5
        bad = MagicMock()
        bad.QueryTable.Refresh.side_effect = Exception("credentials needed")
        tables = [{"sheet": "A", "table": good, "name": "T1", "query": "Q1"},
                  {"sheet": "B", "table": bad, "name": "T2", "query": "Q2"}]
        with patch.object(impl, "query_tables", return_value=tables):
            result = _run(impl, MagicMock())
        self.assertEqual("refresh_failed", result["status"])
        self.assertEqual([True, False], [t["ok"] for t in result["tables"]])
        self.assertIn("credentials needed", result["verification_note"])


class RegistrationTests(unittest.TestCase):
    def test_skills_load_with_matching_schemas(self):
        import inspect
        from skills.base import SKILL_REGISTRY
        import skills  # noqa: F401  (loads the library)

        for name in ("create_vba_macro", "run_macro", "create_power_query", "list_power_queries",
                     "refresh_power_query", "add_macro_button", "list_vba_macros", "delete_vba_macro"):
            with self.subTest(skill=name):
                self.assertIn(name, SKILL_REGISTRY)
                entry = SKILL_REGISTRY[name]
                params = inspect.signature(entry["func"]).parameters
                self.assertEqual(set(params), set(entry["input_schema"].get("properties", {})))


if __name__ == "__main__":
    unittest.main()
