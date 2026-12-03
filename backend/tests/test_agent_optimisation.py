"""Cost, speed and reliability optimisations of the agent's model calls."""

import json
import threading
import time
import unittest
from unittest.mock import patch

import config
from agent import core, openai_responses as oai, providers, usage


class _Response:
    def __init__(self, status_code=200, body=None, headers=None):
        self.status_code = status_code
        self._body = body or {}
        self.text = json.dumps(self._body)
        self.headers = headers or {}

    def json(self):
        return self._body


def _ok(text="Done.", **usage_counts):
    return _Response(200, {
        "status": "completed", "model": "gpt-main",
        "output": [{"type": "message", "role": "assistant",
                    "content": [{"type": "output_text", "text": text}]}],
        "usage": {"input_tokens": usage_counts.get("input", 100), "output_tokens": usage_counts.get("output", 10),
                  "input_tokens_details": {"cached_tokens": usage_counts.get("cached", 0)}},
    })


def _settings(**extra):
    values = dict(
        OPENAI_API_KEY="sk-test", OPENAI_MODEL_CHAIN=["gpt-main", "gpt-backup"], OPENAI_STORE=False,
        OPENAI_REASONING_EFFORT="medium", OPENAI_MAX_TOOLS=128, OPENAI_TRANSIENT_RETRIES=2,
        OPENAI_BASE_URL="https://api.openai.com/v1", TASK_TOKEN_BUDGET=0, USER_DAILY_TOKEN_BUDGET=0,
        GLOBAL_DAILY_TOKEN_BUDGET=0, OPENAI_SIMPLE_TASK_MODEL="", OPENAI_SIMPLE_TASK_REASONING_EFFORT="low",
    )
    values.update(extra)
    return patch.multiple(config, **values)


class RetryTests(unittest.TestCase):
    def test_rate_limit_is_retried_on_the_same_model_with_backoff(self):
        replies = [_Response(429, {"error": {"message": "slow down", "code": "rate_limit_exceeded"}},
                             headers={"retry-after": "0.01"}), _ok("Sorted.")]
        models = []

        def post(url, headers=None, json=None, timeout=None):
            models.append(json["model"])
            return replies.pop(0)

        with _settings(), patch("requests.post", post), patch("time.sleep") as sleep:
            _, texts, _ = providers.call_openai(core.AgentTask("Sort the data."), "SYSTEM")
        self.assertEqual(["Sorted."], texts)
        self.assertEqual(["gpt-main", "gpt-main"], models, "retried the same model, no failover")
        sleep.assert_called_once()

    def test_exhausted_quota_is_not_retried(self):
        quota = _Response(429, {"error": {"message": "no credit", "code": "insufficient_quota"}})
        calls = []

        def post(url, headers=None, json=None, timeout=None):
            calls.append(1)
            return quota

        with _settings(OPENAI_MODEL_CHAIN=["gpt-main"]), patch("requests.post", post), patch("time.sleep"):
            with self.assertRaises(oai.OpenAIError):
                providers.call_openai(core.AgentTask("Sort the data."), "SYSTEM")
        self.assertEqual(1, len(calls))


class ContextTrimTests(unittest.TestCase):
    def test_old_tool_results_are_shortened_and_recent_ones_kept(self):
        items = []
        for n in range(5):
            items.append({"type": "function_call", "call_id": f"c{n}", "name": "read_range", "arguments": "{}"})
            items.append({"type": "function_call_output", "call_id": f"c{n}", "output": "x" * 5000})
        trimmed = oai.compact_old_tool_outputs(items, keep_recent=2, max_chars=100)
        outputs = [item["output"] for item in trimmed if item["type"] == "function_call_output"]

        self.assertTrue(all(len(out) < 300 and "shortened" in out for out in outputs[:3]))
        self.assertEqual(["x" * 5000] * 2, outputs[3:])
        self.assertEqual(5000, len(items[1]["output"]), "the stored history is not modified")

    def test_trimming_is_stable_between_turns_for_prompt_caching(self):
        items = [{"type": "function_call_output", "call_id": f"c{n}", "output": "y" * 3000} for n in range(6)]
        first = oai.compact_old_tool_outputs(items[:5], keep_recent=2, max_chars=100)
        second = oai.compact_old_tool_outputs(items, keep_recent=2, max_chars=100)
        self.assertEqual(first[:3], second[:3])


