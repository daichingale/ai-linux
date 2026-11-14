import json
import os
import shutil
import subprocess
import tarfile
import tempfile
import unittest

from envfix import Env
from ai_assistant import changelog, evolution, proposals, settings_actions as sa, settings_flow

SKILL = {"schema": 1, "name": "focus_mode", "version": "1.0.0", "title": "集中モード", "description": "d", "triggers": ["集中モード"],
         "explanation": "画面をダークにして音量を下げます。", "actions": [{"type": "setting", "key": "dark_mode", "value": "on"},
                                                          {"type": "setting", "key": "volume", "value": "10"}]}
MODULE = '''"""キーリピート速度"""
import re
KEY = "key_repeat"
LABEL = "キーリピート速度"
HINT = "10-60"
VERSION = "1.0.0"
UNIT = "回/秒"
GET_CMD = ["xset", "q"]
def parse_current(output):
    m = re.search(r"repeat rate:\\s*(\\d+)", output)
    return m.group(1) if m else None
def normalize(value, current):
    n = int(value)
    if not 10 <= n <= 60:
        raise ValueError("10〜60")
    return str(n)
def cmds(value):
    return [["xset", "r", "rate", "300", str(value)]]
TESTS = [("30", [["xset", "r", "rate", "300", "30"]]), ("100", "error")]
'''


def j(m):
    return json.dumps(m, ensure_ascii=False, indent=2) + "\n"


class Validation(unittest.TestCase):
    def test_skill_schema(self):
        self.assertEqual(evolution.validate_skill(SKILL), [])
        bad = dict(SKILL, actions=[{"type": "setting", "key": "zram", "value": "9999"}])
        self.assertTrue(evolution.validate_skill(bad))
        self.assertTrue(evolution.validate_skill(dict(SKILL, actions=[{"type": "xfconf", "channel": "xfce4-session", "property": "/x", "vtype": "string", "value": "a"}])))
        self.assertTrue(evolution.validate_skill(dict(SKILL, actions=[{"type": "shell", "cmd": "rm -rf ~"}])))
        self.assertTrue(evolution.validate_skill(dict(SKILL, actions=[{"type": "package", "manager": "apt", "id": "x; rm -rf /"}])))
        self.assertTrue(evolution.validate_skill(dict(SKILL, extra="x")))
        self.assertTrue(evolution.validate_skill(dict(SKILL, name="Bad Name")))

    def test_module_ast_rejects_dangerous_code(self):
        self.assertEqual(evolution.validate_module(MODULE), [])
        for evil in ["import os\n", "import subprocess\n", "from os import system\n", "x = eval('1')\n", "x = open('/etc/passwd')\n",
                     "x = __import__('os')\n", "x = ().__class__\n", "class A: pass\n", "try:\n    pass\nexcept Exception:\n    pass\n",
                     "exec('1')\n", "x = getattr(1,'a')\n", "print('hi')\n"]:
            errs = evolution.validate_module(MODULE + evil)
            self.assertTrue(errs, evil)

    def test_argv_allowlist(self):
        self.assertEqual(evolution.check_argv([["xset", "r", "rate", "300", "30"]]), [])
        self.assertTrue(evolution.check_argv([["rm", "-rf", "/"]]))
        self.assertTrue(evolution.check_argv([["sudo", "x"]]))
        self.assertTrue(evolution.check_argv("xset"))


class Sandbox(Env):
    def test_module_passes_in_sandbox(self):
        r = evolution.sandbox_test("module", {"key_repeat.py": MODULE})
        self.assertTrue(r["ok"], r)
        self.assertIn(r["mode"], ("bwrap", "limited"))

    def test_module_with_bad_output_fails_test(self):
        evil = MODULE.replace('[["xset", "r", "rate", "300", str(value)]]', '[["rm", "-rf", "/"]]')
        r = evolution.sandbox_test("module", {"key_repeat.py": evil})
        self.assertFalse(r["ok"])

    def test_module_runtime_escape_attempts_blocked_even_if_ast_bypassed(self):
        """AST検査をすり抜けた想定でも、ホストの制限ビルトインとサンドボックスでファイルは読めない。"""
        host = os.path.join(os.path.dirname(evolution.__file__), "plugin_host.py")
        src = MODULE + "\nSECRET = 1\n"
        d = tempfile.mkdtemp()
        p = os.path.join(d, "plugin.py")
        open(p, "w").write(MODULE.replace("KEY =", "x = open('/etc/hostname').read()\nKEY ="))
        r, mode = evolution.host_call(p, "meta")
        self.assertIn("__error__", r)  # open が存在しない

    def test_bwrap_has_no_network_or_home(self):
        if not shutil.which("bwrap"):
            self.skipTest("bwrap なし")
        marker = os.path.join(self.tmp, "marker")
        open(marker, "w").write("x")
        p = subprocess.run(["bwrap", "--unshare-all", "--ro-bind", "/usr", "/usr", "--symlink", "usr/bin", "/bin", "--symlink", "usr/lib", "/lib",
                            "--symlink", "usr/lib64", "/lib64", "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp", "ls", marker],
                           capture_output=True, text=True)
        self.assertNotEqual(p.returncode, 0)  # ホームや一時ディレクトリは見えない

    def test_skill_sandbox(self):
        r = evolution.sandbox_test("skill", {"a.json": j(SKILL)})
        self.assertTrue(r["ok"], r)
        r = evolution.sandbox_test("skill", {"a.json": j(dict(SKILL, actions=[{"type": "setting", "key": "volume", "value": "999"}]))})
        self.assertFalse(r["ok"])


