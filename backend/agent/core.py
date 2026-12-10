"""
agent/core.py
The brain of the system. Goal -> Planning -> Execution -> Verification
-> Correction -> Completion, dispatching each action to one of three
layers: skill library, code generation, or visual fallback.
"""

import concurrent.futures
import contextlib
import contextvars
import json
import os
import re
import sys
import threading
import time as _time

import config
from skills.registry import has_skill, run_skill
from codegen.executor import run_generated_code
from agent import providers
from agent.capabilities import (
    build_execution_capabilities,
    planning_context,
    recovery_options,
)
from agent import audit
from agent.tool_registry import availability as tool_registry_availability
from agent.tool_registry import get_tool_spec, validate_tool_input
from agent.permissions import decide_action
from agent.prompts import build_system_prompt

VISUAL_TOOL_NAMES = {"take_screenshot", "parse_screen", "click", "double_click", "hover_and_read_tooltip", "inspect_popup", "click_popup_button", "click_popup_control", "set_popup_text", "save_workbook", "type_text", "press_key", "hotkey", "scroll", "activate_ribbon_tab", "press_alt", "press_shortcut", "go_to_range", "paste_table", "fill_formula_down", "format_currency", "format_bold", "autofit_columns", "create_clustered_column_chart", "create_pie_chart", "execute_excel_shortcut", "batch_excel_operations", "search_cached_elements", "find_and_click", "click_ribbon_tab", "click_button", "create_sheet", "rename_sheet", "go_to_sheet", "navigate_to_cell_on_sheet", "verify_task_completion", "get_active_sheet_name", "verify_current_sheet", "get_sheet_info", "get_cell_value", "apply_cell_style", "set_header_style", "set_fill_color", "set_font_color", "apply_dashboard_theme"}
READ_ONLY_TOOL_NAMES = {"take_screenshot", "parse_screen", "inspect_popup", "search_cached_elements", "get_execution_capabilities", "list_workspace_files", "read_workspace_file", "search_workspace_files", "get_workspace_file_metadata", "run_terminal"}

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

SKILL_TIMEOUT_SECONDS = config.SKILL_TIMEOUT_SECONDS

try:
    from vision.ui_control import _get_agent_excel_window
    _HAS_WINDOW_SAFETY = True
except ImportError:
    _HAS_WINDOW_SAFETY = False


HEARTBEAT_FIRST_SECONDS = 10
HEARTBEAT_EVERY_SECONDS = 20
STALL_HINT_SECONDS = 60


