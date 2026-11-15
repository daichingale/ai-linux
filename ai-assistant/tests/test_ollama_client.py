"""ollama_client の既定値(文脈・スレッド)。"""
import os
import unittest

from envfix import *  # noqa: F401,F403
from ai_assistant import ollama_client


class Defaults(unittest.TestCase):
    def test_default_context_is_2048(self):
        self.assertEqual(ollama_client._NUM_CTX_DEFAULT, 2048)
        self.assertEqual(ollama_client.num_ctx(), 2048)

    def test_num_thread_is_physical_cores(self):
        n = ollama_client.num_thread()
        self.assertGreaterEqual(n, 1)
        self.assertLessEqual(n, os.cpu_count() or n)
        self.assertEqual(n, ollama_client._physical_cores())


if __name__ == "__main__":
    unittest.main()
