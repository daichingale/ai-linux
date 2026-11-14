"""自然文 → 設定変更の意図。まず規則(数ミリ秒)、だめなときだけローカルLLM(JSON出力)。

返すのは (設定キー, 値) の組だけ。実行は settings_flow が確認つきで行う。
特別な意図: ("@undo",""), ("@history",""), ("@setup",""), ("@diagnose",""), ("@proposals",""), ("@update",""),
            ("@evolve", 依頼文), ("@tune",""), ("@printers",""), ("@wifilist",""), ("@learned","")
"""
from __future__ import annotations

import json
import re
import unicodedata
from typing import List, Optional, Tuple

from . import settings_actions as sa

Intent = Tuple[str, str]


def norm(text: str) -> str:
    return unicodedata.normalize("NFKC", text).strip()


def _num(s: str) -> Optional[int]:
    m = re.search(r"\d+", s)
    return int(m.group()) if m else None


def _amount(c: str, small=5, mid=10, big=20) -> int:
    if re.search(r"少し|ちょっと|ほんの|little|slightly", c):
        return small
    if re.search(r"かなり|ぐっと|もっと|大幅|a lot|much", c):
        return big
    return mid


UP = r"上げ|あげ|上が|大き(?:く|め)?|増や|ふやし|強く|明る(?:く|め)|うるさ|up|louder|higher|brighter|increase|raise"
DOWN = r"下げ|さげ|下が|小さ(?:く|め)?|減ら|へら|弱く|暗(?:く|め)|down|quieter|lower|dimmer|decrease|reduce"
OFF = r"オフ|切(?:っ|る|れ|り)|やめ|止め|とめ|無効|解除|消し|消す|しない|off|disable|stop"
ON = r"オン|入れ|つけ|付け|有効|開始|on\b|enable|start"


def _onoff(c: str, default="on") -> str:
    if re.search(OFF, c, re.I):
        return "off"
    if re.search(ON, c, re.I):
        return "on"
    return default


COMPLAIN_UP = r"(?:小さ|暗|低|弱|見えにく|見づら|見にく|聞こえにく|聞こえない|聞こえづら)(?:くて|い(?!です)|すぎ|過ぎ|かった)|読みにく|読みづら"
COMPLAIN_DOWN = r"(?:大き|明る|高|強)(?:くて|すぎ|過ぎ)|うるさ|まぶし|眩し|静かに|静か(?:め)?に"


def _rel(c: str, step_small=5, step_mid=10, step_big=20) -> Optional[str]:
    if re.search(COMPLAIN_UP, c):
        return f"+{_amount(c, step_small, step_mid, step_big)}"
    if re.search(COMPLAIN_DOWN, c):
        return f"-{_amount(c, step_small, step_mid, step_big)}"
    if re.search(UP, c, re.I):
        return f"+{_amount(c, step_small, step_mid, step_big)}"
    if re.search(DOWN, c, re.I):
        return f"-{_amount(c, step_small, step_mid, step_big)}"
    return None


TZ_WORDS = {"東京": "Asia/Tokyo", "日本": "Asia/Tokyo", "ニューヨーク": "America/New_York", "ロンドン": "Europe/London",
            "パリ": "Europe/Paris", "ロサンゼルス": "America/Los_Angeles", "ソウル": "Asia/Seoul", "上海": "Asia/Shanghai",
            "シドニー": "Australia/Sydney", "utc": "UTC", "tokyo": "Asia/Tokyo", "new york": "America/New_York", "london": "Europe/London"}
APP_WORDS = ("firefox", "ファイアフォックス", "ブラウザ", "thunar", "ファイルマネージャー", "mousepad", "ristretto", "ターミナル")