@contextlib.contextmanager
def _heartbeat(task, label: str):
    """Tell the user what Xelora is waiting on while a slow step runs.

    A model turn or an Excel action can take tens of seconds; without this
    the live progress view looks frozen. ``task.live_status`` shows the
    label at once; the progress log adds the elapsed time to slow steps.
    """
    stop = threading.Event()
    started = _time.monotonic()
    previous_status = getattr(task, "live_status", None)
    task.live_status = label

    def beat():
        wait = HEARTBEAT_FIRST_SECONDS
        hinted = False
        while not stop.wait(wait):
            elapsed = int(_time.monotonic() - started)
            task.log_step(f"⏳ {label}… ({elapsed}s)")
            if "Excel" in label and elapsed >= STALL_HINT_SECONDS and not hinted:
                # Never leave a stuck start looking like normal work: say what to check.
                hinted = True
                task.live_status = f"{label}. This is taking longer than usual; if Excel shows a dialog box, close it"
                task.log_step("Excel is slow to respond. If it is showing a dialog box or a sign-in prompt, "
                              "close it and the task will continue.")
            wait = HEARTBEAT_EVERY_SECONDS

    thread = threading.Thread(target=beat, name="xelora-heartbeat", daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()
        task.live_status = previous_status


def _action_label(tool_name: str) -> str:
    if tool_name in {"web_search", "web_fetch"}:
        return "Researching on the web"
    if tool_name.startswith("cua"):
        return "Checking the Excel window"
    if tool_name == "run_excel_code":
        return "Running a custom Excel step"
    from agent.reveal import _TIMELINE_LABELS, NATIVE_FEATURE_NAMES
    if tool_name in _TIMELINE_LABELS:
        done = _TIMELINE_LABELS[tool_name]
        # "Removed duplicate rows" -> "Removing duplicate rows" for the live line.
        verb, _, rest = done.partition(" ")
        live = {"Reviewed": "Reviewing", "Read": "Reading", "Chose": "Choosing", "Opened": "Opening",
                "Searched": "Searching", "Looked": "Looking", "Checked": "Checking", "Removed": "Removing",
                "Sorted": "Sorting", "Filtered": "Filtering", "Replaced": "Replacing", "Created": "Creating",
                "Added": "Adding", "Renamed": "Renaming", "Wrote": "Writing", "Applied": "Applying",
                "Sized": "Sizing", "Froze": "Freezing", "Saved": "Saving", "Ran": "Running",
                "Arranged": "Arranging"}.get(verb)
        if live:
            return f"{live} {rest}"
    label = NATIVE_FEATURE_NAMES.get(tool_name)
    return f"Working in Excel: {label}" if label else "Working in Excel"


def _run_skill_with_timeout(
    tool_name: str,
    tool_input: dict,
    timeout: int = SKILL_TIMEOUT_SECONDS,
    recover_excel_on_timeout: bool = True,
):
    ex = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    # The selected workbook is stored in a ContextVar.  New threads do not
    # inherit it automatically, which previously let a skill fall back to
    # whichever Excel workbook happened to be active.  Run each skill inside
    # a copy of the task context so all calls target the same workbook.
    task_context = contextvars.copy_context()
    future = ex.submit(task_context.run, run_skill, tool_name, **tool_input)
    timed_out = False
    try:
        return future.result(timeout=timeout)
    except concurrent.futures.TimeoutError:
        timed_out = True
        future.cancel()

        if not recover_excel_on_timeout:
            return {
                "error": f"'{tool_name}' did not finish within {timeout}s.",
                "verified": False,
                "status": "timeout",
                "verification_note": (
                    "This optional startup check timed out. Excel was left open and no workbook "
                    "restart was attempted. Xelora will use conservative Excel-compatible behavior."
                ),
            }

        from skills.excel_shared import force_restart_excel_and_reopen
        recovered_identity = {}
        try:
            recovered_workbook, _ = force_restart_excel_and_reopen()
            recovered_identity = {
                "workbook_recovered": True,
                "workbook_name": recovered_workbook.name,
                "excel_app_pid": recovered_workbook.app.pid,
            }
            recovery_note = "Excel was automatically restarted to clear the hang - everything written before this point is safely saved."
        except Exception as recovery_error:
            recovery_note = f"Attempted auto-recovery but it also failed: {recovery_error}"

        return {
            "error": f"'{tool_name}' did not finish within {timeout}s. "
                     f"Excel was restarted to recover the automation session. {recovery_note}",
            "verified": False,
            "status": "timeout_recovered",
            **recovered_identity,
        }
    finally:
        ex.shutdown(wait=not timed_out, cancel_futures=True)


class AgentTask:
    def __init__(self, instruction: str, user_id: int = None, workbook_name: str = None):
        self.instruction = instruction
        self.user_id = user_id
        # Explicit default: only main.py sets this after JWT verification. It
        # gates the user-scoped file tools so a local-API-key client cannot
        # reach another user's storage.
        self.has_authenticated_user = False
        # (pid, window_id) pairs inspected with cua__get_window_state in this
        # task. Cua input is refused for any window not observed first.
        self.cua_observed_targets: set[tuple[int, int]] = set()
        self.workbook_name = workbook_name
        # Set after the first live workbook inspection.  Names such as Book1
        # are not unique, so all later codegen and visual fallback work must
        # retain this process identity too.
        self.excel_app_pid = None
        self.messages = [{"role": "user", "content": instruction}]
        self.is_paused = False
        self.is_done = False
        # Compact record of what this run has already done, kept current while
        # it works and saved with the chat. It is what lets a run that was cut
        # off (PC asleep, connection lost, app closed) pick up where it left
        # off instead of starting from nothing. See update_work_journal().
        self.work_journal = []
        # True when the last run of this conversation stopped before finishing.
        self.unfinished_work = False
        self.progress_log = []
        self.structured_steps = []
        self.execution_plan = None
        # Assigned by the API layer when SSE streaming is enabled. Keeping the
        # callback optional prevents the core executor from depending on HTTP.
        self.progress_callback = None
        self.retry_counts = {}
        self.gemini_model_index = 0
        # The task normally stays with the configured primary provider.  This
        # changes only after a proven provider availability failure, never
        # because an Excel action merely failed verification.
        self.active_provider = providers.task_provider()
        self.provider_failover_history = []
        self.final_response = None
        self.chat_transcript = [{"role": "user", "text": instruction}]
        # True when the latest message was answered directly (a greeting or a
        # question needing no workbook) instead of by an Excel run.
        self.answered_conversationally = False
        self.excel_version_info = None  # filled in once at task start, see run_task()
        self.workbook_state = None  # semantic, read-only state used for tool selection
        self.execution_capabilities = None
        self.text_only_action_retry_used = False
        self.final_verification_requested = False
        self.formula_error_repair_requested = False
        self.last_formula_error_audit = None
        # A formula that stored but returned #REF!, #VALUE!, or blank output
        # is a hard dependency boundary. The task may inspect freely and
        # repair the affected sheet, but it may not build downstream sheets
        # from an unverified calculation.
        self.pending_formula_repair = None
        # Gemini may return several parallel function calls in one response.
        # Their results must be returned together, otherwise a later unsigned
        # call is treated as a malformed new tool turn.
        self.gemini_expected_function_responses = 0
        self.gemini_function_response_order = []
        self.gemini_function_response_batch = []
        # A failed, eligible skill is escalated to a single code-generation
        # attempt on the next model turn. Keeping this explicit task state
        # lets both providers enforce the fallback instead of merely hoping
        # the model remembers a sentence in the prompt.
        self.pending_codegen_fallback = None
        # Failures per tool, and the tools already told to research their
        # error online, so a repeated failure prompts one web lookup instead
        # of the same attempt again.
        self.failures_by_tool = {}
        self.research_hinted = []
        self.identical_failures = {}
        # A task may be actively recovering after a failed action. This is
        # visible to the user, but it never authorizes overlapping or
        # speculative Excel writes. The executor remains serial.
        self.recovery_state = None
        self.recovery_guard_block_count = 0
        # What Xelora is doing at this moment ("Opening Excel"), shown live.
        self.live_status = None
        self.successful_visual_actions = set()
        self.successful_action_signatures = set()
        self.visual_checkpoints = []
        self.visual_checkpoint_unavailable = False
        # For structured visual-only workbook builds, the controller derives
        # the promised worksheet list from the user's instruction.  The model
        # may not replace that list with a convenient partial list such as
        # ["Sheet1"] when it asks to verify completion.
        self.required_visual_sheet_names = []
        self.final_save_requested = False
        # Explicit workbook-build requests carry a small, evidence-based
        # delivery contract. This is derived only from objectively stated
        # requirements, so empty tabs cannot be confused with a finished
        # workbook merely because no formula error was found.
        self.delivery_contract = _derive_workbook_delivery_contract(instruction)
        self.last_delivery_contract = None
        self.delivery_contract_repair_requests = 0
        self.owns_new_workbook = False
        self.workbook_path = None
        # A file the user attached that was not open in Excel at task start.
        self.attached_file_name = None
        # One automatic reopen is helpful after an accidental close, but a
        # loop that keeps reopening a window a user deliberately closed is
        # not respectful or reliable.
        self.closed_workbook_recovery_attempted = False
        # A request sent to the Excel agent is a request to do the work, so
        # tasks start in execution mode however they are worded ("I need a
        # sales report" as much as "create a sales report"). The model asks
        # (ask_user) only when an answer would change the result. Planning
        # first remains a protocol rule for the one case the user states it:
        # "plan first and wait for my approval".
        self.defer_excel_until_approval = _requires_explicit_plan_approval(instruction)
        self.awaiting_approval = self.defer_excel_until_approval
        # True while the task is stopped on an ask_user question: the user's
        # next message answers it and the same task continues.
        self.awaiting_answer = False
        # True until the task is bound to a workbook while Excel already has
        # the user's own workbooks open: the model chooses (select_workbook)
        # or asks the user, instead of a keyword rule deciding for them.
        self.workbook_choice_pending = False
        self.open_workbooks_snapshot = None
        # True when the very first message was already an imperative
        # ("click the Insert tab"), so execution was approved from the start.
        # Used by run_task to stop visual-mode tasks after the one requested
        # action succeeds. Tasks that began in planning mode (multi-step plan
        # awaiting approval) keep this False, so once approved they still run
        # the whole plan.
        self.started_in_execution_mode = not self.awaiting_approval

    def pause(self):
        self.is_paused = True

    def resume(self, correction: str = None):
        if _run_ended_unfinished(self):
            self.unfinished_work = True
        self.is_paused = False
        self.is_done = False
        self.final_response = None
        self.answered_conversationally = False
        if correction:
            # A bare confirmation approves the plan already proposed; it is
            # not a replacement task. Keeping the original instruction is
            # important for deterministic execution and for an accurate task
            # record. A substantive follow-up remains a new active request.
            if (getattr(self, "unfinished_work", False)
                    and not getattr(self, "awaiting_answer", False)
                    and not self.awaiting_approval):
                # The previous run was cut off or stopped short (PC asleep,
                # connection lost, app closed). Whatever the user says now
                # ("continue", a correction, even something unrelated) is read
                # by the model with the original request and the record of
                # finished work in front of it. No word list decides this.
                self.messages = [{"role": "user", "content": _interrupted_work_brief(self, correction)}]
                self.unfinished_work = False
            elif getattr(self, "awaiting_answer", False):
                # The reply answers the agent's own ask_user question: keep the
                # original request and tool history, add the answer, continue.
                self.awaiting_answer = False
                self.awaiting_approval = False
                self.defer_excel_until_approval = False
                self.messages.append({
                    "role": "user",
                    "content": (
                        f"The user answered your question: {correction}\n\n"
                        "Continue the original request with this answer."
                    ),
                })
            elif self.awaiting_approval and not _is_hold_reply(correction):
                # A reply to a proposed plan, in whatever words ("confirm",
                # "proceed with executing this plan", "ok go", "yes but use
                # RWF"), continues the SAME request. Matching a short list
                # of exact words made "proceed with executing this plan" a
                # brand-new instruction that had lost the original request,
                # so the agent proposed the plan again. The model reads the
                # reply and judges it; the controller only keeps the context.
                self.awaiting_approval = False
                self.defer_excel_until_approval = False
                self.messages.append({
                    "role": "user",
                    "content": (
                        f"The user replied to your proposed plan: \"{correction}\"\n\n"
                        "Treat any approval, in any wording, as the go-ahead: carry out the "
                        "original request below now with the tools, applying any changes the "
                        "reply asks for. Do not ask for confirmation again.\n\n"
                        f"Original request:\n{self.instruction}"
                    ),
                })
            else:
                is_plan_confirmation = self.awaiting_approval and _is_explicit_approval(correction)
                is_plan_acknowledgement = self.awaiting_approval and _is_plan_acknowledgement(correction)
                # A follow-up such as "click the Insert tab" is an unambiguous
                # instruction to carry out the proposed action.  Previously only
                # a handful of exact words ("confirm", "yes", etc.) unlocked a
                # conversation, so retrying a command repeatedly replayed the
                # planning-only refusal from the existing chat.
                if self.awaiting_approval and (
                    is_plan_confirmation or _is_direct_action_instruction(correction)
                ):
                    self.awaiting_approval = False
                    self.defer_excel_until_approval = False
                if is_plan_acknowledgement:
                    # "Continue" is a common conversational acknowledgement of a
                    # proposed plan, not a new Excel request.  Treating it as a
                    # replacement instruction loses the original workbook task;
                    # the next model turn then has no idea what it was supposed
                    # to execute after the user eventually confirms.
                    self.messages.append({"role": "user", "content": correction})
                elif is_plan_confirmation:
                    # Make the handoff unambiguous for the execution model.  The
                    # short word "Confirm" alone is easy for a provider to treat
                    # as ordinary chat and reply to without taking a tool action.
                    # Repeating the original instruction here preserves the plan
                    # in context and explicitly directs it to begin working.
                    self.messages.append({
                        "role": "user",
                        "content": (
                            "The user explicitly approved the proposed plan. Execute it now. "
                            "Do not ask for confirmation again and do not ask what to do next. "
                            "Use Excel tools to complete this original request:\n\n"
                            f"{self.instruction}"
                        ),
                    })
                else:
                    # A substantive message is a new request in the same visible
                    # conversation. Keep the transcript for the user, but reset
                    # model/tool history so a previous failure cannot poison the
                    # next task (the old "cache" behaviour).
                    self.instruction = correction
                    self.defer_excel_until_approval = _requires_explicit_plan_approval(correction)
                    self.awaiting_approval = self.defer_excel_until_approval
                    self.started_in_execution_mode = not self.awaiting_approval
                    self.work_journal = []  # a new request starts a new record of work
                    # Fresh tool history, but the model still sees what was said
                    # before, so "make it bold" or "do the same for March" work.
                    self.messages = [{"role": "user", "content": conversation_context(self.chat_transcript) + correction}]
            # These values describe a completed attempt.  They must not leak
            # into a corrected run, otherwise a previous visual/API failure
            # can make the next response look failed even after it succeeds.
            self.structured_steps = []
            self.execution_plan = None
            self.progress_log = []
            self.retry_counts = {}
            self.identical_failures = {}
            self.text_only_action_retry_used = False
            self.final_verification_requested = False
            self.formula_error_repair_requested = False
            self.last_formula_error_audit = None
            self.pending_formula_repair = None
            self.workbook_state = None
            self.execution_capabilities = None
            self.gemini_expected_function_responses = 0
            self.gemini_function_response_order = []
            self.gemini_function_response_batch = []
            self.active_provider = providers.task_provider()
            self.provider_failover_history = []
            self.pending_codegen_fallback = None
            self.recovery_state = None
            self.recovery_guard_block_count = 0
            self.live_status = None
            self.successful_visual_actions = set()
            self.successful_action_signatures = set()
            self.visual_checkpoints = []
            self.visual_checkpoint_unavailable = False
            self._journal_seen = 0
            self.chat_transcript.append({"role": "user", "text": correction})
        # Progress tracking belongs to one run. Carried over, the counters
        # from the previous turn (and the minutes the user spent typing)
        # ended a fresh run at once with "lack of progress".
        _reset_progress_tracking(self)

    def log_step(self, message: str):
        self.progress_log.append(message)
        try:
            print(message)
        except UnicodeEncodeError:
            # Windows consoles can still use a legacy code page even when the
            # API and UI fully support Unicode.  Progress logging must never
            # terminate a workbook task merely because a provider used an
            # emoji or another non-ASCII character.
            encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
            safe_message = message.encode(encoding, errors="backslashreplace").decode(encoding)
            print(safe_message)
        if self.progress_callback is not None:
            try:
                self.progress_callback(message)
            except Exception:
                # Progress delivery must never interrupt workbook execution.
                pass

    def set_recovery_state(
        self,
        phase: str,
        message: str,
        *,
        tool_name: str | None = None,
        safe_to_continue: bool = False,
    ) -> None:
        """Publish a truthful, user-visible recovery checkpoint.

        This is progress information, not a second executor. Dependent
        workbook edits remain paused until the current action has either been
        verified or stopped with a clear reason.
        """
        self.recovery_state = {
            "phase": phase,
            "message": message,
            "tool_name": tool_name,
            "safe_to_continue": safe_to_continue,
        }
        self.structured_steps.append({
            "type": "recovery",
            "phase": phase,
            "text": message,
            "tool_name": tool_name,
            "safe_to_continue": safe_to_continue,
        })
        self.log_step(f"Recovery ({phase}): {message}")

    def clear_recovery_state(self, message: str | None = None) -> None:
        """End an active recovery only after a verified action succeeds."""
        if self.recovery_state is None:
            return
        previous = self.recovery_state
        self.recovery_state = None
        self.recovery_guard_block_count = 0
        if message:
            self.structured_steps.append({
                "type": "recovery",
                "phase": "recovered",
                "text": message,
                "tool_name": previous.get("tool_name"),
                "safe_to_continue": True,
            })
            self.log_step(f"Recovery complete: {message}")

    def log_rate_limit(self, model: str):
        """Log a rate limit hit for a model."""
        self.log_step(f"OpenRouter rate limited: {model}")


def _is_explicit_approval(message: str) -> bool:
    normalized = " ".join(message.lower().strip().split())
    return normalized in {
        "confirm", "confirmed", "approve", "approved", "yes", "yes proceed",
        "yes, proceed", "go ahead", "go ahead and do it", "proceed", "do it",
    }


_HOLD_REPLY = re.compile(
    r"^\s*(no|nope|not yet|wait|hold on|hold|stop|cancel|don'?t|do not|never ?mind|pause)\b",
    re.IGNORECASE,
)


def _is_hold_reply(message: str) -> bool:
    """Whether a reply to a proposed plan withholds the go-ahead ("no", "wait")."""
    return bool(_HOLD_REPLY.match(message or ""))


_GO_AHEAD_REQUEST = re.compile(
    r"\b(reply|respond|type|say)\s+[\"“']?(confirm|yes|approve|go)\b"
    r"|\b(shall|should|may|can)\s+i\s+(proceed|go ahead|start|continue|begin)\b"
    r"|\bwould you like me to\b|\bdo you want me to\b|\bplease (confirm|approve)\b"
    r"|\bonce you (confirm|approve)\b|\bwith your (approval|confirmation)\b",
    re.IGNORECASE,
)


def _asks_for_go_ahead(text: str) -> bool:
    """Whether a reply stops to ask the user for permission or a decision."""
    return bool(_GO_AHEAD_REQUEST.search(text or "")) or (text or "").rstrip().endswith("?")


def _is_workbook_tool(tool_name) -> bool:
    """Whether a tool works on a workbook (so Excel is involved), judged by the tool itself.

    File, folder, web, memory and question tools never touch Excel; everything
    else (the Excel skills, generated code, screen control) does, and so do
    opening and choosing a workbook.
    """
    name = str(tool_name or "")
    return name in {"select_workbook", "open_workbook"} or not _usable_before_workbook_choice(name)


def _has_meaningful_workbook_change(task) -> bool:
    return any(
        step.get("type") == "action"
        and _is_workbook_tool(step.get("tool_name"))
        and step.get("tool_name") not in _OBSERVATION_TOOL_NAMES
        and step.get("tool_name") not in {"select_workbook", "open_workbook", "ask_user"}
        and step.get("status") == "success"
        and isinstance(step.get("result"), dict)
        and step["result"].get("verified") is True
        for step in task.structured_steps
    )


def _spending_limit_reached(task) -> str | None:
    """A user-facing reason to stop when a token cap is reached, else None."""
    from agent import usage as ai_usage

    totals = getattr(task, "token_usage", None) or {}
    if config.TASK_TOKEN_BUDGET and ai_usage.total_tokens(totals) >= config.TASK_TOKEN_BUDGET:
        return ("This request reached the AI usage limit for a single task, so I stopped here to keep "
                "costs under control. What I finished stays in the workbook; send the remaining part "
                "as a new message and I'll continue.")
    if "/agent-link/llm" not in config.OPENAI_BASE_URL:
        try:
            ai_usage.check_daily(getattr(task, "user_id", None))
        except ai_usage.BudgetExceeded as exc:
            return str(exc)
    return None


_SIMPLE_REQUEST_MARKERS = re.compile(
    r"dashboard|report|analy|pivot|chart|graph|model|forecast|reconcil|clean|dedup|duplicate|"
    r"summar|template|tracker|budget|invoice|\bthen\b|\band\b.*\band\b|\n",
    re.IGNORECASE,
)


def _is_simple_request(instruction: str) -> bool:
    """A short, single-step request (bold a row, sort column B, rename a sheet).

    Such requests run on the lighter, cheaper model setup; anything with
    several parts or real analysis keeps the full reasoning setup.
    """
    text = " ".join(str(instruction or "").split())
    return 0 < len(text) <= 140 and not _SIMPLE_REQUEST_MARKERS.search(text)


def _reset_progress_tracking(task) -> None:
    task._progress_step_count = len(getattr(task, "structured_steps", []) or [])
    task._turns_without_progress = 0
    task._progress_nudged = False


def _is_plan_acknowledgement(message: str) -> bool:
    """Return True for a non-approval acknowledgement of the current plan.

    These messages should keep the proposed plan and request intact while
    Xelora asks for the explicit approval required before changing Excel.
    """
    normalized = " ".join(message.lower().strip().split())
    return normalized in {
        "continue", "continue please", "please continue", "ok", "okay",
        "alright", "sure", "i understand", "got it",
    }


def _requires_explicit_plan_approval(message: str) -> bool:
    """Whether the user expressly prohibited starting Excel work yet."""
    normalized = " ".join(message.lower().strip().split())
    approval_markers = (
        "wait for my approval",
        "wait for explicit approval",
        "wait for my explicit approval",
        "only after i approve",
        "only after approval",
        "do not modify excel immediately",
        "do not change excel immediately",
        "do not open excel immediately",
        "plan first and wait",
    )
    return any(marker in normalized for marker in approval_markers)


def _is_direct_action_instruction(message: str) -> bool:
    """Recognize a new imperative as approval to execute an existing plan.

    This is intentionally limited to common imperative verbs so ordinary
    clarifications (for example, "the workbook is open") still remain in
    planning mode until the user explicitly asks the agent to act.
    """
    normalized = " ".join(message.lower().strip().split())
    if _requires_explicit_plan_approval(normalized):
        return False
    return normalized.startswith((
        "click ", "double click ", "open ", "close ", "insert ", "add ",
        "delete ", "remove ", "update ", "change ", "edit ", "write ",
        "create ", "format ", "sort ", "filter ", "run ", "apply ",
        "select ", "type ", "press ", "go to ", "make ", "build ",
    ))


def _is_one_step_navigation_request(message: str) -> bool:
    """Whether a request can truthfully finish after one UI interaction.

    This is deliberately about the *shape* of the request, not a list of
    Excel commands. It prevents a completed navigation request from invoking
    Gemini again, while keeping multi-step workbook work (data entry, charts,
    formulas, formatting) in the normal planner/executor loop.
    """
    normalized = " ".join(message.lower().strip().split())
    if not normalized.startswith(("click ", "open ", "go to ", "select ", "press ")):
        return False
    multi_step_markers = (
        " then ", " and ", " after ", "create ", "add ",
        "write ", "type ", "enter ", "format ", "chart", "formula",
        "table", "data", "save", "delete", "remove", "change", "edit",
    )
    return not any(marker in normalized for marker in multi_step_markers)


def _order_tool_calls_by_sheet_dependency(tool_calls):
    """Run a requested create_sheet call before calls that target that sheet.

    Providers can return multiple function calls together. They do not always
    preserve the workbook dependency (for example, write_table('Sales Data')
    before create_sheet('Sales Data')). Reordering only those direct
    dependencies keeps the provider's otherwise chosen sequence intact while
    preventing a guaranteed missing-sheet failure.
    """
    calls_with_inputs = []
    created_sheets = set()
    targeted_sheets = set()
    for index, tool_call in enumerate(tool_calls):
        try:
            # Handle both object (Gemini/Claude) and dict (OpenRouter) formats
            tool_name = tool_call.name if hasattr(tool_call, 'name') else tool_call.get('name', '')
            tool_input = providers.tool_input(tool_call)
        except Exception:
            tool_name, tool_input = "", {}
        calls_with_inputs.append((index, tool_call, tool_name, tool_input))
        if tool_name == "create_sheet" and isinstance(tool_input.get("sheet_name"), str):
            created_sheets.add(tool_input["sheet_name"])
        elif isinstance(tool_input.get("sheet_name"), str):
            targeted_sheets.add(tool_input["sheet_name"])

    dependency_sheets = created_sheets & targeted_sheets
    ordered = sorted(
        calls_with_inputs,
        key=lambda item: (
            0 if item[2] == "create_sheet" and item[3].get("sheet_name") in dependency_sheets else 1,
            item[0],
        ),
    )
    return [item[1] for item in ordered]


def _standard_ribbon_tab_shortcut(instruction: str) -> tuple[str, list[str]] | None:
    """Resolve only an unambiguous *navigation-only* ribbon request locally.

    This is an execution policy, not a replacement for Gemini's planning:
    workbook creation, data entry, formulas, charts, and formatting still go
    through Gemini.  Excel's top-level tabs have stable keyboard access keys,
    so sending a CPU-heavy visual parser there is unnecessary and fragile.
    """
    if not _is_one_step_navigation_request(instruction):
        return None
    normalized = " ".join(instruction.lower().strip().split())
    match = re.fullmatch(
        r"(?:please )?(?:click|open|go to|select) (?:the )?([a-z]+(?: [a-z]+)?) tab(?: in excel)?[.!]?",
        normalized,
    )
    if not match:
        return None
    tab_keys = {
        "home": ["alt", "h"],
        "insert": ["alt", "n"],
        "page layout": ["alt", "p"],
        "formulas": ["alt", "m"],
        "data": ["alt", "a"],
        "review": ["alt", "r"],
        "view": ["alt", "w"],
    }
    tab = match.group(1)
    return (tab, tab_keys[tab]) if tab in tab_keys else None


def _standard_go_to_range(instruction: str) -> str | None:
    """Resolve direct Name Box / Go To requests without visual parsing."""
    normalized = " ".join(instruction.strip().split())
    match = re.fullmatch(
        r"(?:please )?(?:go to|select) (?:cell |range |the cell |the range )?([^.!?]+?)(?: in excel)?[.!?]?",
        normalized,
        flags=re.IGNORECASE,
    )
    if not match:
        return None
    reference = match.group(1).strip()
    # A1 references and ordinary defined names are safe to send to Excel's
    # Go To dialog. Do not turn arbitrary natural-language text into keys.
    a1_reference = r"(?:(?:'[^']+'|[A-Za-z0-9_ ]+)!?)?\$?[A-Za-z]{1,3}\$?\d+(?::\$?[A-Za-z]{1,3}\$?\d+)?"
    defined_name = r"[A-Za-z_][A-Za-z0-9_.]*"
    if re.fullmatch(a1_reference, reference) or re.fullmatch(defined_name, reference):
        return reference
    return None


def _visual_only_requires_structured_workbook_automation(instruction: str) -> bool:
    """Whether the request needs Excel's object model rather than keystrokes.

    Visual-only mode is deliberately a narrow accessibility fallback.  It can
    safely navigate or perform a small, directly observable command, but it
    cannot reliably create/rename sheets, build a dashboard, or inspect the
    resulting formulas and chart objects.  Letting an LLM try those jobs with
    raw keystrokes caused the exact failure in the reported run: sheet names
    were typed into cells and the task sounded complete despite no workbook
    structure ever having been created.
    """
    normalized = " ".join(instruction.lower().split())
    structured_markers = (
        "worksheet", "worksheets", "sheet", "sheets", "dashboard", "pivot",
        "formula", "formulas", "table", "tables", "report", "chart", "charts",
        "sample data", "dataset", "data set", "transaction", "transactions",
        "summary", "summaries", "rename", "multiple tabs", "multiple sheets",
    )
    return any(marker in normalized for marker in structured_markers)


def _finish_visual_only_routing_block(task: AgentTask) -> AgentTask:
    """Finish without sending any input when visual-only mode is insufficient."""
    task.is_done = True
    if config.OMNIPARSER_ONLY_MODE:
        task.final_response = (
            "INCOMPLETE: This request needs structured Excel automation (such as worksheets, "
            "formulas, charts, or a dashboard) that cannot be reliably performed through "
            "keyboard/mouse automation alone. OmniParser-only mode uses visual UI tools and "
            "cannot create complex workbook structures. Try a simpler request, or switch to "
            "hybrid mode (OMNIPARSER_ONLY_MODE=false) for API-backed automation."
        )
    else:
        task.final_response = (
            "INCOMPLETE: This request needs structured Excel automation (such as worksheets, "
            "formulas, charts, or a dashboard), but VISUAL_ONLY_MODE is enabled. "
            "No workbook changes were sent because keyboard-only automation cannot safely "
            "create and verify this work. Set VISUAL_ONLY_MODE=false and keep "
            "ENABLE_CODEGEN_LAYER=true, restart the backend, then retry the same task."
        )
    task.structured_steps.append({
        "type": "routing",
        "mode": "visual_only_blocked",
        "verified": True,
        "reason": "Structured workbook automation requires Excel skills or code generation.",
    })
    task.log_step(task.final_response)
    task.chat_transcript.append({"role": "assistant", "text": task.final_response})
    return task


def _normalise_visual_tool_result(tool_name: str, result):
    """Keep a malformed visual helper from crashing the agent loop.

    Every provider tool must return an evidence mapping.  The guard converts a
    legacy primitive return (such as a bare sheet-name string) into a normal
    failed action, so the model can recover instead of the worker stopping
    with ``'str' object has no attribute 'get'``.
    """
    if isinstance(result, dict):
        if isinstance(result.get("verified"), bool):
            return result
        normalized = dict(result)
        normalized["verified"] = False
        normalized.setdefault("status", "missing_verification_evidence")
        normalized.setdefault(
            "error",
            f"Visual tool '{tool_name}' returned without a boolean verified result.",
        )
        return normalized
    return {
        "verified": False,
        "status": "invalid_visual_tool_result",
        "error": f"Visual tool '{tool_name}' returned {type(result).__name__}, not a result mapping.",
    }


def _is_lost_task_workbook(result: dict | None) -> bool:
    """Recognise a lost task workbook as terminal in every execution mode.

    Retrying with codegen, shortcuts, or another skill cannot recreate the
    exact workbook safely. It only wastes time and risks editing a different
    Excel window.
    """
    if not isinstance(result, dict):
        return False
    detail = " ".join(
        str(result.get(key, "")) for key in ("error", "verification_note", "status")
    ).lower()
    return any(phrase in detail for phrase in (
        "task's target workbook",
        "target workbook is not open in excel",
        "xelora-owned excel window is no longer visible",
        "excel workbook bound to this task is no longer visible",
        "excel process is no longer visible",
        "agent window lost",
    ))


def _is_lost_visual_excel_window(result: dict | None) -> bool:
    """Backward-compatible name for visual callers."""
    return _is_lost_task_workbook(result)


def _recover_closed_owned_workbook(task: AgentTask) -> dict:
    """Reopen one saved Xelora-owned workbook after an accidental close.

    This never searches for or attaches to another open workbook. It is
    deliberately unavailable for a user-supplied workbook, because reopening
    or replacing a user's document without an explicit request is unsafe.
    """
    if not getattr(task, "owns_new_workbook", False):
        return {
            "verified": False,
            "status": "user_workbook_reopen_requires_user",
            "error": "This task uses a user workbook, so Xelora will not reopen or replace it automatically.",
        }
    if getattr(task, "closed_workbook_recovery_attempted", False):
        return {
            "verified": False,
            "status": "owned_workbook_reopen_already_attempted",
            "error": "Xelora already attempted one safe reopen for this task workbook.",
        }

    workbook_path = getattr(task, "workbook_path", None)
    if not isinstance(workbook_path, str) or not os.path.isfile(workbook_path):
        return {
            "verified": False,
            "status": "owned_workbook_checkpoint_missing",
            "error": "No saved Xelora workbook checkpoint is available to reopen safely.",
        }

    task.closed_workbook_recovery_attempted = True
    try:
        from skills.excel_shared import reopen_owned_workbook

        recovered = reopen_owned_workbook(workbook_path)
    except Exception as exc:
        return {
            "verified": False,
            "status": "owned_workbook_reopen_failed",
            "error": str(exc),
        }
    if not isinstance(recovered, dict) or recovered.get("verified") is not True:
        return recovered if isinstance(recovered, dict) else {
            "verified": False,
            "status": "owned_workbook_reopen_invalid_result",
            "error": "The workbook reopen helper returned no verified result.",
        }
    recovered["workbook_recovered"] = True
    recovered["recovery_reason"] = "closed_owned_workbook"
    return recovered


def _has_pending_create_table_completion(task: AgentTask, popups: list[dict]) -> bool:
    """Whether this task opened the valid Create Table dialog it now sees.

    A large clipboard paste can make Excel expose Create Table just after the
    first local wait expires. Only resume that dialog automatically when this
    same task attempted ``insert_table`` and received that specific timeout;
    a dialog a user opened independently is never accepted on their behalf.
    """
    if not any(
        isinstance(popup, dict) and "create table" in str(popup.get("title", "")).lower()
        for popup in popups
    ):
        return False
    for step in reversed(getattr(task, "structured_steps", [])):
        if step.get("type") != "action":
            continue
        if step.get("tool_name") not in {"execute_excel_shortcut", "press_shortcut"}:
            continue
        shortcut = str((step.get("input") or {}).get("shortcut_name", "")).strip().lower()
        outcome = step.get("result") if isinstance(step.get("result"), dict) else {}
        if shortcut == "insert_table" and outcome.get("status") == "create_table_dialog_not_found":
            return True
    return False


def _dispatch_general_tool(
    tool_spec,
    tool_name: str,
    tool_input: dict,
    *,
    workbook_name: str | None = None,
    user_id: int | None,
    file_access_authorized: bool,
    excel_app_pid: int | None,
    cua_observed_targets: set | None,
):
    """Execute non-Excel tools (web, files, terminal, Cua, MCP).

    Returns None for Excel layers so the established skill/codegen/visual
    dispatch below stays unchanged. Every failure becomes a structured,
    user-meaningful result instead of an exception.
    """
    layer = tool_spec.execution_layer
    if layer not in {"web", "files", "terminal", "cua_driver", "mcp", "workspace_import", "local_pc"}:
        return None
    enabled, why = tool_registry_availability(tool_spec)
    if not enabled:
        return {"verified": False, "status": "disabled", "error": why}, layer, None
    if layer in {"files", "workspace_import"} and not file_access_authorized:
        return {
            "verified": False,
            "status": "authenticated_file_access_required",
            "error": "User file tools require a JWT-authenticated Xelora session.",
        }, layer, None
    arguments, error = validate_tool_input(tool_spec, tool_input)
    if error:
        return {"verified": False, "status": "invalid_arguments", "error": error, "retryable": False}, layer, None
    try:
        if layer == "web":
            from tools.web import web_fetch, web_search
            result = web_search(**arguments) if tool_name == "web_search" else web_fetch(**arguments)
        elif layer == "files":
            from tools import filesystem
            result = getattr(filesystem, tool_name)(user_id, **arguments)
        elif layer == "workspace_import":
            from tools.workspace_import import import_workspace_file_to_sheet
            result = import_workspace_file_to_sheet(
                user_id, **arguments, workbook_name=workbook_name, excel_app_pid=excel_app_pid,
            )
        elif layer == "local_pc":
            from tools import local_pc
            result = getattr(local_pc, tool_name)(**arguments)
        elif layer == "terminal":
            from tools.terminal import run_terminal
            result = run_terminal(**arguments)
        elif layer == "mcp":
            from tools.mcp_external import call_tool as call_mcp_tool
            result = call_mcp_tool(tool_name, arguments)
        elif tool_name == "cua_act_and_verify":
            from vision.cua_driver import act_and_verify
            result = act_and_verify(
                arguments["action"], arguments["arguments"], arguments["expect"],
                max_attempts=arguments.get("max_attempts", 2),
                timeout_ms=arguments.get("timeout_ms", 5000),
                observed_targets=cua_observed_targets,
                bound_pid=excel_app_pid,
            )
        else:
            from vision.cua_driver import call_tool
            result = call_tool(
                tool_name[len("cua__"):], arguments,
                observed_targets=cua_observed_targets, bound_pid=excel_app_pid,
            )
    except PermissionError as exc:
        result = {"verified": False, "status": "permission_denied", "error": str(exc), "retryable": False}
    except (ValueError, TypeError) as exc:
        result = {"verified": False, "status": "invalid_arguments", "error": str(exc), "retryable": False}
    except FileNotFoundError as exc:
        result = {"verified": False, "status": "not_found", "error": str(exc), "retryable": False}
    except OSError as exc:
        result = {"verified": False, "status": "io_error", "error": str(exc), "retryable": True}
    return result, layer, None


def dispatch_action(
    tool_name: str,
    tool_input: dict,
    workbook_name: str | None = None,
    excel_app_pid: int | None = None,
    skill_timeout: int | None = None,
    recover_excel_on_timeout: bool = True,
    user_id: int | None = None,
    file_access_authorized: bool = False,
    cua_observed_targets: set | None = None,
):
    tool_spec = get_tool_spec(tool_name, visual_tool_names=VISUAL_TOOL_NAMES)
    if tool_spec is None:
        return {"error": f"Unknown tool '{tool_name}'", "verified": False, "status": "unknown_tool"}, "unknown", None

    if tool_name == "get_execution_capabilities":
        result = build_execution_capabilities()
        result["tool_metadata"] = {
            "category": tool_spec.category,
            "risk": tool_spec.risk.value,
            "verification_required": tool_spec.verification_required,
        }
        return result, "capability_catalog", None

    general = _dispatch_general_tool(
        tool_spec, tool_name, tool_input,
        workbook_name=workbook_name,
        user_id=user_id,
        file_access_authorized=file_access_authorized,
        excel_app_pid=excel_app_pid,
        cua_observed_targets=cua_observed_targets,
    )
    if general is not None:
        return general

    if config.VISUAL_ONLY_MODE:
        if tool_name not in VISUAL_TOOL_NAMES:
            # In OmniParser-only mode, suggest a visual equivalent when possible
            if config.OMNIPARSER_ONLY_MODE:
                visual_hint = _suggest_visual_alternative(tool_name, tool_input)
                return {
                    "error": (
                        f"Tool '{tool_name}' is not available in OmniParser-only mode. "
                        f"{visual_hint}"
                    ),
                    "verified": False,
                    "status": "function_not_available_in_visual_mode",
                }, "blocked", None
            return {"error": "VISUAL_ONLY_MODE blocks Excel API and code-generation tools.", "verified": False}, "blocked", None
        if tool_name == "hotkey":
            keys = [str(key).lower() for key in tool_input.get("keys", [])]
            if keys in (["ctrl", "g"], ["f5"]):
                return {
                    "error": "Use go_to_range with a valid reference; raw Go To shortcuts can leave an unfinished dialog.",
                    "verified": False,
                }, "blocked", None
            if keys == ["ctrl", "s"]:
                from vision import ui_control
                return ui_control.save_workbook(), "visual", None
        from vision import ui_control
        result = getattr(ui_control, tool_name)(**tool_input)
        return _normalise_visual_tool_result(tool_name, result), "visual", None

    if tool_name == "write_table" and _write_table_input_contains_formula_values(tool_input):
        return {
            "error": (
                "write_table rows must contain source values only, not formulas. "
                "Keep the calculated-column headers, use blank values for those cells, "
                "create the Excel Table, then use insert_formula for each calculated column."
            ),
            "verified": False,
            "status": "formula_values_require_insert_formula",
        }, "input_guard", None

    if has_skill(tool_name):
        return _run_skill_with_timeout(
            tool_name,
            tool_input,
            timeout=skill_timeout or SKILL_TIMEOUT_SECONDS,
            recover_excel_on_timeout=recover_excel_on_timeout,
        ), "skill", None

    if tool_name == "run_excel_code":
        if not config.ENABLE_CODEGEN_LAYER:
            if config.OMNIPARSER_ONLY_MODE:
                return {
                    "error": (
                        "Code generation is disabled in OmniParser-only mode. "
                        "Use visual UI tools (go_to_range, type_text, paste_table, hotkey) "
                        "to perform this operation through Excel's interface."
                    ),
                    "verified": False,
                    "status": "codegen_disabled_visual_mode",
                }, "blocked", None
            return {"error": "The code-generation layer is disabled by configuration.", "verified": False}, "blocked", None
        fallback_reason = str(tool_input.get("fallback_reason") or "").strip()
        atomic_goal = str(tool_input.get("atomic_goal") or "").strip()
        alternatives_considered = tool_input.get("alternatives_considered")
        reveal_reference = str(tool_input.get("reveal_reference") or "").strip()
        valid_alternatives = (
            isinstance(alternatives_considered, list)
            and any(isinstance(item, str) and item.strip() for item in alternatives_considered)
        )
        if not fallback_reason or not atomic_goal or not valid_alternatives or not reveal_reference:
            return {
                "verified": False,
                "status": "codegen_selection_evidence_required",
                "error": (
                    "run_excel_code requires fallback_reason, atomic_goal, alternatives_considered, "
                    "and reveal_reference. Choose a shortcut or skill when one can safely do the "
                    "operation; otherwise name the one bounded goal, explain why the considered "
                    "routes are unsuitable, and state the result range or chart source to reveal."
                ),
            }, "codegen_guard", None
        code = tool_input.get("code", "")
        result = run_generated_code(
            code,
            project_root=PROJECT_ROOT,
            workbook_name=workbook_name,
            excel_app_pid=excel_app_pid,
        )
        if result.get("verified") is True:
            # The codegen runner uses a separate process. Save the same
            # named workbook again from the task process so a subsequent
            # timeout recovery has a persisted checkpoint to reopen.
            try:
                from skills.excel_shared import bind_workbook_context, save_active_workbook_best_effort

                bind_workbook_context(workbook_name, excel_app_pid)
                save_active_workbook_best_effort()
            except Exception:
                pass
        return result, "codegen", code

    if tool_name in VISUAL_TOOL_NAMES:
        keyboard_allowed = config.ENABLE_EXCEL_SHORTCUTS and tool_name in providers.EXCEL_SHORTCUT_TOOL_NAMES
        if not (config.ENABLE_VISUAL_FALLBACK or keyboard_allowed):
            return {"error": "Visual fallback is disabled (ENABLE_VISUAL_FALLBACK=false).",
                    "verified": False}, "visual", None
        from vision import ui_control
        func = getattr(ui_control, tool_name)
        return _normalise_visual_tool_result(tool_name, func(**tool_input)), "visual", None

    return {"error": f"Unknown tool '{tool_name}'", "verified": False}, "unknown", None


def _suggest_visual_alternative(tool_name: str, tool_input: dict) -> str:
    """Suggest a visual UI alternative when a skill/API tool is unavailable."""
    alternatives = {
        "create_sheet": "Use create_sheet with the requested sheet name; it safely creates and verifies the tab before it is renamed or used.",
        "write_cell": "Use go_to_range to navigate to the cell, then type_text to enter the value.",
        "write_table": "Use go_to_range to navigate to the start cell, then paste_table with headers and rows.",
        "insert_formula": "Use go_to_range to navigate to the cell, type_text with the formula, then press_key('enter'). Use fill_formula_down for columns.",
        "apply_formatting": "Use go_to_range to select the range, then hotkey for formatting (Ctrl+B for bold, Ctrl+Shift+4 for currency).",
        "read_range": "Use parse_screen('window') to see the current content, or use take_screenshot.",
        "inspect_workbook": "Use parse_screen('window') to observe the current workbook state.",
        "get_excel_version": "Use parse_screen('ribbon') to see Excel version info in the title bar.",
        "sort_range": "Use hotkey with Excel sort shortcuts (Alt+A for Data tab).",
        "create_pivot_table": "Use hotkey Alt+N for Insert tab, then navigate pivot table creation via keyboard.",
        "create_chart": "Use create_clustered_column_chart visual tool for basic charts.",
        "freeze_panes": "Use hotkey Alt+W+R+F for View > Freeze Panes.",
        "auto_fit_columns": "Use autofit_columns visual tool.",
        "conditional_formatting": "Use hotkey Alt+H+L for Home > Conditional Formatting.",
        "save_workbook": "Use the visual save_workbook tool; provide file_name for a new workbook so it can complete Save As safely.",
        "export_to_pdf": "Use hotkey Ctrl+P for Print, then navigate to PDF export.",
        "open_workbook": "Use hotkey Ctrl+O to open a file.",
    }
    return alternatives.get(tool_name, "Try using go_to_range, type_text, hotkey, or parse_screen to achieve this through Excel's UI.")


def _log_action_to_db(db, task_id, tool_name, tool_input, execution_layer, generated_code, result, status):
    if db is None:
        return
    from models import ActionLog
    entry = ActionLog(
        task_id=task_id,
        action_name=tool_name,
        execution_layer=execution_layer,
        input_params=json.dumps(tool_input, default=str),
        generated_code=generated_code,
        result=json.dumps(result, default=str),
        verified=bool(result.get("verified", False)) if isinstance(result, dict) else False,
        verification_note=result.get("verification_note") if isinstance(result, dict) else None,
        status=status,
    )
    db.add(entry)
    db.commit()


def _adopt_workbook_from_result(task: AgentTask, result: dict, db=None, db_task_id: int = None) -> None:
    """Keep task, worker threads, codegen, and persisted task row on one workbook."""
    if not isinstance(result, dict) or result.get("verified") is not True:
        return
    workbook_name = result.get("workbook_name")
    if not isinstance(workbook_name, str) or not workbook_name.strip():
        return

    task.workbook_name = workbook_name
    task.workbook_choice_pending = False
    file_path = result.get("file_path")
    if isinstance(file_path, str) and file_path.strip():
        task.workbook_path = os.path.abspath(file_path)
    excel_app_pid = result.get("excel_app_pid")
    if not isinstance(excel_app_pid, int):
        excel_app_pid = getattr(task, "excel_app_pid", None)
    task.excel_app_pid = excel_app_pid
    try:
        from skills.excel_shared import bind_workbook_context

        bind_workbook_context(workbook_name, excel_app_pid)
    except Exception:
        pass

    if db is not None and db_task_id is not None:
        try:
            from models import Task

            db_task = db.get(Task, db_task_id)
            if db_task is not None:
                db_task.workbook_name = workbook_name
                db.commit()
        except Exception:
            # Persistence failure must not discard a verified workbook action.
            try:
                db.rollback()
            except Exception:
                pass


def _adopt_recovered_workbook_identity(task: AgentTask, result: dict, db=None, db_task_id: int = None) -> None:
    """Rebind after a timeout restart even though the timed-out action failed.

    A restart creates a new Excel process by design.  Task 265 retained the
    dead PID after this recovery, so subsequent Name Box navigation and
    checkpoints correctly refused to touch the new workbook window.  The
    recovered workbook identity is safe evidence from the restart routine,
    not evidence that the original action succeeded.
    """
    if not isinstance(result, dict) or result.get("workbook_recovered") is not True:
        return
    workbook_name = result.get("workbook_name")
    excel_app_pid = result.get("excel_app_pid")
    if not isinstance(workbook_name, str) or not workbook_name.strip() or not isinstance(excel_app_pid, int):
        return

    task.workbook_name = workbook_name
    file_path = result.get("file_path")
    if isinstance(file_path, str) and file_path.strip():
        task.workbook_path = os.path.abspath(file_path)
    task.excel_app_pid = excel_app_pid
    try:
        from skills.excel_shared import bind_workbook_context

        bind_workbook_context(workbook_name, excel_app_pid)
    except Exception:
        pass

    if db is not None and db_task_id is not None:
        try:
            from models import Task

            db_task = db.get(Task, db_task_id)
            if db_task is not None:
                db_task.workbook_name = workbook_name
                db.commit()
        except Exception:
            try:
                db.rollback()
            except Exception:
                pass


def _action_recovery_key(tool_name: str, tool_input: dict) -> str | None:
    """Identify the workbook target that a later successful call can repair."""
    target_fields = {
        "insert_formula": ("sheet_name", "cell", "fill_to"),
        "write_table": ("sheet_name", "start_cell", "table_name"),
        "create_pivot_table": ("dest_sheet_name", "dest_cell"),
        "create_chart": ("sheet_name", "chart_name"),
    }.get(tool_name)
    if not target_fields:
        return None
    target = tuple(str(tool_input.get(field, "")) for field in target_fields)
    return json.dumps((tool_name, target), separators=(",", ":"))


def _mark_prior_action_recovered(task: AgentTask, tool_name: str, tool_input: dict) -> None:
    """Resolve failed attempts once the same workbook target is verified."""
    recovery_key = _action_recovery_key(tool_name, tool_input)
    if recovery_key is None:
        return
    for step in task.structured_steps:
        if (
            step.get("type") == "action"
            and step.get("status") in {"failed", "retried"}
            and _action_recovery_key(step.get("tool_name", ""), step.get("input", {})) == recovery_key
        ):
            step["status"] = "recovered"
            step["recovery_note"] = "A later verified action completed this same workbook target."


def _detect_excel_version_once(task: AgentTask):
    """
    Runs get_excel_version automatically at the very start of a task
    (not left to the AI to remember to call), so version-awareness is
    guaranteed rather than dependent on the model choosing to check.
    Cached on the task so a resumed conversation doesn't re-detect
    every turn.
    """
    if config.VISUAL_ONLY_MODE:
        if task.excel_version_info is not None:
            return task.excel_version_info
        try:
            from vision.ui_control import get_visual_excel_context

            task.excel_version_info = get_visual_excel_context()
        except Exception as exc:
            task.excel_version_info = {
                "verified": False,
                "label": "visual-only mode (identity unavailable)",
                "supports_dynamic_arrays": False,
                "error": str(exc),
            }
        return task.excel_version_info
    if task.excel_version_info is not None:
        return task.excel_version_info
    try:
        result, _, _ = dispatch_action(
            "get_excel_version",
            {},
            skill_timeout=config.INITIAL_EXCEL_CHECK_TIMEOUT_SECONDS,
            recover_excel_on_timeout=False,
        )
        task.excel_version_info = result
    except Exception as e:
        task.excel_version_info = {"status": "detection_failed", "error": str(e), "verified": False}
    return task.excel_version_info


def _inspect_workbook_state_once(task: AgentTask) -> dict:
    """Collect read-only workbook evidence before the planner chooses write tools."""
    if isinstance(task.workbook_state, dict):
        return task.workbook_state

    try:
        if config.VISUAL_ONLY_MODE:
            from vision import ui_control

            context = ui_control.get_visual_excel_context()
            popup = ui_control.inspect_popup()
            sheets = ui_control.get_existing_sheet_names()
            active = ui_control.get_active_sheet_name()
            task.workbook_state = {
                **context,
                "sheet_names": sheets,
                "active_sheet": active.get("sheet_name"),
                "popup_status": popup.get("status"),
                "verified": bool(context.get("verified") is True and popup.get("status") == "clean"),
            }
        else:
            state, _, _ = dispatch_action("inspect_workbook", {}, workbook_name=task.workbook_name)
            task.workbook_state = state if isinstance(state, dict) else {
                "verified": False,
                "error": "Workbook inspection did not return a result mapping.",
            }
    except Exception as exc:
        task.workbook_state = {
            "verified": False,
            "error": f"Workbook inspection was unavailable: {exc}",
        }

    if task.workbook_state.get("verified") is True:
        task.log_step("Workbook state inspected before tool selection.")
    else:
        task.log_step(
            "Workbook state inspection was unavailable; the AI must use read-only evidence "
            "before changing an unfamiliar workbook."
        )
    return task.workbook_state


def _keep_excel_visible(task: AgentTask) -> None:
    """Make API-driven work observable in the real Excel desktop app."""
    if config.VISUAL_ONLY_MODE or not config.HYBRID_VISIBLE_MODE:
        return
    try:
        from skills.excel_shared import get_active_workbook, keep_workbook_visible

        workbook = get_active_workbook()
        details = keep_workbook_visible(workbook)
        # Visual controls (screenshots, Name Box navigation, and shortcuts)
        # must operate on this exact COM-owned Excel process.  Without this
        # binding, ui_control may create a second blank Excel instance.
        try:
            from vision import ui_control

            ui_control.bind_existing_excel_workbook(workbook.app.pid, workbook.name)
        except Exception:
            # The skill layer is still functional if visual dependencies are
            # unavailable; the following action will report that limitation.
            pass
        if not getattr(task, "visible_session_announced", False):
            task.visible_session_announced = True
            task.log_step(
                f"👁️ Excel is visible: {details['workbook']}. "
                "Using reliable workbook automation with visible checkpoints."
            )
    except Exception as exc:
        # Visibility is a user-experience enhancement.  A transient window
        # activation problem must not make a correctly verified Excel change
        # look like it failed.
        task.log_step(f"👁️ Excel visibility check skipped: {exc}")


def _capture_visual_checkpoint(task: AgentTask, tool_name: str) -> None:
    """Capture the real Excel window after a meaningful verified change.

    Object-model verification remains the source of truth for formulas,
    sheets, and charts.  The checkpoint gives the user a visible, human-like
    audit trail without using fragile mouse automation for structured work.
    """
    if (
        config.VISUAL_ONLY_MODE
        or not config.HYBRID_VISIBLE_MODE
        or not config.ENABLE_VISUAL_CHECKPOINTS
        or tool_name in _OBSERVATION_TOOL_NAMES
        or getattr(task, "visual_checkpoint_unavailable", False)
    ):
        return

    try:
        from datetime import datetime, timezone
        from vision import ui_control

        checkpoint_dir = os.path.join(
            os.getenv("XELORA_DATA_DIR") or os.path.join(PROJECT_ROOT, "storage"),
            "visual-checkpoints",
        )
        os.makedirs(checkpoint_dir, exist_ok=True)
        sequence = len(task.visual_checkpoints) + 1
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        filename = f"checkpoint-{timestamp}-{sequence:03d}.png"
        file_path = os.path.join(checkpoint_dir, filename)
        capture = ui_control.screenshot_active_window(file_path)
        checkpoint = {
            "after_tool": tool_name,
            "filename": filename,
            "file_path": file_path,
            "capture": capture,
            "verified": True,
        }
        task.visual_checkpoints.append(checkpoint)
        task.structured_steps.append({"type": "visual_checkpoint", **checkpoint})
        task.log_step(f"📸 Visible Excel checkpoint captured after {tool_name}.")
    except Exception as exc:
        # Do not spam the log after a missing desktop dependency or a locked
        # display.  The normal skill result is still valid on its own.
        task.visual_checkpoint_unavailable = True
        task.log_step(f"📸 Visual checkpoint unavailable: {exc}")


def _visible_range_reference(tool_name: str, tool_input: dict) -> str | None:
    """Return the range worth showing in the Name Box before a skill edits it."""
    range_keys = (
        "reveal_reference", "cell", "start_cell", "cell_range", "data_range",
        "source_range", "reference",
    )
    address = next((tool_input.get(key) for key in range_keys if tool_input.get(key)), None)
    if not isinstance(address, str):
        return None
    if "!" in address:
        sheet_name, cell_reference = address.rsplit("!", 1)
        stripped_sheet = sheet_name.strip()
        # Excel accepts quoted sheet names universally, but bare multi-word
        # names make Ctrl+G reject the reference. Normalise this UI-only
        # representation instead of letting a missing quote silently skip
        # the visible navigation.
        if not (
            len(stripped_sheet) >= 2
            and stripped_sheet.startswith("'")
            and stripped_sheet.endswith("'")
        ) and not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", stripped_sheet):
            stripped_sheet = "'" + stripped_sheet.replace("'", "''") + "'"
        return f"{stripped_sheet}!{cell_reference.strip()}"

    # Workbook-wide actions such as creating a worksheet do not have a target
    # range.  Selecting a made-up cell would look human but provide no value.
    sheet_name = tool_input.get("sheet_name")
    if not isinstance(sheet_name, str) or not sheet_name:
        return address
    escaped_sheet_name = sheet_name.replace("'", "''")
    return f"'{escaped_sheet_name}'!{address}"


def _show_target_in_excel(task: AgentTask, tool_name: str, tool_input: dict) -> None:
    """Use Excel's visible Name Box before a structured range operation."""
    if (
        config.VISUAL_ONLY_MODE
        or not config.HYBRID_VISIBLE_MODE
        or not config.ENABLE_VISIBLE_RANGE_NAVIGATION
        or tool_name in _OBSERVATION_TOOL_NAMES
    ):
        return
    reference = _visible_range_reference(tool_name, tool_input)
    if reference is None:
        return
    try:
        from vision import ui_control

        ui_control.go_to_range(reference)
        task.log_step(f"⌖ Showing {reference} in Excel before {tool_name}.")
    except Exception as exc:
        # The actual skill still has authoritative range addressing, so a
        # visual navigation failure must not turn into a duplicate edit or
        # block the verified operation.
        task.log_step(f"⌖ Name Box navigation skipped for {tool_name}: {exc}")


def _show_verified_result_in_excel(
    task: AgentTask,
    tool_name: str,
    tool_input: dict,
    result: dict,
) -> None:
    """Reveal an outcome that did not have an existing range before it ran.

    Most structured skills are already shown through the Name Box before they
    edit their target. A newly created sheet does not exist yet, and a bounded
    codegen batch should show its changed range after it has completed.
    """
    if (
        config.VISUAL_ONLY_MODE
        or not config.HYBRID_VISIBLE_MODE
        or not config.ENABLE_VISIBLE_RANGE_NAVIGATION
    ):
        return

    reference = None
    if tool_name == "create_sheet":
        sheet_name = result.get("sheet_name")
        if isinstance(sheet_name, str) and sheet_name.strip():
            escaped = sheet_name.strip().replace("'", "''")
            reference = f"'{escaped}'!A1"
    elif tool_name == "run_excel_code":
        reference = _visible_range_reference(tool_name, tool_input)

    if reference is None:
        return
    try:
        from vision import ui_control

        ui_control.go_to_range(reference)
        task.log_step(f"Showing verified result {reference} in Excel after {tool_name}.")
    except Exception as exc:
        task.log_step(f"Result navigation skipped for {tool_name}: {exc}")


def _live_sheet_names() -> list[str]:
    """Read actual sheet names instead of letting final review invent them."""
    try:
        from skills.excel_shared import get_active_workbook

        return [sheet.name for sheet in get_active_workbook().sheets]
    except Exception:
        return []


def _required_visual_sheet_names(instruction: str) -> list[str]:
    """Extract an explicitly ordered worksheet list from a user request.

    This intentionally recognises only the unambiguous ``worksheets in this
    order`` form.  It is a completion safeguard, not a guesser: ordinary
    requests keep their existing visual workflow, while a structured workbook
    request cannot be signed off against a partial, model-invented list.
    """
    if not isinstance(instruction, str):
        return []
    ordered_block = re.search(
        r"(?:^|\n)\s*create\s+(?:these\s+)?worksheets?\s+in\s+(?:this\s+)?order\s*:\s*"
        r"(.*?)(?=\n\s*before\s+finishing\b|\Z)",
        instruction,
        flags=re.IGNORECASE | re.DOTALL,
    )
    if not ordered_block:
        return []

    names = []
    for match in re.finditer(r"(?m)^\s*\d+\s*[.)]\s*([^\r\n]+?)\s*$", ordered_block.group(1)):
        name = " ".join(match.group(1).split())
        if name and name not in names:
            names.append(name)
    return names


def _normalised_sheet_names(sheet_names) -> list[str]:
    if not isinstance(sheet_names, list):
        return []
    return [" ".join(str(name).split()).casefold() for name in sheet_names if str(name).strip()]


def _visual_completion_check_matches_required_sheets(task: AgentTask, step: dict) -> bool:
    """Return true only for a successful completion check of the full promised list."""
    expected = list(getattr(task, "required_visual_sheet_names", []) or [])
    if not expected:
        return True
    if step.get("tool_name") != "verify_task_completion":
        return False
    if step.get("status") != "success":
        return False
    result = step.get("result")
    if not isinstance(result, dict) or result.get("verified") is not True:
        return False
    return _normalised_sheet_names(step.get("input", {}).get("expected_sheets")) == _normalised_sheet_names(expected)


def _has_post_change_visual_completion_check(task: AgentTask, after_index: int = -1) -> bool:
    return any(
        index > after_index
        and step.get("type") == "action"
        and _visual_completion_check_matches_required_sheets(task, step)
        for index, step in enumerate(task.structured_steps)
    )


def _next_required_visual_sheet(task: AgentTask) -> str | None:
    """Return the next worksheet that must be created and verified in order."""
    required = list(getattr(task, "required_visual_sheet_names", []) or [])
    if not required:
        return None
    completed = set()
    for step in task.structured_steps:
        if step.get("type") != "action" or step.get("tool_name") != "create_sheet":
            continue
        if step.get("status") != "success":
            continue
        result = step.get("result")
        if not isinstance(result, dict) or result.get("verified") is not True:
            continue
        name = result.get("sheet_name") or step.get("input", {}).get("sheet_name")
        if isinstance(name, str) and name.strip():
            completed.add(" ".join(name.split()).casefold())
    for sheet_name in required:
        if " ".join(sheet_name.split()).casefold() not in completed:
            return sheet_name
    return None


def _requested_workbook_file_name(instruction: str) -> str | None:
    """Get an explicit local .xlsx filename without accepting a filesystem path."""
    if not isinstance(instruction, str):
        return None
    match = re.search(
        r"\bsave(?:\s+(?:the|this|your|finished))?(?:\s+workbook)?\s+as\s*:?\s*"
        r"(?:\r?\n\s*)?([^\s\\/:*?\"<>|]+\.xlsx)\b",
        instruction,
        flags=re.IGNORECASE,
    )
    return match.group(1) if match else None


def _derive_workbook_delivery_contract(instruction: str) -> dict:
    """Extract only explicit, objectively inspectable workbook promises.

    This is not a task template and it does not prescribe execution. The
    model still chooses a skill/API, documented shortcut, narrow visual
    action, or justified atomic codegen fallback from the live catalogue.
    The contract only defines what evidence is needed before it can say done.
    """
    if not isinstance(instruction, str):
        return {
            "required_sheet_names": [], "required_table_names": [],
            "requires_formula_evidence": False, "required_chart_count": 0,
            "requires_populated_sheets": False,
        }

    required_sheets = _required_visual_sheet_names(instruction)
    table_names = []
    table_patterns = (
        r"\b(?:Excel\s+)?Table\s+(?:named|called)\s+([A-Za-z_][A-Za-z0-9_]*)\b",
        r"\b(?:Excel\s+)?Table\b(?:(?!\n\s*\n)[\s\S]){0,180}?\b(?:name\s+it|named|called)\s+([A-Za-z_][A-Za-z0-9_]*)\b",
    )
    for pattern in table_patterns:
        for match in re.finditer(pattern, instruction, flags=re.IGNORECASE):
            name = match.group(1)
            if name.casefold() not in {existing.casefold() for existing in table_names}:
                table_names.append(name)

    chart_count = 0
    chart_blocks = re.finditer(
        r"(?im)^\s*(?:[-*]\s*)?(?:add|create|include)\s+(?:these\s+)?(?:[A-Za-z-]+\s+)?charts?\s*:\s*\n"
        r"((?:\s*[-*]\s+[^\r\n]+(?:\r?\n|$))+)",
        instruction,
    )
    for block in chart_blocks:
        chart_count += len(re.findall(r"(?m)^\s*[-*]\s+[^\r\n]+", block.group(1)))

    lowered = instruction.casefold()
    # A dashboard that explicitly asks for charts/graphs must not be marked
    # complete with only KPI cells and summary tables.  Detailed lists above
    # preserve their requested count; this is the minimum for natural wording
    # such as "create a dashboard with graphs".
    if chart_count == 0 and re.search(r"\b(?:charts?|graphs?|visuali[sz]ations?)\b", lowered):
        chart_count = 1
    requires_formula_evidence = bool(re.search(r"\bformulas?\b", lowered))
    structured_content_requested = bool(re.search(
        r"\b(formulas?|charts?|dashboard|transactions?|records?|kpis?|summary|analysis|report|"
        r"populate(?:d)?|realistic|tables?)\b|\bdata\s+(?:from|with|for)\b",
        lowered,
    ))
    return {
        "required_sheet_names": required_sheets,
        "required_table_names": table_names,
        "requires_formula_evidence": requires_formula_evidence,
        "required_chart_count": chart_count,
        "requires_populated_sheets": structured_content_requested,
    }


def _record_created_sheets_in_delivery_contract(task: AgentTask, result: dict, tool_input: dict) -> None:
    """Retain model-created sheet names as a minimum completion boundary.

    Some users phrase a large task as "build a dashboard with Product Master
    and Sales Data" rather than using the exact "worksheets in this order"
    heading. When the model itself creates a batch of tabs for such a request,
    those tabs must at least be populated before it can claim success. This
    does not impose a sheet list on simple "create empty tabs" requests.
    """
    contract = getattr(task, "delivery_contract", None)
    if not isinstance(contract, dict) or contract.get("required_sheet_names"):
        return
    if not contract.get("requires_populated_sheets"):
        return
    candidate_names = result.get("sheet_names") if isinstance(result, dict) else None
    if not isinstance(candidate_names, list):
        candidate_names = tool_input.get("sheet_names") if isinstance(tool_input, dict) else None
    names = []
    for name in candidate_names or []:
        cleaned = " ".join(str(name).split())
        if cleaned and cleaned.casefold() not in {known.casefold() for known in names}:
            names.append(cleaned)
    if names:
        contract["required_sheet_names"] = names


def _evaluate_workbook_delivery_contract(task: AgentTask, inspection: dict) -> dict:
    """Compare the live inspection to the explicit delivery contract."""
    contract = dict(getattr(task, "delivery_contract", {}) or {})
    reports = inspection.get("sheet_reports", []) if isinstance(inspection, dict) else []
    if not isinstance(reports, list):
        reports = []
    valid_reports = [report for report in reports if isinstance(report, dict)]
    names = [str(report.get("sheet", "")).strip() for report in valid_reports]
    name_lookup = {name.casefold(): report for name, report in zip(names, valid_reports) if name}
    missing = []

    def report_is_empty(report: dict) -> bool:
        observed_count = report.get("nonempty_cell_count")
        if isinstance(observed_count, int):
            return observed_count == 0
        # Compatibility fallback for inspections produced before the explicit
        # non-empty-cell count was added.
        return str(report.get("used_range") or "").upper() == "$A$1"

    required_sheets = list(contract.get("required_sheet_names") or [])
    required_sheet_keys = {name.casefold() for name in required_sheets}
    missing_sheets = [name for name in required_sheets if name.casefold() not in name_lookup]
    if missing_sheets:
        missing.append("missing worksheet(s): " + ", ".join(missing_sheets))

    # Only a blank workbook owned by this task may be held to an exact order;
    # a user's pre-existing workbook is never rearranged for a completion test.
    if getattr(task, "owns_new_workbook", False) and required_sheets and not missing_sheets:
        actual_required_order = [name for name in names if name.casefold() in required_sheet_keys]
        if _normalised_sheet_names(actual_required_order) != _normalised_sheet_names(required_sheets):
            missing.append(
                "worksheet order differs from the requested order: expected "
                + ", ".join(required_sheets)
            )
        unexpected_blank_sheets = [
            str(report.get("sheet")) for report in valid_reports
            if str(report.get("sheet", "")).casefold() not in required_sheet_keys
            and report_is_empty(report)
        ]
        if unexpected_blank_sheets:
            missing.append("unexpected blank worksheet(s): " + ", ".join(unexpected_blank_sheets))

    if contract.get("requires_populated_sheets"):
        empty_required_sheets = [
            name for name in required_sheets
            if name.casefold() in name_lookup
            and report_is_empty(name_lookup[name.casefold()])
        ]
        if empty_required_sheets:
            missing.append("unpopulated worksheet(s): " + ", ".join(empty_required_sheets))

    all_tables = {
        str(table).casefold()
        for report in valid_reports
        for table in (report.get("existing_tables") or [])
    }
    missing_tables = [name for name in contract.get("required_table_names", []) if name.casefold() not in all_tables]
    if missing_tables:
        missing.append("missing Excel Table(s): " + ", ".join(missing_tables))

    formula_count = sum(len(report.get("formulas_found") or {}) for report in valid_reports)
    if contract.get("requires_formula_evidence") and formula_count == 0:
        missing.append("no verified worksheet formulas were found")

    chart_count = sum(len(report.get("existing_charts") or []) for report in valid_reports)
    required_chart_count = int(contract.get("required_chart_count") or 0)
    if required_chart_count and chart_count < required_chart_count:
        missing.append(
            f"only {chart_count} verified chart(s) found; at least {required_chart_count} were explicitly requested"
        )

    return {
        "verified": not missing,
        "status": "delivery_contract_verified" if not missing else "delivery_contract_incomplete",
        "missing": missing,
        "contract": contract,
        "observed_sheet_names": names,
        "observed_formula_count": formula_count,
        "observed_chart_count": chart_count,
    }


def _delivery_contract_repair_request(result: dict) -> str:
    missing = result.get("missing") if isinstance(result, dict) else []
    detail = "; ".join(str(item) for item in missing) or "the final workbook evidence is incomplete"
    return (
        "The controller blocked completion because the live workbook does not yet meet explicit user "
        "requirements: " + detail + ". Do not describe this as complete. Inspect the relevant worksheet and choose "
        "the fastest safe capability from the catalogue for each missing item (skill/API for precise Excel work, a "
        "documented shortcut for a standard command, UIA/OmniParser only for an unknown visible control, and codegen "
        "only for one justified atomic fallback). Verify each result, then run inspect_workbook with no sheet_name again."
    )


def _audit_workbook_formula_errors() -> dict:
    """Read every worksheet for displayed Excel errors before completion."""
    try:
        audit = run_skill("inspect_workbook")
    except Exception as exc:
        return {
            "verified": False,
            "status": "formula_audit_failed",
            "error": str(exc),
            "formula_errors": [],
        }
    if not isinstance(audit, dict):
        return {
            "verified": False,
            "status": "formula_audit_invalid_result",
            "error": "inspect_workbook returned an invalid audit result.",
            "formula_errors": [],
        }
    audit.setdefault("formula_errors", [])
    return audit


def _latest_workbook_wide_inspection(action_steps: list[dict], after_index: int = -1) -> dict | None:
    """Return the newest successful full-workbook inspection after a change."""
    for index in range(len(action_steps) - 1, after_index, -1):
        step = action_steps[index]
        result = step.get("result") if isinstance(step, dict) else None
        if (
            isinstance(step, dict)
            and step.get("tool_name") == "inspect_workbook"
            and step.get("status") == "success"
            and isinstance(result, dict)
            and result.get("verified") is True
            and isinstance(result.get("sheet_reports"), list)
        ):
            return dict(result)
    return None


def _formula_error_summary(errors: list[dict], limit: int = 12) -> str:
    """Format error coordinates for an actionable repair request."""
    summary = []
    for error in errors[:limit]:
        if not isinstance(error, dict):
            continue
        location = f"{error.get('sheet', 'unknown sheet')}!{error.get('address', '?')}"
        value = error.get("error", "Excel error")
        formula = error.get("formula")
        detail = f"{location} = {value}"
        if isinstance(formula, str) and formula:
            detail += f" ({formula})"
        summary.append(detail)
    return "; ".join(summary) or "The workbook audit reported formula errors without usable coordinates."


_NOT_EXECUTED_STATUSES = {
    "rejected_by_sandbox", "invalid_arguments", "disabled", "tool_not_authorized",
    "authenticated_file_access_required", "repeated_failure_blocked",
}

# Read-only tools with no Excel or desktop state: several in one model turn
# run at the same time instead of one after another.
PARALLEL_SAFE_TOOLS = frozenset({
    "web_search", "web_fetch", "list_workspace_files", "read_workspace_file",
    "search_workspace_files", "get_workspace_file_metadata",
    "find_local_files", "list_local_folder", "read_local_file",
})
# The same call (tool + identical arguments) failing this many times is a
# loop, not bad luck: it is refused and the model must change its approach.
MAX_IDENTICAL_FAILURES = 2
# Text vision/ui_control.py puts in the error when Windows will not hand Excel
# the foreground because the person is using another window. That is the user
# working alongside Xelora, not a failed approach: it is never counted toward
# the repeated-failure block or the no-progress stop, so the same step is
# simply tried again.
USER_BUSY_MARKER = "using another window right now"


def _is_user_busy_failure(result) -> bool:
    return isinstance(result, dict) and USER_BUSY_MARKER in str(result.get("error") or "")


def _polish_workbook_layout(task) -> list[str]:
    """Tidy ########, clipped labels and overlapping charts before finishing.

    A controller step, so a clean sheet never depends on the model
    remembering to ask. In a user's existing workbook only the sheets this
    task worked on are touched. Returns what could not be repaired.
    """
    if config.VISUAL_ONLY_MODE or not has_skill("polish_layout"):
        return []
    tool_input = {}
    if not task.owns_new_workbook:
        sheets = sorted({
            str(step["input"]["sheet_name"])
            for step in task.structured_steps
            if step.get("type") == "action" and step.get("status") == "success"
            and step.get("tool_name") not in _OBSERVATION_TOOL_NAMES
            and isinstance(step.get("input"), dict) and step["input"].get("sheet_name")
        })
        if not sheets:
            return []
        tool_input = {"sheet_names": sheets}
    try:
        result, _layer, _code = dispatch_action(
            "polish_layout", tool_input,
            workbook_name=task.workbook_name,
            excel_app_pid=task.excel_app_pid,
            recover_excel_on_timeout=False,
        )
    except Exception as exc:
        result = {"verified": False, "error": str(exc)}
    task.structured_steps.append({
        "type": "layout_polish", "result": result,
        "status": "success" if result.get("verified") is True else "failed",
    })
    if result.get("verified") is True:
        task.log_step("Tidied column widths and chart positions.")
        return []
    return list(result.get("problems") or ["the layout check didn't complete"])


def _prefetch_parallel_calls(task, calls) -> dict:
    """Run independent read-only calls concurrently; results keyed by id(call)."""
    batch = [call for call in calls if _tool_call_name(call) in PARALLEL_SAFE_TOOLS]
    if len(batch) < 2:
        return {}
    import contextvars

    def run(call):
        return dispatch_action(
            _tool_call_name(call), providers.tool_input(call),
            workbook_name=task.workbook_name, excel_app_pid=task.excel_app_pid,
            user_id=task.user_id,
            file_access_authorized=bool(getattr(task, "has_authenticated_user", False)),
            cua_observed_targets=task.cua_observed_targets,
        )

    results = {}
    with _heartbeat(task, f"Running {len(batch)} lookups at once"):
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(6, len(batch))) as pool:
            futures = {id(call): pool.submit(contextvars.copy_context().run, run, call) for call in batch}
            for key, future in futures.items():
                try:
                    results[key] = future.result()
                except Exception as exc:
                    results[key] = ({"verified": False, "status": "error", "error": str(exc)}, "error", None)
    return results


