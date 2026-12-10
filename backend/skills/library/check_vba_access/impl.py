"""
skills/library/check_vba_access/impl.py
Reports whether macros can be created. Keep SKILL.md and this file in step.
"""

from skills.excel_shared import get_active_workbook, normalize, hex_to_rgb  # noqa: F401
from skills.office_code import is_macro_enabled_name, vba_trust_enabled


def run():
    wb = get_active_workbook()
    trusted = vba_trust_enabled(wb)
    macro_enabled = is_macro_enabled_name(wb.name)
    note = (
        "VBA project object model access is enabled - macros can be created."
        if trusted else
        "VBA project object model access is NOT trusted. Ask the user to enable it: "
        "File > Options > Trust Center > Trust Center Settings > Macro Settings > "
        "check 'Trust access to the VBA project object model', then retry."
    )
    if trusted and not macro_enabled:
        note += (" The workbook is not saved as .xlsm/.xlsb yet: use save_as_macro_enabled before or right "
                 "after adding macros, or they are lost on save.")
    return {
        "trusted": trusted,
        "workbook_is_macro_enabled_format": macro_enabled,
        "verified": True,
        "verification_note": note,
    }
