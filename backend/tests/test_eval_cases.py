"""The eval set tests the agent; it must never leak into the agent."""
import unittest

from agent import prompts
from evals.routing import load_cases, run
import quick_chat


class EvalCaseTests(unittest.TestCase):
    def test_cases_are_well_formed_and_varied(self):
        cases = load_cases()
        self.assertGreaterEqual(len(cases), 40)
        self.assertEqual({"task", "chat"}, {case["expect"] for case in cases})
        requests = [case["request"].strip().lower() for case in cases]
        self.assertEqual(len(requests), len(set(requests)), "duplicate eval request")

    def test_no_eval_request_is_copied_into_a_prompt(self):
        """Prompts state principles. Quoting a test question would be teaching to the test."""
        text = " ".join([
            prompts.BASE_SYSTEM_PROMPT_TEMPLATE, prompts.build_system_prompt(),
            quick_chat._SYSTEM_PROMPT, quick_chat._ROUTING_PROMPT, quick_chat._EXCEL_CONTEXT_PROMPT,
        ]).lower()
        for case in load_cases():
            self.assertNotIn(case["request"].strip().lower(), text, case["request"])

    def test_scoring_counts_hits_misses_and_failures(self):
        cases = [{"request": "a", "expect": "task"}, {"request": "b", "expect": "chat"},
                 {"request": "c", "expect": "chat"}, {"request": "d", "expect": "task"}]
        answers = {"a": {"route": "task"}, "b": {"route": "task"}, "c": {"route": "chat", "failed": True}}

        def answer(text, history=None, route=False):
            if text == "d":
                raise RuntimeError("boom")
            return answers[text]

        report = run(cases, answer)
        self.assertEqual((1, 4), (report["passed"], report["total"]))
        self.assertEqual("error", report["results"][3]["got"])
        self.assertEqual({"task": {"passed": 1, "total": 2}, "chat": {"passed": 0, "total": 2}}, report["by_expect"])


if __name__ == "__main__":
    unittest.main()
