"""v0.9 milestone 1+: デュアルブート時の EFI 配置と Windows 非破壊、alongside、警告。"""
import hashlib
import os
import shutil
import subprocess
import tempfile
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
INC = os.path.join(ROOT, "live/config/includes.chroot_after_packages")
PKGS = os.path.join(ROOT, "live/config/package-lists/daily.list.chroot")
ESP_LIB = os.path.join(INC, "usr/lib/ai-linux/esp-lib.sh")


def _read(*parts):
    p = os.path.join(*parts)
    with open(p, encoding="utf-8") as f:
        return f.read()


def _run_lib(*commands, env=None):
    script = "set -eu\n. \"%s\"\n%s\n" % (ESP_LIB, "\n".join(commands))
    r = subprocess.run(
        ["sh", "-c", script],
        capture_output=True,
        text=True,
        env=env,
    )
    return r


class PackageAndCalamares(unittest.TestCase):
    def test_os_prober_in_package_list(self):
        t = _read(PKGS)
        pkgs = [ln.strip() for ln in t.splitlines() if ln.strip() and not ln.strip().startswith("#")]
        self.assertIn("os-prober", pkgs)
        self.assertIn("ntfs-3g", pkgs)

    def test_bootloader_id_is_ai_linux(self):
        bl = _read(INC, "etc/calamares/modules/bootloader.conf")
        self.assertIn('efiBootloaderId: "ai-linux"', bl)
        self.assertIn("installEFIFallback: false", bl)
        wr = _read(INC, "usr/lib/ai-linux/grub-install")
        self.assertIn("--bootloader-id=ai-linux", wr)
        self.assertIn("strip_removable", wr)
        ai = _read(INC, "usr/lib/ai-linux/autoinstall.sh")
        self.assertIn("--bootloader-id=ai-linux", ai)
        self.assertNotIn("--bootloader-id=AILinux", ai)

    def test_partition_alongside_default(self):
        t = _read(INC, "etc/calamares/modules/partition.conf")
        self.assertIn("initialPartitioningChoice: alongside", t)
        self.assertIn("allowManualPartitioning: true", t)
        self.assertIn('defaultFileSystemType: "ext4"', t)

    def test_welcome_offline_and_license_warning(self):
        w = _read(INC, "etc/calamares/modules/welcome.conf")
        self.assertNotIn("internetCheckUrl", w)
        self.assertIn("requiredStorage:", w)
        lic = _read(INC, "etc/calamares/modules/license.conf")
        self.assertIn("windows-dualboot", lic)
        self.assertIn("required: true", lic)
        txt = _read(INC, "usr/share/calamares/ai-linux/windows-dualboot.txt")
        self.assertIn("BitLocker", txt)
        self.assertIn("高速スタートアップ", txt)
        self.assertIn("EFI/Microsoft", txt)
        self.assertIn("EFI/ai-linux", txt)
        st = _read(INC, "etc/calamares/settings.conf")
        self.assertIn("- license", st)

    def test_autoinstall_alongside_mode_and_bitlocker_guard(self):
        t = _read(INC, "usr/lib/ai-linux/autoinstall.sh")
        self.assertIn("ai-linux.autoinstall-mode=*", t)
        self.assertIn("autoinstall-shrink", t)
        self.assertIn("ai_linux_disk_has_bitlocker", t)
        self.assertIn("refusing to shrink BitLocker", t)
        self.assertIn("ESP=$ESP left untouched", t)
        # erase 経路ではこれまでどおり wipefs するが、alongside では呼ばない位置にある
        self.assertIn("wipefs -a", t)
        self.assertIn('MODE="erase"', t)


