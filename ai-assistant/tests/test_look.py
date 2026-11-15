"""見た目(macOS風)の設定: ライト/ダークの一括切替と取り消し、軽量化スイッチ、設定ファイルの整合。"""
import os
import re
import unittest
import xml.dom.minidom as md

from envfix import Env
from ai_assistant import appearance, settings_actions as sa, settings_flow, settings_intent as si

ROOT = os.path.join(os.path.dirname(__file__), "..", "..")
INC = os.path.join(ROOT, "live/config/includes.chroot_after_packages")
X = os.path.join(INC, "etc/skel/.config/xfce4/xfconf/xfce-perchannel-xml")


class Flow(Env):
    def test_dark_switches_everything_together_and_undo(self):
        self.sys.xf[("xfwm4", "/general/theme")] = "WhiteSur-Light-solid"
        self.sys.xf[("xsettings", "/Net/IconThemeName")] = "WhiteSur"
        settings_flow.change([("dark_mode", "on")], self.yes)
        self.assertEqual(self.sys.xf[("xsettings", "/Net/ThemeName")], "WhiteSur-Dark-solid")
        self.assertEqual(self.sys.xf[("xsettings", "/Net/IconThemeName")], "WhiteSur-dark")
        self.assertEqual(self.sys.xf[("xfwm4", "/general/theme")], "WhiteSur-Dark-solid")
        self.assertIn(["ai-linux-appearance", "dark"], self.sys.calls)   # 壁紙とドック
        self.asked.clear()
        settings_flow.undo_last(self.yes)
        self.assertEqual(self.sys.xf[("xsettings", "/Net/ThemeName")], "WhiteSur-Light-solid")
        self.assertEqual(self.sys.xf[("xsettings", "/Net/IconThemeName")], "WhiteSur")
        self.assertEqual(self.sys.xf[("xfwm4", "/general/theme")], "WhiteSur-Light-solid")
        self.assertIn(["ai-linux-appearance", "light"], self.sys.calls)

    def test_compositor_toggle_and_phrases(self):
        self.sys.xf[("xfwm4", "/general/use_compositing")] = "true"
        settings_flow.change([("compositor", "off")], self.yes)
        self.assertEqual(self.sys.xf[("xfwm4", "/general/use_compositing")], "false")
        self.asked.clear()
        settings_flow.undo_last(self.yes)
        self.assertEqual(self.sys.xf[("xfwm4", "/general/use_compositing")], "true")
        self.assertEqual(si.parse_rules("ウィンドウの影を消して"), [("compositor", "off")])
        self.assertEqual(si.parse_rules("透明効果をつけて"), [("compositor", "on")])

    def test_variants_are_consistent(self):
        for d in (False, True):
            v = appearance.variant(d)
            self.assertEqual(("dark" in v["gtk"].lower()), d)
            self.assertEqual(("dark" in v["icons"].lower()), d)
            self.assertEqual(v["mode"], "dark" if d else "light")


class Config(unittest.TestCase):
    def test_xml_wellformed(self):
        for n in ("xsettings", "xfwm4", "xfce4-panel", "xfce4-keyboard-shortcuts"):
            md.parse(os.path.join(X, n + ".xml"))

    def test_defaults_are_light_and_consistent(self):
        xs = open(os.path.join(X, "xsettings.xml")).read()
        wm = open(os.path.join(X, "xfwm4.xml")).read()
        self.assertIn(appearance.LIGHT["gtk"], xs)
        self.assertIn(appearance.LIGHT["icons"], xs)
        self.assertIn(appearance.LIGHT["wm"], wm)
        self.assertIn('value="CHM|"', wm)                       # 左側に 閉じる/最小化/最大化
        gtk = open(os.path.join(INC, "etc/skel/.config/gtk-3.0/settings.ini")).read()
        self.assertIn("gtk-theme-name=" + appearance.LIGHT["gtk"], gtk)
        self.assertEqual(gtk, open(os.path.join(INC, "etc/gtk-3.0/settings.ini")).read())

    def test_menubar_panel_and_dock(self):
        panel = open(os.path.join(X, "xfce4-panel.xml")).read()
        self.assertIn("p=6", panel)                              # 上
        for p in ("whiskermenu", "systray", "pulseaudio", "clock"):
            self.assertIn(p, panel)
        launchers = sorted(os.listdir(os.path.join(INC, "etc/skel/.config/plank/dock1/launchers")))
        self.assertEqual(len(launchers), 7)
        apps = " ".join(open(os.path.join(INC, "etc/skel/.config/plank/dock1/launchers", f)).read() for f in launchers)
        for a in ("thunar", "firefox-esr", "xfce4-terminal", "ai-assistant", "xfce-settings-manager",
                   "org.shotcut.Shotcut", "audacity"):
            self.assertIn(a + ".desktop", apps)

    def test_assets_and_branding(self):
        for f in ("usr/share/backgrounds/ai-linux/light.jpg", "usr/share/backgrounds/ai-linux/dark.jpg",
                  "usr/share/icons/hicolor/scalable/apps/ai-linux-logo.svg", "usr/local/bin/ai-linux-appearance",
                  "etc/calamares/branding/debian/branding.desc"):
            self.assertTrue(os.path.exists(os.path.join(INC, f)), f)
        desc = open(os.path.join(INC, "etc/calamares/branding/debian/branding.desc")).read()
        self.assertIn("productName:         AI Linux", desc)
        self.assertNotRegex(desc, r"productName:\s+Debian")
        self.assertTrue(os.access(os.path.join(INC, "usr/local/bin/ai-linux-appearance"), os.X_OK))

    def test_no_apple_trademark_assets(self):
        for root, _, files in os.walk(INC):
            for f in files:
                self.assertNotRegex(f.lower(), r"(?<!pine)apple(?!t)|macos|sfpro|sf-pro|san.?francisco", os.path.join(root, f))

    def test_greeter_matches(self):
        g = open(os.path.join(INC, "etc/lightdm/lightdm-gtk-greeter.conf")).read()
        self.assertIn("theme-name = " + appearance.LIGHT["gtk"], g)
        self.assertIn("icon-theme-name = " + appearance.LIGHT["icons"], g)
        self.assertIn("BIZ UDPGothic", g)


if __name__ == "__main__":
    unittest.main()