class Lifecycle(Env):
    def propose(self, kind="skill", name="focus_mode", content=None, title="集中モード"):
        return evolution.create_proposal(kind, name, content or j(SKILL), title, "説明です")

    def test_failed_test_is_never_offered(self):
        bad = j(dict(SKILL, actions=[{"type": "setting", "key": "volume", "value": "999"}]))
        e = self.propose(content=bad)
        self.assertEqual(e["status"], "failed_test")
        self.assertEqual(proposals.pending("evolution"), [])
        self.assertIn("テストに通っていない", evolution.apply(e["id"], self.yes))
        self.assertEqual(self.asked, [])

    def test_apply_requires_confirmation_with_diff_and_is_logged(self):
        e = self.propose()
        self.assertIn("+++ b/focus_mode.json", e["diff"])
        self.assertTrue(proposals.pending("evolution"))
        r = evolution.apply(e["id"], self.no)
        self.assertIn("拒否", r)
        self.assertFalse(os.path.exists(os.path.join(evolution.SKILL_DIR, "focus_mode.json")))
        r = evolution.apply(e["id"], self.yes)
        req = self.asked[-1]
        self.assertEqual(req.tool, "evolution")
        self.assertIn("focus_mode", req.diff)
        self.assertIn("サンドボックステスト: 合格", req.explanation)
        self.assertIn("適用しました", r)
        self.assertTrue(os.path.exists(os.path.join(evolution.SKILL_DIR, "focus_mode.json")))
        from ai_assistant import audit
        log = open(audit.LOG_PATH).read()
        self.assertIn("evolution_apply", log)

    def test_skill_runs_with_confirmation_and_undo_reverts_skill(self):
        from ai_assistant import assistant_cmds
        e = self.propose()
        evolution.apply(e["id"], self.yes)
        self.asked.clear()
        out = assistant_cmds.handle("集中モードにして", self.yes, use_llm=False)
        self.assertEqual(self.asked[0].tool, "change_settings")
        self.assertEqual(self.sys.vol, 10)
        # 設定を戻す → さらにもう一度で、スキル自体を戻す
        settings_flow.undo_last(self.yes)
        self.assertEqual(self.sys.vol, 30)
        settings_flow.undo_last(self.yes)
        self.assertFalse(os.path.exists(os.path.join(evolution.SKILL_DIR, "focus_mode.json")))
        self.assertIsNone(evolution.match_skill("集中モード"))

    def test_tampered_or_unapproved_files_are_ignored(self):
        e = self.propose()
        evolution.apply(e["id"], self.yes)
        p = os.path.join(evolution.SKILL_DIR, "focus_mode.json")
        self.assertIsNotNone(evolution.match_skill("集中モード"))
        m = dict(SKILL, actions=[{"type": "setting", "key": "volume", "value": "100"}])
        open(p, "w").write(j(m))  # 承認後に書き換え
        self.assertIsNone(evolution.match_skill("集中モード"))
        open(os.path.join(evolution.SKILL_DIR, "other.json"), "w").write(j(dict(SKILL, name="other", triggers=["別のやつ"])))
        self.assertIsNone(evolution.match_skill("別のやつ"))  # 手置きは無視

    def test_update_shows_diff_against_previous_and_revert_restores(self):
        e1 = self.propose()
        evolution.apply(e1["id"], self.yes)
        v2 = dict(SKILL, version="1.1.0", actions=SKILL["actions"] + [{"type": "setting", "key": "night_light", "value": "weak"}])
        e2 = self.propose(content=j(v2))
        self.assertIn("night_light", e2["diff"])
        self.assertIn("-  \"version\": \"1.0.0\"", e2["diff"])
        evolution.apply(e2["id"], self.yes)
        self.assertIn("1.1.0", open(os.path.join(evolution.SKILL_DIR, "focus_mode.json")).read())
        evolution.revert(e2["id"], self.yes)
        self.assertIn("1.0.0", open(os.path.join(evolution.SKILL_DIR, "focus_mode.json")).read())

    def test_module_becomes_new_setting_key_and_runs_via_sandbox(self):
        e = self.propose("module", "key_repeat", MODULE, "キーリピート")
        self.assertEqual(e["status"], "proposed", e["test"])
        evolution.apply(e["id"], self.yes)
        self.assertIn("key_repeat", sa.REGISTRY)
        plan = sa.make_plan("key_repeat", "40")
        self.assertEqual(plan.cmds, [["xset", "r", "rate", "300", "40"]])
        with self.assertRaises(sa.SettingError):
            sa.make_plan("key_repeat", "999")

    def test_ai_proposal_pipeline_with_stub_llm_and_dialog(self):
        out = json.dumps({"title": "会議モード", "name": "meeting", "description": "x", "triggers": ["会議モード"],
                          "explanation": "画面を消さず、音量を下げます。", "actions": [{"type": "setting", "key": "screen_off", "value": "0"},
                                                                        {"type": "setting", "key": "volume", "value": "5"}]}, ensure_ascii=False)
        r = evolution.propose_skill_from_text("会議モードを作って", llm=lambda msgs: out)
        self.assertEqual(r["status"], "proposed")
        self.assertEqual(self.asked, [])  # 提案しただけでは何も聞かれず、何も書かれない
        self.assertFalse(os.path.exists(evolution.SKILL_DIR))
        evolution.apply(r["id"], self.yes)
        self.assertTrue(os.path.exists(os.path.join(evolution.SKILL_DIR, "meeting.json")))

    def test_ai_proposal_with_dangerous_actions_rejected(self):
        out = json.dumps({"title": "x", "name": "evil", "triggers": ["悪い"], "actions": [{"type": "shell", "cmd": "rm -rf ~"}]})
        r = evolution.propose_skill_from_text("何か", llm=lambda m: out)
        self.assertIn("error", r)
        self.assertFalse(os.path.exists(evolution.SKILL_DIR))

    def test_package_skill_installs_only_after_confirmation(self):
        m = dict(SKILL, name="vlc", title="VLC", triggers=["VLCを入れて"], actions=[{"type": "package", "manager": "flatpak", "id": "org.videolan.VLC"}])
        e = self.propose(name="vlc", content=j(m), title="VLC")
        self.assertIn("パッケージのインストール", " ".join(evolution.request_for(e).reasons))
        evolution.apply(e["id"], self.yes)
        from ai_assistant import assistant_cmds
        self.asked.clear()
        assistant_cmds.handle("VLCを入れて", self.no, use_llm=False)
        self.assertFalse(any(c[:2] == ["flatpak", "install"] for c in self.sys.calls))
        assistant_cmds.handle("VLCを入れて", self.yes, use_llm=False)
        self.assertTrue(any(c[:2] == ["flatpak", "install"] for c in self.sys.calls))


