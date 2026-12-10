"""skills/office_code.py - shared checks and helpers for the VBA and Power Query skills.

Nothing here talks to Excel except the small helpers that take a workbook or a
VBA code module. The source checks are pure functions so they can be tested
without Excel.

Why check the code first: Excel only reports a VBA compile error when the
macro is run, and it does so with a modal dialog that stops everything until a
person clicks it. Catching broken or dangerous code before it is written into
the workbook keeps the agent from hanging and keeps it from planting code that
can run programs, delete files or reach the network.
"""
from __future__ import annotations

import re

# First line of every module Xelora creates. Only a module carrying this marker
# is replaced when the same name is used again; a module the user wrote is
# never overwritten.
GENERATED_MARKER = "' Xelora-generated module"

_MODULE_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,30}$")


def valid_module_name(name) -> bool:
    return bool(_MODULE_NAME.fullmatch(str(name or "")))


# ── VBA source ──────────────────────────────────────────────────────────────

def _scrub_vba_line(line: str, keep_strings: bool) -> str:
    """One physical line without its comment. String contents are blanked unless kept."""
    out = []
    in_string = False
    i = 0
    while i < len(line):
        ch = line[i]
        if in_string:
            if ch == '"':
                if i + 1 < len(line) and line[i + 1] == '"':
                    out.append('""' if keep_strings else "")
                    i += 2
                    continue
                in_string = False
                out.append('"')
            else:
                out.append(ch if keep_strings else "")
        elif ch == '"':
            in_string = True
            out.append('"')
        elif ch == "'":
            break
        else:
            out.append(ch)
        i += 1
    return "".join(out)


def _logical_lines(code: str, keep_strings: bool = False) -> list[str]:
    """Code lines with continuations joined, comments and Rem/# lines dropped."""
    lines = []
    pending = ""
    for raw in str(code).replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        text = _scrub_vba_line(raw, keep_strings).rstrip()
        if text.endswith(" _"):
            pending += text[:-1] + " "
            continue
        text = (pending + text).strip()
        pending = ""
        if text and not re.match(r"(?i)^rem\b", text) and not text.startswith("#"):
            lines.append(text)
    if pending.strip():
        lines.append(pending.strip())
    return lines


_PROC_DECL = re.compile(
    r"^(?:(?:public|private|friend|static|global)\s+)*(sub|function|property\s+(?:get|let|set))\s+"
    r"([A-Za-z_][A-Za-z0-9_]*)",
    re.IGNORECASE,
)
_PROC_CLOSE = re.compile(r"^end\s+(sub|function|property)\b", re.IGNORECASE)
_IF_BLOCK = re.compile(r"^if\b.*\bthen$", re.IGNORECASE)

# What VBA that Xelora writes may not do. These can run programs, delete files,
# reach the network or rewrite code; the person can add such code themselves.
_BLOCKED_VBA = (
    (r"(?<![\w.])shell\s*\(|^shell\s+[\"\w]", "Shell (runs other programs)"),
    (r"wscript\.shell|shell\.application|\bshellexecute", "running other programs"),
    (r"(?:^|:|\bthen\b|\belse\b)\s*(?:kill|rmdir)\s+[\"\w(]|\.(?:deletefile|deletefolder)\b", "deleting files or folders"),
    (r"\bsendkeys\b", "sending keystrokes to other programs"),
    (r"urldownloadtofile|xmlhttp|winhttp|adodb\.stream|internetexplorer|msxml2\.", "network access"),
    (r"outlook\.application", "sending email"),
    (r"^(?:public\s+|private\s+)?declare\s+(?:ptrsafe\s+)?(?:function|sub)\b", "Windows API calls (Declare)"),
    (r"\bvbproject\b|\bvbcomponents\b|\bvbe\b", "editing VBA code from VBA"),
    (r"\b(?:savesetting|deletesetting)\b", "changing the Windows registry"),
    (r"\bexecuteexcel4macro\b", "Excel 4.0 macro commands"),
)


