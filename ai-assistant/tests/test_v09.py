"""v0.9 milestone 1+: デュアルブート時の EFI 配置と Windows 非破壊、alongside、警告。"""
import hashlib
from pathlib import Path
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


UNINSTALL = os.path.join(INC, "usr/lib/ai-linux/uninstall")


class UninstallSafety(unittest.TestCase):
    def _tree(self):
        tmp = tempfile.mkdtemp(prefix="ai-uninst-")
        win = os.path.join(tmp, "EFI", "Microsoft", "Boot")
        boot = os.path.join(tmp, "EFI", "BOOT")
        ours = os.path.join(tmp, "EFI", "ai-linux")
        legacy = os.path.join(tmp, "EFI", "AILinux")
        os.makedirs(win)
        os.makedirs(boot)
        os.makedirs(ours)
        os.makedirs(legacy)
        Path(win, "bootmgfw.efi").write_bytes(b"MS-BOOTMGFW\n")
        Path(win, "marker.bin").write_bytes(b"unique-microsoft-v09-uninstall\n")
        Path(boot, "BOOTX64.EFI").write_bytes(b"WINDOWS-FALLBACK\n")
        Path(ours, "shimx64.efi").write_bytes(b"OUR-SHIM\n")
        Path(legacy, "old.txt").write_text("legacy\n", encoding="utf-8")
        return tmp

    def _mock(self, tmp):
        mock = os.path.join(tmp, "mock-efibootmgr")
        log = os.path.join(tmp, "efibootmgr-args.log")
        body = (
            "#!/bin/sh\n"
            "echo \"$@\" >> \"%s\"\n"
            "if [ \"$1\" = \"-v\" ] || [ \"$#\" -eq 0 ]; then\n"
            "cat <<'E'\n"
            "BootCurrent: 0001\n"
            "BootOrder: 0001,0000,0003\n"
            "Boot0000* Windows Boot Manager\tHD(1,GPT,0000)/File(\\EFI\\Microsoft\\Boot\\bootmgfw.efi)\n"
            "Boot0001* ai-linux\tHD(1,GPT,0000)/File(\\EFI\\ai-linux\\shimx64.efi)\n"
            "Boot0003* Other App\tHD(1,GPT,0000)/File(\\EFI\\Other\\boot.efi)\n"
            "E\n"
            "fi\n"
            "exit 0\n"
        ) % log
        with open(mock, "w", encoding="utf-8") as f:
            f.write(body)
        os.chmod(mock, 0o755)
        return mock, log

    def _run(self, tmp, mock, *args, env_extra=None, input_text=None):
        env = os.environ.copy()
        env["AI_LINUX_ESP"] = tmp
        env["AI_LINUX_EFIBOOTMGR"] = mock
        if env_extra:
            env.update(env_extra)
        return subprocess.run(
            ["sh", UNINSTALL, *args],
            capture_output=True,
            text=True,
            env=env,
            input=input_text,
        )

    def test_preview_lists_only_our_paths(self):
        tmp = self._tree()
        try:
            mock, _log = self._mock(tmp)
            r = self._run(tmp, mock, "--preview")
            self.assertEqual(r.returncode, 0, r.stderr)
            out = r.stdout
            self.assertIn("まだ何も変更していません", out)
            self.assertIn(os.path.join(tmp, "EFI", "ai-linux"), out)
            self.assertIn(os.path.join(tmp, "EFI", "AILinux"), out)
            self.assertIn("0001", out)
            self.assertIn("Windows Boot Manager を先頭: 0000", out)
            self.assertIn("触らないもの", out)
            self.assertIn("EFI/Microsoft", out)
            delete, _, _keep = out.partition("【触らないもの】")
            self.assertIn("削除する予定", delete)
            self.assertNotIn("/EFI/Microsoft", delete)
            self.assertNotIn("/EFI/BOOT", delete)
            self.assertTrue(os.path.exists(os.path.join(tmp, "EFI", "Microsoft", "Boot", "marker.bin")))
            self.assertTrue(os.path.exists(os.path.join(tmp, "EFI", "BOOT", "BOOTX64.EFI")))
            self.assertTrue(os.path.exists(os.path.join(tmp, "EFI", "ai-linux", "shimx64.efi")))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_apply_without_confirm_does_nothing(self):
        tmp = self._tree()
        try:
            mock, log = self._mock(tmp)
            r = self._run(tmp, mock, "--apply", "--i-understand")
            self.assertNotEqual(r.returncode, 0)
            self.assertTrue(os.path.exists(os.path.join(tmp, "EFI", "ai-linux", "shimx64.efi")))
            self.assertTrue(os.path.exists(os.path.join(tmp, "EFI", "Microsoft", "Boot", "marker.bin")))
            logged = ""
            if os.path.exists(log):
                with open(log, encoding="utf-8") as f:
                    logged = f.read()
            self.assertNotIn(" -B", " " + logged.replace("\n", " "))
            self.assertNotRegex(logged, r"(^|\n)-o ")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_apply_removes_only_our_files_and_reorders(self):
        tmp = self._tree()
        try:
            mock, log = self._mock(tmp)
            ms = os.path.join(tmp, "EFI", "Microsoft", "Boot", "marker.bin")
            bootf = os.path.join(tmp, "EFI", "BOOT", "BOOTX64.EFI")
            before_ms = Path(ms).read_bytes()
            before_boot = Path(bootf).read_bytes()
            r = self._run(
                tmp,
                mock,
                "--apply",
                "--i-understand",
                env_extra={"AI_LINUX_UNINSTALL_CONFIRM": "削除する"},
            )
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertFalse(os.path.exists(os.path.join(tmp, "EFI", "ai-linux")))
            self.assertFalse(os.path.exists(os.path.join(tmp, "EFI", "AILinux")))
            self.assertTrue(os.path.exists(os.path.join(tmp, "EFI", "Microsoft", "Boot", "bootmgfw.efi")))
            self.assertEqual(Path(ms).read_bytes(), before_ms)
            self.assertEqual(Path(bootf).read_bytes(), before_boot)
            with open(log, encoding="utf-8") as f:
                logged = f.read()
            self.assertIn("-o 0000,0003", logged)
            self.assertIn("-b 0001 -B", logged)
            self.assertNotIn("Microsoft", logged)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_desktop_and_windows_docs_exist(self):
        desk = _read(INC, "usr/share/applications/ai-linux-uninstall.desktop")
        self.assertIn("Name[ja]=AI入りLinuxを削除", desk)
        self.assertIn("uninstall-gui", desk)
        self.assertTrue(os.path.islink(os.path.join(INC, "usr/sbin/ai-linux-uninstall")) or
                        os.path.isfile(os.path.join(INC, "usr/sbin/ai-linux-uninstall")))
        wr = _read(ROOT, "windows/README.txt")
        self.assertIn("diskmgmt.msc", wr)
        self.assertIn("設定", wr)
        self.assertIn("USB 書き込みツール", wr)
        ps = _read(ROOT, "windows/Remove-AILinuxBoot.ps1")
        self.assertIn("-Apply", ps)
        self.assertIn("EFI\\Microsoft", ps)
        self.assertIn("削除する", ps)
        self.assertIn("mountvol", ps)


if __name__ == "__main__":
    unittest.main()
