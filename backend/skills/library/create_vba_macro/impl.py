"""
skills/library/create_vba_macro/impl.py
Writes a checked VBA macro into the workbook. Keep SKILL.md and this file in step.

Before anything is written the code is checked (see skills/office_code.py): it
must have balanced blocks, so Excel can compile it, and it may not run
programs, delete files or reach the network. After it is written, the code is
read back from the workbook and its procedures are listed as the evidence.
"""

from skills.excel_shared import get_active_workbook, normalize, hex_to_rgb  # noqa: F401
from skills.office_code import (
    GENERATED_MARKER,
    check_vba_source,
    is_macro_enabled_name,
    remove_procedure,
    valid_module_name,
    vba_trust_enabled,
)


def _event_component(wb, vb_project, event_target: str):
    """The code module behind ThisWorkbook or a sheet (event handlers live there)."""
    if event_target.strip().lower() == "thisworkbook":
        code_name = wb.api.CodeName
    else:
        names = [sheet.name for sheet in wb.sheets]
        match = next((name for name in names if name.lower() == event_target.strip().lower()), None)
        if match is None:
            return None, f"There is no sheet named '{event_target}'. Sheets: {', '.join(names)}."
        code_name = wb.sheets[match].api.CodeName
    for component in vb_project.VBComponents:
        if component.Name == code_name:
            return component, None
    return None, f"Could not find the code module for '{event_target}'."


def run(module_name: str, vba_code: str, event_target: str = None):
    wb = get_active_workbook()

    checked = check_vba_source(vba_code)
    if checked["blocked"]:
        return {
            "status": "vba_blocked", "verified": False, "blocked_calls": checked["blocked"],
            "verification_note": (
                "Not written: this macro uses " + "; ".join(checked["blocked"]) + ". Xelora does not write VBA "
                "that runs programs, deletes files, reaches the network or edits code. Rewrite it without those, "
                "or tell the user they would need to add that part themselves."
            ),
        }
    if checked["problems"]:
        return {
            "status": "vba_syntax_problem", "verified": False, "problems": checked["problems"],
            "verification_note": "Not written, Excel would not compile this: " + " ".join(checked["problems"]),
        }
    if not event_target and not valid_module_name(module_name):
        return {
            "status": "invalid_module_name", "verified": False,
            "verification_note": (
                f"'{module_name}' is not a valid module name. Use letters, digits and underscores, starting "
                "with a letter, at most 31 characters (for example 'Report_Macros')."
            ),
        }

    if not vba_trust_enabled(wb):
        return {
            "status": "trust_not_enabled", "verified": False,
            "verification_note": (
                "Cannot create a macro: 'Trust access to the VBA project object model' "
                "is disabled in this Excel install. Ask the user to enable it manually "
                "(File > Options > Trust Center > Trust Center Settings > Macro Settings), "
                "then retry."
            ),
        }

    vb_project = wb.api.VBProject
    code = checked["code"]
    replaced = []

    if event_target:
        # Event handlers (Workbook_Open, Worksheet_Change...) belong in ThisWorkbook or a sheet's own module.
        component, problem = _event_component(wb, vb_project, event_target)
        if component is None:
            return {"status": "event_target_not_found", "verified": False, "verification_note": problem}
        code_module = component.CodeModule
        for name in checked["procedures"]:
            try:
                code_module.ProcStartLine(name, 0)
            except Exception:
                continue  # not there yet
            remove_procedure(code_module, name)
            replaced.append(name)
        code_module.AddFromString(code)
        target_label = component.Name
    else:
        for component in list(vb_project.VBComponents):
            if component.Name != module_name:
                continue
            existing = component.CodeModule
            first_line = existing.Lines(1, 1) if existing.CountOfLines else ""
            if not first_line.startswith(GENERATED_MARKER):
                return {
                    "status": "module_exists", "verified": False, "module_name": module_name,
                    "verification_note": (
                        f"A module named '{module_name}' already exists and was not created by Xelora, so it was "
                        "left untouched. Use a different module_name."
                    ),
                }
            vb_project.VBComponents.Remove(component)
            replaced.append(module_name)
        new_module = vb_project.VBComponents.Add(1)  # 1 = vbext_ct_StdModule
        new_module.Name = module_name
        new_module.CodeModule.AddFromString(GENERATED_MARKER + "\r\n" + code)
        code_module = new_module.CodeModule
        target_label = module_name

    # Read the code back from the workbook: this, not the call returning, is the proof.
    written = code_module.Lines(1, code_module.CountOfLines)
    missing = []
    for name in checked["procedures"]:
        try:
            code_module.ProcStartLine(name, 0)
        except Exception:
            missing.append(name)
    verified = not missing and len(written.strip()) >= len(code.strip()) // 2
    macro_enabled = is_macro_enabled_name(wb.name)

    notes = []
    if not verified:
        notes.append("The code was written but these procedures were not found when read back: "
                     + ", ".join(missing) + ".")
    if not macro_enabled:
        notes.append(
            "This workbook is NOT saved as .xlsm/.xlsb - the macro will be SILENTLY STRIPPED the next time "
            "this file is saved. Call save_as_macro_enabled before saving again."
        )
    notes.extend(checked["warnings"])
    notes.append(
        "The code was checked for balanced blocks and blocked calls, but not run. Use run_macro to test it, "
        "then confirm the effect in the workbook."
    )
    return {
        "module_name": target_label, "status": "module_created" if verified else "module_unverified",
        "verified": verified, "procedures": checked["procedures"], "lines_written": code_module.CountOfLines,
        "replaced": replaced, "workbook_is_macro_enabled_format": macro_enabled,
        "verification_note": " ".join(notes),
    }
