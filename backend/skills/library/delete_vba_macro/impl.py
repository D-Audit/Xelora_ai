"""
skills/library/delete_vba_macro/impl.py
Removes a VBA module (or clears a sheet/ThisWorkbook code module). Keep SKILL.md and this file in step.
"""

from skills.excel_shared import get_active_workbook, normalize, hex_to_rgb  # noqa: F401
from skills.office_code import vba_trust_enabled, workbook_is_saved_to_disk


def run(module_name: str):
    wb = get_active_workbook()
    if not vba_trust_enabled(wb):
        return {"status": "trust_not_enabled", "verified": False,
                "verification_note": "VBA project object model access is not trusted - "
                "cannot delete a macro module. See check_vba_access."}

    vb_project = wb.api.VBProject
    for component in list(vb_project.VBComponents):
        if component.Name != module_name:
            continue
        if int(component.Type) == 100:
            # ThisWorkbook and sheet modules cannot be removed, only emptied.
            code_module = component.CodeModule
            if code_module.CountOfLines:
                code_module.DeleteLines(1, code_module.CountOfLines)
            action = "module_cleared"
        else:
            vb_project.VBComponents.Remove(component)
            action = "module_deleted"
        still_there = any(c.Name == module_name for c in vb_project.VBComponents)
        emptied = action == "module_cleared" and component.CodeModule.CountOfLines == 0
        gone = action == "module_deleted" and not still_there
        saved = False
        if (gone or emptied) and workbook_is_saved_to_disk(wb):
            wb.save()
            saved = True
        return {
            "module_name": module_name, "status": action, "verified": bool(gone or emptied), "saved": saved,
            "verification_note": (
                "Confirmed from the VBA project." if (gone or emptied)
                else "The module is still present after the delete."
            ) + ("" if saved else " The workbook was not saved (it has never been saved to a file)."),
        }

    return {"module_name": module_name, "status": "not_found", "verified": False,
            "verification_note": f"No VBA module named '{module_name}' exists in this workbook."}
