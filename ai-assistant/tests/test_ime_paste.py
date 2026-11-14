import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from ai_assistant import ime_paste as p  # noqa: E402


class T(unittest.TestCase):
    def test_terminal_uses_shift_paste(self):
        for c in ("xfce4-terminal", "Xfce4-terminal", "gnome-terminal-server", "XTerm", "kitty"):
            self.assertEqual(p.paste_keys(c), "ctrl+shift+v", c)

    def test_normal_apps_use_ctrl_v(self):
        for c in ("firefox", "Navigator", "libreoffice", "mousepad", ""):
            self.assertEqual(p.paste_keys(c), "ctrl+v", c)

    def test_no_window_no_paste(self):
        self.assertFalse(p.paste_into(None))


if __name__ == "__main__":
    unittest.main()
