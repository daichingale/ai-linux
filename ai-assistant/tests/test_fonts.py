import os
import re
import unittest

from envfix import Env
from ai_assistant import fontconf, settings_actions as sa, settings_flow, settings_intent as si

ROOT = os.path.join(os.path.dirname(__file__), "..", "..")
INC = os.path.join(ROOT, "live/config/includes.chroot_after_packages")


class Rules(unittest.TestCase):
    def p(self, t):
        return si.parse_rules(t)

    def test_family_phrases(self):
        self.assertEqual(self.p("フォントをBIZ UDにして"), [("font_family", "BIZ UDPGothic")])
        self.assertEqual(self.p("フォントを読みやすいものにして"), [("font_family", "BIZ UDPGothic")])
        self.assertEqual(self.p("フォントをNotoにして"), [("font_family", "Noto Sans CJK JP")])
        self.assertEqual(self.p("font noto"), [("font_family", "Noto Sans CJK JP")])
        self.assertEqual(self.p("ターミナルのフォントをNotoにして"), [("mono_font", "Noto Sans Mono CJK JP")])
        self.assertEqual(self.p("等幅フォントをDejaVuにして"), [("mono_font", "DejaVu Sans Mono")])
        self.assertEqual(self.p("端末のフォントを標準に"), [("mono_font", "BIZ UDGothic")])

    def test_size_phrases_still_work(self):
        self.assertEqual(self.p("フォントを大きくして"), [("font_size", "+2")])
        self.assertEqual(self.p("文字を12ptにして"), [("font_size", "12")])

    def test_gate(self):
        self.assertTrue(si.looks_like_settings_request("フォントを変えたい"))


class Flow(Env):
    def test_family_switch_before_after_pair_and_undo(self):
        self.sys.xf[("xsettings", "/Gtk/FontName")] = "BIZ UDPGothic 11"
        self.sys.xf[("xsettings", "/Gtk/MonospaceFontName")] = "BIZ UDGothic 11"
        r = settings_flow.change([("font_family", "Noto Sans CJK JP")], self.yes)
        self.assertEqual(self.asked[0].changes[0][1:], ("BIZ UDPゴシック(読みやすさ重視)", "Noto Sans CJK JP(標準的)"))
        self.assertEqual(self.sys.xf[("xsettings", "/Gtk/FontName")], "Noto Sans CJK JP 11")   # サイズは保つ
        self.assertEqual(self.sys.xf[("xsettings", "/Gtk/MonospaceFontName")], "Noto Sans Mono CJK JP 11")
        conf = open(os.environ["AI_ASSISTANT_FONTCONF"], encoding="utf-8").read()
        self.assertLess(conf.index("<family>Noto Sans CJK JP</family>"), conf.index("<family>BIZ UDPGothic</family>"))
        settings_flow.undo_last(self.yes)
        self.assertEqual(self.sys.xf[("xsettings", "/Gtk/FontName")], "BIZ UDPGothic 11")
        self.assertEqual(self.sys.xf[("xsettings", "/Gtk/MonospaceFontName")], "BIZ UDGothic 11")
        conf = open(os.environ["AI_ASSISTANT_FONTCONF"], encoding="utf-8").read()
        self.assertLess(conf.index("<family>BIZ UDPGothic</family>"), conf.index("<family>Noto Sans CJK JP</family>"))

    def test_mono_only(self):
        settings_flow.change([("mono_font", "DejaVu Sans Mono")], self.yes)
        self.assertEqual(self.sys.xf[("xsettings", "/Gtk/MonospaceFontName")], "DejaVu Sans Mono 10")
        self.assertEqual(self.sys.xf[("xsettings", "/Gtk/FontName")], "Noto Sans CJK JP 10")
        settings_flow.undo_last(self.yes)
        self.assertEqual(self.sys.xf[("xsettings", "/Gtk/MonospaceFontName")], "DejaVu Sans Mono 10")

    def test_size_change_keeps_family(self):
        self.sys.xf[("xsettings", "/Gtk/FontName")] = "BIZ UDPGothic 11"
        self.sys.xf[("xsettings", "/Gtk/MonospaceFontName")] = "BIZ UDGothic 11"
        settings_flow.change([("font_size", "+2")], self.yes)
        self.assertEqual(self.sys.xf[("xsettings", "/Gtk/FontName")], "BIZ UDPGothic 13")
        self.assertEqual(self.sys.xf[("xsettings", "/Gtk/MonospaceFontName")], "BIZ UDGothic 13")

    def test_only_allowlisted_families(self):
        for bad in ("Comic Sans MS", "VL Gothic", "<alias>", "x'; rm -rf ~"):
            with self.assertRaises(sa.SettingError):
                sa.make_plan("font_family", bad)
        with self.assertRaises(sa.SettingError):
            sa.make_plan("mono_font", "Papyrus")

    def test_end_to_end_text(self):
        from ai_assistant import assistant_cmds
        out = assistant_cmds.handle("フォントをNotoにして", self.yes, use_llm=False)
        self.assertIn("画面のフォント", out)
        self.assertEqual(self.sys.xf[("xsettings", "/Gtk/FontName")], "Noto Sans CJK JP 10")


class Config(unittest.TestCase):
    def test_render_is_wellformed_and_ordered(self):
        import xml.dom.minidom as md
        x = fontconf.render("Noto Sans CJK JP", "DejaVu Sans Mono")
        md.parseString(x.split("?>", 1)[1].split("\n", 1)[1].replace('<!DOCTYPE fontconfig SYSTEM "urn:fontconfig:fonts.dtd">', ""))
        fams = re.findall(r"<family>([^<]+)</family>", x)
        self.assertEqual(fams[0], "sans-serif")
        self.assertEqual(fams[1], "Noto Sans CJK JP")
        self.assertIn("monospace", fams)

    def test_default_skel_file_matches_generator(self):
        p = os.path.join(INC, "etc/skel/.config/fontconfig/conf.d/58-ai-linux-user-font.conf")
        self.assertEqual(open(p, encoding="utf-8").read(), fontconf.render())

    def test_system_conf_wellformed_and_keeps_emoji_and_no_chinese_forms(self):
        import xml.dom.minidom as md
        p = os.path.join(INC, "etc/fonts/conf.d/71-ai-linux-ja.conf")
        x = open(p, encoding="utf-8").read()
        md.parseString(x.replace('<!DOCTYPE fontconfig SYSTEM "urn:fontconfig:fonts.dtd">', ""))
        self.assertIn("Noto Color Emoji", x)
        self.assertNotRegex(x, r"Noto Sans CJK (SC|TC|KR|HK)(?!.*reject)")

    def test_ui_defaults_consistent(self):
        for f in ("etc/gtk-3.0/settings.ini", "etc/skel/.config/gtk-3.0/settings.ini", "etc/skel/.config/xfce4/xfconf/xfce-perchannel-xml/xsettings.xml"):
            t = open(os.path.join(INC, f), encoding="utf-8").read()
            self.assertIn("BIZ UDPGothic 11", t, f)
        t = open(os.path.join(INC, "etc/skel/.config/xfce4/xfconf/xfce-perchannel-xml/xsettings.xml"), encoding="utf-8").read()
        self.assertIn("BIZ UDGothic 11", t)


if __name__ == "__main__":
    unittest.main()
