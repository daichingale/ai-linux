"""v0.7: オフラインインストールと日常使いパッケージの設定がリポジトリに入っていること。"""
import os
import unittest

ROOT = os.path.join(os.path.dirname(__file__), "..", "..")
INC = os.path.join(ROOT, "live/config/includes.chroot_after_packages")
PKGS = os.path.join(ROOT, "live/config/package-lists/daily.list.chroot")


def _read(*parts):
    p = os.path.join(*parts)
    with open(p, encoding="utf-8") as f:
        return f.read()


class DailyDriverConfig(unittest.TestCase):
    def test_package_list_has_offline_bootloader_and_daily_apps(self):
        t = _read(PKGS)
        for name in (
            "dosfstools", "grub2-common", "grub-efi-amd64-bin", "grub-efi-amd64-signed",
            "shim-signed", "efibootmgr", "mokutil", "grub-pc-bin",
            "xfce4-power-manager", "upower", "tlp",
            "unattended-upgrades", "bluez", "blueman",
            "cups", "cups-filters", "system-config-printer", "simple-scan",
            "xarchiver", "thunar-archive-plugin", "zip", "unzip",
            "parole", "ufw", "ntfs-3g", "exfatprogs",
        ):
            self.assertIn(name, t)
        # 巨大バンドルは入れない
        self.assertNotIn("printer-driver-all", t)
        self.assertNotIn("nvidia-driver", t)
        self.assertNotIn("libreoffice", t)

    def test_calamares_offline_and_postinst(self):
        boot = _read(INC, "usr/share/calamares/helpers/calamares-bootloader-config")
        self.assertNotIn("apt-get", boot)
        self.assertIn("shim-signed", boot)
        bl = _read(INC, "etc/calamares/modules/bootloader.conf")
        self.assertIn("/usr/lib/ai-linux/grub-install", bl)
        self.assertIn('efiBootLoader: "grub"', bl)
        self.assertIn("installEFIFallback: false", bl)
        settings = _read(INC, "etc/calamares/settings.conf")
        self.assertIn("shellprocess", settings)
        # bootloader のあとに postinst が走る
        exec_part = settings.split("- exec:", 1)[1].split("- show:", 1)[0]
        self.assertLess(exec_part.find("bootloader\n"), exec_part.find("shellprocess"))
        sp = _read(INC, "etc/calamares/modules/shellprocess.conf")
        self.assertIn("calamares-postinst", sp)
        self.assertIn("dontChroot: false", sp)

    def test_grub_install_wrapper_adds_secure_boot_flag(self):
        t = _read(INC, "usr/lib/ai-linux/grub-install")
        self.assertIn("--uefi-secure-boot", t)
        self.assertIn("/usr/sbin/grub-install", t)

    def test_postinst_unmasks_updates_and_enables_ufw_without_running_ufw(self):
        t = _read(INC, "usr/lib/ai-linux/calamares-postinst")
        self.assertIn("unmask", t)
        self.assertIn("apt-daily.timer", t)
        self.assertIn("unattended-upgrades.service", t)
        self.assertIn("restrict-unattended-origins", t)
        self.assertIn("ENABLED=yes", t)
        # Linux 専用時のフォールバック経路は esp-lib。Windows があるときは書かない。
        self.assertIn("ai-linux/esp-lib.sh", t)
        self.assertIn("leaving EFI/Microsoft untouched", t)
        lib = _read(INC, "usr/lib/ai-linux/esp-lib.sh")
        self.assertIn("EFI/BOOT/grub.cfg", lib)
        self.assertIn("DEFAULT_INPUT_POLICY", t)
        # ライブ側のファイアウォールを変えない
        self.assertNotRegex(t, r"(?m)^\s*ufw\s")

    def test_hook_keeps_live_updates_masked_and_cups_socket(self):
        hook = _read(ROOT, "live/config/hooks/live/0100-ai-linux.hook.chroot")
        self.assertIn("apt-daily.timer", hook)
        self.assertIn("unattended-upgrades.service", hook)
        self.assertIn("systemctl mask", hook)
        daily = _read(ROOT, "live/config/hooks/live/0105-ai-linux-daily.hook.chroot")
        self.assertIn("cups.socket", daily)
        self.assertIn("disable bluetooth.service", daily)
        self.assertIn("restrict-unattended-origins", daily)
        helper = _read(INC, "usr/lib/ai-linux/restrict-unattended-origins")
        self.assertIn("Origins-Pattern", helper)
        self.assertIn("Debian-Security", helper)

    def test_panel_has_power_plugin(self):
        t = _read(INC, "etc/skel/.config/xfce4/xfconf/xfce-perchannel-xml/xfce4-panel.xml")
        self.assertIn("power-manager-plugin", t)
        pm = _read(INC, "etc/skel/.config/xfce4/xfconf/xfce-perchannel-xml/xfce4-power-manager.xml")
        self.assertIn("handle-brightness-keys", pm)

    def test_autoinstall_uses_same_helpers_and_refuses_live_device(self):
        t = _read(INC, "usr/lib/ai-linux/autoinstall.sh")
        self.assertIn("calamares-postinst", t)
        self.assertIn("/usr/lib/ai-linux/grub-install", t)
        self.assertIn("filesystem.squashfs", t)
        self.assertIn("refusing device", t)


if __name__ == "__main__":
    unittest.main()
