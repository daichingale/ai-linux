"""テスト用の共通部品: 一時ディレクトリと、設定コマンドを模倣する偽の proc。"""
import os
import re
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from ai_assistant import audit, changelog, evolution, proc, settings_actions as sa  # noqa: E402


class FakeSystem:
    """xfconf / brightnessctl / pactl / nmcli / xrandr などを模倣して、実行されたコマンドを記録する。"""

    def __init__(self):
        self.xf = {("xsettings", "/Net/ThemeName"): "WhiteSur-Light-solid", ("xsettings", "/Gtk/FontName"): "Noto Sans CJK JP 10", ("xsettings", "/Gtk/MonospaceFontName"): "DejaVu Sans Mono 10"}
        self.bright = 50
        self.vol = 30
        self.mute = "no"
        self.wifi = "enabled"
        self.bt_blocked = "no"
        self.kbd = "jp"
        self.calls = []
        self.fail = set()

    def run(self, argv, timeout=30, input=None):
        self.calls.append(list(argv))
        a = argv
        if a[0] in self.fail:
            return 1, "failed"
        if a[0] == "xfconf-query":
            ch, prop = a[a.index("-c") + 1], a[a.index("-p") + 1]
            if "-r" in a:
                self.xf.pop((ch, prop), None)
                return 0, ""
            if "-s" in a:
                self.xf[(ch, prop)] = a[a.index("-s") + 1]
                return 0, ""
            return (0, self.xf[(ch, prop)]) if (ch, prop) in self.xf else (1, "Property not found")
        if a[0] == "brightnessctl":
            if a[1] == "-m":
                return 0, f"intel_backlight,backlight,{self.bright * 10},{self.bright}%,1000"
            self.bright = int(a[2].rstrip("%"))
            return 0, ""
        if a[0] == "pactl":
            if a[1] == "get-sink-volume":
                return 0, f"Volume: front-left: 1 / {self.vol}% / -1 dB"
            if a[1] == "set-sink-volume":
                self.vol = int(a[3].rstrip("%"))
                return 0, ""
            if a[1] == "get-sink-mute":
                return 0, f"Mute: {self.mute}"
            if a[1] == "set-sink-mute":
                self.mute = "yes" if a[3] == "1" else "no"
                return 0, ""
            if a[1] == "list":
                return 0, "0\talsa_output.pci.analog-stereo\tPipeWire\n1\talsa_output.hdmi-stereo\tPipeWire"
            if a[1] == "get-default-sink":
                return 0, "alsa_output.pci.analog-stereo"
        if a[0] == "nmcli" and a[1] == "radio":
            if len(a) == 3:
                return 0, self.wifi
            self.wifi = "enabled" if a[3] == "on" else "disabled"
            return 0, ""
        if a[0] == "nmcli" and a[1] == "-t":
            return 0, "Home:802-11-wireless"
        if a[0] == "nmcli":
            return 0, ""
        if a[0] == "rfkill":
            if a[1] == "list":
                return 0, f"0: hci0: Bluetooth\n\tSoft blocked: {self.bt_blocked}\n\tHard blocked: no"
            self.bt_blocked = "yes" if a[1] == "block" else "no"
            return 0, ""
        if a[0] == "setxkbmap":
            return 0, f"rules: evdev\nmodel: jp106\nlayout: {self.kbd}"
        if a[0] == "ai-linux-keyboard":
            self.kbd = a[1]
            return 0, ""
        if a[0] == "xrandr":
            return 0, "eDP-1 connected primary 1920x1080+0+0 (normal) 344mm x 193mm\n   1920x1080     60.00*+\n   1280x720      60.00 +"
        return 0, ""

    def out(self, argv, timeout=30):
        rc, o = self.run(argv, timeout)
        return o if rc == 0 else None


class Env(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._save = (changelog.DIR, evolution.SKILL_DIR, sa.PREF_PATH, audit.LOG_PATH, proc.run, proc.out)
        changelog.DIR = os.path.join(self.tmp, "data")
        evolution.SKILL_DIR = os.path.join(changelog.DIR, "skills")
        sa.PREF_PATH = os.path.join(self.tmp, "prefs.json")
        audit.LOG_PATH = os.path.join(self.tmp, "audit.log")
        os.environ["AI_ASSISTANT_FONTCONF"] = os.path.join(self.tmp, "fontconf", "58.conf")
        self.sys = FakeSystem()
        proc.run, proc.out = self.sys.run, self.sys.out
        self.asked = []
        os.environ.pop("AI_ASSISTANT_NO_LEARNING", None)

    def tearDown(self):
        changelog.DIR, evolution.SKILL_DIR, sa.PREF_PATH, audit.LOG_PATH, proc.run, proc.out = self._save
        os.environ.pop("AI_ASSISTANT_FONTCONF", None)
        for k in [k for k, a in sa.REGISTRY.items() if getattr(a, "plugin", False)]:
            del sa.REGISTRY[k]

    def yes(self, req):
        self.asked.append(req)
        return True

    def no(self, req):
        self.asked.append(req)
        return False
