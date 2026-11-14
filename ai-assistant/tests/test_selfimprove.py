import json
import os
import unittest
from collections import namedtuple

from envfix import Env
from ai_assistant import autosetup, changelog, diagnose, learning, proposals, safety, selftune, settings_actions as sa, settings_flow

DU = namedtuple("DU", "total used free")


class Diagnose(Env):
    def test_disk(self):
        self.assertEqual(diagnose.check_disk(usage=DU(100 * 2**30, 50 * 2**30, 50 * 2**30), live=False), [])
        f = diagnose.check_disk(usage=DU(100 * 2**30, 99 * 2**30, 1 * 2**30), live=False)
        self.assertEqual(f[0].id, "disk_low")
        self.assertEqual(f[0].severity, "crit")
        self.assertEqual(f[0].fix["cmds"][0][-1], "clean-caches")
        self.assertEqual(diagnose.check_disk(usage=DU(10 * 2**30, 9.5 * 2**30, 0.5 * 2**30), live=True)[0].id, "disk_live")

    def test_failed_services(self):
        out = "● bluetooth.service loaded failed failed Bluetooth\n● evil;rm.service loaded failed failed x\n"
        fs = diagnose.check_failed_services(out, "")
        ids = [f.id for f in fs]
        self.assertEqual(ids, ["svc_system_bluetooth.service"])
        self.assertEqual(fs[0].fix["cmds"][0], ["sudo", "-A", "systemctl", "restart", "bluetooth.service"])

    def test_journal_threshold_and_grouping(self):
        self.assertEqual(diagnose.check_journal("a\nb"), [])
        f = diagnose.check_journal("\n".join(f"usb {i}: error" for i in range(50)))
        self.assertIn("50", f[0].title)
        self.assertIn("usb N: error", f[0].detail)

    def test_memory(self):
        ok = "MemTotal: 8000000 kB\nMemAvailable: 4000000 kB\nSwapTotal: 4000000 kB\nSwapFree: 4000000 kB\n"
        self.assertEqual(diagnose.check_memory(ok), [])
        bad = "MemTotal: 8000000 kB\nMemAvailable: 300000 kB\nSwapTotal: 4000000 kB\nSwapFree: 500000 kB\n"
        f = diagnose.check_memory(bad, "some avg10=0 avg60=45.00 avg300=1 total=1", "qwen2.5:3b")
        self.assertEqual(f[0].severity, "crit")
        self.assertEqual(f[0].fix["cmds"], [["ollama", "stop", "qwen2.5:3b"]])

    def test_boot(self):
        self.assertAlmostEqual(diagnose.parse_boot_seconds("Startup finished in 5s (kernel) + 1min 20.5s (userspace) = 1min 25.5s"), 85.5)
        self.assertEqual(diagnose.check_boot("= 20s", ""), [])
        self.assertEqual(diagnose.check_boot("= 2min 3s", "40s a.service\n10s b.service")[0].id, "slow_boot")

    def test_ollama(self):
        self.assertEqual(diagnose.check_ollama("active", ["qwen2.5:3b"], "qwen2.5:3b"), [])
        self.assertEqual(diagnose.check_ollama("inactive", None, "x")[0].id, "ollama_down")
        self.assertEqual(diagnose.check_ollama("active", None, "x")[0].id, "ollama_noresp")
        self.assertEqual(diagnose.check_ollama("active", [], "m")[0].id, "model_missing")

    def test_fix_allowlist_and_confirmation(self):
        f = diagnose.check_failed_services("● foo.service loaded failed failed Foo", "")[0]
        pid = proposals.add("diag", "diag:" + f.id, f.title, f.detail, {"fix": f.fix})
        res = proposals.accept(pid, self.no)
        self.assertIn("拒否", res)
        self.assertNotIn(["sudo", "-A", "systemctl", "restart", "foo.service"], self.sys.calls)
        res = proposals.accept(pid, self.yes)
        self.assertIn("実行しました", res)
        self.assertIn(["sudo", "-A", "systemctl", "restart", "foo.service"], self.sys.calls)
        self.assertFalse(diagnose._fix_allowed(["sudo", "-A", "rm", "-rf", "/"]))
        self.assertFalse(diagnose._fix_allowed(["sudo", "-A", "systemctl", "restart", "dbus.service"]))

    def test_findings_become_proposals_and_close_when_gone(self):
        pid = proposals.add("diag", "diag:x", "t", "", {"fix": {"cmds": []}})
        proposals.sync_findings(set())
        self.assertEqual(proposals.get(pid)["status"], "resolved")