def _real_run(argv, timeout=30, input=None):
    p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, input=input)
    return p.returncode, (p.stdout + p.stderr).strip()


class Bundles(Env):
    def setUp(self):
        super().setUp()
        from ai_assistant import proc
        proc.run = _real_run  # 署名検証は本物の gpg で確かめる(Env が proc を差し替え済みなので上書き)
    def make_bundle(self, files, sign=True):
        gh = tempfile.mkdtemp()
        env = dict(os.environ, GNUPGHOME=gh)
        os.chmod(gh, 0o700)
        subprocess.run(["gpg", "--batch", "--passphrase", "", "--quick-gen-key", "test@local", "default", "default", "never"], env=env, capture_output=True, check=True)
        kr = os.path.join(self.tmp, "ring.gpg")
        with open(kr, "wb") as f:
            f.write(subprocess.run(["gpg", "--export"], env=env, capture_output=True, check=True).stdout)
        bundle = os.path.join(self.tmp, "mods.tar.gz")
        with tarfile.open(bundle, "w:gz") as tf:
            for n, c in files.items():
                p = os.path.join(self.tmp, n)
                open(p, "w").write(c)
                tf.add(p, arcname=n)
        if sign:
            subprocess.run(["gpg", "--batch", "--detach-sign", "-o", bundle + ".sig", bundle], env=env, capture_output=True, check=True)
        return bundle, kr

    @unittest.skipUnless(shutil.which("gpg"), "gpg が必要")
    def test_signed_bundle_creates_tested_proposals_only(self):
        bundle, kr = self.make_bundle({"focus_mode.json": j(SKILL)})
        r = evolution.import_bundle(bundle, kr)
        self.assertEqual(r["items"][0][1], "proposed")
        self.assertFalse(os.path.exists(evolution.SKILL_DIR))  # 取り込んだだけでは適用されない

    @unittest.skipUnless(shutil.which("gpg"), "gpg が必要")
    def test_unsigned_or_tampered_or_no_keyring_rejected(self):
        bundle, kr = self.make_bundle({"focus_mode.json": j(SKILL)}, sign=False)
        self.assertIn("error", evolution.import_bundle(bundle, kr))
        bundle, kr = self.make_bundle({"focus_mode.json": j(SKILL)})
        open(bundle, "ab").write(b"tamper")
        self.assertIn("error", evolution.import_bundle(bundle, kr))
        self.assertIn("error", evolution.import_bundle(bundle, os.path.join(self.tmp, "nokeys.gpg")))


if __name__ == "__main__":
    unittest.main()
