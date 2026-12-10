"""
skills/library/list_vba_macros/impl.py
Lists the macros in the workbook. Keep SKILL.md and this file in step.
"""

from skills.excel_shared import get_active_workbook, normalize, hex_to_rgb  # noqa: F401
from skills.office_code import is_macro_enabled_name, list_procedures, vba_trust_enabled


def run():
    wb = get_active_workbook()
    if not vba_trust_enabled(wb):
        return {"trusted": False, "macros": [], "verified": True,
                "verification_note": "VBA project object model access is not trusted - "
                "cannot list macros. See check_vba_access."}

    procedures = list_procedures(wb.api.VBProject)
    macros = [
        {"name": p["name"], "module": p["module"], "kind": p["kind"], "private": p["private"]}
        for p in procedures
    ]
    note = f"{len(macros)} procedure(s) found."
    if macros and not is_macro_enabled_name(wb.name):
        note += " This workbook is not .xlsm/.xlsb, so these macros will be lost on the next save."
    return {"macros": macros, "count": len(macros), "trusted": True, "verified": True,
            "verification_note": note}