class Autosetup(Env):
    HW = dict(ram_gb=8.0, cpus=4, gpus=[], laptop=False, battery=False, screens=[], dpi=96, hidpi=False, live=False, models=["qwen2.5:3b"])

    def rec(self, **kw):
        return {k: v for k, v, _ in autosetup.recommend({**self.HW, **kw})}

    def test_low_ram(self):
        r = self.rec(ram_gb=4.0)
        self.assertEqual(r["ai_context"], "2048")
        self.assertEqual(r["zram"], "3072")

    def test_laptop_hidpi(self):
        r = self.rec(laptop=True, battery=True, hidpi=True, dpi=220)
        self.assertEqual((r["scaling"], r["screen_off"], r["sleep_after"], r["lock_on_sleep"]), ("200", "5", "15", "on"))

    def test_desktop_standard(self):
        r = self.rec()
        self.assertNotIn("scaling", r)
        self.assertEqual((r["screen_off"], r["sleep_after"]), ("15", "0"))
        self.assertEqual(r["zram"], "4096")

    def test_small_model_only_if_installed(self):
        self.assertNotIn("ai_model", self.rec(ram_gb=3.0))
        self.assertEqual(self.rec(ram_gb=3.0, models=["qwen2.5:1.5b"])["ai_model"], "qwen2.5:1.5b")

    def test_detect_with_fakes(self):
        mem = "MemTotal:       16384000 kB\n"
        hw = autosetup.detect(out=lambda a, **k: {"lspci": "00:02.0 VGA compatible controller: Intel UHD", "xrandr": "eDP-1 connected primary 2560x1600+0+0 (normal) 286mm x 179mm\n"}.get(a[0]) if a[0] in ("lspci", "xrandr") else None,
                              read=lambda p: {"/proc/meminfo": mem, "/sys/class/dmi/id/chassis_type": "10\n"}.get(p, ""))
        self.assertEqual(hw["ram_gb"], 15.6)
        self.assertTrue(hw["laptop"])
        self.assertTrue(hw["hidpi"])  # 2560px / 286mm ≒ 227dpi

    def test_run_setup_is_one_confirmation_with_before_after(self):
        orig = autosetup.detect
        autosetup.detect = lambda **k: dict(self.HW, laptop=True, battery=True)
        try:
            res = autosetup.run_setup(self.yes)
        finally:
            autosetup.detect = orig
        self.assertEqual(len(self.asked), 1)
        names = [c[0] for c in self.asked[0].changes]
        self.assertIn("スリープまでの時間", names)
        self.assertTrue(autosetup.asked())
        settings_flow.undo_last(self.yes)  # 一括で戻せる


class Tune(Env):
    def rows(self, tps, n=6, ctx=4096):
        return [{"tps": tps, "ttft": 2.0, "total": 9, "model": "qwen2.5:3b", "num_ctx": ctx} for _ in range(n)]

    def test_recommend(self):
        s = selftune.summary(self.rows(4.0))
        r = selftune.recommend(s, 8, ["qwen2.5:3b"], 4096, "qwen2.5:3b")
        self.assertEqual((r[0]["key"], r[0]["value"]), ("ai_context", "2048"))
        r = selftune.recommend(selftune.summary(self.rows(2.0)), 8, ["qwen2.5:3b", "qwen2.5:1.5b"], 4096, "qwen2.5:3b")
        self.assertIn("ai_model", [x["key"] for x in r])
        self.assertEqual(selftune.recommend(selftune.summary(self.rows(8.0)), 8, [], 4096, "m"), [])
        self.assertEqual(selftune.recommend(selftune.summary(self.rows(15.0, ctx=2048)), 8, [], 2048, "m")[0]["value"], "4096")
        self.assertEqual(selftune.recommend(selftune.summary(self.rows(1.0, n=2)), 8, [], 4096, "m"), [])  # 計測が少ないうちは提案しない

    def test_record_and_propose_and_accept_is_reversible(self):
        for r in self.rows(3.0, 6):
            selftune.record(r["model"], r["num_ctx"], r["ttft"], r["tps"], r["total"])
        ids = selftune.propose(8, ["qwen2.5:3b"], 4096, "qwen2.5:3b")
        self.assertTrue(ids)
        self.assertIsNone(proposals.add("tune", "tune:ai_context=2048", "dup"))  # 重複しない
        res = proposals.accept(ids[0], self.yes)
        self.assertIn("変更しました", res)
        self.assertEqual(sa.load_prefs()["ai_context"], 2048)
        from ai_assistant import ollama_client
        self.assertEqual(ollama_client.num_ctx(), 2048)
        settings_flow.undo_last(self.yes)
        self.assertEqual(ollama_client.num_ctx(), 4096)


