import os, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from ai_assistant import ime_assist as ia, ollama_client


class T(unittest.TestCase):
    def test_romaji(self):
        cases = {"konnichiha": "こんにちは", "kyouhaiitenkidesune": "きょうはいいてんきですね", "shinkansen": "しんかんせん",
                 "nippon": "にっぽん", "kitte": "きって", "onnna": "おんな", "kinnyuu": "きんにゅう", "hon": "ほん",
                 "gakkou": "がっこう", "ryokou": "りょこう", "ko-hi-": "こーひー", "sou desu ne.": "そう です ね。",
                 "chotto": "ちょっと", "jikan": "じかん", "fuji": "ふじ", "tsukue": "つくえ"}
        for r, k in cases.items():
            self.assertEqual(ia.romaji_to_kana(r), k, r)

    def test_default_mode(self):
        self.assertEqual(ia.default_mode("kyouha"), "convert")
        self.assertEqual(ia.default_mode("きょうは"), "convert")
        self.assertEqual(ia.default_mode("今日は天気が良いですね"), "fix")
        self.assertEqual(ia.default_mode(""), "convert")

    def test_build_messages(self):
        m = ia.build_messages("convert", "kyouha", "天気の話")
        self.assertEqual(m[0]["role"], "system")
        self.assertIn("入力: きょうは", m[-1]["content"])
        self.assertIn("文脈: 天気の話", m[-1]["content"])
        self.assertEqual(ia.build_messages("敬語", "来て", "")[-1]["content"], "入力: 来て")
        self.assertEqual([x["role"] for x in m[1:3]], ["user", "assistant"])  # few-shot

    def test_parse_candidates(self):
        raw = "1. 今日は\n2) 京は\n- 教は\n以下は説明です\n今日は\n"
        self.assertEqual(ia.parse_candidates(raw, "convert", "きょうは"), ["今日は", "京は", "教は"])
        self.assertEqual(ia.parse_candidates("「ご確認ください。」\n入力: x\n結果: 確認をお願いします。", "polite", "確認して"),
                         ["ご確認ください。", "x", "確認をお願いします。"])
        self.assertEqual(ia.parse_candidates("A" * 500, "fix", "短い"), [])  # 極端に長い出力は捨てる
        self.assertEqual(ia.parse_candidates("\n\n", "fix", "x"), [])

    def test_replacement(self):
        self.assertEqual(ia.to_replacement("continue", "今日は ", "天気が良い。"), "今日は天気が良い。")
        self.assertEqual(ia.to_replacement("fix", "原文", "直し"), "直し")

    def test_suggest_streams_and_never_touches_clipboard(self):
        seen = []

        def fake(msgs, tools=None, model=None, on_token=None, options=None):
            assert tools is None and options["num_predict"] <= 260
            for t in ["1. 今日は\n", "2. 京は\n", "3. 教"]:
                on_token(t)
            return "1. 今日は\n2. 京は\n3. 教は", []
        from ai_assistant import mozc_client as mc
        orig, omc = ollama_client.chat_stream, mc.convert
        ollama_client.chat_stream = fake
        mc.convert = lambda k: None  # Mozc が無い環境(LLMのみ)
        try:
            res = ia.suggest("convert", "kyouha", on_update=lambda c: seen.append(list(c)))
        finally:
            ollama_client.chat_stream, mc.convert = orig, omc
        self.assertEqual(res, ["今日は", "京は", "教は"])
        self.assertEqual(seen[0], ["今日は"])
        self.assertEqual(ia.suggest("fix", "  "), [])

    def test_minimal_edit(self):
        f = ia.is_minimal_edit
        self.assertTrue(f("日本語入力の制度を上げたい", "日本語入力の精度を上げたい"))
        self.assertFalse(f("新幹線で大阪へ行く", "新幹線で大阪へ行きます"))  # 文体の変更
        self.assertFalse(f("医者に病院を予約した", "医者に病院を予約しました"))
        self.assertFalse(f("あいう", "あいう。"))
        self.assertFalse(f("あいう", "あいう"))
        self.assertFalse(f("あいう", ""))

    def test_diff_spans(self):
        sp = ia.diff_spans("制度を上げる", "精度を上げる")
        self.assertEqual(sp[0], ("精", True))
        self.assertTrue(all(not ch for _, ch in sp[1:]))

    def test_kana_to_romaji(self):
        from ai_assistant import mozc_client as mc
        self.assertEqual(mc.kana_to_romaji("しゃしん"), "syasinnn".replace("nnn", "nn"))
        self.assertEqual(mc.kana_to_romaji("がっこう"), "gakkou")
        self.assertEqual(mc.kana_to_romaji("でーた、"), "de-ta,")
        self.assertEqual(mc.kana_to_romaji("じゅう"), "zyuu")

    def test_convert_uses_mozc_then_ai_minimal_fix(self):
        from ai_assistant import mozc_client as mc
        o1, o2 = mc.convert, ollama_client.chat_stream
        mc.convert = lambda k: "日本語入力の制度を上げたい"
        ollama_client.chat_stream = lambda msgs, tools=None, model=None, on_token=None, options=None: ("日本語入力の精度を上げたい", [])
        try:
            res = ia.suggest("変換", "にほんごにゅうりょくのせいどをあげたい")
        finally:
            mc.convert, ollama_client.chat_stream = o1, o2
        self.assertEqual(res, ["日本語入力の制度を上げたい", "日本語入力の精度を上げたい", "にほんごにゅうりょくのせいどをあげたい"])


if __name__ == "__main__":
    unittest.main()
