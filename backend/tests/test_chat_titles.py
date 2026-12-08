import unittest

import chat_titles
import quick_chat


class ChatTitleTests(unittest.TestCase):
    def test_model_reply_is_cleaned_into_a_title(self):
        self.assertEqual("Sales by region chart", chat_titles.clean_title('"Sales by region chart."\n'))
        self.assertEqual("", chat_titles.clean_title("Sure! Here is how you can build that chart in Excel, step by step."))
        self.assertEqual("", chat_titles.clean_title(""))

    def test_folder_requests_are_described_to_the_model_as_desktop_agent_work(self):
        # The model, not a keyword rule, decides; its instructions must say files and folders are agent work.
        prompt = quick_chat._system_prompt("List what is in my invoices folder", None, False, route=True)
        self.assertIn("listing what is in a folder", prompt)


if __name__ == "__main__":
    unittest.main()
