"""
skills/library/add_macro_button/impl.py
Draws a button that runs a macro. Keep SKILL.md and this file in step.

The macro must exist (when the VBA project can be read), and the wiring is
read back from the button afterwards.
"""

from skills.excel_shared import get_active_workbook, normalize, hex_to_rgb  # noqa: F401
from skills.office_code import is_macro_enabled_name, list_procedures, vba_trust_enabled


def run(sheet_name: str, cell: str, label: str, macro_name: str,
                      background_color: str = None, width: float = 160, height: float = 30):
    wb = get_active_workbook()
    sheet = wb.sheets[sheet_name]
    anchor = sheet.range(cell)

    macro_checked = False
    if vba_trust_enabled(wb):
        bare_name = macro_name.split("!")[-1].split(".")[-1]
        procedures = list_procedures(wb.api.VBProject)
        if not any(p["name"].lower() == bare_name.lower() for p in procedures):
            return {
                "sheet": sheet_name, "macro_name": macro_name, "status": "macro_not_found", "verified": False,
                "available_macros": [f"{p['module']}.{p['name']}" for p in procedures if not p["private"]][:50],
                "verification_note": (
                    f"No macro named '{bare_name}' exists, so no button was drawn. Create it first with "
                    "create_vba_macro, or use a name from available_macros."
                ),
            }
        macro_checked = True

    buttons = sheet.api.Buttons()
    before = buttons.Count
    button = buttons.Add(anchor.left, anchor.top, width, height)
    # Not workbook-qualified on purpose: the name keeps working when the file is saved under a new name.
    button.OnAction = macro_name
    button.Characters().Text = label

    if background_color:
        r, g, b = hex_to_rgb(background_color)
        rgb_int = r + (g * 256) + (b * 65536)  # Excel packs colors as BGR longs
        try:
            button.Font.Color = 0xFFFFFF
        except Exception:
            pass
        try:
            button.Interior.Color = rgb_int
        except Exception:
            pass  # fill styling isn't exposed identically across Excel versions - not fatal

    # Read the wiring back from the sheet rather than trusting the calls returned.
    after = sheet.api.Buttons().Count
    try:
        wired = str(button.OnAction or "")
    except Exception:
        wired = ""
    on_action_ok = wired.lower().endswith(macro_name.lower())
    verified = after == before + 1 and on_action_ok

    notes = []
    if not verified:
        notes.append("The button could not be confirmed on the sheet with the macro attached.")
    if not macro_checked:
        notes.append("The macro's existence could not be checked (VBA project access is not trusted).")
    if not is_macro_enabled_name(wb.name):
        notes.append("This workbook is not .xlsm/.xlsb: the button will do nothing after a save and reopen "
                     "until the macro is kept - save_as_macro_enabled.")
    notes.append("Buttons are verified by their wiring; click it once to see the macro fire.")
    return {
        "sheet": sheet_name, "cell": cell, "label": label, "macro_name": macro_name,
        "button_count": after, "attached_macro": wired,
        "status": "button_added" if verified else "button_unverified", "verified": verified,
        "verification_note": " ".join(notes),
    }
