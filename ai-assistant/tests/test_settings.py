import json
import os
import unittest

from envfix import Env, FakeSystem  # noqa: F401
from ai_assistant import assistant_cmds, changelog, settings_actions as sa, settings_flow, settings_intent as si


class Rules(unittest.TestCase):
    def check(self, text, expect):
        self.assertEqual(si.parse_rules(text), expect, text)

    def test_basic_settings(self):
        for t, e in [("音量を30%にして", [("volume", "30")]), ("音量を少し上げて", [("volume", "+5")]), ("音が大きすぎる", [("volume", "-10")]),
                     ("明るさを50にして", [("brightness", "50")]), ("画面が暗すぎる", [("brightness", "+10")]),
                     ("ダークモードにして", [("dark_mode", "on")]), ("ダークモードをやめて", [("dark_mode", "off")]),
                     ("ライトモードにして", [("dark_mode", "off")]), ("Wi-Fiを切って", [("wifi", "off")]),
                     ("Bluetoothをオンにして", [("bluetooth", "on")]), ("文字が小さくて読みにくい", [("font_size", "+2")]),
                     ("拡大率を150%にして", [("scaling", "150")]), ("解像度を1920x1080にして", [("resolution", "1920x1080")]),
                     ("キーボードを英語配列にして", [("keyboard", "us")]), ("日本語入力をオフにして", [("ime", "off")]),
                     ("スリープを15分にして", [("sleep_after", "15")]), ("画面を10分で消して", [("screen_off", "10")]),
                     ("デフォルトのブラウザをFirefoxにして", [("default_browser", "firefox")]),
                     ("タイムゾーンをニューヨークにして", [("timezone", "America/New_York")]), ("ナイトライトをつけて", [("night_light", "medium")]),
                     ("ミュートにして", [("mute", "on")]), ("dark mode", [("dark_mode", "on")]), ("volume 40", [("volume", "40")])]:
            self.check(t, e)

    def test_multi_and_special(self):
        self.check("音量を20にして、明るさを70にして", [("volume", "20"), ("brightness", "70")])
        self.check("元に戻して", [("@undo", "")])
        self.check("undo", [("@undo", "")])
        self.check("おまかせセットアップして", [("@setup", "")])
        self.check("パソコンの調子が悪い", [("@diagnose", "")])
        self.check("提案を見せて", [("@proposals", "")])
        self.check("アップデートを確認して", [("@update", "")])
        self.check("プリンターを探して", [("@printers", "")])

    def test_wifi_connect(self):
        self.check("Wi-Fi「HomeNet」に接続 パスワード abcd1234efg", [("wifi_connect", "HomeNet\tabcd1234efg")])

    def test_not_settings(self):
        self.check("今日の天気は?", [])
        self.check("ファイルを探して", [])

    def test_llm_output_validation(self):
        ok = si.parse_llm_output('{"actions":[{"key":"night_light","value":"medium"},{"key":"rm_rf","value":"/"},{"key":"volume","value":"-10"}]}')
        self.assertEqual(ok, [("night_light", "medium"), ("volume", "-10")])
        self.assertEqual(si.parse_llm_output("not json"), [])
        self.assertEqual(si.parse_llm_output('{"actions":[{"key":"wifi_connect","value":"x"}]}'), [])

    def test_hint_gate(self):
        self.assertTrue(si.looks_like_settings_request("目が疲れるから画面を暖かくして"))
        self.assertFalse(si.looks_like_settings_request("東京タワーの高さは?"))