def _is_unresolved_workbook_action(step: dict) -> bool:
    """Whether an action left a workbook change unresolved.

    A failed observation (for example, version detection) never changes a
    workbook and should not invalidate verified work.  Likewise, code rejected
    by the AST gate has not executed at all.  Both still appear in the task
    log, but only a change that may be missing or unverified belongs in the
    completion warning.
    """
    if step.get("type") != "action" or step.get("tool_name") in _OBSERVATION_TOOL_NAMES:
        return False
    if step.get("status") == "recovered":
        return False

    result = step.get("result")
    # Refused before execution: nothing touched the workbook.
    if isinstance(result, dict) and result.get("status") in _NOT_EXECUTED_STATUSES:
        return False

    return (
        step.get("status") in {"failed", "retried", "blocked"}
        or (isinstance(result, dict) and result.get("verified") is False)
    )


_WORKBOOK_CAPABILITIES = {
    "excel_skills", "python_codegen", "excel_shortcuts", "cua_accessibility", "ui_automation", "omniparser",
}
_GENERAL_EVIDENCE_TOOLS = {
    "web_search", "web_fetch", "list_workspace_files", "read_workspace_file", "search_workspace_files",
    "get_workspace_file_metadata", "create_workspace_file", "update_workspace_file", "run_terminal",
    "find_local_files", "list_local_folder", "read_local_file", "save_local_file", "create_local_folder",
    "copy_local_file", "move_local_file", "recycle_local_file", "open_local_file",
}


