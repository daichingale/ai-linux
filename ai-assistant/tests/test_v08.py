"""v0.8: 起動短縮・Win代替・本文検索・バックアップ・機種に合わせたモデル選定の設定。"""
import os
import unittest

ROOT = os.path.join(os.path.dirname(__file__), "..", "..")
INC = os.path.join(ROOT, "live/config/includes.chroot_after_packages")
PKGS = os.path.join(ROOT, "live/config/package-lists/daily.list.chroot")


def _read(*parts):
    p = os.path.join(*parts)
    with open(p, encoding="utf-8") as f:
        return f.read()


class BootSpeedConfig(unittest.TestCase):
    def test_cryptsetup_initramfs_not_in_package_list(self):
        t = _read(PKGS)
        pkgs = [ln.strip() for ln in t.splitlines() if ln.strip() and not ln.strip().startswith("#")]
        self.assertNotIn("cryptsetup-initramfs", pkgs)
        # オフラインインストール用のブートローダは残す
        self.assertIn("shim-signed", t)
        self.assertIn("grub-efi-amd64-signed", t)

    def test_initramfs_skips_cryptsetup_keeps_lz4(self):
        t = _read(INC, "etc/initramfs-tools/conf.d/ai-linux.conf")
        self.assertIn("COMPRESS=lz4", t)
        self.assertIn("CRYPTSETUP=n", t)

    def test_tlp_deferred_after_graphical(self):
        unit = _read(INC, "etc/systemd/system/ai-linux-tlp-defer.service")
        self.assertIn("After=graphical.target", unit)
        self.assertIn("systemctl start tlp.service", unit)
        hook = _read(ROOT, "live/config/hooks/live/0105-ai-linux-daily.hook.chroot")
        self.assertIn("disable tlp.service", hook)
        self.assertIn("enable ai-linux-tlp-defer.service", hook)
        # cups / bluetooth の遅延は維持
        self.assertIn("cups.socket", hook)
        self.assertIn("disable bluetooth.service", hook)


class SmartFeaturesConfig(unittest.TestCase):
    def test_poppler_and_rsync_present(self):
        daily = _read(PKGS)
        pkgs = [ln.strip() for ln in daily.splitlines() if ln.strip() and not ln.strip().startswith("#")]
        self.assertIn("poppler-utils", pkgs)
        system = _read(ROOT, "live/config/package-lists/system.list.chroot")
        self.assertIn("rsync", system)

    def test_units_and_bins_wired(self):
        hook = _read(ROOT, "live/config/hooks/live/0100-ai-linux.hook.chroot")
        self.assertIn("ai-hwprobe", hook)
        self.assertIn("ai-linux-filesearch.timer", hook)
        self.assertIn("ai-linux-backup.timer", hook)
        self.assertIn("ai-linux-hwprobe.service", hook)
        build = _read(ROOT, "scripts/build.sh")
        self.assertIn("ai-filesearch", build)
        self.assertIn("ai-backup", build)
        self.assertIn("ai-hwprobe", build)
        hw = _read(INC, "etc/systemd/system/ai-linux-hwprobe.service")
        self.assertIn("ai-hwprobe", hw)
        fs = _read(INC, "etc/systemd/user/ai-linux-filesearch.service")
        self.assertIn("Nice=19", fs)
        self.assertIn("IOSchedulingClass=idle", fs)
        bk = _read(INC, "etc/systemd/user/ai-linux-backup.service")
        self.assertIn("ai-backup run", bk)
        warm = _read(INC, "usr/lib/ai-linux/ollama-warmup.sh")
        self.assertIn("hwprofile.json", warm)
        self.assertIn("$MODEL", warm)

    def test_prompts_mention_new_features(self):
        rs = _read(ROOT, "assistant-rs/src/agent.rs")
        py = _read(ROOT, "ai-assistant/ai_assistant/agent.py")
        for t in (rs, py):
            self.assertIn("本文検索", t)
            self.assertIn("昨日の状態に戻して", t)
            self.assertIn("自己改変は拒否", t)
