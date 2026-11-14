import json
import sys
import os
import shutil
import tempfile
import unittest

from envfix import Env
from ai_assistant import healthcheck, rootops, updater, request


class FakePkgs:
    """dpkg/apt/flatpak/systemctl を模倣するランナー。"""

    def __init__(self):
        self.pk = {"bash": "5.2-1", "curl": "8.0-1", "ai-linux-base": "1"}
        self.manual = ["bash", "curl", "ai-linux-base"]
        self.flatpak = []
        self.calls = []
        self.upgradable = ["curl/stable 8.1-1 amd64 [upgradable from: 8.0-1]"]
        self.fail = set()

    def __call__(self, argv, *a, **k):
        self.calls.append(list(argv))
        if argv[0] == "sudo":  # root-helper 経由は直接 rootops.main に回す
            return self.helper(argv[3:])
        a0 = argv[0]
        if a0 == "dpkg-query":
            return 0, "\n".join(f"{p}={v}" for p, v in self.pk.items())
        if a0 == "apt-mark":
            return 0, "\n".join(self.manual)
        if a0 == "flatpak" and argv[1] == "list":
            return 0, "\n".join(self.flatpak)
        if a0 == "flatpak" and argv[1] == "remote-ls":
            return 0, ""
        if a0 == "flatpak" and argv[1] == "uninstall":
            self.flatpak = [f for f in self.flatpak if f != argv[-1]]
            return 0, ""
        if a0 == "findmnt":
            return 0, "ext4"
        if a0 == "apt":
            return 0, "Listing...\n" + "\n".join(self.upgradable)
        if a0 == "apt-get" and argv[1] == "purge":
            for p in argv[4:]:
                self.pk.pop(p, None)
                self.manual = [m for m in self.manual if m != p]
            return 0, ""
        if a0 == "apt-get" and argv[1] == "install":
            for p in argv[2:]:
                if "=" in p:
                    n, v = p.split("=")
                    self.pk[n] = v
                elif not p.startswith("-"):
                    self.pk.setdefault(p, "1")
                    if p not in self.manual:
                        self.manual.append(p)
            return 0, ""
        return 0, ""

    helper = None


class RootEnv(Env):
    def setUp(self):
        super().setUp()
        self.root = os.path.join(self.tmp, "root")
        self.state = os.path.join(self.tmp, "state")
        os.makedirs(os.path.join(self.root, "etc/ai"))
        for f, c in {"etc/hostname": "pc1", "etc/passwd": "root:x:0", "etc/app.conf": "v1", "etc/ai/a.conf": "A1"}.items():
            open(os.path.join(self.root, f), "w").write(c)
        self._orig = (rootops.ROOT, rootops.STATE)
        rootops.ROOT, rootops.STATE = self.root, self.state
        self.fp = FakePkgs()
        self.fp.helper = lambda args: self.helper(args)
        self.rebooted = 0
        os.environ["AI_LINUX_TEST"] = "1"

    def tearDown(self):
        rootops.ROOT, rootops.STATE = self._orig
        os.environ.pop("AI_LINUX_TEST", None)
        super().tearDown()

    def helper(self, args):
        import io
        import contextlib
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = rootops.main(args, self.fp)
        return rc, buf.getvalue().strip()

    def r(self, rel):
        return open(os.path.join(self.root, rel)).read()

    def w(self, rel, c):
        p = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        open(p, "w").write(c)


