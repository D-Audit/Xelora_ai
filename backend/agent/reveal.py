"""
agent/reveal.py
Reveal Workflow + Intelligent Progress Visualization.

Reveal Workflow: turns the raw action log into the sequence of native
Excel feature names a human would recognize ("Data > Sort", "Insert >
PivotTable") instead of internal tool/skill names - hidden by default,
the user can request it at any time to learn/verify/reproduce what the
AI did manually.

Progress Visualization: structures the same log into current task /
completed actions / decision explanations, for a live status view.
"""

NATIVE_FEATURE_NAMES = {
    "read_range": "Selecting a range",
    "inspect_workbook": "Reviewing the sheet",
    "write_cell": "Typing into a cell",
    "insert_formula": "Entering a formula",
    "write_table": "Typing a table of data",
    "remove_duplicates": "Data > Remove Duplicates",
    "sort_range": "Data > Sort",
    "filter_data": "Data > Filter",
    "find_replace": "Home > Find & Select > Replace",
    "apply_formatting": "Home > Font / Number Format",
    "conditional_formatting": "Home > Conditional Formatting",
    "freeze_panes": "View > Freeze Panes",
    "auto_fit_columns": "Home > Format > AutoFit Column Width",
    "create_chart": "Insert > Chart",
    "create_pivot_table": "Insert > PivotTable",
    "create_named_range": "Formulas > Name Manager > New Name",
    "create_sheet": "Right-click sheet tabs > Insert Sheet",
    "rename_sheet": "Double-click sheet tab > Rename",
    "delete_sheet": "Right-click sheet tab > Delete",
    "combine_sheets": "Manually copying rows from each sheet",
    "insert_row": "Right-click row header > Insert",
    "insert_column": "Right-click column header > Insert",
    "data_validation": "Data > Data Validation",
    "protect_sheet": "Review > Protect Sheet",
    "export_to_pdf": "File > Export > Create PDF/XPS",
    "split_column": "Data > Text to Columns",
    "merge_columns": "Formula (CONCAT) across columns",
    "fetch_live_data": "Data > Get Data (external source)",
    "run_excel_code": "Custom automation (no direct menu equivalent)",
    "screenshot_active_window": "(observing the screen)",
    "click_at": "Mouse click",
    "type_text": "Keyboard input",
    "press_key": "Keyboard shortcut",
    "create_new_workbook": "Creating a new Excel workbook",
    "create_sheet": "Adding a worksheet",
    "rename_sheet": "Renaming a worksheet",
    "write_cell": "Writing to a cell",
    "write_table": "Writing a data table",
    "insert_formula": "Calculating with an Excel formula",
    "apply_formatting": "Applying workbook formatting",
    "conditional_formatting": "Applying conditional formatting",
    "freeze_panes": "Freezing header rows or columns",
    "auto_fit_columns": "Sizing columns to fit the content",
    "create_chart": "Creating an Excel chart",
    "create_pivot_table": "Creating a PivotTable",
}


def reveal_workflow(structured_steps: list) -> list:
    """Returns an ordered list of {step, native_feature, detail} for
    every action in the log - the on-demand replay view."""
    revealed = []
    step_num = 1
    for step in structured_steps:
        if step.get("type") != "action":
            continue
        tool_name = step["tool_name"]
        revealed.append({
            "step": step_num,
            "native_feature": NATIVE_FEATURE_NAMES.get(tool_name, tool_name),
            "tool_name": tool_name,
            "execution_layer": step.get("execution_layer"),
            "succeeded": step.get("status") == "success",
        })
        step_num += 1
    return revealed


_TIMELINE_LABELS = {
    "inspect_workbook": "Reviewed the workbook",
    "read_range": "Read the data",
    "select_workbook": "Chose the workbook to work in",
    "open_workbook": "Opened the workbook",
    "find_local_files": "Searched your PC for the file",
    "list_local_folder": "Looked through a folder",
    "read_local_file": "Read a file",
    "web_search": "Searched the web",
    "web_fetch": "Read a web page",
    "get_excel_version": "Checked your Excel version",
    "remove_duplicates": "Removed duplicate rows",
    "sort_range": "Sorted the data",
    "filter_data": "Filtered the data",
    "find_replace": "Replaced values",
    "create_chart": "Created a chart",
    "create_pivot_table": "Created a PivotTable",
    "create_sheet": "Added a sheet",
    "rename_sheet": "Renamed a sheet",
    "write_table": "Wrote a table",
    "write_cell": "Wrote a value",
    "insert_formula": "Added formulas",
    "apply_formatting": "Applied formatting",
    "conditional_formatting": "Added conditional formatting",
    "auto_fit_columns": "Sized the columns",
    "freeze_panes": "Froze the header row",
    "save_workbook": "Saved the workbook",
    "run_excel_code": "Ran a custom workbook step",
    "arrange_dashboard_layout": "Arranged the dashboard layout",
    "polish_layout": "Tidied the layout",
}
# Internal bookkeeping a user would not recognise as a step.
_QUIET_TOOLS = {"get_execution_capabilities", "search_cached_elements", "ask_user", "screenshot_active_window"}