class EspLibSafety(unittest.TestCase):
    def test_windows_detection_and_fallback_skip(self):
        tmp = tempfile.mkdtemp(prefix="ai-esp-")
        try:
            win = os.path.join(tmp, "EFI", "Microsoft", "Boot")
            ours = os.path.join(tmp, "EFI", "ai-linux")
            os.makedirs(win)
            os.makedirs(ours)
            bootmgfw = os.path.join(win, "bootmgfw.efi")
            with open(bootmgfw, "wb") as f:
                f.write(b"FAKE-WINDOWS-BOOTMGFW-DO-NOT-TOUCH\n")
            marker = os.path.join(win, "unique-marker.bin")
            with open(marker, "wb") as f:
                f.write(b"unique-microsoft-payload-v09\n")
            with open(os.path.join(ours, "shimx64.efi"), "wb") as f:
                f.write(b"OUR-SHIM\n")
            with open(os.path.join(ours, "grub.cfg"), "w") as f:
                f.write("set timeout=0\n")
            # 既存の Windows 用 EFI/BOOT 予備も残す
            boot = os.path.join(tmp, "EFI", "BOOT")
            os.makedirs(boot)
            bootx64 = os.path.join(boot, "BOOTX64.EFI")
            with open(bootx64, "wb") as f:
                f.write(b"WINDOWS-FALLBACK-BOOTX64\n")

            def digest(path):
                h = hashlib.sha256()
                with open(path, "rb") as f:
                    h.update(f.read())
                return h.hexdigest()

            before = {
                "bootmgfw": digest(bootmgfw),
                "marker": digest(marker),
                "bootx64": digest(bootx64),
            }
            r = _run_lib(
                'ai_linux_windows_on_esp "%s" && echo DETECTED || echo MISSING' % tmp,
                'ai_linux_maybe_install_fallback "%s"' % tmp,
            )
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("DETECTED", r.stdout)
            self.assertIn("leaving EFI/BOOT and EFI/Microsoft untouched", r.stderr)
            after = {
                "bootmgfw": digest(bootmgfw),
                "marker": digest(marker),
                "bootx64": digest(bootx64),
            }
            self.assertEqual(before, after)
            # 自前のファイルで BOOT を上書きしていない
            with open(bootx64, "rb") as f:
                self.assertEqual(f.read(), b"WINDOWS-FALLBACK-BOOTX64\n")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_linux_only_writes_efi_boot_fallback(self):
        tmp = tempfile.mkdtemp(prefix="ai-esp-")
        try:
            ours = os.path.join(tmp, "EFI", "ai-linux")
            os.makedirs(ours)
            with open(os.path.join(ours, "shimx64.efi"), "wb") as f:
                f.write(b"OUR-SHIM\n")
            with open(os.path.join(ours, "grubx64.efi"), "wb") as f:
                f.write(b"OUR-GRUB\n")
            with open(os.path.join(ours, "grub.cfg"), "w") as f:
                f.write("# cfg\n")
            r = _run_lib(
                'ai_linux_windows_on_esp "%s" && echo DETECTED || echo NONE' % tmp,
                'ai_linux_maybe_install_fallback "%s"' % tmp,
            )
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("NONE", r.stdout)
            self.assertIn("shim fallback installed", r.stderr)
            boot = os.path.join(tmp, "EFI", "BOOT")
            with open(os.path.join(boot, "BOOTX64.EFI"), "rb") as f:
                self.assertEqual(f.read(), b"OUR-SHIM\n")
            with open(os.path.join(boot, "grub.cfg"), "r") as f:
                self.assertEqual(f.read(), "# cfg\n")
            self.assertFalse(os.path.isdir(os.path.join(tmp, "EFI", "Microsoft")))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_our_efi_id_helper(self):
        r = _run_lib(
            'ai_linux_is_our_efi_id ai-linux && echo ok1',
            'ai_linux_is_our_efi_id AILinux && echo ok2',
            'ai_linux_is_our_efi_id Microsoft && echo bad || echo ok3',
            'ai_linux_is_our_efi_id BOOT && echo bad || echo ok4',
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.split(), ["ok1", "ok2", "ok3", "ok4"])


if __name__ == "__main__":
    unittest.main()