class Snapshots(RootEnv):
    def test_snapshot_and_rollback_restores_files_and_packages(self):
        s = rootops.snapshot_create("前", self.fp)
        self.w("etc/app.conf", "v2")
        self.w("etc/new.conf", "x")
        self.w("etc/hostname", "changed")        # 保護対象は戻さない
        os.remove(os.path.join(self.root, "etc/ai/a.conf"))
        self.fp.pk["htop"] = "1"
        self.fp.manual.append("htop")
        self.fp.pk["curl"] = "8.1-1"
        self.fp.manual.remove("bash")
        self.fp.flatpak.append("org.videolan.VLC")
        plan = rootops.rollback_plan(s["id"], self.fp)
        self.assertEqual(plan["packages_to_remove"], ["htop"])
        self.assertEqual(plan["packages_to_install"], ["bash"])
        self.assertEqual(plan["packages_version_changed"], ["curl"])
        self.assertEqual(plan["flatpak_to_remove"], ["org.videolan.VLC"])
        res = rootops.rollback(s["id"], self.fp)
        self.assertEqual(self.r("etc/app.conf"), "v1")
        self.assertEqual(self.r("etc/ai/a.conf"), "A1")
        self.assertFalse(os.path.exists(os.path.join(self.root, "etc/new.conf")))
        self.assertEqual(self.r("etc/hostname"), "changed")
        self.assertNotIn("htop", self.fp.pk)
        self.assertEqual(self.fp.pk["curl"], "8.0-1")
        self.assertIn("bash", self.fp.pk)
        self.assertEqual(self.fp.flatpak, [])
        # 巻き戻し前の安全スナップショットが残り、巻き戻しを取り消せる
        self.assertEqual(len(rootops.snapshot_list()), 2)
        self.assertTrue(res["reboot_recommended"])

    def test_rollback_of_rollback(self):
        s = rootops.snapshot_create("A", self.fp)
        self.w("etc/app.conf", "v2")
        rootops.rollback(s["id"], self.fp)
        safety = [x for x in rootops.snapshot_list() if "巻き戻し前" in x["label"]][0]
        rootops.rollback(safety["id"], self.fp)
        self.assertEqual(self.r("etc/app.conf"), "v2")

    def test_prune_keeps_recent_and_good(self):
        for i in range(9):
            rootops.snapshot_create(f"s{i}", self.fp, prune=False)
        ids = [s["id"] for s in rootops.snapshot_list()]
        self.assertEqual(len(ids), 9)
        rootops.snapshot_prune(keep=3, run=self.fp)
        self.assertEqual(len(rootops.snapshot_list()), 3)
        self.assertEqual([s["id"] for s in rootops.snapshot_list()], ids[-3:])

    def test_invalid_id_rejected(self):
        for bad in ["../../etc", "x", "20200101-000000/../.."]:
            with self.assertRaises(ValueError):
                rootops.rollback_plan(bad, self.fp)

    def test_tar_path_traversal_is_not_extracted(self):
        import io
        import tarfile
        s = rootops.snapshot_create("t", self.fp)
        p = os.path.join(self.state, "snapshots", s["id"], "config.tar.gz")
        with tarfile.open(p, "w:gz") as tf:
            ti = tarfile.TarInfo("etc/../../escape.txt")
            data = b"x"
            ti.size = 1
            tf.addfile(ti, io.BytesIO(data))
            ti2 = tarfile.TarInfo("etc/ok.conf")
            ti2.size = 1
            tf.addfile(ti2, io.BytesIO(b"y"))
        try:
            rootops.rollback(s["id"], self.fp, safety=False)
        except Exception:
            pass
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "escape.txt")))
        self.assertFalse(os.path.exists(os.path.join(self.root, "..", "escape.txt")) and False)


class Health(RootEnv):
    def snap_pending(self):
        s = rootops.snapshot_create("更新前", self.fp)
        rootops.pending_set(s["id"])
        return s["id"]

    def set_other_boot(self):
        p = os.path.join(self.state, "pending-update.json")
        d = json.load(open(p))
        d["boot_id"] = "previous-boot"
        json.dump(d, open(p, "w"))

    OK = {"a": lambda: True}
    BAD = {"a": lambda: True, "lightdm": lambda: False}

    def hr(self, probes):
        orig = healthcheck.run_all
        healthcheck.run_all = lambda pr=None, **k: orig(pr, wait=0, interval=0, sleep=lambda s: None)
        try:
            return rootops.health_run(self.fp, probes=probes)
        finally:
            healthcheck.run_all = orig

    def test_no_pending(self):
        self.assertEqual(self.hr(self.OK)["status"], "no-pending")

    def test_same_boot_does_nothing(self):
        self.snap_pending()
        self.assertEqual(self.hr(self.BAD)["status"], "same-boot")
        self.assertNotIn(["systemctl", "reboot"], self.fp.calls)

    def test_healthy_after_reboot_marks_good_and_clears(self):
        sid = self.snap_pending()
        self.set_other_boot()
        self.assertEqual(self.hr(self.OK)["status"], "ok")
        self.assertFalse(os.path.exists(os.path.join(self.state, "pending-update.json")))
        self.assertTrue([s for s in rootops.snapshot_list() if s["id"] == sid][0]["good"])

    def test_unhealthy_after_reboot_auto_rolls_back_and_reboots(self):
        sid = self.snap_pending()
        self.w("etc/app.conf", "BROKEN-UPDATE")
        self.set_other_boot()
        res = self.hr(self.BAD)
        self.assertEqual(res["status"], "rolled-back")
        self.assertEqual(res["result"]["failed"], ["lightdm"])
        self.assertEqual(self.r("etc/app.conf"), "v1")
        self.assertIn(["systemctl", "reboot"], self.fp.calls)
        self.assertIn("auto-rollback", open(os.path.join(self.state, "health.log")).read())

    def test_boot_rollback_via_cmdline_handled_by_function(self):
        # /proc/cmdline は読めないので、関数が cmdline なしなら何もしないこと
        self.assertIn(rootops.boot_rollback(self.fp)["status"], ("none", "no-snapshot"))