def _non_workbook_task_evidence(task: AgentTask) -> bool:
    """Whether a task that never needed Excel produced verified tool evidence.

    Research, file, terminal, and MCP-only requests are judged by their own
    verified results instead of by a workbook change they never asked for.
    """
    if _task_needs_workbook(task):
        return False
    for step in task.structured_steps:
        name = str(step.get("tool_name") or "")
        result = step.get("result")
        if step.get("type") != "action" or step.get("status") != "success" or not isinstance(result, dict):
            continue
        if (name in _GENERAL_EVIDENCE_TOOLS or name.startswith("mcp__")) and result.get("verified") is True \
                and result.get("succeeded", True) is not False:
            return True
    return False


_DATA_READING_TOOLS = {"read_range", "filter_data", "search_knowledge_base"}


def _answered_from_workbook_data(task: AgentTask) -> bool:
    """Whether a run that changed nothing answered from data it actually read.

    Every Excel task now starts in execution mode, including questions about
    the user's own data ("what is the total in column C?"). Such an answer is
    a result, not a failed edit, provided it rests on verified reads of the
    data itself (not only a structure inspection, which is how a text-only
    plan looks) and nothing is left unresolved.
    """
    steps = [step for step in task.structured_steps if step.get("type") == "action"]
    if _unresolved_actions(task):
        return False
    return any(
        step.get("tool_name") in _DATA_READING_TOOLS and step.get("status") == "success"
        and isinstance(step.get("result"), dict) and step["result"].get("verified") is True
        for step in steps
    )


def _build_final_response_reality_check(task: AgentTask, ai_final_text: str) -> str:
    """
    The single most important fix from today's testing: the AI's own
    closing summary has repeatedly claimed full success (sometimes
    describing detailed work on entire sheets it never touched at all)
    while the real structured_steps showed genuine, unresolved
    failures. Trusting that text as-is means the user has no reliable
    way to know whether their workbook is actually complete.

    This rebuilds the user-facing final message by checking REALITY
    (structured_steps) against the AI's claim, and if they disagree,
    prepends a clear, code-generated correction that cannot be
    silently overridden by confident-sounding prose.
    """
    action_steps = [
        step for step in task.structured_steps if step.get("type") == "action"
    ]
    failed_or_unresolved = _unresolved_actions(task)
    meaningful_verified_actions = [
        step for step in action_steps
        if step.get("tool_name") not in _OBSERVATION_TOOL_NAMES
        and step.get("status") == "success"
        and isinstance(step.get("result"), dict)
        and step["result"].get("verified") is True
    ]
    summary = _strip_incomplete_marker(ai_final_text)

    # A completion paragraph is not evidence that Excel changed.  This also
    # keeps a text-only response from being shown above a red failure
    # status, which previously made the user see two contradictory results.
    if (task.started_in_execution_mode and not meaningful_verified_actions
            and not _non_workbook_task_evidence(task) and not _answered_from_workbook_data(task)):
        if action_steps:
            detail = ("I wasn't able to complete the changes in Excel this time, so your workbook "
                      "has not been changed.")
        else:
            detail = "I couldn't get started in Excel on this one, so nothing has been changed yet."
        reason = _strip_incomplete_marker(ai_final_text) if _is_incomplete(ai_final_text) else ""
        return (
            "INCOMPLETE: " + detail
            + (f"\n\n{reason}" if reason else "")
            + "\n\nSend the request again and I'll pick it up, or tell me what to change in the approach."
        )

    contract = getattr(task, "last_delivery_contract", None)
    if isinstance(contract, dict) and contract.get("verified") is False:
        missing = [str(item) for item in contract.get("missing", []) if str(item).strip()]
        return _with_attention_list(
            summary, missing or ["the final check of the workbook could not be completed"],
        )

    if not failed_or_unresolved:
        return ai_final_text

    items = []
    for step in failed_or_unresolved:
        item = _describe_action_for_user(step)
        if item not in items:
            items.append(item)
    # Model prose is not evidence: whatever it says, the items the live
    # workbook did not confirm are named plainly right under it.
    return _with_attention_list(summary, items)


def _is_incomplete(text: str | None) -> bool:
    return str(text or "").lstrip().upper().startswith("INCOMPLETE:")


def _strip_incomplete_marker(text: str | None) -> str:
    text = str(text or "").strip()
    if _is_incomplete(text):
        text = text.lstrip()[len("INCOMPLETE:"):].strip()
    return text


def _with_attention_list(summary: str, items: list[str]) -> str:
    """The model's summary, then exactly what still needs attention.

    Keeps the "INCOMPLETE:" marker for the status policy; the app shows the
    rest as a normal message with a "needs a quick check" status.
    """
    marker = "\n\n**Still needs attention**\n"
    summary = _strip_incomplete_marker(summary)
    if marker in summary:
        # Already listed once (an earlier check); add to the same list.
        summary, _, rest = summary.partition(marker)
        earlier = [line[2:] for line in rest.split("\n\n")[0].splitlines() if line.startswith("- ")]
        items = earlier + [item for item in items if item not in earlier]
    bullets = "\n".join(f"- {item[0].upper() + item[1:] if item else item}" for item in items)
    lead = summary or "Here's where this stands."
    return (
        "INCOMPLETE: " + lead
        + marker + bullets
        + "\n\nPlease check these before relying on them, or reply *continue* and I'll finish them."
    )


def _action_target(step: dict) -> tuple:
    tool_input = step.get("input") if isinstance(step.get("input"), dict) else {}
    keys = ("sheet_name", "sheet", "target_sheet", "range", "cell", "cell_range", "reference",
            "title", "chart_title", "name", "new_name", "file_name", "path")
    return tuple((key, str(tool_input[key])) for key in keys if tool_input.get(key) not in (None, ""))


def _unresolved_actions(task) -> list[dict]:
    """Unresolved workbook actions, minus those a later attempt fixed.

    A failed step that was retried and then succeeded (same tool, same
    target) is recovered work, not an open problem. Counting it made a
    finished workbook report "INCOMPLETE".
    """
    steps = [step for step in task.structured_steps if step.get("type") == "action"]
    unresolved = []
    for index, step in enumerate(steps):
        if not _is_unresolved_workbook_action(step):
            continue
        target = _action_target(step)
        fixed_later = any(
            later.get("tool_name") == step.get("tool_name")
            and later.get("status") == "success"
            and isinstance(later.get("result"), dict)
            and later["result"].get("verified") is True
            and (not target or _action_target(later) == target)
            for later in steps[index + 1:]
        )
        if not fixed_later:
            unresolved.append(step)
    return unresolved


def _describe_action_for_user(step: dict) -> str:
    name = _user_facing_action_name(step.get("tool_name", "unknown"))
    tool_input = step.get("input") if isinstance(step.get("input"), dict) else {}
    title = tool_input.get("title") or tool_input.get("chart_title") or tool_input.get("new_name")
    sheet = tool_input.get("sheet_name") or tool_input.get("sheet") or tool_input.get("target_sheet")
    where = tool_input.get("range") or tool_input.get("cell") or tool_input.get("cell_range")
    detail = ""
    if title:
        detail += f" \u201c{title}\u201d"
    if sheet:
        detail += f" on the {sheet} sheet"
    if where and not title:
        detail += f" ({where})"
    return name + detail


def _user_facing_action_name(tool_name: str) -> str:
    known = {
        "activate_ribbon_tab": "opening an Excel tab",
        "go_to_range": "selecting a cell or range",
        "hotkey": "using an Excel keyboard shortcut",
        "press_key": "using an Excel key command",
        "type_text": "entering information",
        "parse_screen": "checking the relevant Excel area",
        "click": "selecting an Excel control",
        "double_click": "opening an Excel control",
        "scroll": "navigating Excel",
        "create_clustered_column_chart": "creating a clustered column chart",
        "run_excel_code": "a custom workbook step",
    }
    if tool_name in known:
        return known[tool_name]
    from agent.reveal import NATIVE_FEATURE_NAMES
    label = NATIVE_FEATURE_NAMES.get(tool_name)
    if label and ">" not in label and not label.startswith("("):
        return label[0].lower() + label[1:]
    return tool_name.replace("_", " ").strip() or "a workbook step"


class _ObservationToolNames(frozenset):
    """Tools that cannot change the workbook.

    Their failures must not put the task into Excel recovery, their successes
    are not workbook evidence, and repeating them is never a duplicate edit.
    Allowlisted read-only external MCP tools are recognised by name at lookup
    time because their names come from administrator configuration.
    """

    def __contains__(self, name) -> bool:
        if frozenset.__contains__(self, name):
            return True
        if isinstance(name, str) and name.startswith("mcp__"):
            try:
                from tools.mcp_external import find_tool
                remote = find_tool(name)
            except Exception:
                return False
            return bool(remote and remote.get("risk") == "read")
        return False

    def __or__(self, other):
        return _ObservationToolNames(frozenset.__or__(self, other))