class Flow(Env):
    def test_plan_before_after_and_confirm_shows_changes(self):
        r = settings_flow.change([("dark_mode", "on"), ("brightness", "+20")], self.yes)
        req = self.asked[0]
        self.assertEqual(req.changes, [("ダークモード", "オフ", "オン"), ("画面の明るさ", "50%", "70%")])
        self.assertIn("変更しました", r)
        self.assertEqual(self.sys.xf[("xsettings", "/Net/ThemeName")], "WhiteSur-Dark-solid")
        self.assertEqual(self.sys.bright, 70)

    def test_denied_changes_nothing(self):
        r = settings_flow.change([("volume", "80")], self.no)
        self.assertIn("拒否", r)
        self.assertEqual(self.sys.vol, 30)
        self.assertFalse(any(c[:2] == ["pactl", "set-sink-volume"] for c in self.sys.calls))
        self.assertEqual(changelog.load(), [])

    def test_undo_restores_previous_values_batch(self):
        settings_flow.change([("dark_mode", "on"), ("volume", "10"), ("font_size", "14")], self.yes)
        self.assertEqual((self.sys.vol, self.sys.xf[("xsettings", "/Gtk/FontName")]), (10, "Noto Sans CJK JP 14"))
        self.asked.clear()
        r = settings_flow.undo_last(self.yes)
        self.assertIn("元に戻しました", r)
        self.assertEqual(self.sys.vol, 30)
        self.assertEqual(self.sys.xf[("xsettings", "/Net/ThemeName")], "WhiteSur-Light-solid")
        self.assertEqual(self.sys.xf[("xsettings", "/Gtk/FontName")], "Noto Sans CJK JP 10")
        self.assertEqual(self.asked[0].tool, "undo")  # 取り消しも確認が出る
        self.assertEqual(settings_flow.undo_last(self.yes), "元に戻せる変更はありません。")

    def test_undo_scaling_returns_to_100(self):
        settings_flow.change([("scaling", "150")], self.yes)
        self.assertEqual(self.sys.xf[("xsettings", "/Xft/DPI")], "144")
        settings_flow.undo_last(self.yes)
        self.assertEqual(self.sys.xf[("xsettings", "/Xft/DPI")], "96")  # 未設定は100%(96dpi)として戻す

    def test_undo_denied_keeps_change(self):
        settings_flow.change([("volume", "10")], self.yes)
        r = settings_flow.undo_last(self.no)
        self.assertIn("拒否", r)
        self.assertEqual(self.sys.vol, 10)

    def test_already_set_is_noop(self):
        r = settings_flow.change([("volume", "30")], self.yes)
        self.assertIn("すでに", r)
        self.assertEqual(self.asked, [])

    def test_invalid_values_rejected_without_prompt(self):
        r = settings_flow.change([("volume", "300")], self.yes)
        self.assertIn("範囲", r)
        self.assertEqual(self.asked, [])
        r = settings_flow.change([("timezone", "Asia/Tokyo; rm -rf ~")], self.yes)
        self.assertIn("不正", r)
        self.assertEqual(self.asked, [])
        r = settings_flow.change([("nonexistent", "1")], self.yes)
        self.assertIn("対応", r)

    def test_failure_rolls_back_partial_and_not_recorded(self):
        self.sys.fail = {"pactl"}
        r = settings_flow.change([("volume", "10")], self.yes)
        self.assertIn("失敗", r)
        self.assertEqual(changelog.load(), [])

    def test_root_setting_marks_admin_and_uses_sudo_A(self):
        plan = sa.make_plan("timezone", "東京")
        self.assertTrue(plan.root)
        self.assertEqual(plan.cmds[0][:3], ["sudo", "-A", "timedatectl"])
        req = settings_flow.build_request([plan])
        self.assertIn("管理者権限", req.reasons)

    def test_wifi_password_never_shown_or_logged(self):
        plan = sa.make_plan("wifi_connect", "HomeNet\tsecret-pass-123")
        self.assertNotIn("secret-pass-123", plan.display_cmds())
        settings_flow.change([("wifi_connect", "HomeNet\tsecret-pass-123")], self.yes)
        self.assertNotIn("secret-pass-123", json.dumps(self.asked[0].__dict__, ensure_ascii=False))
        from ai_assistant import audit
        self.assertNotIn("secret-pass-123", open(audit.LOG_PATH).read())
        self.assertNotIn("secret-pass-123", open(os.path.join(changelog.DIR, "changes.json")).read())

    def test_startup_app_roundtrip(self):
        home = os.path.join(self.tmp, "home")
        os.makedirs(home)
        old = os.environ.get("HOME")
        os.environ["HOME"] = home
        try:
            plan = sa.make_plan("startup_app", "firefox=off")
            self.assertEqual(plan.cmds[0][0], "rm")
            self.assertEqual(plan.before_text, "しない")
        finally:
            os.environ["HOME"] = old

    def test_pref_actions_use_user_file_not_system(self):
        settings_flow.change([("ai_context", "2048")], self.yes)
        self.assertEqual(json.load(open(sa.PREF_PATH))["ai_context"], 2048)
        settings_flow.undo_last(self.yes)
        self.assertNotIn("ai_context", json.load(open(sa.PREF_PATH)))


class Dispatch(Env):
    def test_handle_dark_mode_end_to_end(self):
        r = assistant_cmds.handle("ダークモードにして", self.yes, use_llm=False)
        self.assertIn("変更しました", r)
        r = assistant_cmds.handle("元に戻して", self.yes, use_llm=False)
        self.assertIn("元に戻しました", r)
        self.assertIsNone(assistant_cmds.handle("今日の天気は?", self.yes, use_llm=False))

    def test_history(self):
        assistant_cmds.handle("音量を10にして", self.yes, use_llm=False)
        self.assertIn("音量", assistant_cmds.handle("設定の履歴を見せて", self.yes, use_llm=False))


if __name__ == "__main__":
    unittest.main()