class ModelChoiceTests(unittest.TestCase):
    def test_simple_requests_use_the_light_setup_until_a_step_fails(self):
        task = core.AgentTask("Make row 1 bold")
        task.simple_request = core._is_simple_request(task.instruction)
        with _settings(OPENAI_SIMPLE_TASK_MODEL="gpt-mini"):
            self.assertEqual((["gpt-mini", "gpt-main", "gpt-backup"], "low"), providers.openai_setup_for(task))
            task.escalated = True
            self.assertEqual((["gpt-main", "gpt-backup"], "medium"), providers.openai_setup_for(task))

    def test_multi_part_requests_are_not_simple(self):
        self.assertTrue(core._is_simple_request("Sort column B from A to Z"))
        self.assertFalse(core._is_simple_request("Clean the data and build a dashboard"))
        self.assertFalse(core._is_simple_request("Create a pivot of sales by region"))


class BudgetTests(unittest.TestCase):
    def setUp(self):
        usage._user_tokens.clear()
        usage._calls.clear()
        usage._alerted.clear()

    def test_task_stops_at_its_token_budget(self):
        task = core.AgentTask("Build a model")
        task.token_usage = {"input_tokens": 900, "output_tokens": 200}
        with _settings(TASK_TOKEN_BUDGET=1000):
            self.assertIn("usage limit", core._spending_limit_reached(task))
        with _settings(TASK_TOKEN_BUDGET=5000):
            self.assertIsNone(core._spending_limit_reached(task))

    def test_usage_is_counted_per_task_and_per_user(self):
        task = core.AgentTask("Sort the data.", user_id=7)
        with _settings(), patch("requests.post", lambda *a, **k: _ok(input=500, output=50, cached=400)):
            providers.call_openai(task, "SYSTEM")
        self.assertEqual(550, usage.total_tokens(task.token_usage))
        self.assertEqual(400, task.token_usage["cached_tokens"])
        self.assertEqual(550, usage.usage_today(7)["user_tokens"])

    def test_daily_user_cap_and_rate_limit(self):
        with _settings(USER_DAILY_TOKEN_BUDGET=100, RELAY_MAX_CALLS_PER_MINUTE=2):
            usage.record(9, {"input_tokens": 150, "output_tokens": 0})
            with self.assertRaises(usage.BudgetExceeded):
                usage.check_daily(9)
            usage.check_rate(9)
            usage.check_rate(9)
            with self.assertRaises(usage.RateLimited):
                usage.check_rate(9)

    def test_relay_budget_error_is_final_not_retried(self):
        error = oai.OpenAIError("limit", status=429, code="budget_exceeded")
        self.assertFalse(error.transient)
        self.assertFalse(error.retry_next_model)


class LoopGuardAndParallelTests(unittest.TestCase):
    def test_independent_lookups_run_at_the_same_time(self):
        task = core.AgentTask("Research rates")
        calls = [{"name": "web_search", "arguments": {"query": f"q{n}"}, "id": f"c{n}"} for n in range(3)]
        running, peak = [0], [0]
        lock = threading.Lock()

        def slow(*_args, **_kwargs):
            with lock:
                running[0] += 1
                peak[0] = max(peak[0], running[0])
            time.sleep(0.05)
            with lock:
                running[0] -= 1
            return {"verified": True}, "general", None

        with patch("agent.core.dispatch_action", slow):
            results = core._prefetch_parallel_calls(task, calls)
        self.assertEqual(3, len(results))
        self.assertGreater(peak[0], 1)

    def test_excel_calls_are_never_run_in_parallel(self):
        task = core.AgentTask("Format")
        calls = [{"name": "apply_formatting", "arguments": {}, "id": "a"},
                 {"name": "write_table", "arguments": {}, "id": "b"}]
        self.assertEqual({}, core._prefetch_parallel_calls(task, calls))

    def test_refused_repeat_is_not_counted_as_a_new_failure(self):
        step = {"type": "action", "tool_name": "write_table", "status": "failed",
                "result": {"verified": False, "status": "repeated_failure_blocked"}}
        self.assertFalse(core._is_unresolved_workbook_action(step))


if __name__ == "__main__":
    unittest.main()