_OBSERVATION_TOOL_NAMES = _ObservationToolNames({
    "select_workbook", "ask_user", "remember",
    "get_excel_version", "inspect_workbook", "read_range", "screenshot_active_window",
    "take_screenshot", "parse_screen", "inspect_popup", "search_cached_elements",
    "get_active_sheet_name", "verify_current_sheet", "get_sheet_info", "get_cell_value",
    "verify_task_completion", "get_execution_capabilities",
    "cua__list_apps", "cua__list_windows", "cua__get_desktop_state",
    "cua__get_screen_size", "cua__get_cursor_position", "cua__get_window_state",
    "cua__verify_state", "cua__clipboard_read",
    # General research/inspection tools never touch the workbook.
    "web_search", "web_fetch", "list_workspace_files", "read_workspace_file",
    "search_workspace_files", "get_workspace_file_metadata", "run_terminal",
})


_FORMULA_REPAIR_FAILURE_STATUSES = {
    "formula_error",
    "formula_blank_result",
    "formula_not_preserved",
    "fill_down_not_preserved",
}


def _pending_formula_repair_blocks_action(task: AgentTask, tool_name: str, tool_input: dict) -> bool:
    """Whether a failed calculation must be repaired before this write.

    Formula errors are different from a cosmetic failure: a summary or chart
    built on top of one is necessarily untrustworthy. We permit read-only
    inspection and repairs on the affected sheet only; all other writes wait
    for a verified repaired formula and a read-back audit.
    """
    pending = getattr(task, "pending_formula_repair", None)
    if not isinstance(pending, dict) or tool_name in _OBSERVATION_TOOL_NAMES:
        return False
    expected_sheet = str(pending.get("sheet_name") or "").strip().casefold()
    supplied_sheet = str(tool_input.get("sheet_name") or "").strip().casefold()
    return not expected_sheet or supplied_sheet != expected_sheet


def _formula_repair_audit_passed(task: AgentTask, tool_name: str, tool_input: dict, result: dict) -> bool:
    """Clear a formula repair hold only after an explicit, clean read-back."""
    pending = getattr(task, "pending_formula_repair", None)
    if not isinstance(pending, dict) or tool_name != "inspect_workbook":
        return False
    if result.get("verified") is not True or not pending.get("formula_rewritten"):
        return False
    expected_sheet = str(pending.get("sheet_name") or "").strip().casefold()
    supplied_sheet = str(tool_input.get("sheet_name") or "").strip().casefold()
    # A workbook-wide audit has no supplied sheet and is stronger evidence.
    if supplied_sheet and supplied_sheet != expected_sheet:
        return False
    return not result.get("formula_errors") and int(result.get("formula_error_count") or 0) == 0

_VISUAL_SAVE_TOOL_NAMES = {"save_workbook"}


def _is_visual_save_attempt(tool_name: str, tool_input: dict) -> bool:
    """Recognise every visual route that could save before verification."""
    if tool_name in _VISUAL_SAVE_TOOL_NAMES:
        return True
    if tool_name == "execute_excel_shortcut":
        return str(tool_input.get("shortcut_name", "")).strip().lower() in {"save", "save_as"}
    if tool_name == "hotkey":
        keys = tuple(str(key).lower().strip() for key in tool_input.get("keys", []))
        return keys in {("ctrl", "s"), ("control", "s")}
    return False


def _visual_save_is_ready(task: AgentTask) -> bool:
    """Allow the final visual save only after a post-change completion check."""
    latest_change = -1
    for index, step in enumerate(task.structured_steps):
        if step.get("type") != "action":
            continue
        if step.get("tool_name") in _OBSERVATION_TOOL_NAMES | _VISUAL_SAVE_TOOL_NAMES:
            continue
        result = step.get("result")
        if step.get("status") == "success" and isinstance(result, dict) and result.get("verified") is True:
            latest_change = index

    # A user may simply ask Xelora to save an existing workbook.  The ordering
    # guard is for tasks that have already made a verified change.
    if latest_change < 0:
        return True
    if getattr(task, "required_visual_sheet_names", None):
        return _has_post_change_visual_completion_check(task, latest_change)
    return any(
        index > latest_change
        and step.get("type") == "action"
        and step.get("tool_name") == "verify_task_completion"
        and step.get("status") == "success"
        and isinstance(step.get("result"), dict)
        and step["result"].get("verified") is True
        for index, step in enumerate(task.structured_steps)
    )

# Code generation is deliberately not a substitute for skills whose safety
# contract cannot be reproduced in the code runner. In particular, formula
# writes must stay in insert_formula, where capability checks and formula
# verification are enforced. Read-only tools also have no workbook change to
# recover, while VBA and workbook-opening failures normally require user
# configuration or a valid path rather than alternate Python syntax.
_CODEGEN_FALLBACK_EXCLUDED_SKILLS = _OBSERVATION_TOOL_NAMES | {
    "insert_formula",
    "check_vba_access",
    "create_vba_macro",
    "delete_vba_macro",
    "list_vba_macros",
    "run_macro",
    "open_workbook",
    "save_as_macro_enabled",
    "add_macro_button",
    "create_power_query",
    "refresh_power_query",
    "list_power_queries",
}

_CODEGEN_FALLBACK_PREFLIGHT_STATUSES = {
    "at_column_reference_blocked",
    "destination_folder_not_found",
    "field_not_found",
    "file_not_found",
    "formula_too_complex",
    "formula_values_require_insert_formula",
    "function_not_available_this_excel_version",
    "invalid_fill_target",
    "invalid_headers",
    "invalid_path",
    "invalid_row_shape",
    "invalid_structured_reference",
    "table_name_used_as_sheet_reference",
    "no_data_found",
    "not_found",
    "refused",
    "spill_area_blocked",
    "trust_not_enabled",
    "vba_blocked",
    "vba_syntax_problem",
    "invalid_module_name",
    "module_exists",
    "macro_not_found",
    "needs_confirmation",
    "m_code_problem",
    "invalid_query_name",
    "destination_not_empty",
    "power_query_unavailable",
    "whole_column_reference_blocked",
}


def _write_table_input_contains_formula_values(tool_input: dict) -> bool:
    """Prevent formulas from being bulk-written before their Table exists.

    A formula that refers to a Table's calculated column cannot be valid until
    the native Table has been created. Sending hundreds of those formulas in
    the initial value matrix is also a common source of Excel's opaque
    0x800A03EC COM error. Formula writes therefore stay on insert_formula's
    verified path after write_table has created the Table.
    """
    rows = tool_input.get("rows") if isinstance(tool_input, dict) else None
    if not isinstance(rows, list):
        return False
    return any(
        isinstance(value, str) and value.lstrip().startswith("=")
        for row in rows if isinstance(row, list)
        for value in row
    )


RESEARCH_AFTER_FAILURES = 2
_NO_RESEARCH_TOOLS = {"web_search", "web_fetch"}


def _add_research_hint(task: AgentTask, tool_name: str, result: dict) -> None:
    """After repeated failures of one tool, tell the model to look it up once.

    A second identical guess rarely fixes an unfamiliar Excel feature or an
    error message the model does not understand; the documented method does.
    """
    if not isinstance(result, dict) or tool_name in _NO_RESEARCH_TOOLS or tool_name.startswith("cua"):
        return
    count = task.failures_by_tool.get(tool_name, 0) + 1
    task.failures_by_tool[tool_name] = count
    if count < RESEARCH_AFTER_FAILURES or tool_name in task.research_hinted:
        return
    task.research_hinted.append(tool_name)
    error = str(result.get("error") or result.get("verification_note") or result.get("status") or "")[:200]
    result["research_hint"] = (
        f"{tool_name} has now failed {count} times in this task. Do not repeat the same attempt. "
        "Call web_search with the exact error text or the Excel feature/function name "
        "(prefer learn.microsoft.com and support.microsoft.com), web_fetch the most relevant "
        "page, then retry once using the documented method or switch to the skill it points to."
        + (f" Error to search: {error}" if error else "")
    )


def _should_schedule_codegen_fallback(
    tool_name: str,
    result: dict,
    execution_layer: str,
) -> bool:
    """Return whether an unsuccessful skill should get one codegen attempt.

    This is intentionally narrower than "every false result". Bad inputs,
    unsupported Excel features, and protected VBA operations cannot become
    correct merely by running generated code. Operational skill failures
    (for example Excel rejecting a large table write) can often be recovered
    by a more targeted xlwings/COM implementation, so those are escalated.
    """
    if (
        config.VISUAL_ONLY_MODE
        or not config.ENABLE_CODEGEN_LAYER
        or tool_name in _CODEGEN_FALLBACK_EXCLUDED_SKILLS
        or not has_skill(tool_name)
        or not isinstance(result, dict)
        or result.get("verified") is not False
        # A known skill can raise before dispatch returns its normal "skill"
        # layer (for example an Excel COM exception). That is still an
        # eligible skill failure, but unknown/visual dispatch errors are not.
        or execution_layer not in {"skill", "error"}
    ):
        return False

    status = str(result.get("status", "")).strip().lower()
    if status in _CODEGEN_FALLBACK_PREFLIGHT_STATUSES or status.startswith("invalid_"):
        return False
    return True


def _schedule_codegen_fallback(task: AgentTask, tool_name: str, tool_input: dict, result: dict) -> None:
    """Record one forced, traceable fallback without duplicating large inputs."""
    task.pending_codegen_fallback = {
        "tool_name": tool_name,
        "tool_input": tool_input,
    }
    result["codegen_fallback"] = {
        "required": True,
        "failed_skill": tool_name,
        "instruction": (
            "Generate a focused run_excel_code call for the same workbook goal. "
            "Use the original skill arguments already present in the tool-call history; "
            "do not repeat the failed skill first. Include fallback_reason naming this verified "
            "failure, one atomic_goal, alternatives_considered, and a valid reveal_reference for the result."
        ),
    }


def _mark_codegen_fallback_recovered(task: AgentTask, fallback: dict | None) -> None:
    """Resolve only the skill attempt that the successful codegen replaced."""
    if not fallback:
        return
    fallback_name = fallback.get("tool_name")
    fallback_input = fallback.get("tool_input")
    for step in reversed(task.structured_steps):
        if (
            step.get("type") == "action"
            and step.get("tool_name") == fallback_name
            and step.get("status") in {"failed", "retried", "fallback_pending"}
            and step.get("input") == fallback_input
        ):
            step["status"] = "recovered"
            step["recovery_note"] = (
                "The code-generation fallback completed and verified this same workbook goal."
            )
            return


# Tools that never touch a workbook, usable while the workbook is unchosen.
_WORKBOOK_FREE_TOOLS = {
    "ask_user", "select_workbook", "open_workbook", "web_search", "web_fetch",
    "list_workspace_files", "read_workspace_file", "search_workspace_files",
    "get_workspace_file_metadata", "create_workspace_file", "update_workspace_file",
    "search_knowledge_base", "remember", "run_terminal", "get_execution_capabilities",
    "find_local_files", "list_local_folder", "read_local_file", "save_local_file", "create_local_folder",
    "copy_local_file", "move_local_file", "recycle_local_file", "open_local_file",
}


def _usable_before_workbook_choice(tool_name: str) -> bool:
    return tool_name in _WORKBOOK_FREE_TOOLS or tool_name.startswith("mcp__")


def _fail_to_start_excel(task: AgentTask, exc: Exception) -> bool:
    task.is_done = True
    task.final_response = (
        "INCOMPLETE: I couldn't start Excel on your PC, so nothing has been changed. "
        "Please make sure Excel is installed and not showing a dialog box, then send the request again."
        f"\n\n_Details: {exc}_"
    )
    task.chat_transcript.append({"role": "assistant", "text": task.final_response})
    task.log_step(task.final_response)
    return False


def _start_new_task_workbook(task: AgentTask):
    from skills.excel_shared import start_task_workbook

    task.log_step("Opening Excel with a new workbook.")
    with _heartbeat(task, "Opening Excel"):
        workbook = start_task_workbook()
    task.workbook_name = workbook.name
    task.excel_app_pid = workbook.app.pid
    task.workbook_path = workbook.fullname
    task.owns_new_workbook = True
    task.workbook_choice_pending = False
    return workbook


def _prepare_workbook_choice(task: AgentTask) -> bool:
    """Decide how a task without a workbook gets one. False when Excel cannot start.

    With nothing of the user's open in Excel there is nothing to choose, so a
    new workbook starts at once. When the user already has workbooks with
    content open, or names a file, the model decides from what is really
    open (and asks the user when that is unclear) before anything is touched.
    """
    from agent.router import _LOCAL_WORKBOOK
    from skills.excel_shared import ExcelUnavailableError, list_open_workbooks

    try:
        with _heartbeat(task, "Checking what is open in Excel"):
            snapshot = list_open_workbooks()
    except ExcelUnavailableError as exc:
        return _fail_to_start_excel(task, exc)
    except Exception as exc:
        task.log_step(f"Could not list the open workbooks ({exc}); starting a new workbook.")
        snapshot = []
    task.open_workbooks_snapshot = snapshot
    names_a_file = bool(_LOCAL_WORKBOOK.search(task.instruction or ""))
    in_use = [book for book in snapshot if not book.get("blank")]
    if names_a_file or in_use:
        task.workbook_choice_pending = True
        if in_use:
            names = ", ".join(f"'{book['workbook_name']}'" for book in in_use[:4])
            task.log_step(f"Excel already has {names} open; deciding which workbook this request belongs in.")
        return True
    try:
        _start_new_task_workbook(task)
    except ExcelUnavailableError as exc:
        return _fail_to_start_excel(task, exc)
    return True


def _workbook_key(name) -> str:
    return re.sub(r"\.(xlsx|xlsm|xlsb|xls|csv)$", "", str(name or "").strip().casefold())


def _resolve_named_workbook(task: AgentTask) -> bool:
    """Bind a task started with a file name (an attachment) to the real workbook.

    If a workbook of that name is open in Excel, use it. Otherwise the model
    locates the file (on the PC, or the copy uploaded to Xelora) before any
    workbook tool runs. False only when Excel cannot start.
    """
    from skills.excel_shared import ExcelUnavailableError, list_open_workbooks

    try:
        with _heartbeat(task, "Looking for your file in Excel"):
            snapshot = list_open_workbooks()
    except ExcelUnavailableError as exc:
        return _fail_to_start_excel(task, exc)
    except Exception as exc:
        task.log_step(f"Could not list the open workbooks ({exc}).")
        snapshot = []
    task.open_workbooks_snapshot = snapshot
    wanted = _workbook_key(task.workbook_name)
    match = next((book for book in snapshot if _workbook_key(book.get("workbook_name")) == wanted), None)
    if match is not None:
        task.workbook_name = match.get("workbook_name") or task.workbook_name
        task.excel_app_pid = match.get("excel_app_pid")
        task.workbook_path = match.get("file_path") or task.workbook_path
        task.log_step(f"Found {task.workbook_name} open in Excel.")
        return True
    task.attached_file_name = task.workbook_name
    task.workbook_name = None
    task.workbook_choice_pending = True
    task.log_step(f"{task.attached_file_name} isn't open in Excel yet; locating it.")
    return True


def _workbook_on_demand(task: AgentTask, db=None, db_task_id: int = None) -> dict | None:
    """A workbook tool was called before any workbook was chosen.

    This is the moment the model has decided the request needs Excel. With
    nothing of the user's open, a new workbook is started and its environment
    and structure are returned (the model repeats its call against it);
    otherwise the result tells the model what is open and how to choose.
    """
    from agent.router import _LOCAL_WORKBOOK
    from skills.excel_shared import list_open_workbooks

    if task.open_workbooks_snapshot is None:
        try:
            with _heartbeat(task, "Checking what is open in Excel"):
                task.open_workbooks_snapshot = list_open_workbooks()
        except Exception as exc:
            return {"verified": False, "status": "excel_unavailable", "error": f"Excel is not available: {exc}"}
        in_use = [book for book in task.open_workbooks_snapshot if not book.get("blank")]
        if not in_use and not _LOCAL_WORKBOOK.search(task.instruction or ""):
            result = _select_workbook(task, {"choice": "new"}, db, db_task_id)
            if result.get("verified") is True:
                result["note"] = "A new blank workbook was started for this task. Repeat your last call now."
            else:
                result["status"] = result.get("status") or "excel_unavailable"
                result["error"] = (f"{result.get('error') or 'Excel did not start.'} Excel could not be started on this "
                                   "PC. Do not retry: tell the user what went wrong and finish.")
            return result
    listing = "\n".join(_describe_open_workbook(book) for book in task.open_workbooks_snapshot or [])
    return {
        "verified": False, "status": "workbook_not_chosen",
        "error": (
            "No workbook is chosen for this task yet. First call select_workbook (choice='open' with "
            "one of the open workbooks below, or choice='new'), open_workbook for a file path, or "
            "ask_user if it is unclear which the user means."
            + (f" The user attached '{task.attached_file_name}': locate and open that file first."
               if getattr(task, "attached_file_name", None) else "")
        ),
        "open_workbooks": listing or "(none open)",
    }


def _describe_open_workbook(book: dict) -> str:
    where = book.get("file_path") or "not saved yet"
    flags = [flag for flag, on in (("active", book.get("active")), ("empty", book.get("blank")),
                                    ("opened by Xelora", book.get("opened_by_xelora"))) if on]
    line = f"- '{book['workbook_name']}' ({where}{'; ' + ', '.join(flags) if flags else ''})"
    sheets = []
    for sheet in book.get("sheets") or []:
        if sheet.get("empty"):
            sheets.append(f"{sheet['sheet_name']} (empty)")
        elif sheet.get("rows"):
            headers = ", ".join(sheet.get("headers") or [])
            sheets.append(f"{sheet['sheet_name']} ({sheet['rows']:,} rows x {sheet['columns']} cols"
                          + (f"; headers: {headers}" if headers else "") + ")")
        else:
            sheets.append(sheet["sheet_name"])
    more = book.get("sheet_count", 0) - len(book.get("sheets") or [])
    if more > 0:
        sheets.append(f"... {more} more sheet(s)")
    return line + ("\n    sheets: " + "; ".join(sheets) if sheets else "")


def _workspace_copy(user_id: int | None, name: str | None) -> str | None:
    """The desktop's synced copy of an uploaded file, or None.

    Sync names a second upload "Sales (12).xlsx", where 12 is its id, so the
    highest id is the one uploaded last.
    """
    from tools.filesystem import _user_root

    if user_id is None or not name:
        return None
    wanted = os.path.basename(name).casefold()
    stem, suffix = os.path.splitext(wanted)
    numbered = re.compile(re.escape(stem) + r" \((\d+)\)" + re.escape(suffix))
    copies = []
    try:
        for path in _user_root(user_id).iterdir():
            match = numbered.fullmatch(path.name.casefold())
            if path.is_file() and (match or path.name.casefold() == wanted):
                copies.append((int(match.group(1)) if match else 0, str(path)))
    except OSError:  # no synced files yet, or the folder cannot be read
        return None
    return max(copies)[1] if copies else None


def _workbook_choice_context(task: AgentTask) -> str:
    if not task.workbook_choice_pending:
        return ""
    if task.open_workbooks_snapshot is None and not getattr(task, "attached_file_name", None):
        return (
            "\n\nEXCEL HAS NOT BEEN TOUCHED YET. First work out what the request needs. Questions about files, "
            "folders or the web are answered with the file and web tools and never need Excel, even if the "
            "words 'Excel' or 'spreadsheet' appear in them. When the work does need a workbook, call a "
            "workbook tool (or open_workbook with a file path, or select_workbook): Excel then starts and "
            "you are shown what is open and how to choose.\n"
        )
    books = task.open_workbooks_snapshot or []
    listing = "\n".join(_describe_open_workbook(book) for book in books) or "- (no workbooks are open)"
    attached = getattr(task, "attached_file_name", None)
    copy = _workspace_copy(getattr(task, "user_id", None), attached)
    if copy:
        attached_note = (
            f"\nThe user attached the file '{attached}' and this request is about it. Open their "
            f"uploaded copy with open_workbook using exactly this path: {copy}\nWork in that file itself, "
            "so every sheet and formula is kept and changes are saved back to their Xelora files. Do not "
            "search the PC for it and do not work in any other workbook.\n"
        )
    elif attached:
        attached_note = (
            f"\nThe user attached the file '{attached}' and this request is about it. It is not open in "
            "Excel. Find it on the PC with find_local_files and open it with open_workbook. If it is not "
            "on the PC, start a new workbook (select_workbook choice='new') and bring the uploaded copy in "
            "with import_workspace_file_to_sheet. Do not work in any other workbook.\n"
        )
    else:
        attached_note = ""
    return (
        "\n\nWORKBOOK NOT CHOSEN YET." + attached_note + " OPEN WORKBOOKS in the user's Excel right now:\n" + listing
        + "\nDecide which workbook this request belongs in (see WHICH WORKBOOK) before any other "
        "workbook tool: select_workbook, open_workbook for a named file path, or ask_user if unclear.\n"
    )


def _select_workbook(task: AgentTask, tool_input: dict, db=None, db_task_id: int = None) -> dict:
    """Bind the task to the workbook the model chose and return its structure."""
    from agent.capabilities import workbook_state_summary
    from agent.prompts import _format_excel_version_block
    from skills.excel_shared import use_open_workbook

    choice = str(tool_input.get("choice") or "").strip().lower()
    try:
        if choice == "new":
            workbook = _start_new_task_workbook(task)
        elif choice == "open":
            name = str(tool_input.get("workbook_name") or "").strip()
            known = next((book for book in task.open_workbooks_snapshot or []
                          if book.get("workbook_name") == name), None)
            if not name:
                return {"verified": False, "status": "invalid_input",
                        "error": "choice='open' needs workbook_name from the OPEN WORKBOOKS list."}
            task.log_step(f"Using the open workbook '{name}'.")
            workbook = use_open_workbook(name, (known or {}).get("excel_app_pid"))
            task.workbook_name = workbook.name
            task.excel_app_pid = workbook.app.pid
            task.workbook_path = workbook.fullname
            task.owns_new_workbook = False
            task.workbook_choice_pending = False
        else:
            return {"verified": False, "status": "invalid_input", "error": "choice must be 'open' or 'new'."}
    except Exception as exc:
        return {"verified": False, "status": "workbook_selection_failed", "error": str(exc)}

    _adopt_workbook_from_result(task, {
        "verified": True, "workbook_name": task.workbook_name,
        "excel_app_pid": task.excel_app_pid, "file_path": task.workbook_path,
    }, db, db_task_id)
    _keep_excel_visible(task)
    task.workbook_state = None
    version = _detect_excel_version_once(task)
    state = _inspect_workbook_state_once(task)
    return {
        "verified": True, "status": "workbook_selected",
        "workbook_name": task.workbook_name, "new_workbook": choice == "new",
        "excel_environment": _format_excel_version_block(version),
        "workbook": workbook_state_summary(state),
    }


