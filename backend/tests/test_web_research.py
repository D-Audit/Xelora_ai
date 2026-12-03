"""The agent's web research: fallbacks, sources, ranking and readable pages."""

import unittest
from unittest.mock import patch

from tools import web


def _clear_caches():
    web._cache.clear()
    web._fetch_cache.clear()


class SearchFallbackTests(unittest.TestCase):
    def setUp(self):
        _clear_caches()
        self.remote = patch.object(web, "_remote", None)
        self.remote.start()

    def tearDown(self):
        self.remote.stop()

    def test_office_question_falls_back_to_microsoft_docs_when_web_search_fails(self):
        docs = [{"title": "Range.AutoFilter method (Excel)", "url": "https://learn.microsoft.com/x", "snippet": "Filters"}]
        with patch.object(web, "search_providers", return_value=["duckduckgo"]), \
                patch.dict(web._PROVIDERS, {"duckduckgo": (lambda q, c: [], lambda: True)}), \
                patch.dict(web._REFERENCE_SOURCES, {"microsoft_docs": lambda q, c: docs, "reference": lambda q, c: []}):
            result = web.web_search("Excel Range.AutoFilter syntax")
        self.assertTrue(result["verified"])
        self.assertEqual("microsoft_docs", result["provider"])
        self.assertIn("Microsoft's documentation", result["note"])

    def test_general_question_falls_back_to_reference(self):
        wiki = [{"title": "Depreciation", "url": "https://en.wikipedia.org/wiki/Depreciation", "snippet": "..."}]
        with patch.object(web, "search_providers", return_value=["duckduckgo"]), \
                patch.dict(web._PROVIDERS, {"duckduckgo": (lambda q, c: [], lambda: True)}), \
                patch.dict(web._REFERENCE_SOURCES, {"microsoft_docs": lambda q, c: self.fail("not an Office query"),
                                                    "reference": lambda q, c: wiki}):
            result = web.web_search("straight line depreciation method")
        self.assertEqual("reference", result["provider"])

    def test_when_nothing_is_found_the_agent_is_told_to_carry_on(self):
        with patch.object(web, "search_providers", return_value=["duckduckgo"]), \
                patch.dict(web._PROVIDERS, {"duckduckgo": (lambda q, c: [], lambda: True)}), \
                patch.dict(web._REFERENCE_SOURCES, {"microsoft_docs": lambda q, c: [], "reference": lambda q, c: []}):
            result = web.web_search("some very obscure thing")
        self.assertFalse(result["verified"])
        self.assertEqual("search_unavailable", result["status"])
        self.assertIn("Do not stop the task", result["guidance"])

    def test_source_goes_straight_to_that_reference(self):
        docs = [{"title": "Workbook.SaveAs method (Excel)", "url": "https://learn.microsoft.com/y", "snippet": ""}]
        with patch.dict(web._REFERENCE_SOURCES, {"microsoft_docs": lambda q, c: docs}), \
                patch.object(web, "_search_general", side_effect=AssertionError("general search not used")):
            result = web.web_search("Workbook.SaveAs", source="microsoft_docs")
        self.assertEqual("https://learn.microsoft.com/y", result["results"][0]["url"])

    def test_keyed_search_results_win_when_available(self):
        hits = [{"title": "XLOOKUP", "url": "https://exceljet.net/x", "snippet": ""}]
        with patch.object(web, "search_providers", return_value=["tavily"]), \
                patch.dict(web._PROVIDERS, {"tavily": (lambda q, c: hits, lambda: "key")}):
            result = web.web_search("Excel XLOOKUP multiple criteria")
        self.assertEqual("tavily", result["provider"])


class MicrosoftDocsRankingTests(unittest.TestCase):
    def test_pages_matching_the_query_come_first(self):
        data = {"results": [
            {"title": "Microsoft Office Specialist: Excel Associate", "url": "https://learn.microsoft.com/en-us/credentials/x"},
            {"title": "Getting started with VBA in Office", "url": "https://learn.microsoft.com/en-us/office/vba/start"},
            {"title": "Range.AutoFilter method (Excel)", "url": "https://learn.microsoft.com/en-us/office/vba/api/excel.range.autofilter"},
        ]}
        with patch.object(web, "_get_json", return_value=data):
            results = web._microsoft_docs("Excel VBA Range.AutoFilter method", 2)
        self.assertEqual("Range.AutoFilter method (Excel)", results[0]["title"])
        self.assertEqual(2, len(results))


class ReadablePageTests(unittest.TestCase):
    def test_menus_are_skipped_and_the_article_is_preferred(self):
        article = "XLOOKUP finds things in a table by row. " * 15
        html = (
            "<html><body><nav><a>Home</a><a>Products</a></nav><header>Site banner</header>"
            f"<main><h1>XLOOKUP function</h1><p>Use the <b>XLOOKUP</b> function. {article}</p></main>"
            "<footer>Privacy</footer></body></html>"
        )
        parser = web._VisibleText()
        parser.feed(html)
        text = "\n".join(parser.parts)
        self.assertTrue(text.startswith("XLOOKUP function"))
        self.assertIn("Use the XLOOKUP function.", text, "inline formatting does not split the sentence")
        for noise in ("Home", "Site banner", "Privacy"):
            self.assertNotIn(noise, text)

    def test_pages_without_a_main_element_still_read(self):
        parser = web._VisibleText()
        parser.feed("<html><body><div><p>Rate: 1 USD = 1,300 RWF</p></div><nav>Menu</nav></body></html>")
        self.assertEqual(["Rate: 1 USD = 1,300 RWF"], parser.parts)


class ToolSpecTests(unittest.TestCase):
    def test_agent_can_choose_a_source(self):
        from agent.tool_registry import web_tool_spec

        spec = web_tool_spec("web_search")
        self.assertEqual(["web", "microsoft_docs", "reference"],
                         spec.input_schema["properties"]["source"]["enum"])
        self.assertIn("unsure how to do", spec.description)


if __name__ == "__main__":
    unittest.main()
