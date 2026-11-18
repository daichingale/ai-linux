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
