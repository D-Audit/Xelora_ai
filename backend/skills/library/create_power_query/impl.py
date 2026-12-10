"""
skills/library/create_power_query/impl.py
Creates a real Power Query (M code) in the workbook and loads it to a sheet.
Keep SKILL.md and this file in step.

The M code is checked first (shape, brackets, the addresses it reaches), the
query is added to the workbook's own query list (Data > Queries & Connections),
loaded to a table, refreshed, and the table is read back: its row count and
column names are the evidence, not the calls returning.
"""

import re

from skills.excel_shared import get_active_workbook, normalize, hex_to_rgb  # noqa: F401
from skills.office_code import (
    check_m_source,
    find_query,
    query_tables,
    table_name_for,
    valid_query_name,
)

_TABLE_SETTINGS = (
    ("RowNumbers", False), ("FillAdjacentFormulas", False), ("PreserveFormatting", True),
    ("RefreshOnFileOpen", False), ("BackgroundQuery", False), ("RefreshStyle", 1),
    ("SavePassword", False), ("SaveData", True), ("AdjustColumnWidth", True),
    ("RefreshPeriod", 0), ("PreserveColumnInfo", True),
)


def _fail(status: str, note: str, **extra):
    return {"status": status, "verified": False, "verification_note": note, **extra}


def _read_table(sheet, list_object, query_name: str) -> dict:
    rows = int(list_object.ListRows.Count)
    columns = [str(column.Name) for column in list_object.ListColumns]
    preview = []
    if rows:
        top = list_object.Range.Resize(min(rows + 1, 4))
        values = sheet.range(top.Address.replace("$", "")).options(ndim=2).value
        preview = [[("" if cell is None else str(cell)[:40]) for cell in row] for row in values]
    return {"rows": rows, "columns": columns, "preview": preview,
            "range": str(list_object.Range.Address).replace("$", "")}


def run(query_name: str, m_code: str, dest_sheet_name: str = None, dest_cell: str = "A1",
        load_to: str = "table"):
    if not valid_query_name(query_name):
        return _fail("invalid_query_name",
                     "Use a query name of letters, digits, spaces, underscores or hyphens (at most 80 characters).")
    if load_to not in ("table", "connection_only"):
        return _fail("invalid_load_to", "load_to must be 'table' or 'connection_only'.")

    checked = check_m_source(m_code)
    if not checked["ok"]:
        return _fail("m_code_problem", "Not added, the M code has a problem: " + " ".join(checked["problems"]),
                     problems=checked["problems"])

    wb = get_active_workbook()
    try:
        queries = wb.api.Queries
        existing = find_query(queries, query_name)
    except Exception as exc:
        return _fail("power_query_unavailable",
                     "This Excel does not expose Power Query to automation (it needs Excel 2016 or newer, or "
                     "Microsoft 365, on Windows). For a plain database connection use create_power_query_connection "
                     f"or import_from_database. Details: {exc}")

    try:
        if existing is None:
            queries.Add(query_name, checked["code"])
        else:
            existing.Formula = checked["code"]
    except Exception as exc:
        return _fail("query_rejected", f"Excel rejected the query: {exc}", error=str(exc))
    replaced = existing is not None

    if load_to == "connection_only":
        present = find_query(queries, query_name) is not None
        return {
            "query_name": query_name, "status": "query_created" if present else "query_unverified",
            "verified": present, "load_to": load_to, "replaced": replaced, "warnings": checked["warnings"],
            "verification_note": (
                "The query is in the workbook (Data > Queries & Connections) as connection-only. It has not "
                "been run, so its M code is not yet proven to work: load it to a table or refresh it to test."
            ),
        }

    loaded = [t for t in query_tables(wb) if (t["query"] or "").lower() == query_name.lower()]
    created_table = False
    if loaded:
        sheet = wb.sheets[loaded[0]["sheet"]]
        list_object = loaded[0]["table"]
    else:
        sheet_name = re.sub(r"[\[\]:*?/\\]", "_", (dest_sheet_name or query_name))[:31]
        created_sheet = sheet_name not in [s.name for s in wb.sheets]
        sheet = wb.sheets.add(sheet_name, after=wb.sheets[-1]) if created_sheet else wb.sheets[sheet_name]
        if not created_sheet and wb.app.api.WorksheetFunction.CountA(sheet.api.Cells) > 0:
            return _fail(
                "destination_not_empty",
                f"Sheet '{sheet_name}' already has data and a query table could overwrite it. Use a new sheet "
                "name (dest_sheet_name). The query itself was added to the workbook.",
            )
        source = (f'OLEDB;Provider=Microsoft.Mashup.OleDb.1;Data Source=$Workbook$;'
                  f'Location="{query_name}";Extended Properties=""')
        try:
            list_object = sheet.api.ListObjects.Add(0, source, None, 1, sheet.range(dest_cell).api)
            table = list_object.QueryTable
            table.CommandType = 2  # xlCmdSql
            table.CommandText = f"SELECT * FROM [{query_name}]"
            for setting, value in _TABLE_SETTINGS:
                try:
                    setattr(table, setting, value)
                except Exception:
                    pass  # presentation settings differ between Excel builds; not fatal
            created_table = True
        except Exception as exc:
            return _fail("load_failed", f"The query was added but could not be loaded to the sheet: {exc}",
                         error=str(exc))
        try:
            list_object.Name = table_name_for(query_name)
        except Exception:
            pass  # name already taken; Excel keeps its own

    try:
        list_object.QueryTable.Refresh(False)  # False = wait for the result
    except Exception as exc:
        if created_table:
            try:
                list_object.Delete()
            except Exception:
                pass
        return _fail(
            "refresh_failed",
            "The query could not run: " + str(exc) + ". Check the M code (names are case-sensitive), that its "
            "source is reachable, and that Excel was not waiting for credentials or a privacy-level answer.",
            error=str(exc),
        )

    info = _read_table(sheet, list_object, query_name)
    has_error_cell = any(cell == "[Error]" for row in info["preview"] for cell in row)
    verified = info["rows"] > 0 and bool(info["columns"]) and not has_error_cell
    notes = list(checked["warnings"])
    if info["rows"] == 0:
        notes.append("The query ran but returned no rows: check its source and filters.")
    if has_error_cell:
        notes.append("Some cells came back as [Error]: a step in the query failed for those rows.")
    notes.append("The query and its loaded table are stored in the workbook; save the workbook to keep them.")
    return {
        "query_name": query_name, "sheet": sheet.name, "table_name": str(list_object.Name),
        "status": "query_loaded" if verified else "query_loaded_with_problems", "verified": verified,
        "load_to": load_to, "replaced": replaced, **info, "warnings": checked["warnings"],
        "verification_note": " ".join(notes),
    }
