"""
agent/usage.py
Token accounting, spending caps and rate limits for model calls.

Three layers stop a bug or a runaway loop from draining the API account:

* per task   - TASK_TOKEN_BUDGET: the agent loop stops cleanly at the cap;
* per user   - USER_DAILY_TOKEN_BUDGET and RELAY_MAX_CALLS_PER_MINUTE, enforced
               by the model relay that every Xelora Desktop call goes through;
* overall    - GLOBAL_DAILY_TOKEN_BUDGET across all users.

An alert is logged (and emailed to BUDGET_ALERT_EMAIL when set) the first time
a day's usage passes BUDGET_ALERT_FRACTION of a daily cap. The provider's own
dashboard limits remain the last line of defence; see docs/OPTIMISATION.md.

Counters live in memory and reset at midnight UTC. That is deliberate: a cap
is a safety net against runaway spending, not billing, and needs no database.
"""
from __future__ import annotations

import logging
import threading
import time
from collections import defaultdict, deque
from datetime import datetime, timezone

import config

logger = logging.getLogger(__name__)

_lock = threading.Lock()
_day = ""
_user_tokens: dict[int, int] = defaultdict(int)
_global_tokens = 0
_alerted: set[str] = set()
_calls: dict[int, deque] = defaultdict(deque)


class BudgetExceeded(RuntimeError):
    """A spending cap was reached; the message is safe to show to the user."""

    code = "budget_exceeded"


class RateLimited(BudgetExceeded):
    """Too many calls in a minute: temporary, worth retrying after a pause."""

    code = "rate_limited"


def _today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _roll_day() -> None:
    global _day, _global_tokens
    today = _today()
    if today != _day:
        _day = today
        _user_tokens.clear()
        _global_tokens = 0
        _alerted.clear()


def total_tokens(usage: dict) -> int:
    return int(usage.get("input_tokens") or 0) + int(usage.get("output_tokens") or 0)


def check_daily(user_id: int | None) -> None:
    """Raise BudgetExceeded when today's cap for this user, or overall, is used up."""
    with _lock:
        _roll_day()
        if config.GLOBAL_DAILY_TOKEN_BUDGET and _global_tokens >= config.GLOBAL_DAILY_TOKEN_BUDGET:
            raise BudgetExceeded(
                "Xelora has reached today's AI usage limit. It resets at midnight UTC; please try again then."
            )
        if (user_id is not None and config.USER_DAILY_TOKEN_BUDGET
                and _user_tokens[user_id] >= config.USER_DAILY_TOKEN_BUDGET):
            raise BudgetExceeded(
                "You've reached today's AI usage limit for your account. It resets at midnight UTC."
            )


def check_rate(user_id: int) -> None:
    """Raise BudgetExceeded when a user makes more model calls per minute than allowed."""
    limit = config.RELAY_MAX_CALLS_PER_MINUTE
    if not limit:
        return
    now = time.monotonic()
    with _lock:
        window = _calls[user_id]
        while window and now - window[0] > 60:
            window.popleft()
        if len(window) >= limit:
            raise RateLimited("Too many AI requests in a short time; slowing down for a moment.")
        window.append(now)


def record(user_id: int | None, usage: dict) -> None:
    """Add one call's tokens to today's totals and alert near a cap."""
    tokens = total_tokens(usage)
    if tokens <= 0:
        return
    global _global_tokens
    alerts = []
    with _lock:
        _roll_day()
        _global_tokens += tokens
        if user_id is not None:
            _user_tokens[user_id] += tokens
        alerts += _crossed("global", _global_tokens, config.GLOBAL_DAILY_TOKEN_BUDGET)
        if user_id is not None:
            alerts += _crossed(f"user {user_id}", _user_tokens[user_id], config.USER_DAILY_TOKEN_BUDGET)
    for alert in alerts:
        _send_alert(alert)


def _crossed(scope: str, used: int, cap: int) -> list[str]:
    if not cap or used < cap * config.BUDGET_ALERT_FRACTION or scope in _alerted:
        return []
    _alerted.add(scope)
    return [f"AI usage alert: {scope} has used {used:,} of its {cap:,} daily tokens ({used / cap:.0%})."]


def _send_alert(message: str) -> None:
    logger.warning(message)
    if not config.BUDGET_ALERT_EMAIL:
        return
    try:
        import emailer

        if emailer.configured():
            emailer.send_email(config.BUDGET_ALERT_EMAIL, "Xelora AI usage alert", "AI usage alert", [message])
    except Exception:
        logger.exception("Could not email the AI usage alert")


def usage_today(user_id: int | None = None) -> dict:
    with _lock:
        _roll_day()
        return {
            "day": _day,
            "global_tokens": _global_tokens,
            "user_tokens": _user_tokens.get(user_id, 0) if user_id is not None else None,
        }


def usage_from_response(provider: str, data: dict) -> dict:
    """Token counts from any relayed provider's response body."""
    if not isinstance(data, dict):
        return {}
    if provider == "gemini":
        meta = data.get("usageMetadata") or {}
        return {"input_tokens": int(meta.get("promptTokenCount") or 0),
                "output_tokens": int(meta.get("candidatesTokenCount") or 0)}
    usage = data.get("usage") or {}
    if not isinstance(usage, dict):
        return {}
    if provider == "openrouter":
        return {"input_tokens": int(usage.get("prompt_tokens") or 0),
                "output_tokens": int(usage.get("completion_tokens") or 0)}
    if provider == "anthropic":
        return {"input_tokens": int(usage.get("input_tokens") or 0)
                + int(usage.get("cache_read_input_tokens") or 0)
                + int(usage.get("cache_creation_input_tokens") or 0),
                "output_tokens": int(usage.get("output_tokens") or 0)}
    details = usage.get("input_tokens_details") or {}
    return {"input_tokens": int(usage.get("input_tokens") or 0),
            "cached_tokens": int(details.get("cached_tokens") or 0),
            "output_tokens": int(usage.get("output_tokens") or 0)}