def risky_vba_calls(code: str) -> list[str]:
    """Plain-language list of the risky things this VBA does (empty when none)."""
    found = []
    for line in _logical_lines(code, keep_strings=True):
        for pattern, label in _BLOCKED_VBA:
            if label not in found and re.search(pattern, line, re.IGNORECASE):
                found.append(label)
    return found


def check_vba_source(code) -> dict:
    """Check VBA before it is written into a workbook.

    Returns {"ok", "problems", "blocked", "warnings", "procedures", "code"}.
    ``ok`` is False when the code is empty, its blocks do not balance (it
    would not compile), or it does something Xelora does not write.
    """
    text = str(code or "")
    result = {"ok": False, "problems": [], "blocked": [], "warnings": [], "procedures": [], "code": ""}
    if not text.strip():
        result["problems"].append("The VBA code is empty.")
        return result

    opens = {"procedure": 0, "If": 0, "For": 0, "Do": 0, "While": 0, "With": 0, "Select Case": 0}
    closes = dict.fromkeys(opens, 0)
    procedures = []
    for line in _logical_lines(text):
        declared = _PROC_DECL.match(line)
        if declared:
            opens["procedure"] += 1
            if declared.group(2) not in procedures:
                procedures.append(declared.group(2))
        if _IF_BLOCK.match(line):
            opens["If"] += 1
        for statement in (part.strip() for part in line.split(":")):
            if not statement:
                continue
            if _PROC_CLOSE.match(statement):
                closes["procedure"] += 1
            elif re.match(r"(?i)^end\s*if\b", statement):
                closes["If"] += 1
            elif re.match(r"(?i)^end\s+with\b", statement):
                closes["With"] += 1
            elif re.match(r"(?i)^end\s+select\b", statement):
                closes["Select Case"] += 1
            elif re.match(r"(?i)^for\b", statement):
                opens["For"] += 1
            elif re.match(r"(?i)^next\b", statement):
                closes["For"] += 1 + statement.count(",")  # "Next i, j" closes two loops
            elif re.match(r"(?i)^do\b", statement):
                opens["Do"] += 1
            elif re.match(r"(?i)^loop\b", statement):
                closes["Do"] += 1
            elif re.match(r"(?i)^while\b", statement):
                opens["While"] += 1
            elif re.match(r"(?i)^wend\b", statement):
                closes["While"] += 1
            elif re.match(r"(?i)^with\b", statement):
                opens["With"] += 1
            elif re.match(r"(?i)^select\s+case\b", statement):
                opens["Select Case"] += 1

    if not procedures:
        result["problems"].append("No Sub, Function or Property procedure was found; a macro needs at least one.")
    closers = {"procedure": "End Sub/End Function", "If": "End If", "For": "Next", "Do": "Loop",
               "While": "Wend", "With": "End With", "Select Case": "End Select"}
    openers = {"procedure": "Sub/Function/Property"}
    for name in opens:
        if opens[name] != closes[name]:
            result["problems"].append(
                f"Unbalanced blocks: {opens[name]} x {openers.get(name, name)} but {closes[name]} x "
                f"{closers[name]}. Excel would refuse to compile this."
            )

    result["blocked"] = risky_vba_calls(text)
    if re.search(r"(?i)\b(msgbox|inputbox)\b", "\n".join(_logical_lines(text))):
        result["warnings"].append(
            "MsgBox/InputBox pop up a dialog that waits for a click; a macro run by Xelora stops there until "
            "someone answers it."
        )
    result["procedures"] = procedures
    result["code"] = text.replace("\r\n", "\n").replace("\r", "\n").strip("\n").replace("\n", "\r\n")
    result["ok"] = not result["problems"] and not result["blocked"]
    return result


# ── VBA project helpers (need Excel) ────────────────────────────────────────

def vba_trust_enabled(wb) -> bool:
    """Touching VBProject raises a COM error if trust access isn't granted."""
    try:
        _ = wb.api.VBProject.VBComponents.Count
        return True
    except Exception:
        return False


