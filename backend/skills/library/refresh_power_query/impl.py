"""
skills/library/refresh_power_query/impl.py
Refreshes the tables loaded from Power Queries and reports the row counts. Keep SKILL.md and this file in step.
"""

from skills.excel_shared import get_active_workbook, normalize, hex_to_rgb  # noqa: F401
from skills.office_code import query_tables


def run(query_name: str = None):
    wb = get_active_workbook()
    tables = query_tables(wb)
    if query_name:
        tables = [t for t in tables if (t["query"] or "").lower() == query_name.lower()]
    if not tables:
        return {
            "status": "nothing_to_refresh", "verified": False,
            "verification_note": (
                "No table in this workbook is loaded from "
                + (f"a Power Query named '{query_name}'" if query_name else "a Power Query")
                + ". A connection-only query has no table to refresh; list_power_queries shows what exists, "
                "and create_power_query loads one to a sheet."
            ),
        }

    results = []
    for table in tables:
        list_object = table["table"]
        entry = {"sheet": table["sheet"], "table": table["name"], "query": table["query"]}
        try:
            entry["rows_before"] = int(list_object.ListRows.Count)
            list_object.QueryTable.Refresh(False)
            entry["rows_after"] = int(list_object.ListRows.Count)
            entry["ok"] = True
        except Exception as exc:
            entry["ok"] = False
            entry["error"] = str(exc)
        results.append(entry)

    ok = all(entry["ok"] for entry in results)
    failed = [entry for entry in results if not entry["ok"]]
    return {
        "status": "refreshed" if ok else "refresh_failed", "verified": ok, "tables": results,
        "verification_note": (
            f"Refreshed {len(results)} table(s); row counts are read back from the sheet."
            if ok else
            "These failed to refresh: " + "; ".join(f"{e['table']}: {e['error']}" for e in failed)
            + ". Check that the source is reachable and no credential or privacy prompt is waiting in Excel."
        ),
    }