def _tool_call_name(tool_call) -> str:
    """Tool name from an object (Gemini/Claude) or dict (OpenAI/OpenRouter) call."""
    return tool_call.name if hasattr(tool_call, "name") else tool_call.get("name", "")


def _stop_for_user_answer(task: AgentTask, tool_call) -> None:
    """End this run on the model's ask_user question; the reply continues the task."""
    tool_input = providers.tool_input(tool_call)
    question = str(tool_input.get("question") or "").strip() or "Could you tell me a bit more about what you want?"
    options = [str(option).strip() for option in (tool_input.get("options") or []) if str(option).strip()]
    text = question + ("".join(f"\n- {option}" for option in options) if options else "")
    providers.submit_tool_result(task, tool_call, {
        "verified": True, "status": "asked_user",
        "note": "The question was shown to the user; their reply will arrive as the next message.",
    })
    task.awaiting_answer = True
    # Shown as "waiting for you"; the reply goes straight back to this task.
    task.awaiting_approval = True
    task.is_done = True
    task.final_response = text
    task.chat_transcript.append({"role": "assistant", "text": text})
    task.structured_steps.append({"type": "question", "text": text})
    task.log_step(f"❓ {question}")


_JOURNAL_MAX_ENTRIES = 60
_JOURNAL_ENTRY_CHARS = 200