def is_macro_enabled_name(name: str) -> bool:
    return str(name or "").lower().endswith((".xlsm", ".xlsb", ".xltm"))


def workbook_is_saved_to_disk(wb) -> bool:
    """False for a brand-new workbook, where Save would open a Save As dialog."""
    try:
        return bool(str(wb.api.Path or "").strip())
    except Exception:
        return False


_DECL_KIND = re.compile(r"(?i)\b(sub|function|property\s+(?:get|let|set))\b")


def list_procedures(vb_project) -> list[dict]:
    """Every procedure in the project, found by jumping from one to the next.

    Reading procedure by procedure, not line by line, keeps this fast in large
    modules.
    """
    procedures = []
    for component in vb_project.VBComponents:
        code_module = component.CodeModule
        total = code_module.CountOfLines
        line = code_module.CountOfDeclarationLines + 1
        while line <= total:
            try:
                name = code_module.ProcOfLine(line, 0)
            except Exception:
                name = None
            if not name:
                line += 1
                continue
            start = code_module.ProcStartLine(name, 0)
            length = code_module.ProcCountLines(name, 0)
            declaration = ""
            try:
                declaration = code_module.Lines(code_module.ProcBodyLine(name, 0), 1)
            except Exception:
                pass
            kind = _DECL_KIND.search(declaration)
            procedures.append({
                "name": name,
                "module": component.Name,
                "module_type": int(component.Type),
                "kind": kind.group(1).lower() if kind else "sub",
                "private": bool(re.match(r"(?i)\s*private\b", declaration)),
            })
            line = max(line + 1, start + max(length, 1))
    return procedures


def remove_procedure(code_module, name: str) -> None:
    """Delete one procedure (used to replace an event handler in a sheet or ThisWorkbook)."""
    start = code_module.ProcStartLine(name, 0)
    length = code_module.ProcCountLines(name, 0)
    code_module.DeleteLines(start, length)


# ── Power Query M source ────────────────────────────────────────────────────

_QUERY_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _\-]{0,79}$")
_SENSITIVE_PATH_PARTS = {
    "appdata", "application data", "windows", "system32", "program files", "program files (x86)", "programdata",
}


def valid_query_name(name) -> bool:
    return bool(_QUERY_NAME.fullmatch(str(name or "")))


def table_name_for(query_name: str) -> str:
    """A legal Excel table name for a query: letters, digits and underscores only."""
    cleaned = re.sub(r"[^A-Za-z0-9_]", "_", str(query_name))
    if not re.match(r"[A-Za-z_]", cleaned):
        cleaned = "Q_" + cleaned
    return cleaned[:60]


def _scan_m(text: str):
    """(code with comments removed and string contents blanked, string literals) or (None, ...) if malformed."""
    out = []
    literals = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch == '"':
            j = i + 1
            buf = []
            closed = False
            while j < n:
                if text[j] == '"':
                    if j + 1 < n and text[j + 1] == '"':
                        buf.append('"')
                        j += 2
                        continue
                    closed = True
                    break
                buf.append(text[j])
                j += 1
            if not closed:
                return None, literals
            literals.append("".join(buf))
            out.append('""')
            i = j + 1
        elif text.startswith("//", i):
            j = text.find("\n", i)
            i = n if j == -1 else j
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            if j == -1:
                return None, literals
            i = j + 2
        else:
            out.append(ch)
            i += 1
    return "".join(out), literals