def parse_clause(c: str) -> List[Intent]:
    out: List[Intent] = []
    low = c.lower()

    # --- 特別な意図 ---
    if re.search(r"元に戻|もとに戻|取り消し|取り消して|ひとつ前|一つ前|\bundo\b|revert", c, re.I):
        return [("@undo", "")]
    if re.search(r"設定の履歴|変更の履歴|履歴を見|history", c, re.I) and not re.search(r"検索|ブラウザ", c):
        return [("@history", "")]
    if re.search(r"おまかせ|お任せ|自動セットアップ|初期設定|最適な設定|おすすめ設定|\bsetup\b|autoconfig", c, re.I):
        return [("@setup", "")]
    if re.search(r"診断|調子が悪|重い|遅い|おかしい|不調|diagnos|health ?check", c, re.I):
        return [("@diagnose", "")]
    if re.search(r"提案(?:を|は|一覧|リスト)?|おすすめ(?!設定)|改善案|proposals?|suggestions?", c, re.I):
        return [("@proposals", "")]
    if re.search(r"アップデート|更新(?:の確認|確認|して|ある)|update|upgrade", c, re.I) and not re.search(r"設定", c):
        return [("@update", "")]
    if re.search(r"プリンタ|プリンター|印刷機|printer", c, re.I):
        return [("@printers", "")]
    if re.search(r"(wi-?fi|無線LAN|ワイファイ).*(一覧|リスト|探|スキャン|list|scan)", c, re.I):
        return [("@wifilist", "")]
    if re.search(r"学習した|覚えたこと|学習内容|learned", c, re.I):
        return [("@learned", "")]
    if re.search(r"チューニング|速度を測|AIを速く|応答が遅|tune|benchmark", c, re.I):
        return [("@tune", "")]
    m = re.search(r"(.+?)(?:が|を)?(?:できるように|する機能を|を扱えるように)(?:して|なって|追加|作って)|スキル(?:を)?(?:追加|作|覚え)|(?:機能|スキル)を(?:追加|作|覚え)|evolve", c)
    if m:
        return [("@evolve", c)]

    # --- 画面オフ時間(「10分で画面を消して」は明るさより先に判定) ---
    if re.search(r"(画面|ディスプレイ|モニター|screen)", c, re.I) and re.search(r"(\d+)\s*分", c) and re.search(r"消|オフ|暗く?なる|off|blank|切", c, re.I) \
            and not re.search(r"スリープ|サスペンド|ロック", c):
        return [("screen_off", str(_num(c)))]
    # --- 明るさ(ダークモードと区別) ---
    if re.search(r"^(?:もっと|少し|ちょっと)?(?:明る|暗)(?:く|め)", c) and not re.search(r"ダーク|テーマ", c):
        c = "画面を" + c
    if re.search(r"明るさ|輝度|brightness|画面を(?:明る|暗)|画面が(?:明る|暗|まぶし|眩し)|まぶし|眩し|暗すぎ|暗くて", c, re.I) and not re.search(r"ダーク|dark mode|テーマ", c, re.I):
        n = _num(re.sub(r"\d+\s*分", "", c))
        r = _rel(c)
        if n is not None and not r:
            out.append(("brightness", str(n)))
        elif r:
            out.append(("brightness", r))
        elif re.search(r"最大|max", c, re.I):
            out.append(("brightness", "100"))
        elif re.search(r"最小|min", c, re.I):
            out.append(("brightness", "1"))
        return out or [("brightness", "+10")]
    # --- 音量 ---
    if re.search(r"ミュート|消音|mute|音を消|音を出さ|無音", c, re.I):
        return [("mute", "off" if re.search(r"解除|戻|unmute|出して|オフ|off", c, re.I) and not re.search(r"ミュートにして|ミュートオン", c) else "on")]
    if re.search(r"音量|ボリューム|音(?:を|が)|volume|サウンド", c, re.I) and not re.search(r"出力|スピーカーに|ヘッドホン|イヤホン|HDMI", c, re.I):
        n = _num(c)
        r = _rel(c)
        if n is not None and not r:
            return [("volume", str(n))]
        if r:
            return [("volume", r)]
        if re.search(r"最大|max", c, re.I):
            return [("volume", "100")]
        return []
    if re.search(r"出力(?:先|デバイス)?|スピーカー|ヘッドホン|ヘッドフォン|イヤホン|hdmi|output", c, re.I) and re.search(r"切り替|変え|にして|に出|use|switch|にする", c, re.I):
        m = re.search(r"(スピーカー|ヘッドホン|ヘッドフォン|イヤホン|ヘッドセット|hdmi|bluetooth|ブルートゥース)", c, re.I)
        if m:
            return [("output", m.group(1))]
    # --- ウィンドウの影・透明効果(古いPCで軽くする) ---
    if re.search(r"(?:ウィンドウ|窓|画面)?の?(?:影|かげ|透明|エフェクト|アニメーション|コンポジ|compositor|視覚効果)", c, re.I) and \
            re.search(r"消|切|オフ|off|やめ|なし|無効|軽く|つけ|付け|入れ|オン|on|有効|戻|出", c, re.I):
        return [("compositor", "off" if re.search(OFF, c, re.I) or re.search(r"消|やめ|なし|無効|軽く", c) else "on")]
    # --- ダークモード ---
    if re.search(r"ダーク|dark ?(?:mode|theme)?|夜モード|暗いテーマ|黒い画面|ライトモード|light ?mode|明るいテーマ|白い画面", c, re.I):
        light = re.search(r"ライト|light|明るいテーマ|白い画面", c, re.I)
        if light and not re.search(r"ダーク|dark", c, re.I):
            return [("dark_mode", "on" if re.search(OFF, c) and "ライト" in c and re.search(r"やめ|解除", c) else "off")]
        return [("dark_mode", "off" if re.search(OFF, c, re.I) or re.search(r"戻", c) else "on")]
    # --- 拡大率 / 文字サイズ ---
    if re.search(r"拡大率|スケーリング|スケール|scaling|DPI|画面(?:の)?表示(?:サイズ)?(?:を)?(?:大きく|拡大)|HiDPI", c, re.I):
        n = _num(c)
        if n is not None:
            return [("scaling", str(n))]
        if re.search(UP, c, re.I):
            return [("scaling", "150")]
        if re.search(DOWN, c, re.I):
            return [("scaling", "100")]
    # --- フォントの種類(画面 / 等幅) ---
    if re.search(r"フォント|書体|font|文字の形|字体", c, re.I):
        mono = re.search(r"ターミナル|端末|等幅|コード|プログラ|terminal|mono", c, re.I)
        if re.search(r"dejavu|デジャヴ|デジャブ", c, re.I) and mono:
            return [("mono_font", "DejaVu Sans Mono")]
        if re.search(r"noto|ノト|ノート", c, re.I):
            return [("mono_font" if mono else "font_family", "Noto Sans Mono CJK JP" if mono else "Noto Sans CJK JP")]
        if re.search(r"biz|ud|ユニバーサル|ビズ|読みやすい|見やすい|標準|デフォルト|おすすめ|初期", c, re.I) and not re.search(r"サイズ|大き|小さ|\d+\s*(?:pt|ポイント)", c, re.I):
            return [("mono_font" if mono else "font_family", "BIZ UDGothic" if mono else "BIZ UDPGothic")]
    if re.search(r"フォント|文字(?:の)?(?:サイズ|大きさ)?|font", c, re.I) and re.search(r"サイズ|大き|小さ|size|pt|ポイント|\d", c, re.I):
        n = _num(c)
        r = _rel(c, 1, 2, 4)
        if n is not None and not r:
            return [("font_size", str(n))]
        if r:
            return [("font_size", r)]
    # --- 解像度 ---
    m = re.search(r"(\d{3,5})\s*[x×]\s*(\d{3,5})", c)
    if m and re.search(r"解像度|resolution|画面|ディスプレイ", c, re.I):
        return [("resolution", f"{m.group(1)}x{m.group(2)}")]
    # --- ナイトライト ---
    if re.search(r"ナイトライト|夜間モード|ブルーライト|night ?light|目に優しい|暖色", c, re.I):
        if re.search(OFF, c, re.I):
            return [("night_light", "off")]
        lvl = "strong" if re.search(r"強|strong", c, re.I) else ("weak" if re.search(r"弱|weak", c, re.I) else "medium")
        return [("night_light", lvl)]
    # --- Bluetooth / Wi-Fi ---
    if re.search(r"bluetooth|ブルートゥース", c, re.I):
        return [("bluetooth", _onoff(c))]
    if re.search(r"wi-?fi|ワイファイ|無線LAN", c, re.I):
        m = re.search(r"[「\"'](.+?)[」\"']", c) or re.search(r"(?:SSID|ssid)\s*[:=は]?\s*(\S+)", c) or re.search(r"(\S+?)\s*(?:に|へ)\s*接続", c)
        if m and re.search(r"接続|つなげ|繋げ|つなぎ|connect|join", c, re.I):
            ssid = m.group(1)
            pw = re.search(r"(?:パスワード|password|pw|パス)\s*(?:は|:|=)?\s*[「\"']?([^\s「」\"']+)", c, re.I)
            return [("wifi_connect", ssid + ("\t" + pw.group(1) if pw else ""))]
        return [("wifi", _onoff(c))]
    # --- キーボード / 日本語入力 ---
    if re.search(r"キーボード|配列|keyboard|layout", c, re.I):
        if re.search(r"日本語|jp|106", c, re.I):
            return [("keyboard", "jp")]
        if re.search(r"英語|us|101|104|english", c, re.I):
            return [("keyboard", "us")]
    if re.search(r"日本語入力|IME|かな入力|漢字入力", c, re.I) and re.search(ON + "|" + OFF, c, re.I):
        return [("ime", _onoff(c))]
    # --- 電源 ---
    if re.search(r"スリープ|サスペンド|待機|sleep|suspend", c, re.I):
        if re.search(r"ロック|lock", c, re.I):
            return [("lock_on_sleep", _onoff(c))]
        n = _num(c)
        if re.search(r"しない|無効|オフ|never|off", c, re.I):
            return [("sleep_after", "0")]
        if n is not None:
            return [("sleep_after", str(n))]
    if re.search(r"画面(?:を|が)?(?:消|暗|オフ|切)|ディスプレイ(?:を|が)?(?:消|オフ|切)|モニター(?:を|が)?(?:消|オフ)|screen ?(?:off|blank|timeout)|消灯", c, re.I):
        if re.search(r"消さない|しない|never|無効", c, re.I):
            return [("screen_off", "0")]
        n = _num(c)
        if n is not None:
            return [("screen_off", str(n))]
    # --- 標準アプリ ---
    m = re.search(r"(標準|デフォルト|既定|default)(?:の)?(ブラウザ|webブラウザ|pdf|メール|mail|ファイルマネージャー|フォルダ)", c, re.I)
    if m:
        what = m.group(2).lower()
        key = {"ブラウザ": "default_browser", "webブラウザ": "default_browser", "pdf": "default_pdf", "メール": "default_mail", "mail": "default_mail",
               "ファイルマネージャー": "default_files", "フォルダ": "default_files"}[what]
        rest = c[m.end():]
        app = next((w for w in APP_WORDS if w in rest.lower()), None)
        if app:
            return [(key, app)]
    # --- 自動起動 ---
    m = re.search(r"(?:起動時|ログイン時|スタートアップ|自動起動)", c)
    if m:
        app = next((w for w in APP_WORDS if w in low), None)
        if app:
            return [("startup_app", f"{app}={'off' if re.search(OFF + '|外', c, re.I) else 'on'}")]
    # --- タイムゾーン ---
    if re.search(r"タイムゾーン|時間帯|time ?zone|標準時", c, re.I):
        for w, z in TZ_WORDS.items():
            if w in low:
                return [("timezone", z)]
        m = re.search(r"[A-Z][A-Za-z_]+/[A-Za-z_+-]+", c)
        if m:
            return [("timezone", m.group())]
    # --- システム調整 ---
    if re.search(r"zram|圧縮メモリ", c, re.I) and _num(c):
        n = _num(c)
        return [("zram", str(n * 1024 if re.search(r"GB|ギガ", c, re.I) else n))]
    if re.search(r"AI.*(?:文脈|コンテキスト)|context", c, re.I) and _num(c):
        return [("ai_context", str(_num(c)))]
    return out


