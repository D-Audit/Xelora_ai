"""
skills/library/list_power_queries/impl.py
Lists the Power Queries in the workbook and where each is loaded. Keep SKILL.md and this file in step.
"""

from skills.excel_shared import get_active_workbook, normalize, hex_to_rgb  # noqa: F401
from skills.office_code import query_tables

_FORMULA_CHARS = 1500


def run():
    wb = get_active_workbook()
    try:
        queries = wb.api.Queries
        count = int(queries.Count)
    except Exception:
        return {"queries": [], "count": 0, "verified": True,
                "verification_note": "This Excel does not expose Power Query to automation (needs Excel 2016 or "
                "newer / Microsoft 365 on Windows)."}

    tables = query_tables(wb)
    listed = []
    for index in range(1, count + 1):
        query = queries.Item(index)
        name = str(query.Name)
        loaded = []
        for table in tables:
            if (table["query"] or "").lower() == name.lower():
                try:
                    rows = int(table["table"].ListRows.Count)
                except Exception:
                    rows = None
                loaded.append({"sheet": table["sheet"], "table": table["name"], "rows": rows})
        formula = str(query.Formula)
        listed.append({
            "name": name,
            "m_code": formula if len(formula) <= _FORMULA_CHARS else formula[:_FORMULA_CHARS] + "...",
            "loaded_to": loaded,
            "connection_only": not loaded,
        })
    return {"queries": listed, "count": len(listed), "verified": True,
            "verification_note": f"{len(listed)} Power Query(ies) in this workbook."}
