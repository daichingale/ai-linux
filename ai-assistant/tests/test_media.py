import os
import tempfile
import unittest

from envfix import Env
from ai_assistant import assistant_cmds, changelog, media_actions as ma, media_flow, media_intent as mi


class Rules(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.home = os.path.join(self.tmp, "home")
        os.makedirs(os.path.join(self.home, "Videos"))
        self.src = os.path.join(self.home, "Videos", "映画.mov")
        open(self.src, "wb").write(b"xxxx")
        self.wav = os.path.join(self.home, "music.wav")
        open(self.wav, "wb").write(b"RIFF")
        self.mp4 = os.path.join(self.home, "Videos", "clip.mp4")
        open(self.mp4, "wb").write(b"xxxx")
        self.old_home = os.environ.get("HOME")
        os.environ["HOME"] = self.home
        os.environ["AI_ASSISTANT_MEDIA_ROOTS"] = self.home

    def tearDown(self):
        if self.old_home is None:
            os.environ.pop("HOME", None)
        else:
            os.environ["HOME"] = self.old_home
        os.environ.pop("AI_ASSISTANT_MEDIA_ROOTS", None)

    def test_japanese_phrases(self):
        cases = [
            (f"{self.src} をmp4にして", "convert_video", "mp4"),
            (f"「{self.src}」を mp4 に変換して", "convert_video", "mp4"),
            (f"{self.wav} をmp3にして", "convert_audio", "mp3"),
            (f"{self.mp4} から音声を抽出して", "extract_audio", "mp3"),
            (f"{self.mp4} の音声を wav で抜き出して", "extract_audio", "wav"),
            (f"{self.mp4} の最初の30秒を切り取って", "trim", ""),
            (f"{self.src} をwebmに変換して", "convert_video", "webm"),
            ("この動画をmp4にして", "convert_video", "mp4"),  # パスなしでも意図は取る
        ]
        for text, action, fmt in cases:
            got = mi.parse_rules(text)
            self.assertTrue(got, text)
            self.assertEqual(got[0]["action"], action, text)
            if fmt:
                self.assertEqual(got[0]["format"], fmt, text)
        trim = mi.parse_rules(f"{self.mp4} の最初の30秒を切り取って")[0]
        self.assertEqual(trim["start"], "0")
        self.assertEqual(trim["duration"], "30")
        rng = mi.parse_rules(f"{self.mp4} の3分から5分まで切り出して")[0]
        self.assertEqual(rng["action"], "trim")
        self.assertEqual(rng["start"], "180")
        self.assertEqual(rng["duration"], "120")

    def test_filename_search(self):
        r = mi.parse_rules("映画.mov をmp4にして")
        self.assertEqual(r[0]["action"], "convert_video")
        self.assertEqual(os.path.realpath(r[0]["path"]), os.path.realpath(self.src))

    def test_not_media(self):
        self.assertEqual(mi.parse_rules("今日の天気は?"), [])
        self.assertEqual(mi.parse_rules("音量を30%にして"), [])
        self.assertFalse(mi.looks_like_media("音量を30%にして"))
        self.assertFalse(mi.looks_like_media("今日の天気は?"))
        self.assertTrue(mi.looks_like_media("この動画をmp4にして"))

    def test_llm_output_validation(self):
        ok = mi.parse_llm_output(
            '{"actions":[{"action":"convert_video","path":"/tmp/a.mov","format":"mp4","start":"","duration":""},'
            '{"action":"rm_rf","path":"/","format":"mp4"}]}')
        self.assertEqual(len(ok), 1)
        self.assertEqual(ok[0]["action"], "convert_video")
        self.assertEqual(mi.parse_llm_output("not json"), [])


class PlanAndFlow(Env):
    def setUp(self):
        super().setUp()
        self.home = os.path.join(self.tmp, "home")
        os.makedirs(os.path.join(self.home, "Videos"))
        self.src = os.path.join(self.home, "Videos", "a.mov")
        open(self.src, "wb").write(b"xxxx")
        self.old_home = os.environ.get("HOME")
        os.environ["HOME"] = self.home
        os.environ["AI_ASSISTANT_MEDIA_ROOTS"] = self.home

    def tearDown(self):
        if self.old_home is None:
            os.environ.pop("HOME", None)
        else:
            os.environ["HOME"] = self.old_home
        os.environ.pop("AI_ASSISTANT_MEDIA_ROOTS", None)
        super().tearDown()

    def test_plan_never_overwrites_and_shows_command(self):
        plan = ma.make_plan("convert_video", self.src, "mp4")
        self.assertNotEqual(os.path.realpath(plan.src), os.path.realpath(plan.dest))
        self.assertEqual(os.path.dirname(plan.dest), os.path.dirname(plan.src))
        self.assertTrue(plan.dest.endswith(".mp4"))
        cmd = plan.cmds[0]
        self.assertEqual(cmd[0], "ffmpeg")
        self.assertIn("-i", cmd)
        self.assertEqual(cmd[cmd.index("-i") + 1], plan.src)
        self.assertEqual(cmd[-1], plan.dest)
        self.assertEqual(cmd[-2], "-y")
        self.assertNotIn(plan.src, cmd[-1])  # dest is a different file
        self.assertIn("file", cmd)
        req = media_flow.build_request([plan])
        self.assertIn("ffmpeg", req.command)
        self.assertEqual(req.changes[0][0], "動画の変換")
        self.assertIn("a.mov", req.changes[0][1])
        self.assertIn("a.mp4", req.changes[0][2])

    def test_unique_name_if_dest_exists(self):
        open(os.path.join(self.home, "Videos", "a.mp4"), "wb").write(b"old")
        plan = ma.make_plan("convert_video", self.src, "mp4")
        self.assertTrue(plan.dest.endswith("a-2.mp4") or "変換" in plan.dest or plan.dest.endswith("a-2.mp4"))
        self.assertFalse(os.path.exists(plan.dest) or os.path.realpath(plan.dest) == os.path.realpath(self.src))
        self.assertNotEqual(plan.dest, os.path.join(self.home, "Videos", "a.mp4"))

    def test_rejects_outside_home_and_missing(self):
        with self.assertRaises(ma.MediaError):
            ma.make_plan("convert_video", "/etc/passwd", "mp4")
        with self.assertRaises(ma.MediaError):
            ma.make_plan("convert_video", os.path.join(self.home, "no-such.mov"), "mp4")
        with self.assertRaises(ma.MediaError):
            ma.make_plan("convert_video", self.src, "exe")

    def test_timestamp_injection_rejected(self):
        with self.assertRaises(ma.MediaError):
            ma.make_plan("trim", self.src, "mp4", start="1; rm -rf /", duration="10")
        with self.assertRaises(ma.MediaError):
            ma.make_plan("trim", self.src, "mp4", start="-ss", duration="10")

    def test_confirm_denied_does_not_run(self):
        r = media_flow.convert([{"action": "convert_video", "path": self.src, "format": "mp4"}], self.no)
        self.assertIn("拒否", r)
        self.assertFalse(any(c and c[0] == "ffmpeg" for c in self.sys.calls))
        self.assertEqual(changelog.load(), [])
        self.assertTrue(os.path.isfile(self.src))

    def test_approved_runs_ffmpeg_and_undo_deletes_only_output(self):
        def runner(argv, timeout=None):
            self.sys.calls.append(list(argv))
            if argv[0] == "ffmpeg":
                open(argv[-1], "wb").write(b"out")
                return 0, ""
            if argv[0] == "rm":
                os.remove(argv[-1]) if argv[-1] != "-f" else os.remove(argv[2])
                return 0, ""
            return 0, ""

        r = media_flow.convert([{"action": "convert_video", "path": self.src, "format": "mp4"}], self.yes, runner=runner)
        self.assertIn("変換しました", r)
        dest = os.path.join(self.home, "Videos", "a.mp4")
        self.assertTrue(os.path.isfile(dest))
        self.assertTrue(os.path.isfile(self.src))
        self.assertTrue(any(c[0] == "ffmpeg" for c in self.sys.calls))
        self.asked.clear()
        r = media_flow.__dict__  # keep import used
        from ai_assistant import settings_flow
        r = settings_flow.undo_last(self.yes, runner=runner)
        self.assertIn("元に戻しました", r)
        self.assertFalse(os.path.isfile(dest))
        self.assertTrue(os.path.isfile(self.src))

    def test_ffmpeg_failure_removes_partial_and_not_recorded(self):
        def runner(argv, timeout=None):
            if argv[0] == "ffmpeg":
                open(argv[-1], "wb").write(b"partial")
                return 1, "encode error"
            return 0, ""

        r = media_flow.convert([{"action": "convert_video", "path": self.src, "format": "mp4"}], self.yes, runner=runner)
        self.assertIn("失敗", r)
        self.assertFalse(os.path.isfile(os.path.join(self.home, "Videos", "a.mp4")))
        self.assertEqual(changelog.load(), [])

    def test_handle_end_to_end_rules(self):
        def runner(argv, timeout=None):
            self.sys.calls.append(list(argv))
            if argv[0] == "ffmpeg":
                open(argv[-1], "wb").write(b"out")
                return 0, ""
            return self.sys.run(argv)

        # patch proc via media_flow runner through handle? handle uses media_flow.convert without runner.
        # Use assistant_cmds only for intent routing with missing file message, and convert() for execution.
        r = assistant_cmds.handle("この動画をmp4にして", self.yes, use_llm=False)
        self.assertIn("対象のファイルが分かりません", r)
        r = assistant_cmds.handle("今日の天気は?", self.yes, use_llm=False)
        self.assertIsNone(r)
        r = assistant_cmds.handle(f"{self.src} をmp4にして", self.no, use_llm=False)
        self.assertIn("拒否", r)


class FastPath(Env):
    def test_open_app_and_find_and_sysinfo(self):
        r = assistant_cmds.handle("今日の天気は?", self.yes, use_llm=False)
        self.assertIsNone(r)
        # ファイル検索(規則)。テスト用にファイルを置く
        d = os.path.join(self.tmp, "home")
        os.makedirs(d, exist_ok=True)
        open(os.path.join(d, "履歴書.pdf"), "w").close()
        old = os.environ.get("HOME")
        os.environ["HOME"] = d
        try:
            r = assistant_cmds.handle("履歴書を探して", self.yes, use_llm=False)
            self.assertIsNotNone(r)
            self.assertIn("履歴書.pdf", r)
        finally:
            os.environ["HOME"] = old if old is not None else d

    def test_settings_still_win(self):
        r = assistant_cmds.handle("音量を10にして", self.yes, use_llm=False)
        self.assertIn("変更しました", r)


if __name__ == "__main__":
    unittest.main()