SPLIT = re.compile(r"[、,。;；\n]|そして|それから|あと(?:は)?|および|\band\b|ついでに|して(?=.{2,}?(?:を|は|も|に))")


def parse_rules(text: str) -> List[Intent]:
    text = norm(text)
    found: List[Intent] = []
    seen = set()
    # まず全体で特別な意図を見る(「元に戻して」など)
    whole = parse_clause(text)
    if whole and whole[0][0].startswith("@"):
        return whole
    clauses = [p for p in SPLIT.split(text) if p and p.strip()] or [text]
    for cl in clauses:
        for it in parse_clause(cl.strip()):
            if it[0] not in seen:
                seen.add(it[0])
                found.append(it)
    if not found and len(clauses) > 1:
        found = whole
    return found


# ---- LLM フォールバック -------------------------------------------------------
HINT = re.compile(r"設定|にして|にする|変えて|変更|オン|オフ|切って|つけて|増や|減ら|上げ|下げ|大きく|小さく|モード|自動|分後|分で|接続|したい|直して|戻して|表示|ずっと|消さない|暗|明る|うるさ|静か|見にくい|見づらい|まぶし|疲れ|暖か|ほしい|欲しい|フォント|書体|font", re.I)


NOT_SETTINGS = re.compile(r"探|開いて|調べ|教えて|検索|インストール|削除|消して|作成|書いて|読んで|ファイル|フォルダ|アプリ|起動して|天気|ニュース|翻訳|要約", re.I)


