"""
skills/library/run_macro/impl.py
Runs a macro that already exists in the workbook. Keep SKILL.md and this file in step.

The name is resolved against the workbook's real procedures first, so a typo
or a missing macro gives a useful answer instead of an Excel dialog, and a
macro that contains risky calls (running programs, deleting files, network)
is only run after the user has said so.
"""

from skills.excel_shared import get_active_workbook, normalize, hex_to_rgb  # noqa: F401
from skills.office_code import is_macro_enabled_name, list_procedures, risky_vba_calls, vba_trust_enabled


def _module_source(vb_project, module_name: str) -> str:
    for component in vb_project.VBComponents:
        if component.Name == module_name:
            code_module = component.CodeModule
            return code_module.Lines(1, code_module.CountOfLines) if code_module.CountOfLines else ""
    return ""


def run(macro_name: str, args: list = None, confirmed_by_user: bool = False):
    wb = get_active_workbook()
    args = args or []
    bare_name = macro_name.split("!")[-1].split(".")[-1].strip("'")
    qualified = macro_name if "!" in macro_name else f"'{wb.name}'!{macro_name}"

    if vba_trust_enabled(wb):
        procedures = list_procedures(wb.api.VBProject)
        found = [p for p in procedures if p["name"].lower() == bare_name.lower()]
        if not found:
            return {
                "macro_name": macro_name, "status": "macro_not_found", "verified": False,
                "available_macros": [f"{p['module']}.{p['name']}" for p in procedures if not p["private"]][:50],
                "verification_note": (
                    f"No macro named '{bare_name}' exists in {wb.name}. Check the spelling against "
                    "available_macros, or create it with create_vba_macro."
                ),
            }
        if not confirmed_by_user:
            risky = []
            for procedure in found:
                for call in risky_vba_calls(_module_source(wb.api.VBProject, procedure["module"])):
                    if call not in risky:
                        risky.append(call)
            if risky:
                return {
                    "macro_name": macro_name, "status": "needs_confirmation", "verified": False,
                    "risky_calls": risky,
                    "verification_note": (
                        "Not run: the module containing this macro uses " + "; ".join(risky) + ". Ask the user "
                        "(ask_user) whether to run it. Only after they say yes, call run_macro again with "
                        "confirmed_by_user true."
                    ),
                }

    try:
        result = wb.app.macro(qualified)(*args)
    except Exception as exc:
        return {
            "macro_name": macro_name, "args": args, "status": "macro_failed", "verified": False,
            "error": str(exc),
            "verification_note": (
                "The macro did not run. Common causes: macros are disabled for this file (open it from a "
                "trusted location or enable content), the macro has a compile or run-time error, or it needs "
                "arguments it was not given. Fix the cause, or tell the user what to enable."
            ),
        }
    note = (
        "The macro ran without raising an error. That does not confirm the macro's own logic succeeded: "
        "read the cells or objects it should have changed (read_range / inspect_workbook) before saying it worked."
    )
    if not is_macro_enabled_name(wb.name):
        note += " This workbook is not .xlsm/.xlsb, so the macro will not survive a save."
    return {"macro_name": macro_name, "args": args, "macro_return_value": result,
            "status": "macro_executed", "verified": True, "verification_note": note}