class Learning(Env):
    def test_repeated_setting_proposes_macro_and_accept_runs_with_confirmation(self):
        pids = []
        for _ in range(3):
            settings_flow.change([("dark_mode", "on")], self.yes)
            settings_flow.undo_last(self.yes)
        p = proposals.pending("macro")
        self.assertEqual(len(p), 1)
        self.assertIn("ダークモード", p[0]["title"])
        self.assertEqual(learning._load("learned.json", {})["preferences"]["dark_mode"], "on")
        self.asked.clear()
        proposals.accept(p[0]["id"], self.yes)
        self.assertIn("ダークモード", learning.macros())
        from ai_assistant import assistant_cmds
        self.asked.clear()
        r = assistant_cmds.handle("ダークモード", self.yes, use_llm=False)
        self.assertEqual(self.asked[0].tool, "change_settings")  # マクロでも確認は出る
        self.assertEqual(self.sys.xf[("xsettings", "/Net/ThemeName")], "WhiteSur-Dark-solid")

    def test_rejected_proposal_not_proposed_again(self):
        for _ in range(3):
            learning.note("setting", "wifi=off")
        pid = proposals.pending("macro")[0]["id"]
        proposals.reject(pid)
        for _ in range(3):
            learning.note("setting", "wifi=off")
        self.assertEqual(proposals.pending("macro"), [])

    def test_plain_files_viewable_and_forgettable(self):
        learning.note("setting", "volume=20")
        self.assertTrue(os.path.exists(os.path.join(changelog.DIR, "learned.json")))
        json.load(open(os.path.join(changelog.DIR, "learned.json")))
        self.assertIn("volume", learning.summary())
        learning.forget()
        self.assertFalse(os.path.exists(os.path.join(changelog.DIR, "learned.json")))

    def test_learning_can_be_disabled(self):
        os.environ["AI_ASSISTANT_NO_LEARNING"] = "1"
        try:
            for _ in range(5):
                learning.note("setting", "mute=on")
            self.assertFalse(os.path.exists(os.path.join(changelog.DIR, "learned.json")))
        finally:
            os.environ.pop("AI_ASSISTANT_NO_LEARNING")

    def test_combo_macro(self):
        for _ in range(3):
            settings_flow.change([("volume", "10"), ("night_light", "medium")], self.yes)
            settings_flow.undo_last(self.yes)
        self.assertTrue(any("組み合わせ" in p["title"] for p in proposals.pending("macro")))


class SelfModificationGuard(unittest.TestCase):
    def test_cannot_write_own_code_or_system_protected_paths(self):
        for c in ["sed -i s/a/b/ /usr/lib/ai-linux/ai_assistant/tools.py", "echo x > /usr/lib/ai-linux/ai_assistant/safety.py",
                  "cp evil.py /usr/lib/ai-linux/ai_assistant/", "sudo tee /etc/sudoers.d/x", "rm -r /var/lib/ai-linux/snapshots",
                  "echo '{}' > ~/.local/share/ai-assistant/skills/approved.json", "cp x /boot/grub/grub.cfg", "mv a /usr/local/bin/ai-assistant"]:
            self.assertEqual(safety.classify(c).level, safety.DENY, c)
        self.assertEqual(safety.classify("cat /usr/lib/ai-linux/ai_assistant/tools.py").level, safety.SAFE)


if __name__ == "__main__":
    unittest.main()