def looks_like_settings_request(text: str) -> bool:
    """LLM解析に回す価値があるか(ファイル操作や雑談は回さず、通常のAI応答へ)。"""
    return bool(HINT.search(text)) and not NOT_SETTINGS.search(text)


def llm_prompt(text: str) -> list:
    keys = "\n".join(f"- {k}: {a.label} ({a.hint})" for k, a in sa.REGISTRY.items() if k not in ("wifi_connect", "startup_app", "theme", "ai_model"))
    sys = ("あなたはPC設定の意図解析器です。ユーザーの依頼を、次の設定キーと値のJSONに変換します。"
           "該当する設定が無ければ {\"actions\": []}。説明は書かず、JSONだけを出力します。\n"
           "相対指定は +10 / -10 のように書けます(brightness, volume, font_size)。\n設定キー:\n" + keys +
           "\n出力形式: {\"actions\": [{\"key\": \"...\", \"value\": \"...\"}]}")
    shots = [
        ("目が疲れるから画面を暖かい色にして", {"actions": [{"key": "night_light", "value": "medium"}]}),
        ("文字が小さくて読みにくい", {"actions": [{"key": "font_size", "value": "+2"}]}),
        ("夜なので静かにして、画面も暗めで", {"actions": [{"key": "volume", "value": "-20"}, {"key": "brightness", "value": "-20"}]}),
        ("5分何もしなかったら画面を消して", {"actions": [{"key": "screen_off", "value": "5"}]}),
        ("今日の天気は?", {"actions": []}),
    ]
    msgs = [{"role": "system", "content": sys}]
    for q, a in shots:
        msgs += [{"role": "user", "content": q}, {"role": "assistant", "content": json.dumps(a, ensure_ascii=False)}]
    msgs.append({"role": "user", "content": text})
    return msgs