def _short_note(text: str, limit: int = 240) -> str:
    text = " ".join(str(text or "").split())
    if len(text) <= limit:
        return text
    cut = text[:limit]
    end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
    return cut[: end + 1] if end > 60 else cut.rstrip() + "…"


def action_label(step: dict) -> str:
    name = str(step.get("tool_name") or "")
    label = _TIMELINE_LABELS.get(name)
    if label is None:
        native = NATIVE_FEATURE_NAMES.get(name, "")
        label = native if native and not native.startswith("(") else name.replace("_", " ").capitalize()
    tool_input = step.get("input") if isinstance(step.get("input"), dict) else {}
    title = tool_input.get("title") or tool_input.get("chart_title")
    sheet = tool_input.get("sheet_name") or tool_input.get("new_name") or tool_input.get("name")
    if name == "web_search" and tool_input.get("query"):
        return f"{label} \u00b7 {str(tool_input['query'])[:80]}"
    if name == "web_fetch" and tool_input.get("url"):
        from urllib.parse import urlsplit
        return f"{label} \u00b7 {urlsplit(str(tool_input['url'])).netloc or tool_input['url']}"
    if title:
        label += f" \u201c{title}\u201d"
    elif sheet and isinstance(sheet, str) and len(sheet) <= 40:
        label += f" \u00b7 {sheet}"
    return label


def progress_timeline(structured_steps: list, is_done: bool) -> list[dict]:
    """What Xelora said and did, in order, for the live view.

    The model's short notes ("Found 14 duplicate rows; removing them") are
    interleaved with the steps they led to, so the user sees a colleague at
    work rather than a spinner. The final answer is shown separately, so a
    note that no step followed is only included while the task is running.
    """
    entries: list[dict] = []
    note = None
    for step in structured_steps:
        kind = step.get("type")
        if kind == "reasoning":
            text = _short_note(step.get("text"))
            if text and not text.upper().startswith("INCOMPLETE"):
                note = text
        elif kind == "action":
            name = str(step.get("tool_name") or "")
            status = step.get("status")
            if name in _QUIET_TOOLS or status == "awaiting_approval":
                continue
            if note:
                entries.append({"kind": "note", "text": note})
                note = None
            entries.append({
                "kind": "step",
                "text": action_label(step),
                "status": "done" if status in {"success", "recovered"} else "retry",
            })
        elif kind == "recovery" and step.get("phase") == "recovered" and step.get("text"):
            entries.append({"kind": "note", "text": _short_note(step["text"])})
    if note and not is_done:
        entries.append({"kind": "note", "text": note})
    # A step that failed and then succeeded is shown once, as done.
    collapsed: list[dict] = []
    for entry in entries:
        if (entry["kind"] == "step" and entry["status"] == "done" and collapsed
                and collapsed[-1]["kind"] == "step" and collapsed[-1]["status"] == "retry"
                and collapsed[-1]["text"] == entry["text"]):
            collapsed[-1] = entry
            continue
        if collapsed and collapsed[-1] == entry:
            continue
        collapsed.append(entry)
    return collapsed[-80:]


def progress_snapshot(
    structured_steps: list,
    is_done: bool,
    final_response: str | None = None,
    recovery_state: dict | None = None,
    live_status: str | None = None,
) -> dict:
    """A compact 'what is the AI doing right now' view - Current task /
    Completed actions / Decision explanations, per the Intelligent
    Progress Visualization capability."""
    completed = [s for s in structured_steps if s.get("type") == "action" and s.get("status") == "success"]
    reasoning = [s["text"] for s in structured_steps if s.get("type") == "reasoning"]
    visual_checkpoints = [s for s in structured_steps if s.get("type") == "visual_checkpoint"]

    active_recovery = recovery_state if isinstance(recovery_state, dict) else None
    if is_done:
        current_task = "Done"
    elif active_recovery and active_recovery.get("message"):
        current_task = active_recovery["message"]
    elif live_status:
        current_task = live_status
    else:
        current_task = reasoning[-1] if reasoning else "Getting started"

    return {
        "current_task": current_task,
        "completed_action_count": len(completed),
        "completed_actions": [
            {"tool_name": s["tool_name"], "execution_layer": s.get("execution_layer")} for s in completed
        ],
        "visual_checkpoints": [
            {"after_tool": s.get("after_tool"), "filename": s.get("filename")}
            for s in visual_checkpoints
        ],
        "decision_explanations": reasoning,
        "timeline": progress_timeline(structured_steps, is_done),
        "recovery": active_recovery,
        "is_done": is_done,
        "final_response": final_response,
    }
