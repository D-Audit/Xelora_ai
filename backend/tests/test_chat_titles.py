import unittest

import chat_titles
import quick_chat


class ChatTitleTests(unittest.TestCase):
    def test_model_reply_is_cleaned_into_a_title(self):
        self.assertEqual("Sales by region chart", chat_titles.clean_title('"Sales by region chart."\n'))
        self.assertEqual("", chat_titles.clean_title("Sure! Here is how you can build that chart in Excel, step by step."))
        self.assertEqual("", chat_titles.clean_title(""))

    def test_folder_requests_go_to_the_desktop_agent(self):
        for text in ("Summarise the PDFs in my Downloads folder", "List what is in my invoices folder"):
            self.assertEqual("task", quick_chat.classify_message(text).kind, text)
        self.assertEqual("chat", quick_chat.classify_message("How do I create a folder?").kind)


if __name__ == "__main__":
    unittest.main()
