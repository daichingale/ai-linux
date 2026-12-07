"""v1.0: 更新の事前ダウンロード・apt 取り消し・音声モデル・署名つき部品更新(root 側)。"""
import io
import json
import os
import subprocess
import tarfile
import tempfile
import unittest

from envfix import Env  # noqa: F401
from ai_assistant import rootops

SIM = """NOTE: This is only a simulation!
Inst curl [8.0-1] (8.1-1 Debian:13.2/stable [amd64])
Inst libssl3t64 [3.5.0-1] (3.5.1-1 Debian-Security:13/stable-security [amd64])
Conf curl (8.1-1 Debian:13.2/stable [amd64])
"""

HIST = """
Start-Date: 2026-12-01  10:00:00
Commandline: apt-get install -y vlc
Install: vlc:amd64 (3.0.21-1), libvlc5:amd64 (3.0.21-1, automatic)
End-Date: 2026-12-01  10:01:00

Start-Date: 2026-12-02  09:00:00
Commandline: apt-get -y dist-upgrade
Upgrade: curl:amd64 (8.0-1, 8.1-1), libssl3t64:amd64 (3.5.0-1, 3.5.1-1)
End-Date: 2026-12-02  09:01:00
"""


class V10(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        rootops.STATE = os.path.join(self.tmp, "state")
        rootops.ROOT = os.path.join(self.tmp, "root")
        os.makedirs(rootops.ROOT)
        rootops.APT_ARCHIVES = os.path.join(self.tmp, "archives")
        os.makedirs(rootops.APT_ARCHIVES)
        rootops.APT_HISTORY = os.path.join(self.tmp, "history.log")
        rootops.PUBLIC_STATUS = os.path.join(self.tmp, "pub", "status.json")

    def test_parse_simulate(self):
        pk = rootops.parse_simulate(SIM)
        self.assertEqual([p["name"] for p in pk], ["curl", "libssl3t64"])
        self.assertEqual(pk[0]["current"], "8.0-1")
        self.assertTrue(pk[1]["security"])
        self.assertFalse(pk[0]["security"])

    def test_undo_plan_uses_cache(self):
        open(rootops.APT_HISTORY, "w").write(HIST)
        open(os.path.join(rootops.APT_ARCHIVES, "curl_8.0-1_amd64.deb"), "w").write("x")
        plan = rootops.apt_undo_plan()
        self.assertTrue(plan["ok"])
        self.assertEqual(plan["downgrade"], ["curl=8.0-1"])
        self.assertEqual(plan["missing"], ["libssl3t64=3.5.0-1"])
        self.assertEqual(plan["remove"], [])

    def test_undo_plan_install(self):
        open(rootops.APT_HISTORY, "w").write(HIST.split("\n\nStart-Date: 2026-12-02")[0] + "\n")
        plan = rootops.apt_undo_plan()
        self.assertEqual(plan["remove"], ["vlc", "libvlc5"])

    def test_whisper_rejects_unknown_and_bad_hash(self):
        with self.assertRaises(ValueError):
            rootops.whisper_pull("../../etc/passwd")
        rootops.WHISPER_DIR = os.path.join(self.tmp, "w")

        def fake(argv, *a, **k):
            if argv[0] == "curl":
                open(argv[argv.index("-o") + 1], "wb").write(b"not a model")
            return 0, ""
        r = rootops.whisper_pull("base-q5_1", fake)
        self.assertFalse(r["ok"])
        self.assertIn("SHA-256", r["error"])
        self.assertFalse(os.path.exists(os.path.join(rootops.WHISPER_DIR, "ggml-base-q5_1.bin")))

    def _bundle(self, members, sign_ok=True, version="1.1.0-test", valid_until="2099-01-01", manifest_extra=None):
        d = os.path.join(self.tmp, "dl")
        os.makedirs(d, exist_ok=True)
        b = os.path.join(d, "ai-linux-components.tar.gz")
        with tarfile.open(b, "w:gz") as tf:
            for name, data in members:
                ti = tarfile.TarInfo(name)
                ti.size = len(data)
                ti.mode = 0o755
                tf.addfile(ti, io.BytesIO(data))
        import hashlib
        h = hashlib.sha256(open(b, "rb").read()).hexdigest()
        m = {"version": version, "bundle": "ai-linux-components.tar.gz"}
        if valid_until:
            m["valid_until"] = valid_until
        m.update(manifest_extra or {})
        open(os.path.join(d, "manifest.json"), "w").write(json.dumps(m))
        hm = hashlib.sha256(open(os.path.join(d, "manifest.json"), "rb").read()).hexdigest()
        open(os.path.join(d, "SHA256SUMS"), "w").write(f"{h}  ai-linux-components.tar.gz\n{hm}  manifest.json\n")
        open(os.path.join(d, "SHA256SUMS.sig"), "w").write("sig")
        return b

    def test_component_apply_and_rollback(self):
        b = self._bundle([("usr/local/bin/ai-voice", b"new")])
        os.makedirs(os.path.join(rootops.ROOT, "usr/local/bin"))
        open(os.path.join(rootops.ROOT, "usr/local/bin/ai-voice"), "w").write("old")
        ok = lambda argv, *a, **k: (0, "") if argv[0] == "gpgv" else (1, "")
        r = rootops.component_apply(b, ok)
        self.assertTrue(r["ok"])
        self.assertEqual(open(os.path.join(rootops.ROOT, "usr/local/bin/ai-voice")).read(), "new")
        rootops.component_rollback()
        self.assertEqual(open(os.path.join(rootops.ROOT, "usr/local/bin/ai-voice")).read(), "old")

    def test_component_rejects_bad_sig_and_paths(self):
        b = self._bundle([("usr/local/bin/ai-voice", b"new")])
        bad = lambda argv, *a, **k: (1, "BAD signature")
        with self.assertRaises(ValueError):
            rootops.component_apply(b, bad)
        ok = lambda argv, *a, **k: (0, "")
        b2 = self._bundle([("etc/sudoers", b"evil")])
        with self.assertRaises(ValueError):
            rootops.component_apply(b2, ok)
        b3 = self._bundle([("usr/local/bin/../../../etc/shadow", b"evil")])
        with self.assertRaises(ValueError):
            rootops.component_apply(b3, ok)

    def test_component_real_gpg_signature(self):
        home = "/workspace/ai-linux-keys/gnupg"
        pub = "/workspace/ai-linux-keys/pub.gpg"
        if not os.path.isdir(home):
            self.skipTest("署名鍵はビルド機にだけある")
        b = self._bundle([("usr/local/bin/ai-voice", b"new")])
        d = os.path.dirname(b)
        os.remove(os.path.join(d, "SHA256SUMS.sig"))
        subprocess.run(["gpg", "--homedir", home, "--batch", "--yes", "--detach-sign", "-o", os.path.join(d, "SHA256SUMS.sig"),
                        os.path.join(d, "SHA256SUMS")], check=True, capture_output=True)
        rootops.KEYRING = pub
        self.assertTrue(rootops.component_verify(b)["ok"])
        open(os.path.join(d, "SHA256SUMS"), "a").write("tampered\n")
        with self.assertRaises(ValueError):
            rootops.component_verify(b)


    # ---- v1.1: 巻き戻し防止・有効期限・差し替え対策 ----
    def _installed(self, ver):
        os.makedirs(os.path.join(rootops.ROOT, "usr/share/ai-linux"), exist_ok=True)
        open(os.path.join(rootops.ROOT, "usr/share/ai-linux/components.json"), "w").write(json.dumps({"version": ver}))

    def test_v11_version_key(self):
        k = rootops.version_key
        self.assertLess(k("1.0.0-test"), k("1.1.0-test"))
        self.assertLess(k("1.1.0-test"), k("1.1.0"))
        self.assertLess(k("1.1.0"), k("1.1.1-test"))
        self.assertLess(k("1.9.0"), k("1.10.0"))
        with self.assertRaises(ValueError):
            k("1.0; rm -rf /")

    def test_v11_rejects_same_or_older_version(self):
        ok = lambda argv, *a, **k: (0, "")
        self._installed("1.1.0-test")
        for v in ("1.1.0-test", "1.0.0-test"):
            b = self._bundle([("usr/local/bin/ai-voice", b"new")], version=v)
            with self.assertRaises(ValueError, msg=v):
                rootops.component_apply(b, ok)
        b = self._bundle([("usr/local/bin/ai-voice", b"new")], version="1.1.1-test")
        os.makedirs(os.path.join(rootops.ROOT, "usr/local/bin"), exist_ok=True)
        self.assertEqual(rootops.component_apply(b, ok)["version"], "1.1.1-test")

    def test_v11_expiry(self):
        ok = lambda argv, *a, **k: (0, "")
        self._installed("1.0.0-test")
        b = self._bundle([("usr/local/bin/ai-voice", b"new")], valid_until="2020-01-01")
        with self.assertRaises(ValueError):
            rootops.component_apply(b, ok)
        b = self._bundle([("usr/local/bin/ai-voice", b"new")], valid_until=None)
        with self.assertRaises(ValueError):
            rootops.component_apply(b, ok)

    def test_v11_manifest_must_be_signed_and_match(self):
        ok = lambda argv, *a, **k: (0, "")
        self._installed("1.0.0-test")
        b = self._bundle([("usr/local/bin/ai-voice", b"new")])
        # 署名済みの SHA256SUMS に載っていない manifest(版を書き換えたもの)
        open(os.path.join(os.path.dirname(b), "manifest.json"), "w").write(json.dumps({"version": "9.9.9", "bundle": "ai-linux-components.tar.gz", "valid_until": "2099-01-01"}))
        with self.assertRaises(ValueError):
            rootops.component_apply(b, ok)
        b = self._bundle([("usr/local/bin/ai-voice", b"new")], manifest_extra={"bundle": "other.tar.gz"})
        with self.assertRaises(ValueError):
            rootops.component_apply(b, ok)

    def test_v11_swap_after_verify_has_no_effect(self):
        """確認の後に利用者側のファイルを差し替えても、複製したものが適用される。"""
        self._installed("1.0.0-test")
        b = self._bundle([("usr/local/bin/ai-voice", b"good")])
        os.makedirs(os.path.join(rootops.ROOT, "usr/local/bin"), exist_ok=True)
        def swap(argv, *a, **k):
            if argv[0] == "gpgv":
                with tarfile.open(b, "w:gz") as tf:
                    ti = tarfile.TarInfo("usr/local/bin/ai-voice"); ti.size = 4; ti.mode = 0o755
                    tf.addfile(ti, io.BytesIO(b"evil"))
                return (0, "")
            return (1, "")
        rootops.component_apply(b, swap)
        self.assertEqual(open(os.path.join(rootops.ROOT, "usr/local/bin/ai-voice")).read(), "good")


if __name__ == "__main__":
    unittest.main()