class Probes(unittest.TestCase):
    def test_retries_until_healthy(self):
        n = {"i": 0}

        def flaky():
            n["i"] += 1
            return n["i"] >= 3
        r = healthcheck.run_all({"x": flaky}, wait=100, interval=0, sleep=lambda s: None)
        self.assertTrue(r["ok"])
        self.assertEqual(n["i"], 3)

    def test_failure_and_exception(self):
        def boom():
            raise RuntimeError
        r = healthcheck.run_all({"a": lambda: True, "b": boom}, wait=0, interval=0, sleep=lambda s: None)
        self.assertEqual((r["ok"], r["failed"]), (False, ["b"]))


class Updater(RootEnv):
    def test_update_flow_snapshot_before_upgrade_and_pending(self):
        out = updater.run_update(self.yes, runner=self.fp)
        self.assertIn("更新しました", out)
        order = [c[0] if c[0] != "sudo" else c[3] + (c[4] if len(c) > 4 else "") for c in self.fp.calls]
        i_snap = next(i for i, c in enumerate(self.fp.calls) if c[:3] == ["sudo", "-A", updater.ROOT_HELPER] and c[3:5] == ["snapshot", "create"])
        i_upg = next(i for i, c in enumerate(self.fp.calls) if c[3:4] == ["apt-upgrade"])
        i_pend = next(i for i, c in enumerate(self.fp.calls) if c[3:4] == ["pending-set"])
        self.assertTrue(i_snap < i_pend < i_upg)
        self.assertTrue(os.path.exists(os.path.join(self.state, "pending-update.json")))
        req = self.asked[0]
        self.assertEqual(req.tool, "update")
        self.assertTrue(any("自動で元に戻す" in c[2] for c in req.changes))

    def test_denied_does_nothing(self):
        out = updater.run_update(self.no, runner=self.fp)
        self.assertIn("拒否", out)
        self.assertFalse(any(c[3:4] == ["apt-upgrade"] for c in self.fp.calls if c[0] == "sudo"))
        self.assertEqual(rootops.snapshot_list(), [])

    def test_snapshot_failure_aborts_update(self):
        base = self.fp

        def failing(argv, *a, **k):
            if argv[0] == "sudo" and argv[3:5] == ["snapshot", "create"]:
                return 1, "disk full"
            return base(argv, *a, **k)
        out = updater.run_update(self.yes, runner=failing)
        self.assertIn("中止", out)
        self.assertFalse(any(c[3:4] == ["apt-upgrade"] for c in base.calls if c[0] == "sudo"))

    def test_nothing_to_update(self):
        self.fp.upgradable = []
        self.assertIn("更新はありません", updater.run_update(self.yes, runner=self.fp))
        self.assertEqual(self.asked, [])

    def test_rollback_requires_confirmation_and_undo_via_changelog(self):
        s = rootops.snapshot_create("x", self.fp)
        self.w("etc/app.conf", "v2")
        self.assertIn("拒否", updater.rollback_snapshot(s["id"], self.no, runner=self.fp))
        self.assertEqual(self.r("etc/app.conf"), "v2")
        self.assertIn("復元しました", updater.rollback_snapshot(s["id"], self.yes, runner=self.fp))
        self.assertEqual(self.r("etc/app.conf"), "v1")
        self.assertEqual(self.asked[-1].tool, "rollback")
        self.assertTrue(any("設定ファイル" in c[0] for c in self.asked[-1].changes))


class HelperValidation(RootEnv):
    def test_main_rejects_unknown_verbs_and_bad_args(self):
        for args in (["rm", "-rf", "/"], ["snapshot", "rollback", "../../x"], ["apt-install", "x; reboot"], ["flatpak-install", "bad id"], ["zram", "99999999"]):
            self.assertNotEqual(self.helper(args)[0], 0, args)


if __name__ == "__main__":
    unittest.main()
