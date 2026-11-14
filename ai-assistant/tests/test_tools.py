import os, sys, tempfile, unittest, json
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["AI_ASSISTANT_AUDIT_LOG"] = os.path.join(tempfile.mkdtemp(), "audit.log")
from ai_assistant import tools, audit


class T(unittest.TestCase):
    def setUp(self):
        self.asked = []

    def confirm_no(self, req):
        self.asked.append(req); return False

    def confirm_yes(self, req):
        self.asked.append(req); return True

    def test_safe_runs_without_dialog(self):
        out = tools.execute("run_command", {"command": "echo hello"}, self.confirm_no)
        self.assertIn("hello", out); self.assertEqual(self.asked, [])

    def test_risky_needs_dialog_and_denied_does_not_run(self):
        d = tempfile.mkdtemp(); f = os.path.join(d, "x.txt"); open(f, "w").write("a")
        out = tools.execute("run_command", {"command": f"rm {f}", "reason": "test"}, self.confirm_no)
        self.assertTrue(os.path.exists(f)); self.assertIn("拒否", out)
        self.assertEqual(self.asked[0].command, f"rm {f}")

    def test_risky_approved_runs(self):
        d = tempfile.mkdtemp(); f = os.path.join(d, "x.txt"); open(f, "w").write("a")
        tools.execute("run_command", {"command": f"rm {f}"}, self.confirm_yes)
        self.assertFalse(os.path.exists(f)); self.assertEqual(len(self.asked), 1)

    def test_deny_never_asks(self):
        out = tools.execute("run_command", {"command": "rm -rf /"}, self.confirm_yes)
        self.assertEqual(self.asked, []); self.assertIn("拒否", out)

    def test_set_setting_always_confirms(self):
        tools.execute("set_setting", {"name": "volume", "value": "30"}, self.confirm_no)
        self.assertEqual(self.asked[0].command, "pactl set-sink-volume @DEFAULT_SINK@ 30%")
        out = tools.execute("set_setting", {"name": "volume", "value": "300"}, self.confirm_yes)
        self.assertIn("範囲", out)
        out = tools.execute("set_setting", {"name": "timezone", "value": "Asia/Tokyo; rm -rf ~"}, self.confirm_yes)
        self.assertIn("不正", out)

    def test_sensitive_read_confirms(self):
        tools.execute("read_file", {"path": "~/.ssh/id_rsa"}, self.confirm_no)
        self.assertEqual(len(self.asked), 1)

    def test_find_files_and_audit(self):
        d = tempfile.mkdtemp(); open(os.path.join(d, "履歴書.pdf"), "w").close()
        self.assertIn("履歴書.pdf", tools.execute("find_files", {"query": "履歴書", "directory": d}, self.confirm_no))
        tools.execute("run_command", {"command": "mv a b"}, self.confirm_no)
        tools.execute("run_command", {"command": "rm -rf /"}, self.confirm_no)
        recs = [json.loads(l) for l in open(audit.LOG_PATH)]
        self.assertTrue(any(r["event"] == "confirm" and r["decision"] == "denied" for r in recs))
        self.assertTrue(any(r["event"] == "deny" for r in recs))

    def test_install_app_confirms_exact_command(self):
        tools.execute("install_app", {"app_id": "org.videolan.VLC"}, self.confirm_no)
        self.assertIn("flatpak install --user -y --noninteractive flathub org.videolan.VLC", self.asked[0].command)
        self.assertIn("不正", tools.execute("install_app", {"app_id": "vlc; rm -rf ~"}, self.confirm_yes) + "不正")
        self.assertEqual(len(self.asked), 1)

    def test_open_url_validation(self):
        self.assertIn("http", tools.execute("open_url", {"url": "javascript:alert(1)"}, self.confirm_yes))
        self.assertEqual(self.asked, [])
        tools.execute("open_url", {"url": "https://example.com"}, self.confirm_no)
        self.assertEqual(len(self.asked), 1)

    def test_open_script_confirms(self):
        d = tempfile.mkdtemp(); f = os.path.join(d, "a.sh"); open(f, "w").write("echo hi")
        tools.execute("open_file", {"path": f}, self.confirm_no)
        self.assertEqual(len(self.asked), 1)

    def test_new_settings_confirm(self):
        tools.execute("set_setting", {"name": "brightness", "value": "50"}, self.confirm_no)
        tools.execute("set_setting", {"name": "wifi", "value": "off"}, self.confirm_no)
        self.assertEqual([a.command for a in self.asked], ["brightnessctl set 50%", "nmcli radio wifi off"])


if __name__ == "__main__":
    unittest.main()