def check_m_source(m_code) -> dict:
    """Check Power Query M code before it is added to a workbook.

    Returns {"ok", "problems", "warnings", "code"}. M is case-sensitive and
    Excel reports M mistakes only when the query is refreshed, so the shape
    (let ... in ...), balanced brackets and any address the query reaches are
    checked first.
    """
    result = {"ok": False, "problems": [], "warnings": [], "code": ""}
    text = str(m_code or "").strip()
    if not text:
        result["problems"].append("The M code is empty.")
        return result
    scrubbed, literals = _scan_m(text)
    if scrubbed is None:
        result["problems"].append("The M code has an unclosed string or /* comment.")
        return result

    if re.match(r"(?i)^let\b", scrubbed.strip()) and not re.match(r"^let\b", scrubbed.strip()):
        result["problems"].append("M is case-sensitive: write 'let' and 'in' in lowercase.")
    elif not re.match(r"^let\b", scrubbed.strip()):
        result["problems"].append("The M code must be a 'let ... in ...' expression.")
    elif not re.search(r"(?<![\w.#])in\s*[\w#\"(\[{]", scrubbed):
        result["problems"].append("The M code needs an 'in' clause naming the result, e.g. 'in Source'.")

    pairs = {")": "(", "]": "[", "}": "{"}
    stack = []
    for ch in scrubbed:
        if ch in "([{":
            stack.append(ch)
        elif ch in pairs:
            if not stack or stack.pop() != pairs[ch]:
                result["problems"].append("The M code has mismatched brackets.")
                break
    else:
        if stack:
            result["problems"].append("The M code has an unclosed bracket.")

    uses_web = bool(re.search(r"\b(?:Web\.(?:Contents|Page|BrowserContents)|OData\.Feed|Json\.Document\s*\(\s*Web)", scrubbed))
    web_literals = [lit for lit in literals if re.match(r"(?i)^https?://", lit)]
    if uses_web and not web_literals:
        result["problems"].append(
            "The query reads from the web but names no http(s):// address in the code. Write the address "
            "in the query so it can be checked."
        )
    if web_literals:
        try:
            from tools.web_guard import UnsafeUrlError, validate_public_url
        except Exception:  # pragma: no cover - the guard ships with the backend
            UnsafeUrlError = ValueError
            validate_public_url = None
        for url in web_literals:
            if validate_public_url is None:
                break
            try:
                validate_public_url(url)
            except UnsafeUrlError as exc:
                result["problems"].append(f"The query address {url[:80]} is not allowed: {exc}")
    for lit in literals:
        if re.match(r"^(?:[A-Za-z]:[\\/]|\\\\)", lit):
            parts = {part.lower() for part in re.split(r"[\\/]+", lit) if part}
            if parts & _SENSITIVE_PATH_PARTS:
                result["problems"].append(f"The query reads from a protected system folder ({lit[:80]}).")
    if re.search(r"\b(?:Sql\.Database|Sql\.Databases|Odbc\.|OleDb\.|PostgreSQL\.Database|MySQL\.Database)", scrubbed):
        result["warnings"].append(
            "This query connects to a database. Excel may ask for credentials the first time it refreshes."
        )
    if uses_web:
        result["warnings"].append(
            "Excel may ask about data privacy levels the first time a web query refreshes."
        )
    result["code"] = text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\r\n")
    result["ok"] = not result["problems"]
    return result


# ── Power Query objects (need Excel) ────────────────────────────────────────

_LOCATION = re.compile(r'Location="?([^";]+)"?', re.IGNORECASE)


def find_query(queries, name: str):
    """The workbook query with this name (case-insensitive), or None."""
    for index in range(1, int(queries.Count) + 1):
        query = queries.Item(index)
        if str(query.Name).lower() == str(name).lower():
            return query
    return None


def query_tables(wb) -> list[dict]:
    """Every sheet table that is loaded from a Power Query: {sheet, table, name, query}."""
    found = []
    for sheet in wb.sheets:
        try:
            list_objects = sheet.api.ListObjects
            count = int(list_objects.Count)
        except Exception:
            continue
        for index in range(1, count + 1):
            list_object = list_objects.Item(index)
            try:
                connection = str(list_object.QueryTable.Connection)
            except Exception:
                continue  # an ordinary table, not loaded from a query
            if "mashup" not in connection.lower():
                continue
            match = _LOCATION.search(connection)
            found.append({
                "sheet": sheet.name, "table": list_object, "name": str(list_object.Name),
                "query": match.group(1) if match else None,
            })
    return found