def _journal_text(value, limit: int = 120) -> str:
    text = " ".join(str(value if isinstance(value, str) else json.dumps(value, default=str)).split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def update_work_journal(task) -> None:
    """Append the steps taken since the last call to ``task.work_journal``.

    Called every turn while a task runs. Only what changed the work is kept
    (edits, failures, questions), not every read, so the record stays small
    enough to be saved and sent to the model after an interruption.
    """
    steps = task.structured_steps
    seen = min(getattr(task, "_journal_seen", 0), len(steps))
    for step in steps[seen:]:
        kind = step.get("type")
        if kind == "action":
            result = step.get("result") if isinstance(step.get("result"), dict) else {}
            name = step.get("tool_name")
            ok = step.get("status") == "success" and result.get("verified") is True
            if ok and name in _OBSERVATION_TOOL_NAMES:
                continue
            entry = f"{'done' if ok else 'NOT VERIFIED'}: {name} {_journal_text(step.get('input') or {})}"
            if not ok:
                entry += f" -> {_journal_text(result.get('verification_note') or result.get('error') or 'no details', 80)}"
        elif kind == "question":
            entry = f"asked the user: {_journal_text(step.get('text'), 100)}"
        else:
            continue
        task.work_journal.append(entry[:_JOURNAL_ENTRY_CHARS])
    task._journal_seen = len(steps)
    if len(task.work_journal) > _JOURNAL_MAX_ENTRIES:
        del task.work_journal[: len(task.work_journal) - _JOURNAL_MAX_ENTRIES]


def _run_ended_unfinished(task) -> bool:
    """Whether the last run stopped before it finished, with work worth resuming.

    A paused run, or one that ended with an INCOMPLETE notice after doing some
    work. Plain conversations, questions awaiting an answer and completed
    tasks are not unfinished.
    """
    if getattr(task, "awaiting_answer", False) or task.awaiting_approval or not task.work_journal:
        return False
    if task.is_paused and not task.is_done:
        return True
    return (task.is_done and not getattr(task, "answered_conversationally", False)
            and str(task.final_response or "").lstrip().upper().startswith("INCOMPLETE:"))


_CHECKPOINT_MIN_INTERVAL_SECONDS = 4.0


def _save_checkpoint(task, db, db_task_id) -> None:
    """Write the work journal and chat so far to the database (at most every few seconds).

    Only when this process owns the database (the cloud server running the
    task itself). The Xelora Desktop agent has no database: it pushes the
    journal to the cloud with its progress, and the cloud saves it
    (agent_link.push). Never allowed to interrupt the work.
    """
    update_work_journal(task)
    if db is None or db_task_id is None:
        return
    now = _time.monotonic()
    if now - getattr(task, "_checkpoint_saved_at", -1e9) < _CHECKPOINT_MIN_INTERVAL_SECONDS:
        return
    task._checkpoint_saved_at = now
    try:
        from models import Task
        db.query(Task).filter_by(id=db_task_id).update({
            "checkpoint": json.dumps(build_checkpoint(task), default=str),
            "transcript": json.dumps(task.chat_transcript, default=str),
        })
        db.commit()
    except Exception as exc:
        try:
            db.rollback()
        except Exception:
            pass
        task.log_step(f"Could not save progress notes: {exc}")


def build_checkpoint(task, refresh: bool = True) -> dict:
    """What must survive a restart for the task to be resumed: saved with the chat.

    ``refresh=False`` saves the journal as it is. The cloud copy of a task run by
    Xelora Desktop mirrors the agent's journal and must not rebuild it.
    """
    if refresh:
        update_work_journal(task)
    waiting_on_user =task.awaiting_approval or getattr(task, "awaiting_answer", False)
    unfinished = not waiting_on_user and not getattr(task, "answered_conversationally", False) and (
        not task.is_done or _run_ended_unfinished(task) or bool(getattr(task, "unfinished_work", False))
    )
    return {
        "instruction": task.instruction,
        "journal": list(task.work_journal[-_JOURNAL_MAX_ENTRIES:]),
        "unfinished": unfinished,
        "workbook_name": task.workbook_name,
    }


def restore_checkpoint(task, checkpoint) -> None:
    """Reload a saved checkpoint into a task rebuilt after a restart."""
    if not isinstance(checkpoint, dict):
        return
    journal = checkpoint.get("journal")
    if isinstance(journal, list):
        task.work_journal = [str(entry)[:_JOURNAL_ENTRY_CHARS] for entry in journal][-_JOURNAL_MAX_ENTRIES:]
    if checkpoint.get("instruction"):
        task.instruction = str(checkpoint["instruction"])
    task.unfinished_work = bool(checkpoint.get("unfinished"))


def _interrupted_work_brief(task, reply: str) -> str:
    """The message that hands an interrupted task back to the model."""
    done = "\n".join(f"- {entry}" for entry in task.work_journal[-_JOURNAL_MAX_ENTRIES:]) or "- (nothing recorded)"
    return (
        "Your previous run on this conversation was cut off before it finished (the PC may have gone to "
        "sleep, the connection dropped, or the app was closed). Here is what you were working on.\n\n"
        f"Original request:\n{task.instruction}\n\n"
        + (f"Workbook this conversation was working on: {task.workbook_name}\n\n" if task.workbook_name else "")
        + f"Work recorded before the interruption (oldest first):\n{done}\n\n"
        f"The user now says: {reply}\n\n"
        "If the user wants you to carry on (in any words), continue the original request from where it "
        "stopped: first inspect the live workbook to see what is really there, do not redo anything that is "
        "already in place and verified, then finish what is left. If they changed or corrected the request, "
        "apply that. If their message is clearly a different request, do that instead.\n\n"
        + conversation_context(task.chat_transcript, limit=4).replace("Current request: ", "").rstrip()
    )


def conversation_context(transcript: list[dict], limit: int = 8, chars: int = 700) -> str:
    """The recent conversation, rendered as context to prefix a new request.

    A follow-up starts a fresh tool history (an earlier failure must not
    poison it), so this is how the model knows what "it" or "that rate" means.
    """
    turns = [turn for turn in (transcript or []) if isinstance(turn, dict) and str(turn.get("text") or "").strip()]
    turns = turns[-limit:]
    if not turns:
        return ""
    lines = []
    for turn in turns:
        text = " ".join(str(turn["text"]).split())
        if len(text) > chars:
            text = text[: chars - 1] + "…"
        lines.append(f"{'User' if turn.get('role') == 'user' else 'Xelora'}: {text}")
    return ("Conversation so far (context for the request below; the workbook may have changed since, "
            "so re-check it before relying on earlier results):\n" + "\n".join(lines) + "\n\nCurrent request: ")


def get_task_completion_status(task: AgentTask) -> str:
    """Return the truthful lifecycle state for a task.

    ``is_done`` only means that the worker has stopped. It must not be
    presented as proof that every requested workbook action succeeded. This
    helper is the single status policy used by the live endpoints and the
    persisted task history.
    """
    if task.is_paused:
        return "paused"
    if task.awaiting_approval:
        return "awaiting_approval"
    if not task.is_done:
        return "running"
    if getattr(task, "answered_conversationally", False):
        return "answered"

    actions = [step for step in task.structured_steps if step.get("type") == "action"]
    verified_actions = [
        step for step in actions
        if step.get("status") == "success"
        and isinstance(step.get("result"), dict)
        and step["result"].get("verified") is True
    ]
    meaningful_actions = [
        step for step in verified_actions
        if step.get("tool_name") not in _OBSERVATION_TOOL_NAMES
    ]
    unresolved = _unresolved_actions(task)
    final_text = (task.final_response or "").lstrip().upper()
    explicitly_incomplete = final_text.startswith("INCOMPLETE:") or "VERIFIED STATUS CHECK:" in final_text

    if not verified_actions:
        return "failed"
    if task.started_in_execution_mode and not meaningful_actions:
        if _non_workbook_task_evidence(task) and not unresolved and not explicitly_incomplete:
            return "completed"
        if _answered_from_workbook_data(task) and not explicitly_incomplete:
            return "answered"
        return "failed"
    contract = getattr(task, "last_delivery_contract", None)
    if isinstance(contract, dict) and contract.get("verified") is False:
        return "completed_with_warnings" if meaningful_actions else "failed"
    if unresolved or explicitly_incomplete:
        return "completed_with_warnings" if meaningful_actions else "failed"
    return "completed"


def _task_needs_workbook(task: AgentTask) -> bool:
    """Whether this task is workbook work, judged by what is actually happening.

    Never guessed from the wording of the request: Excel starts only when the
    task already has a workbook (an attachment, a follow-up) or when the model
    itself has used a workbook tool. A question about files, a folder or the
    web therefore never opens Excel, whatever words it contains.
    """
    if task.workbook_name or task.excel_app_pid or task.workbook_path or getattr(task, "attached_file_name", None):
        return True
    return any(
        step.get("type") == "action" and _is_workbook_tool(step.get("tool_name"))
        for step in task.structured_steps
    )


def run_task(task: AgentTask, db=None, db_task_id: int = None, user_preferences: dict = None):
    if task.is_paused:
        return task
    can_start_excel_session = not (task.awaiting_approval and task.defer_excel_until_approval)
    if config.VISUAL_ONLY_MODE and can_start_excel_session:
        task.required_visual_sheet_names = _required_visual_sheet_names(task.instruction)
        if (
            not config.ALLOW_VISUAL_STRUCTURED_EDITS
            and _visual_only_requires_structured_workbook_automation(task.instruction)
        ):
            return _finish_visual_only_routing_block(task)
        from vision import ui_control
        instruction = task.instruction.lower()
        use_existing = bool(re.search(
            r"\b(existing|open|current|my)\s+(excel\s+)?(workbook|spreadsheet|data)\b"
            r"|\buse\s+(the|this|my)\s+(excel\s+)?(workbook|spreadsheet|data)\b",
            instruction,
        ))
        ui_control.set_workbook_mode(use_existing)
        if not use_existing:
            # The agent owns this blank workbook. It is safe to create before
            # planning and removes the false "I cannot see Excel" dead end.
            try:
                ui_control.prepare_agent_workbook()
            except Exception as exc:
                task.is_done = True
                task.final_response = (
                    "INCOMPLETE: Xelora could not prepare its blank Excel workbook. "
                    f"Reason: {exc}"
                )
                task.chat_transcript.append({"role": "assistant", "text": task.final_response})
                task.log_step(task.final_response)
                return task
    if not config.VISUAL_ONLY_MODE:
        from skills.excel_shared import bind_workbook_context
        if (task.workbook_name and task.excel_app_pid is None and not task.workbook_path
                and can_start_excel_session):
            # An attached file is only a name until it is found: binding to a
            # workbook that is not open made every later Excel step fail.
            if not _resolve_named_workbook(task):
                return task
        if task.workbook_name:
            # A follow-up or an attached file: stay on the task's workbook.
            task.workbook_choice_pending = False
            if can_start_excel_session:
                bind_workbook_context(task.workbook_name, task.excel_app_pid)
                _keep_excel_visible(task)
        elif getattr(task, "attached_file_name", None) and can_start_excel_session:
            pass  # the model locates the attached file first (see _workbook_choice_context)
        else:
            # Nothing is bound yet, and the request's wording does not decide
            # what it needs: the model does. Excel (and any open workbooks)
            # are touched only when it first calls a workbook tool, see
            # _workbook_on_demand. Files, folders and research never start it.
            task.workbook_choice_pending = True
            task.open_workbooks_snapshot = None

    # Until a workbook is chosen there is nothing to inspect: reading "the
    # active workbook" now could describe the wrong file.
    workbook_known = can_start_excel_session and not task.workbook_choice_pending
    with _heartbeat(task, "Reading your workbook"):
        excel_version_info = _detect_excel_version_once(task) if workbook_known else None
        workbook_state = _inspect_workbook_state_once(task) if workbook_known else None
    # Inspection is the first reliable source of the active workbook identity.
    # Adopt it before the planner can call codegen, otherwise a subprocess can
    # fall back to an unrelated global xlwings active workbook.
    if isinstance(workbook_state, dict):
        _adopt_workbook_from_result(task, workbook_state, db, db_task_id)
    task.execution_capabilities = build_execution_capabilities()
    system_prompt = build_system_prompt(user_preferences, excel_version_info)
    if config.ENABLE_TASK_PLANNER:
        try:
            from agent.planner import build_plan, plan_context

            task.execution_plan = build_plan(
                task.instruction,
                workbook_info=workbook_state,
                user_id=task.user_id,
            )
            task.structured_steps.append({
                "type": "plan",
                "steps": task.execution_plan.get("plan", []),
                "estimated_steps": task.execution_plan.get("estimated_steps", 0),
            })
            system_prompt += plan_context(task.execution_plan)
            task.log_step(f"Prepared an execution checklist with {task.execution_plan.get('estimated_steps', 0)} step(s).")
        except Exception as exc:
            task.log_step(f"Planning preflight unavailable; continuing with the verified core workflow. ({exc})")
    system_prompt += planning_context(workbook_state, excel_version_info)
    if task.user_id is not None:
        try:
            from memory.context import memory_context
            system_prompt += memory_context(task.user_id, task.instruction)
        except Exception as exc:
            task.log_step(f"Memory of earlier tasks was unavailable; continuing without it. ({exc})")
    try:
        from agent.router import availability_context, route_instruction
        route = route_instruction(
            task.instruction,
            file_access=bool(getattr(task, "has_authenticated_user", False)),
        )
        system_prompt += availability_context(route)
        system_prompt += _workbook_choice_context(task)
        audit.record("task_route", task_user=task.user_id, **route.as_dict())
    except Exception as exc:
        task.log_step(f"Capability routing hint unavailable; continuing with the full catalogue. ({exc})")
    if task.awaiting_approval:
        if task.defer_excel_until_approval:
            system_prompt += (
                "\n\nCURRENT MODE: PLANNING ONLY. The user explicitly required approval before "
                "Excel work begins. Do not open, inspect, or modify Excel and do not call any Excel "
                "tool. Summarize the proposed changes and ask the user to reply Confirm before execution."
            )
        else:
            system_prompt += (
                "\n\nCURRENT MODE: PLANNING ONLY. You may use only read-only workbook tools "
                "to understand the request and workbook. Do not change Excel. Summarize the "
                "proposed changes and ask the user to reply Confirm before execution."
            )
    else:
        system_prompt += (
            "\n\nCURRENT MODE: EXECUTION APPROVED. Apply only the plan the user confirmed. "
            "For a new-workbook request, Xelora has already opened its own blank workbook. "
            "Do not ask the user to describe the screen or confirm that Excel should be opened."
        )
    steps_taken = 0
    model_turns = 0
    _reset_progress_tracking(task)
    task.simple_request = _is_simple_request(task.instruction)
    task.escalated = False
    task.token_usage = {"input_tokens": 0, "cached_tokens": 0, "output_tokens": 0, "calls": 0}

    from knowledge.rag import bind_user_context
    bind_user_context(task.user_id)

    # Do not ask Gemini or OmniParser to rediscover an Excel ribbon tab that
    # has a stable keyboard shortcut.  This runs before the model loop, so a
    # rate limit or a broken local parser cannot prevent a simple navigation
    # request from succeeding.
    if config.VISUAL_ONLY_MODE and task.started_in_execution_mode:
        go_to_reference = _standard_go_to_range(task.instruction)
        if go_to_reference is not None:
            tool_name, tool_input = "go_to_range", {"reference": go_to_reference}
            task.log_step(f"Using Excel Go To for: {go_to_reference}")
            try:
                result, execution_layer, generated_code = dispatch_action(
                    tool_name, tool_input, workbook_name=task.workbook_name,
                    excel_app_pid=task.excel_app_pid,
                )
            except Exception as exc:
                result = {"error": str(exc), "verified": False}
                execution_layer, generated_code = "error", None
            status = "success" if result.get("verified") is True else "failed"
            task.structured_steps.append({
                "type": "action", "tool_name": tool_name, "execution_layer": execution_layer,
                "input": tool_input, "result": result, "status": status,
            })
            task.is_done = True
            task.final_response = (f"Done — selected {go_to_reference}." if status == "success"
                                   else f"INCOMPLETE: Could not select {go_to_reference}: {result.get('error', 'unknown error')}")
            task.log_step(task.final_response)
            task.chat_transcript.append({"role": "assistant", "text": task.final_response})
            return task
        ribbon_shortcut = _standard_ribbon_tab_shortcut(task.instruction)
        if ribbon_shortcut is not None:
            tab, keys = ribbon_shortcut
            tool_name = "activate_ribbon_tab"
            tool_input = {"tab": tab, "fallback_keys": keys}
            task.log_step(f"Using Excel shortcut for the {tab.title()} tab: {' + '.join(keys)}")
            try:
                result, execution_layer, generated_code = dispatch_action(
                    tool_name, tool_input, workbook_name=task.workbook_name,
                    excel_app_pid=task.excel_app_pid,
                )
            except Exception as exc:
                result = {"error": str(exc), "verified": False}
                execution_layer, generated_code = "error", None
            status = "success" if result.get("verified") is True else "failed"
            task.structured_steps.append({
                "type": "action", "tool_name": tool_name,
                "execution_layer": execution_layer, "input": tool_input,
                "result": result, "status": status,
            })
            if db is not None and db_task_id is not None:
                _log_action_to_db(db, db_task_id, tool_name, tool_input, execution_layer, generated_code, result, status)
            task.is_done = True
            if status == "success":
                task.final_response = f"Done — opened the Excel {tab.title()} tab."
                task.log_step(task.final_response)
            else:
                task.final_response = f"INCOMPLETE: Could not open the Excel {tab.title()} tab: {result.get('error', 'unknown error')}"
                task.log_step(task.final_response)
            task.chat_transcript.append({"role": "assistant", "text": task.final_response})
            return task

    while not task.is_done and not task.is_paused:
        # Keep the record of finished work current and saved, so an
        # interruption between here and the end of the run loses nothing.
        _save_checkpoint(task, db, db_task_id)
        if steps_taken >= config.MAX_STEPS_PER_TASK:
            task.log_step("⚠️ Reached the maximum number of steps for this task. Stopping for safety.")
            task.is_done = True
            task.final_response = _build_final_response_reality_check(
                task, "Reached the maximum number of steps for this task before finishing."
            )
            break

        # Stuck detection counts model turns that produced nothing new, never
        # wall-clock time: a reasoning model can legitimately think for a
        # minute, and that is work, not a stall.
        if len(task.structured_steps) > task._progress_step_count:
            task._progress_step_count = len(task.structured_steps)
            task._turns_without_progress = 0
        elif model_turns > 0:
            task._turns_without_progress += 1
            if task._turns_without_progress >= 4:
                task.log_step("Stopping: several turns in a row produced no new step.")
                task.is_done = True
                task.final_response = _build_final_response_reality_check(
                    task,
                    "INCOMPLETE: I paused here because I wasn't making further progress. What I've "
                    "already done stays in the workbook. Tell me which part to focus on, or say "
                    "*continue*, and I'll pick it up from there.",
                )
                task.chat_transcript.append({"role": "assistant", "text": task.final_response})
                break
            if task._turns_without_progress >= 2 and not task._progress_nudged:
                task._progress_nudged = True
                task.messages.append({
                    "role": "user",
                    "content": (
                        "No new step was taken in the last turns. Call the next tool the request "
                        "needs now; do not only describe it. If every requested item is verified, "
                        "give your final answer. If you are blocked, say exactly what blocks you."
                    ),
                })
        model_turns += 1

        limit_message = _spending_limit_reached(task)
        if limit_message:
            task.log_step(limit_message)
            task.is_done = True
            task.final_response = _build_final_response_reality_check(task, "INCOMPLETE: " + limit_message)
            task.chat_transcript.append({"role": "assistant", "text": task.final_response})
            break

        try:
            with _heartbeat(task, "Thinking"):
                active_provider = providers.active_provider_name(task)
                if active_provider == "claude":
                    tool_calls, text_blocks, stop_reason = providers.call_claude(task, system_prompt)
                elif active_provider == "openai":
                    tool_calls, text_blocks, stop_reason = providers.call_openai(task, system_prompt)
                elif active_provider == "openrouter":
                    tool_calls, text_blocks, stop_reason = providers.call_openrouter(task, system_prompt)
                    # Store assistant message with tool_calls for OpenRouter format
                    assistant_content = {"tool_calls": tool_calls} if tool_calls else {}
                    if text_blocks:
                        assistant_content["text"] = " ".join(text_blocks)
                    task.messages.append({
                        "role": "assistant",
                        "content": assistant_content
                    })
                else:
                    tool_calls, text_blocks, stop_reason = providers.call_gemini(task, system_prompt)
        except Exception as exc:
            if getattr(exc, "code", "") == "budget_exceeded":
                task.is_done = True
                task.final_response = _build_final_response_reality_check(
                    task, f"INCOMPLETE: {exc} What I finished before this stays in the workbook."
                )
                task.log_step(str(exc))
                task.chat_transcript.append({"role": "assistant", "text": task.final_response})
                break
            if providers.activate_available_provider_fallback(task, exc):
                # The fallback begins from a clean, provider-neutral user turn
                # and must inspect the persisted live workbook before writing.
                # It therefore cannot replay a half-finished tool call from a
                # provider that has just become unavailable.
                continue
            # The workbook can remain perfectly usable when every configured
            # model is temporarily unavailable. End this run honestly instead
            # of letting the worker crash and leaving the UI at "stopped
            # unexpectedly". No keyboard recovery actions are sent here.
            task.is_done = True
            task.final_response = (
                "INCOMPLETE: I lost my connection to the AI service partway through, so I stopped "
                "here rather than guess. Anything already done stays in the workbook; send the "
                "request again in a moment and I'll continue."
                f"\n\n_Details: {exc}_"
            )
            task.log_step(task.final_response)
            task.chat_transcript.append({"role": "assistant", "text": task.final_response})
            break

        for text in text_blocks:
            if text:
                task.log_step(f"🤖 {text}")
                task.structured_steps.append({"type": "reasoning", "text": text})

        if not tool_calls:
            if not text_blocks:
                # An empty provider response is not a decision and never
                # means that the requested Excel work is complete. Providers
                # normally filter this themselves; this guard protects every
                # provider and prevents a blank workbook from being reported
                # as a finished task.
                task.is_done = True
                task.final_response = (
                    "INCOMPLETE: The AI service didn't send back a response, so I stopped without "
                    "changing anything further. Please send the request again in a moment."
                )
                task.log_step(task.final_response)
                task.chat_transcript.append({"role": "assistant", "text": task.final_response})
                break
            if task.awaiting_approval:
                task.is_done = True
                task.final_response = text_blocks[-1] if text_blocks else (
                    "I need to understand the requested workbook change before proceeding. "
                    "Please clarify what you would like changed."
                )
                task.chat_transcript.append({"role": "assistant", "text": task.final_response})
                break
            has_attempted_action = any(step.get("type") == "action" for step in task.structured_steps)
            
            # Check if the model claims to have done more actions than it actually did
            text_response = " ".join(text_blocks).lower() if text_blocks else ""
            claims_actions = any(phrase in text_response for phrase in [
                "i have entered", "i have typed", "i have filled", "i have created",
                "i have added", "i have formatted", "the formula", "the table"
            ])
            
            if claims_actions and has_attempted_action:
                # Model claims actions but didn't call tools - force it to continue
                task.log_step("Model claimed actions without tool calls. Forcing continuation.")
                task.messages.append({
                    "role": "user",
                    "content": (
                        "You described actions but did not call the required Excel tools. "
                        "You MUST call the actual tools to make changes. "
                        "Use execute_excel_shortcut for formatting, fill_formula_down for formulas, "
                        "go_to_range for navigation. Do not just describe what you would do - "
                        "actually call the tools to do it."
                    ),
                })
                continue
            
            seeks_go_ahead = _asks_for_go_ahead(text_response)
            changed_workbook = _has_meaningful_workbook_change(task)
            if (
                not task.text_only_action_retry_used
                and (_task_needs_workbook(task) or not has_attempted_action)
                and not changed_workbook
                and (not has_attempted_action or seeks_go_ahead)
                and not _answered_from_workbook_data(task)
            ):
                task.text_only_action_retry_used = True
                task.log_step("Getting straight to work on your request.")
                task.messages.append({
                    "role": "user",
                    "content": (
                        "The user's message is already the instruction to do this work, so do not "
                        "propose a plan or ask them to confirm it. Carry the request out now with the "
                        "tools (inspect first if you have not). If the request was only a question "
                        "about the data, answer it. Ask (ask_user) only if an answer would really "
                        "change the result."
                    ),
                })
                continue
            if seeks_go_ahead and not changed_workbook:
                # The model still stopped on a question or a plan. Treat it
                # as a question: the user's reply, in any words, continues
                # this same request instead of starting a new one.
                task.awaiting_answer = True
                task.awaiting_approval = True
                task.is_done = True
                task.final_response = text_blocks[-1]
                task.chat_transcript.append({"role": "assistant", "text": task.final_response})
                task.structured_steps.append({"type": "question", "text": task.final_response})
                break
            layout_problems = _polish_workbook_layout(task) if changed_workbook else []
            action_steps = [
                step for step in task.structured_steps if step.get("type") == "action"
            ]
            read_only_tools = (
                {"take_screenshot", "parse_screen"}
                if config.VISUAL_ONLY_MODE
                else {"get_excel_version", "inspect_workbook", "read_range", "screenshot_active_window"}
            )
            required_visual_sheets = list(getattr(task, "required_visual_sheet_names", []) or [])
            # A narrow one-step visual action does not need a workbook-wide
            # screenshot.  A structured multi-sheet workbook build does: it
            # must prove the exact sheet list the user requested before Xelora
            # can report success.
            # The workbook check (fresh inspection, formula scan, delivery
            # contract) only applies to a task that worked on a workbook; a
            # folder or web question must neither open Excel nor be judged by it.
            requires_final_verification = (
                (not config.VISUAL_ONLY_MODE or bool(required_visual_sheets))
                and _task_needs_workbook(task)
            )
            verification_tool = (
                "verify_task_completion" if config.VISUAL_ONLY_MODE else "inspect_workbook"
            )
            last_workbook_change = max(
                (index for index, step in enumerate(action_steps)
                 if step.get("tool_name") not in read_only_tools | _VISUAL_SAVE_TOOL_NAMES),
                default=-1,
            )
            if config.VISUAL_ONLY_MODE:
                has_final_inspection = _has_post_change_visual_completion_check(
                    task, last_workbook_change
                )
            else:
                has_final_inspection = any(
                    index > last_workbook_change
                    and step.get("tool_name") == verification_tool
                    and step.get("status") == "success"
                    and isinstance(step.get("result"), dict)
                    and step["result"].get("verified") is True
                    and isinstance(step["result"].get("sheet_reports"), list)
                    for index, step in enumerate(action_steps)
                )
            if (requires_final_verification and has_attempted_action
                    and not has_final_inspection and not task.final_verification_requested):
                task.final_verification_requested = True
                if not config.VISUAL_ONLY_MODE:
                    # This is a controller-owned, read-only safety check, not
                    # an Excel edit the model needs to choose. Waiting for an
                    # extra model turn just to request inspect_workbook made a
                    # finished sheet batch appear frozen for minutes when a
                    # provider was slow. Run the same verified inspection now.
                    task.log_step("Final verification required: running a fresh workbook inspection.")
                    try:
                        final_result, final_layer, final_code = dispatch_action(
                            "inspect_workbook", {},
                            workbook_name=task.workbook_name,
                            excel_app_pid=task.excel_app_pid,
                            recover_excel_on_timeout=False,
                        )
                    except Exception as exc:
                        final_result, final_layer, final_code = (
                            {"verified": False, "status": "final_inspection_failed", "error": str(exc)},
                            "error",
                            None,
                        )
                    final_status = (
                        "success" if isinstance(final_result, dict) and final_result.get("verified") is True
                        else "failed"
                    )
                    final_step = {
                        "type": "action", "tool_name": "inspect_workbook",
                        "execution_layer": final_layer, "input": {},
                        "result": final_result, "status": final_status,
                    }
                    task.structured_steps.append(final_step)
                    action_steps.append(final_step)
                    if db is not None and db_task_id is not None:
                        _log_action_to_db(
                            db, db_task_id, "inspect_workbook", {}, final_layer,
                            final_code, final_result, final_status,
                        )
                    if final_status == "success":
                        _adopt_workbook_from_result(task, final_result, db, db_task_id)
                        _keep_excel_visible(task)
                        has_final_inspection = True
                        task.log_step("Final workbook inspection completed by the controller.")
                    else:
                        detail = final_result.get("error", "no details") if isinstance(final_result, dict) else "invalid result"
                        task.log_step("Final workbook inspection failed: " + str(detail))
                        task.messages.append({
                            "role": "user",
                            "content": (
                                "The controller could not complete the required final workbook inspection. "
                                "Call inspect_workbook with no sheet_name now; do not claim completion. Error: "
                                + str(detail)
                            ),
                        })
                        continue
                else:
                    task.log_step("Final verification required: requesting a fresh workbook inspection.")
                    required_json = json.dumps(required_visual_sheets)
                    verification_request = (
                        "Before giving a final answer, call verify_task_completion with expected_sheets "
                        f"EXACTLY {required_json}. Do not substitute a partial list such as ['Sheet1']. "
                        "It must confirm every required sheet exists after the final workbook change. "
                        "Fix any missing sheets before trying the check again."
                    )
                    task.messages.append({
                        "role": "user",
                        "content": verification_request,
                    })
                    continue

            formula_audit = None
            formula_errors = []
            if requires_final_verification and has_attempted_action and has_final_inspection:
                # A successful final inspect_workbook already contains the
                # workbook-wide displayed-error scan. Reuse that exact live
                # evidence instead of issuing a second redundant COM call.
                formula_audit = (
                    _latest_workbook_wide_inspection(action_steps, last_workbook_change)
                    if not config.VISUAL_ONLY_MODE else None
                )
                if formula_audit is None:
                    formula_audit = _audit_workbook_formula_errors()
                task.last_formula_error_audit = formula_audit
                task.structured_steps.append({
                    "type": "formula_audit",
                    "result": formula_audit,
                    "status": "success" if formula_audit.get("verified") is True else "failed",
                })
                if formula_audit.get("verified") is not True:
                    task.log_step(
                        "Formula audit unavailable: "
                        + str(formula_audit.get("error", formula_audit.get("status", "no details")))
                    )
                formula_errors = [
                    error for error in formula_audit.get("formula_errors", [])
                    if isinstance(error, dict)
                ]
                if formula_errors and not task.formula_error_repair_requested:
                    task.formula_error_repair_requested = True
                    error_summary = _formula_error_summary(formula_errors)
                    task.log_step(
                        f"Formula audit found {len(formula_errors)} Excel error(s); requesting repair before completion."
                    )
                    task.messages.append({
                        "role": "user",
                        "content": (
                            "The automatic workbook-wide formula audit found Excel errors. Do not finish. "
                            "Inspect the affected sheets, correct each formula with insert_formula (never codegen), "
                            "then call inspect_workbook with NO sheet_name again. If you are not sure why a "
                            "formula errors (for example #NAME? from a function this Excel version lacks), "
                            "web_search the function and error first. Errors: "
                            + error_summary
                        ),
                    })
                    continue

            delivery_contract = None
            if (
                requires_final_verification
                and has_attempted_action
                and has_final_inspection
                and formula_audit is not None
                and formula_audit.get("verified") is True
            ):
                delivery_contract = _evaluate_workbook_delivery_contract(task, formula_audit)
                task.last_delivery_contract = delivery_contract
                task.structured_steps.append({
                    "type": "delivery_contract",
                    "result": delivery_contract,
                    "status": "success" if delivery_contract.get("verified") is True else "blocked",
                })
                if delivery_contract.get("verified") is not True and task.delivery_contract_repair_requests < 2:
                    task.delivery_contract_repair_requests += 1
                    task.log_step(
                        "Completion blocked: live workbook evidence is missing required deliverables. "
                        "Requesting a focused repair."
                    )
                    task.messages.append({
                        "role": "user",
                        "content": _delivery_contract_repair_request(delivery_contract),
                    })
                    continue

            requested_file_name = _requested_workbook_file_name(task.instruction)
            successful_named_save = any(
                index > last_workbook_change
                and step.get("tool_name") == "save_workbook"
                and step.get("status") == "success"
                and isinstance(step.get("result"), dict)
                and step["result"].get("verified") is True
                and str(step.get("result", {}).get("file_name") or "").casefold()
                    == str(requested_file_name or "").casefold()
                for index, step in enumerate(action_steps)
            )
            if (
                requested_file_name
                and delivery_contract is not None
                and delivery_contract.get("verified") is True
                and not successful_named_save
            ):
                if not task.final_save_requested:
                    task.final_save_requested = True
                    task.log_step("Final verification passed; requesting the one required named workbook save.")
                    task.messages.append({
                        "role": "user",
                        "content": (
                            "The required workbook check passed. Now call save_workbook exactly once with "
                            f"file_name='{requested_file_name}'. Do not use a different filename or any other save route."
                        ),
                    })
                    continue
                task.last_delivery_contract = {
                    "verified": False,
                    "status": "required_final_save_missing",
                    "missing": [f"workbook was not verified as saved with the requested filename: {requested_file_name}"],
                }

            task.is_done = True
            final_text = text_blocks[-1] if text_blocks else "The changes are in your workbook."
            if requires_final_verification and has_attempted_action and not has_final_inspection:
                final_text = _with_attention_list(final_text, [
                    "the final check of the workbook didn't complete, so I couldn't confirm the result"
                ])
            elif formula_audit is not None and formula_audit.get("verified") is not True:
                final_text = _with_attention_list(final_text, [
                    "I couldn't finish scanning every formula for errors"
                ])
            elif formula_errors:
                final_text = _with_attention_list(final_text, [
                    "some formulas still show Excel errors: " + _formula_error_summary(formula_errors)
                ])
            if layout_problems:
                final_text = _with_attention_list(final_text, layout_problems)
            # An unmet delivery contract is listed by the reality check below.
            task.final_response = _build_final_response_reality_check(task, final_text)
            task.chat_transcript.append({"role": "assistant", "text": task.final_response})

            unresolved = _unresolved_actions(task)
            if unresolved:
                failed_names = []
                for step in unresolved:
                    name = step.get("tool_name", "unknown")
                    if name not in failed_names:
                        failed_names.append(name)
                task.log_step(
                    "⚠️ Task stopped with unresolved failures: "
                    + ", ".join(failed_names)
                    + ". Do not treat this run as fully complete."
                )
            elif isinstance(task.last_delivery_contract, dict) and task.last_delivery_contract.get("verified") is False:
                task.log_step(
                    "⚠️ Task stopped incomplete: the final delivery contract was not satisfied. "
                    + "; ".join(str(item) for item in task.last_delivery_contract.get("missing", []))
                )
            elif formula_audit is not None and formula_audit.get("verified") is not True:
                task.log_step(
                    "⚠️ Task stopped incomplete: the workbook-wide formula audit was unavailable."
                )
            else:
                task.log_step("✅ Task complete.")
            break

        ordered_calls = _order_tool_calls_by_sheet_dependency(tool_calls)
        question_call = next((call for call in ordered_calls if _tool_call_name(call) == "ask_user"), None)
        if question_call is not None:
            # The model needs the user's answer before it can continue. Any
            # other call in the same turn is not run: the answer may change it.
            for other in ordered_calls:
                if other is not question_call:
                    providers.submit_tool_result(task, other, {
                        "verified": False, "status": "not_executed",
                        "error": "Not run: you asked the user a question in the same turn. Decide again after the answer.",
                    })
            _stop_for_user_answer(task, question_call)
            break

        prefetched = _prefetch_parallel_calls(task, ordered_calls)
        for tool_call in ordered_calls:
            if task.is_paused:
                task.log_step("Task paused before the next workbook action.")
                break
            # Handle both object (Gemini/Claude) and dict (OpenRouter) formats
            tool_name = _tool_call_name(tool_call)
            tool_input = providers.tool_input(tool_call)
            action_signature = json.dumps([tool_name, tool_input], sort_keys=True, default=str)

            if tool_name == "select_workbook":
                result = _select_workbook(task, tool_input, db, db_task_id)
                task.structured_steps.append({
                    "type": "action", "tool_name": tool_name, "execution_layer": "controller",
                    "input": tool_input, "result": result,
                    "status": "success" if result.get("verified") is True else "failed",
                })
                providers.submit_tool_result(task, tool_call, result)
                continue
            if task.workbook_choice_pending and not _usable_before_workbook_choice(tool_name):
                blocked = _workbook_on_demand(task, db, db_task_id)
                if blocked is not None:
                    providers.submit_tool_result(task, tool_call, blocked)
                    continue

            if config.VISUAL_ONLY_MODE:
                visual_actions = [
                    step for step in task.structured_steps
                    if step.get("type") == "action" and step.get("tool_name") in VISUAL_TOOL_NAMES
                ]
                if len(visual_actions) >= config.MAX_VISUAL_ACTIONS_PER_TASK:
                    task.log_step("Visual action limit reached; stopping to protect the workbook from repeated input.")
                    task.is_done = True
                    task.final_response = "INCOMPLETE: Xelora stopped because the visual action limit was reached before the task could be verified."
                    task.chat_transcript.append({"role": "assistant", "text": task.final_response})
                    break

                if tool_name not in READ_ONLY_TOOL_NAMES and action_signature in task.successful_visual_actions:
                    result = {
                        "verified": True,
                        "status": "already_completed",
                        "verification_note": "This exact Excel action already succeeded in this task and was skipped.",
                    }
                    task.structured_steps.append({
                        "type": "action", "tool_name": tool_name, "execution_layer": "duplicate_guard",
                        "input": tool_input, "result": result, "status": "success",
                    })
                    providers.submit_tool_result(task, tool_call, result)
                    continue

            tool_spec = get_tool_spec(tool_name, visual_tool_names=VISUAL_TOOL_NAMES)
            policy_decision = decide_action(
                tool_spec,
                planning_only=task.awaiting_approval,
                tool_input=tool_input,
                file_access_authorized=bool(getattr(task, "has_authenticated_user", False)),
            )
            audit.record(
                "tool_decision", task_user=task.user_id, tool=tool_name,
                layer=tool_spec.execution_layer if tool_spec else None,
                risk=tool_spec.risk.value if tool_spec else None,
                allowed=policy_decision.allowed, decision=policy_decision.status,
                reason=policy_decision.reason, input=tool_input,
            )
            if not policy_decision.allowed:
                result = {
                    "verified": False,
                    "status": policy_decision.status,
                    "error": policy_decision.reason,
                }
                task.structured_steps.append({
                    "type": "action", "tool_name": tool_name, "execution_layer": "approval_gate",
                    "input": tool_input, "result": result, "status": "awaiting_approval" if policy_decision.needs_user else "blocked",
                })
                providers.submit_tool_result(task, tool_call, result)
                continue

            if _pending_formula_repair_blocks_action(task, tool_name, tool_input):
                pending = task.pending_formula_repair or {}
                result = {
                    "verified": False,
                    "status": "formula_repair_required",
                    "error": (
                        f"Formula verification failed on '{pending.get('sheet_name')}' "
                        f"at {pending.get('cell')}. Do not create or edit another worksheet yet. "
                        "Inspect the affected sheet, repair the formula or its source data there, "
                        "then run inspect_workbook to confirm it has no Excel formula errors."
                    ),
                    "failed_formula": pending,
                }
                task.log_step(
                    f"Blocked {tool_name}: formula repair is still required on "
                    f"{pending.get('sheet_name')} before dependent work can continue."
                )
                task.structured_steps.append({
                    "type": "action", "tool_name": tool_name, "execution_layer": "formula_repair_guard",
                    "input": tool_input, "result": result, "status": "blocked",
                })
                providers.submit_tool_result(task, tool_call, result)
                continue

            if (
                tool_name not in _OBSERVATION_TOOL_NAMES
                and action_signature in task.successful_action_signatures
            ):
                result = {
                    "verified": True,
                    "status": "already_completed",
                    "verification_note": (
                        "This exact Excel action already succeeded in this task, so it was skipped "
                        "to avoid repeating the same workbook change."
                    ),
                }
                task.log_step(f"Skipping repeated successful action: {tool_name}.")
                task.structured_steps.append({
                    "type": "action", "tool_name": tool_name, "execution_layer": "duplicate_guard",
                    "input": tool_input, "result": result, "status": "success",
                })
                providers.submit_tool_result(task, tool_call, result)
                continue

            # A failed workbook action may leave Excel in an unknown partial
            # state. Until that state is read back, do not let a later tool
            # call write elsewhere in the workbook merely because the model
            # continued generating calls. The read-only inspection itself is
            # still allowed so the task can recover rather than looking stuck.
            active_recovery = task.recovery_state or {}
            if (
                active_recovery.get("phase") in {"inspecting_failure", "retry_pending"}
                and tool_name not in _OBSERVATION_TOOL_NAMES
            ):
                # Calls the model made in the same turn as the failure were
                # requested before it could see the failure. Block them, but
                # do not count them as the model skipping the inspection;
                # only a later turn that still ignores it counts.
                if getattr(task, "recovery_set_at_step", None) != model_turns:
                    task.recovery_guard_block_count += 1
                result = {
                    "verified": False,
                    "status": "recovery_inspection_required",
                    "error": (
                        "The prior Excel action was not verified. Inspect the workbook or popup "
                        "state before attempting another workbook change."
                    ),
                    "blocked_action": tool_name,
                }
                task.log_step(
                    f"Recovery guard blocked {tool_name}; waiting for a read-only workbook or popup inspection."
                )
                task.structured_steps.append({
                    "type": "action", "tool_name": tool_name, "execution_layer": "recovery_guard",
                    "input": tool_input, "result": result, "status": "blocked",
                })
                providers.submit_tool_result(task, tool_call, result)
                if task.recovery_guard_block_count >= 2:
                    task.set_recovery_state(
                        "needs_user_action",
                        "Recovery stopped: the model did not request the required workbook inspection, so Xelora will not keep retrying blocked Excel writes.",
                        tool_name=active_recovery.get("tool_name"),
                        safe_to_continue=False,
                    )
                    task.is_done = True
                    task.final_response = (
                        "INCOMPLETE: Xelora stopped after the model repeatedly skipped the required "
                        "read-only workbook inspection following an unverified Excel action."
                    )
                    task.chat_transcript.append({"role": "assistant", "text": task.final_response})
                continue

            if config.VISUAL_ONLY_MODE and tool_name == "verify_task_completion":
                required_sheets = list(getattr(task, "required_visual_sheet_names", []) or [])
                supplied_sheets = tool_input.get("expected_sheets")
                if (
                    required_sheets
                    and _normalised_sheet_names(supplied_sheets) != _normalised_sheet_names(required_sheets)
                ):
                    result = {
                        "verified": False,
                        "status": "required_sheet_verification_mismatch",
                        "error": (
                            "This structured workbook must be verified against the exact requested sheet list: "
                            + json.dumps(required_sheets)
                            + ". Do not verify a partial or substituted list."
                        ),
                        "required_sheets": required_sheets,
                    }
                    task.log_step("Blocked a partial worksheet-completion check.")
                    task.structured_steps.append({
                        "type": "action", "tool_name": tool_name,
                        "execution_layer": "required_sheet_verification_guard",
                        "input": tool_input, "result": result, "status": "blocked",
                    })
                    providers.submit_tool_result(task, tool_call, result)
                    continue

            if config.VISUAL_ONLY_MODE and tool_name == "create_sheet":
                next_required_sheet = _next_required_visual_sheet(task)
                supplied_sheet_name = " ".join(str(tool_input.get("sheet_name", "")).split())
                if (
                    next_required_sheet
                    and supplied_sheet_name.casefold() != next_required_sheet.casefold()
                ):
                    result = {
                        "verified": False,
                        "status": "worksheet_order_guard",
                        "error": (
                            f"Do not create '{supplied_sheet_name or 'an unnamed sheet'}' yet. "
                            f"First create and verify the required worksheet '{next_required_sheet}'. "
                            "Do not move to a later sheet after a sheet-creation failure."
                        ),
                        "next_required_sheet": next_required_sheet,
                    }
                    task.log_step(
                        f"Blocked out-of-order worksheet creation; '{next_required_sheet}' is not verified yet."
                    )
                    task.structured_steps.append({
                        "type": "action", "tool_name": tool_name,
                        "execution_layer": "worksheet_order_guard",
                        "input": tool_input, "result": result, "status": "blocked",
                    })
                    providers.submit_tool_result(task, tool_call, result)
                    continue

            if _is_visual_save_attempt(tool_name, tool_input):
                required_file_name = _requested_workbook_file_name(task.instruction)
                supplied_file_name = str(tool_input.get("file_name", "")).strip()
                if required_file_name and supplied_file_name.casefold() != required_file_name.casefold():
                    result = {
                        "verified": False,
                        "status": "required_filename_mismatch",
                        "error": (
                            f"The user requested the final filename '{required_file_name}'. "
                            "Use save_workbook with that exact file_name after completion verification."
                        ),
                    }
                    task.log_step("Blocked a save that did not use the requested filename.")
                    task.structured_steps.append({
                        "type": "action", "tool_name": tool_name,
                        "execution_layer": "required_filename_guard",
                        "input": tool_input, "result": result, "status": "blocked",
                    })
                    providers.submit_tool_result(task, tool_call, result)
                    continue

            if not config.VISUAL_ONLY_MODE and _is_visual_save_attempt(tool_name, tool_input):
                contract = getattr(task, "delivery_contract", {}) or {}
                structured_build = bool(
                    contract.get("required_sheet_names")
                    or contract.get("required_table_names")
                    or contract.get("requires_formula_evidence")
                    or contract.get("required_chart_count")
                )
                if structured_build and not task.final_save_requested:
                    result = {
                        "verified": False,
                        "status": "save_deferred_until_delivery_verification",
                        "error": (
                            "Do not save this structured workbook yet. Complete the requested sheets, data, "
                            "tables, formulas, and charts; then let the final inspection and delivery contract "
                            "pass before the one final save_workbook action."
                        ),
                    }
                    task.log_step("Blocked an early save; final workbook evidence is still required.")
                    task.structured_steps.append({
                        "type": "action", "tool_name": tool_name, "execution_layer": "save_order_guard",
                        "input": tool_input, "result": result, "status": "blocked",
                    })
                    providers.submit_tool_result(task, tool_call, result)
                    continue

            if (
                config.VISUAL_ONLY_MODE
                and _is_visual_save_attempt(tool_name, tool_input)
                and not _visual_save_is_ready(task)
            ):
                result = {
                    "verified": False,
                    "status": "save_deferred_until_verification",
                    "error": (
                        "Do not save yet. Complete all requested work, then call "
                        "verify_task_completion after the last workbook change before the one final save_workbook call."
                    ),
                }
                task.log_step("Blocked an early save; final workbook verification is still required.")
                task.structured_steps.append({
                    "type": "action", "tool_name": tool_name, "execution_layer": "save_order_guard",
                    "input": tool_input, "result": result, "status": "blocked",
                })
                providers.submit_tool_result(task, tool_call, result)
                continue

            if (
                not config.VISUAL_ONLY_MODE
                and tool_spec is not None
                and tool_spec.execution_layer in {"skill", "codegen", "visual", "workspace_import"}
                and tool_name not in VISUAL_TOOL_NAMES
                and _is_workbook_tool(tool_name)
            ):
                _show_target_in_excel(task, tool_name, tool_input)

            task.log_step(f"⏳ Running: {tool_name} {tool_input}")

            try:
                pre_check = {"status": "clean"}
                if tool_spec is not None and _is_workbook_tool(tool_name) and tool_spec.execution_layer in {"skill", "codegen", "visual", "workspace_import"}:
                    from vision.ui_control import handle_blocking_dialogs, _get_agent_excel_window
                    try:
                        win = _get_agent_excel_window()
                        if win and win.handle:
                            pre_check = handle_blocking_dialogs(win.handle)
                            if pre_check.get("status") == "handled":
                                task.log_step("Safely dismissed a classified stale Excel dialog before the next action.")
                            elif pre_check.get("status") in {"popup_requires_workflow", "popup_requires_attention"}:
                                task.log_step(
                                    "Excel popup identified before the next action: "
                                    + json.dumps(pre_check.get("popups", []), default=str)[:900]
                                )
                    except Exception:
                        pre_check = {"status": "clean"}

                popup_actions = {"inspect_popup", "parse_screen", "click_popup_button", "click_popup_control", "set_popup_text", "save_workbook"}
                is_table_completion = (
                    tool_name in {"execute_excel_shortcut", "press_shortcut"}
                    and str(tool_input.get("shortcut_name", "")).strip().lower() == "insert_table"
                )
                complete_delayed_table = _has_pending_create_table_completion(
                    task, pre_check.get("popups", [])
                )
                if complete_delayed_table:
                    from vision import ui_control
                    task.log_step(
                        "Completing the valid Create Table dialog that this task opened after Excel exposed it late."
                    )
                    result = ui_control.create_excel_table()
                    execution_layer, generated_code = "visual_popup_recovery", None
                elif (
                    pre_check.get("status") in {"popup_requires_workflow", "popup_requires_attention"}
                    and tool_name not in popup_actions
                    and not is_table_completion
                ):
                    result = {
                        "verified": False,
                        "status": "popup_gate",
                        "error": (
                            "A classified Excel popup is open. Inspect it and use click_popup_button "
                            "with one visible, policy-approved label before resuming worksheet input. "
                            "If its title is Create Table, click its exact visible OK button; do not send Enter, "
                            "Escape, or find_and_click."
                        ),
                        "popups": pre_check.get("popups", []),
                    }
                    execution_layer, generated_code = "popup_gate", None
                elif task.identical_failures.get(action_signature, 0) >= MAX_IDENTICAL_FAILURES:
                    result = {
                        "verified": False, "status": "repeated_failure_blocked",
                        "error": (
                            f"This exact call has already failed {MAX_IDENTICAL_FAILURES} times, so it was not "
                            "run again. Change the approach: different arguments, another tool, or a "
                            "narrower step. If the request cannot be done, say so in the final answer."
                        ),
                    }
                    execution_layer, generated_code = "loop_guard", None
                elif id(tool_call) in prefetched:
                    result, execution_layer, generated_code = prefetched.pop(id(tool_call))
                else:
                    with _heartbeat(task, _action_label(tool_name)):
                        result, execution_layer, generated_code = dispatch_action(
                            tool_name, tool_input, workbook_name=task.workbook_name,
                            excel_app_pid=task.excel_app_pid,
                            user_id=task.user_id,
                            file_access_authorized=bool(getattr(task, "has_authenticated_user", False)),
                            cua_observed_targets=task.cua_observed_targets,
                        )
                if _is_user_busy_failure(result):
                    task.live_status = "Waiting for you to finish what you're doing in another window"
                    task.log_step("The person is using another window; the same step will be retried shortly.")
                    task._turns_without_progress = 0  # waiting for the user is not a stall
                    _time.sleep(3)  # give them a moment to finish before the same step is tried again
                elif (isinstance(result, dict) and result.get("verified") is False
                        and result.get("status") != "repeated_failure_blocked"):
                    task.identical_failures[action_signature] = task.identical_failures.get(action_signature, 0) + 1
                    # A failed step means the request is harder than it looked:
                    # use the full reasoning setup from here on.
                    task.escalated = True
                status = "success"
                if (
                    tool_name == "cua__get_window_state"
                    and isinstance(result, dict)
                    and result.get("verified") is True
                ):
                    from vision.cua_driver import target_of
                    observed = target_of(tool_input if isinstance(tool_input, dict) else {})
                    if observed is not None:
                        task.cua_observed_targets.add(observed)
                if tool_name == "cua__verify_state" and isinstance(result, dict) and result.get("verified") is True:
                    from vision.cua_driver import target_of
                    # Normalised (pid, window_id): the model may send ids as
                    # numbers in one call and numeric strings in the next.
                    verify_target = (target_of(tool_input), tool_input.get("target"))
                    for prior_step in reversed(task.structured_steps):
                        if prior_step.get("type") == "action" and str(prior_step.get("tool_name", "")).startswith("cua__") and prior_step.get("tool_name") not in _OBSERVATION_TOOL_NAMES:
                            prior_input = prior_step.get("input") if isinstance(prior_step.get("input"), dict) else {}
                            prior_target = (target_of(prior_input), prior_input.get("target"))
                            prior_result = prior_step.get("result")
                            if isinstance(prior_result, dict) and prior_result.get("status") == "action_dispatched" and verify_target == prior_target and any(verify_target):
                                prior_result["verified"] = True
                                prior_result["verification_note"] = "A subsequent Cua verify_state call confirmed predicates for the same target window."
                            break
                is_failure = isinstance(result, dict) and result.get("verified") is False

                if is_failure and _HAS_WINDOW_SAFETY and tool_spec is not None and _is_workbook_tool(tool_name) and tool_spec.execution_layer in {"skill", "codegen", "visual", "workspace_import"}:
                    try:
                        win = _get_agent_excel_window()
                        if win and win.handle:
                            post_check = handle_blocking_dialogs(win.handle)
                            if post_check.get("status") == "handled":
                                task.log_step("Safely dismissed a classified Excel error after the action.")
                                result["interceptor_note"] = "A classified stale Excel dialog was dismissed after the action."
                            elif post_check.get("status") in {"popup_requires_workflow", "popup_requires_attention"}:
                                result["popup_note"] = post_check.get("popups", [])
                    except Exception:
                        pass

            except Exception as e:
                result = {"error": str(e), "verified": False}
                execution_layer, generated_code = "error", None
                status = "success"  # placeholder, corrected by the shared block below
                is_failure = True

            fallback_being_executed = (
                task.pending_codegen_fallback
                if tool_name == "run_excel_code"
                else None
            )

            if is_failure:
                _adopt_recovered_workbook_identity(task, result, db, db_task_id)
                if (
                    tool_name == "insert_formula"
                    and isinstance(result, dict)
                    and result.get("status") in _FORMULA_REPAIR_FAILURE_STATUSES
                ):
                    task.pending_formula_repair = {
                        "sheet_name": tool_input.get("sheet_name"),
                        "cell": tool_input.get("cell"),
                        "formula": tool_input.get("formula"),
                        "status": result.get("status"),
                        "formula_rewritten": False,
                    }
                    task.log_step(
                        "Formula verification failed; downstream worksheet changes are paused until "
                        f"'{tool_input.get('sheet_name')}' is repaired and audited."
                    )
                result.setdefault(
                    "recovery_options",
                    recovery_options(tool_name, execution_layer, result),
                )
                _add_research_hint(task, tool_name, result)
                task.log_step(f"⚠️ Not verified: {tool_name} -> {result.get('verification_note', result.get('error', 'no details'))}")
                if _is_workbook_tool(tool_name):
                    # Only a failed workbook action leaves Excel in an unknown state.
                    task.set_recovery_state(
                        "inspecting_failure",
                        "Recovering safely: Excel changes are paused while Xelora checks the failed action and selects a verified next step.",
                        tool_name=tool_name,
                        safe_to_continue=False,
                    )
                    # The model asked for the rest of this turn's calls before it
                    # could see this failure; remember the turn (see the guard).
                    task.recovery_set_at_step = model_turns
                workbook_lost = _is_lost_task_workbook(result)
                if workbook_lost:
                    reopened = _recover_closed_owned_workbook(task)
                    if reopened.get("verified") is True:
                        result.update({
                            key: value for key, value in reopened.items()
                            if key in {"workbook_recovered", "workbook_name", "excel_app_pid", "file_path", "recovery_reason"}
                        })
                        _adopt_recovered_workbook_identity(task, result, db, db_task_id)
                        _keep_excel_visible(task)
                        status = "retried"
                        task.set_recovery_state(
                            "retry_pending",
                            "Excel was closed, so Xelora reopened its own saved workbook and will inspect it before continuing.",
                            tool_name=tool_name,
                            safe_to_continue=False,
                        )
                        task.log_step(
                            "Excel window closed. Reopened the same saved Xelora workbook once; "
                            "the interrupted action will be inspected before any retry."
                        )
                    else:
                        status = "failed"
                        task.set_recovery_state(
                            "needs_user_action",
                            "Recovery stopped: the Excel window bound to this task is no longer available. Keep the intended workbook open, then start a new task.",
                            tool_name=tool_name,
                            safe_to_continue=False,
                        )
                        task.log_step(
                            "Excel window lost. Stopping this task without sending recovery shortcuts or opening another workbook."
                        )
                elif not _is_user_busy_failure(result) and _should_schedule_codegen_fallback(tool_name, result, execution_layer):
                    _schedule_codegen_fallback(task, tool_name, tool_input, result)
                    status = "fallback_pending"
                    task.set_recovery_state(
                        "fallback_pending",
                        "Recovering safely: the original action was not verified. Xelora will try one focused alternative and verify the workbook before continuing.",
                        tool_name=tool_name,
                        safe_to_continue=False,
                    )
                    task.log_step(
                        f"🧩 Skill '{tool_name}' could not verify the change; "
                        "escalating this same goal to code generation."
                    )
                else:
                    retry_key = _action_recovery_key(tool_name, tool_input) or action_signature
                    retries_so_far = task.retry_counts.get(retry_key, 0)
                    user_busy = _is_user_busy_failure(result)
                    if user_busy or retries_so_far < config.MAX_RETRIES_PER_ACTION:
                        if not user_busy:
                            task.retry_counts[retry_key] = retries_so_far + 1
                        status = "retried"
                        task.set_recovery_state(
                            "retry_pending",
                            "Recovering safely: Xelora is reviewing the workbook result before deciding whether one compatible retry is safe.",
                            tool_name=tool_name,
                            safe_to_continue=False,
                        )
                        task.log_step(f"🔁 Letting the AI decide whether to retry (attempt {retries_so_far + 1}).")
                    else:
                        status = "failed"
                        task.set_recovery_state(
                            "needs_user_action",
                            "Recovery stopped: this action could not be verified after the allowed attempts. Xelora will not continue dependent Excel changes blindly.",
                            tool_name=tool_name,
                            safe_to_continue=False,
                        )
                        task.log_step(f"❌ Giving up on {tool_name} after {config.MAX_RETRIES_PER_ACTION} attempts.")
            else:
                task.log_step(f"✅ Done: {tool_name} ({execution_layer}) -> {result}")

                pending = getattr(task, "pending_formula_repair", None)
                if (
                    isinstance(pending, dict)
                    and tool_name == "insert_formula"
                    and str(tool_input.get("sheet_name") or "").strip().casefold()
                    == str(pending.get("sheet_name") or "").strip().casefold()
                ):
                    pending["formula_rewritten"] = True
                    task.log_step(
                        "Formula repair was written. A clean workbook inspection is still required "
                        "before work can move to another sheet."
                    )
                if _formula_repair_audit_passed(task, tool_name, tool_input, result):
                    task.pending_formula_repair = None
                    task.log_step("Formula repair audit passed; dependent workbook work may continue.")

            task.structured_steps.append({
                "type": "action", "tool_name": tool_name, "execution_layer": execution_layer,
                "input": tool_input, "result": result, "status": status,
            })

            if status == "success" and isinstance(result, dict) and result.get("verified") is True:
                if tool_name == "create_sheets":
                    _record_created_sheets_in_delivery_contract(task, result, tool_input)
                if fallback_being_executed:
                    _mark_codegen_fallback_recovered(task, fallback_being_executed)
                    task.clear_recovery_state(
                        "A focused alternative completed and the workbook change was verified."
                    )
                elif task.recovery_state and task.recovery_state.get("phase") in {
                    "inspecting_failure", "retry_pending"
                } and tool_name in _OBSERVATION_TOOL_NAMES:
                    task.recovery_guard_block_count = 0
                    task.set_recovery_state(
                        "alternative_selection",
                        "Recovery check complete: Xelora has current workbook evidence and is selecting one compatible next step.",
                        tool_name=task.recovery_state.get("tool_name"),
                        safe_to_continue=False,
                    )
                elif task.recovery_state and task.recovery_state.get("phase") == "alternative_selection":
                    task.clear_recovery_state(
                        "The alternate action completed and its workbook result was verified."
                    )
                _mark_prior_action_recovered(task, tool_name, tool_input)
                _adopt_workbook_from_result(task, result, db, db_task_id)
                if tool_name not in _OBSERVATION_TOOL_NAMES:
                    task.successful_action_signatures.add(action_signature)
                if tool_name not in _OBSERVATION_TOOL_NAMES | _VISUAL_SAVE_TOOL_NAMES:
                    # Any verified edit invalidates an earlier completion
                    # check. A later final response must obtain fresh proof.
                    task.final_verification_requested = False
                    task.final_save_requested = False
                    task.last_delivery_contract = None
                    task.delivery_contract_repair_requests = 0
                if _is_workbook_tool(tool_name):
                    _keep_excel_visible(task)
                    _show_verified_result_in_excel(task, tool_name, tool_input, result)
                    _capture_visual_checkpoint(task, tool_name)

            if config.VISUAL_ONLY_MODE and status == "success" and tool_name not in READ_ONLY_TOOL_NAMES:
                task.successful_visual_actions.add(action_signature)

            audit.record(
                "tool_result", task_user=task.user_id, tool=tool_name, layer=execution_layer,
                step_status=status, result=audit.result_summary(result),
            )
            if db is not None and db_task_id is not None:
                _log_action_to_db(db, db_task_id, tool_name, tool_input, execution_layer, generated_code, result, status)

            providers.submit_tool_result(task, tool_call, result)

            if is_failure and _is_lost_task_workbook(result) and result.get("workbook_recovered") is not True:
                task.is_done = True
                task.final_response = (
                    "INCOMPLETE: The workbook bound to this task became unavailable. "
                    "Xelora stopped safely and did not try another workbook, code generation, or shortcuts. "
                    "Keep the intended workbook open, then start a new task."
                )
                task.chat_transcript.append({"role": "assistant", "text": task.final_response})
                break

            # The fallback is a one-shot recovery attempt. A successful
            # attempt marks the original skill recovered above; a failed one
            # remains visibly unresolved rather than trapping the task in an
            # endless forced-codegen loop.
            if fallback_being_executed:
                task.pending_codegen_fallback = None

        # VISUAL-MODE COMPLETION GUARD. A direct-action request ("click the
        # Insert tab") is done as soon as that action actually succeeded -
        # but nothing in the loop stopped the model from re-parsing and
        # re-clicking the finished action forever. The visual system prompt
        # already tells the model to stop after one action; this enforces it
        # at the loop level. Tasks that began in planning mode (multi-step
        # plan awaiting approval) are not affected - once approved they run
        # the full plan.
        if (config.VISUAL_ONLY_MODE and task.started_in_execution_mode
                and _is_one_step_navigation_request(task.instruction)):
            turn_steps = task.structured_steps[-len(tool_calls):]
            succeeded_actions = [
                step.get("tool_name")
                for step in turn_steps
                if step.get("type") == "action"
                and step.get("status") == "success"
                and step.get("tool_name") not in ("take_screenshot", "parse_screen")
                and isinstance(step.get("result"), dict)
                and step["result"].get("verified") is True
            ]
            if succeeded_actions:
                task.log_step("✅ Requested action completed - stopping.")
                task.is_done = True
                completed = ", ".join(dict.fromkeys(succeeded_actions))
                task.final_response = f"Done - completed: {completed}."
                task.chat_transcript.append({"role": "assistant", "text": task.final_response})
                break

        steps_taken += 1

    # Post-task verification using vision
    if task.is_done and config.VISUAL_ONLY_MODE:
        try:
            from vision.task_verifier import verify_excel_task
            task.log_step("🔍 Running post-task verification...")
            verification = verify_excel_task(task.instruction)
            
            if verification.get("overall_status") == "verified":
                task.log_step("✅ Visible Excel end-state evidence collected.")
            else:
                retry_suggestion = verification.get("retry_suggestion", "Unknown issue")
                task.log_step(f"⚠️ Verification found issues: {retry_suggestion}")
                # Don't mark as failed - just log the issues
        except Exception as e:
            task.log_step(f"⚠️ Verification skipped: {e}")

    return task