def parse_llm_output(raw: str) -> List[Intent]:
    """LLMのJSONを検証して (key, value) にする。未知のキーや不正な値は捨てる。"""
    try:
        m = re.search(r"\{.*\}", raw, re.S)
        data = json.loads(m.group()) if m else {}
    except ValueError:
        return []
    out: List[Intent] = []
    for a in (data.get("actions") or [])[:4]:
        if not isinstance(a, dict):
            continue
        k, v = a.get("key"), a.get("value")
        if k in sa.REGISTRY and v is not None and k not in ("wifi_connect", "startup_app"):
            out.append((k, str(v)))
    return out


def parse_llm(text: str, model: Optional[str] = None) -> List[Intent]:
    from . import ollama_client
    opts = {"num_predict": 80, "temperature": 0.0, "num_ctx": 1536, "format": "json"}
    content, _ = ollama_client.chat_stream(llm_prompt(text), tools=None, model=model, options={k: v for k, v in opts.items() if k != "format"},
                                           fmt="json")
    return parse_llm_output(content)


def parse(text: str, use_llm: bool = True) -> Tuple[List[Intent], str]:
    """(意図のリスト, 方法 'rules'|'llm'|'none')"""
    r = parse_rules(text)
    if r:
        return r, "rules"
    if use_llm and looks_like_settings_request(text):
        try:
            l = parse_llm(text)
        except Exception:  # noqa: BLE001
            l = []
        if l:
            return l, "llm"
    return [], "none"
