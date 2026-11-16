//! 自然文 → 設定変更の意図。まず規則(数ミリ秒)、だめなときだけローカルLLM(JSON出力)。
use crate::settings_actions;
use once_cell::sync::Lazy;
use regex::Regex;
use unicode_normalization::UnicodeNormalization;

pub type Intent = (String, String);

pub fn norm(text: &str) -> String {
    text.nfkc().collect::<String>().trim().to_string()
}

fn num(s: &str) -> Option<i32> {
    static RE: Lazy<Regex> = Lazy::new(|| Regex::new(r#"\d+"#).unwrap());
    RE.find(s).and_then(|m| m.as_str().parse().ok())
}

fn amount(c: &str, small: i32, mid: i32, big: i32) -> i32 {
    static SMALL: Lazy<Regex> = Lazy::new(|| Regex::new(r#"少し|ちょっと|ほんの|little|slightly"#).unwrap());
    static BIG: Lazy<Regex> = Lazy::new(|| Regex::new(r#"かなり|ぐっと|もっと|大幅|a lot|much"#).unwrap());
    if SMALL.is_match(c) { small } else if BIG.is_match(c) { big } else { mid }
}

const UP: &str = r#"上げ|あげ|上が|大き(?:く|め)?|増や|ふやし|強く|明る(?:く|め)|うるさ|up|louder|higher|brighter|increase|raise"#;
const DOWN: &str = r#"下げ|さげ|下が|小さ(?:く|め)?|減ら|へら|弱く|暗(?:く|め)|down|quieter|lower|dimmer|decrease|reduce"#;
const OFF: &str = r#"オフ|切(?:っ|る|れ|り)|やめ|止め|とめ|無効|解除|消し|消す|しない|off|disable|stop"#;
const ON: &str = r#"オン|入れ|つけ|付け|有効|開始|on\b|enable|start"#;

fn re_i(pat: &str) -> Regex {
    Regex::new(&format!("(?i){pat}")).unwrap()
}

fn onoff(c: &str, default: &str) -> String {
    if re_i(OFF).is_match(c) { "off".into() }
    else if re_i(ON).is_match(c) { "on".into() }
    else { default.into() }
}

/// Python: (?:小さ|暗|低|弱|見えにく|見づら|見にく|聞こえにく|聞こえない|聞こえづら)(?:くて|い(?!です)|すぎ|過ぎ|かった)|読みにく|読みづら
fn complain_up(c: &str) -> bool {
    static RE: Lazy<Regex> = Lazy::new(|| {
        Regex::new(r#"(?:小さ|暗|低|弱|見えにく|見づら|見にく|聞こえにく|聞こえない|聞こえづら)(?:くて|すぎ|過ぎ|かった|い)|読みにく|読みづら"#).unwrap()
    });
    for m in RE.find_iter(c) {
        if m.as_str().ends_with('い')
            && !m.as_str().ends_with("くて")
            && !m.as_str().ends_with("すぎ")
            && !m.as_str().ends_with("過ぎ")
            && !m.as_str().ends_with("かった")
            && c[m.end()..].starts_with("です")
        {
            continue;
        }
        return true;
    }
    false
}

fn complain_down(c: &str) -> bool {
    static RE: Lazy<Regex> = Lazy::new(|| {
        Regex::new(r#"(?:大き|明る|高|強)(?:くて|すぎ|過ぎ)|うるさ|まぶし|眩し|静かに|静か(?:め)?に"#).unwrap()
    });
    RE.is_match(c)
}

fn rel(c: &str, step_small: i32, step_mid: i32, step_big: i32) -> Option<String> {
    if complain_up(c) {
        return Some(format!("+{}", amount(c, step_small, step_mid, step_big)));
    }
    if complain_down(c) {
        return Some(format!("-{}", amount(c, step_small, step_mid, step_big)));
    }
    if re_i(UP).is_match(c) {
        return Some(format!("+{}", amount(c, step_small, step_mid, step_big)));
    }
    if re_i(DOWN).is_match(c) {
        return Some(format!("-{}", amount(c, step_small, step_mid, step_big)));
    }
    None
}

const TZ_WORDS: &[(&str, &str)] = &[
    ("東京", "Asia/Tokyo"), ("日本", "Asia/Tokyo"), ("ニューヨーク", "America/New_York"),
    ("ロンドン", "Europe/London"), ("パリ", "Europe/Paris"), ("ロサンゼルス", "America/Los_Angeles"),
    ("ソウル", "Asia/Seoul"), ("上海", "Asia/Shanghai"), ("シドニー", "Australia/Sydney"),
    ("utc", "UTC"), ("tokyo", "Asia/Tokyo"), ("new york", "America/New_York"), ("london", "Europe/London"),
];
const APP_WORDS: &[&str] = &["firefox", "ファイアフォックス", "ブラウザ", "thunar", "ファイルマネージャー", "mousepad", "ristretto", "ターミナル"];

fn intent(k: &str, v: &str) -> Intent { (k.into(), v.into()) }

pub fn parse_clause(c: &str) -> Vec<Intent> {
    let mut out: Vec<Intent> = vec![];
    let low = c.to_lowercase();

    if re_i(r#"元に戻|もとに戻|取り消し|取り消して|ひとつ前|一つ前|\bundo\b|revert"#).is_match(c) {
        return vec![intent("@undo", "")];
    }
    if re_i(r#"設定の履歴|変更の履歴|履歴を見|history"#).is_match(c) && !Regex::new(r#"検索|ブラウザ"#).unwrap().is_match(c) {
        return vec![intent("@history", "")];
    }
    if re_i(r#"おまかせ|お任せ|自動セットアップ|初期設定|最適な設定|おすすめ設定|\bsetup\b|autoconfig"#).is_match(c) {
        return vec![intent("@setup", "")];
    }
    if re_i(r#"診断|調子が悪|重い|遅い|おかしい|不調|diagnos|health ?check"#).is_match(c) {
        return vec![intent("@diagnose", "")];
    }
    {
        let rec = Regex::new(r#"提案(?:を|は|一覧|リスト)?|改善案|(?i)proposals?|suggestions?"#).unwrap();
        let rec2 = Regex::new(r#"おすすめ"#).unwrap();
        let mut ok = rec.is_match(c);
        if !ok {
            for m in rec2.find_iter(c) {
                if !c[m.end()..].starts_with("設定") { ok = true; break; }
            }
        }
        if ok { return vec![intent("@proposals", "")]; }
    }
    if re_i(r#"アップデート|更新(?:の確認|確認|して|ある)|update|upgrade"#).is_match(c) && !Regex::new(r#"設定"#).unwrap().is_match(c) {
        return vec![intent("@update", "")];
    }
    if re_i(r#"プリンタ|プリンター|印刷機|printer"#).is_match(c) {
        return vec![intent("@printers", "")];
    }
    if re_i(r#"(wi-?fi|無線LAN|ワイファイ).*(一覧|リスト|探|スキャン|list|scan)"#).is_match(c) {
        return vec![intent("@wifilist", "")];
    }
    if re_i(r#"学習した|覚えたこと|学習内容|learned"#).is_match(c) {
        return vec![intent("@learned", "")];
    }
    if re_i(r#"チューニング|速度を測|AIを速く|応答が遅|tune|benchmark"#).is_match(c) {
        return vec![intent("@tune", "")];
    }
    if let Some(_m) = Regex::new(r#"(.+?)(?:が|を)?(?:できるように|する機能を|を扱えるように)(?:して|なって|追加|作って)|スキル(?:を)?(?:追加|作|覚え)|(?:機能|スキル)を(?:追加|作|覚え)|evolve"#).unwrap().find(c) {
        return vec![intent("@evolve", c)];
    }

    if re_i(r#"(画面|ディスプレイ|モニター|screen)"#).is_match(c)
        && Regex::new(r#"(\d+)\s*分"#).unwrap().is_match(c)
        && re_i(r#"消|オフ|暗く?なる|off|blank|切"#).is_match(c)
        && !Regex::new(r#"スリープ|サスペンド|ロック"#).unwrap().is_match(c)
    {
        return vec![intent("screen_off", &num(c).unwrap_or(0).to_string())];
    }

    let mut cbuf = c.to_string();
    if Regex::new(r#"^(?:もっと|少し|ちょっと)?(?:明る|暗)(?:く|め)"#).unwrap().is_match(c) && !Regex::new(r#"ダーク|テーマ"#).unwrap().is_match(c) {
        cbuf = format!("画面を{c}");
    }
    let c = cbuf.as_str();

    if re_i(r#"明るさ|輝度|brightness|画面を(?:明る|暗)|画面が(?:明る|暗|まぶし|眩し)|まぶし|眩し|暗すぎ|暗くて"#).is_match(c)
        && !re_i(r#"ダーク|dark mode|テーマ"#).is_match(c)
    {
        let stripped = Regex::new(r#"\d+\s*分"#).unwrap().replace_all(c, "");
        let n = num(&stripped);
        let r = rel(c, 5, 10, 20);
        if n.is_some() && r.is_none() {
            out.push(intent("brightness", &n.unwrap().to_string()));
        } else if let Some(r) = r {
            out.push(intent("brightness", &r));
        } else if re_i(r#"最大|max"#).is_match(c) {
            out.push(intent("brightness", "100"));
        } else if re_i(r#"最小|min"#).is_match(c) {
            out.push(intent("brightness", "1"));
        }
        return if out.is_empty() { vec![intent("brightness", "+10")] } else { out };
    }
    if re_i(r#"ミュート|消音|mute|音を消|音を出さ|無音"#).is_match(c) {
        let off = re_i(r#"解除|戻|unmute|出して|オフ|off"#).is_match(c) && !Regex::new(r#"ミュートにして|ミュートオン"#).unwrap().is_match(c);
        return vec![intent("mute", if off { "off" } else { "on" })];
    }
    if re_i(r#"音量|ボリューム|音(?:を|が)|volume|サウンド"#).is_match(c) && !re_i(r#"出力|スピーカーに|ヘッドホン|イヤホン|HDMI"#).is_match(c) {
        let n = num(c);
        let r = rel(c, 5, 10, 20);
        if n.is_some() && r.is_none() {
            return vec![intent("volume", &n.unwrap().to_string())];
        }
        if let Some(r) = r { return vec![intent("volume", &r)]; }
        if re_i(r#"最大|max"#).is_match(c) { return vec![intent("volume", "100")]; }
        return vec![];
    }
    if re_i(r#"出力(?:先|デバイス)?|スピーカー|ヘッドホン|ヘッドフォン|イヤホン|hdmi|output"#).is_match(c)
        && re_i(r#"切り替|変え|にして|に出|use|switch|にする"#).is_match(c)
    {
        if let Some(m) = re_i(r#"(スピーカー|ヘッドホン|ヘッドフォン|イヤホン|ヘッドセット|hdmi|bluetooth|ブルートゥース)"#).captures(c) {
            return vec![intent("output", &m[1])];
        }
    }
    if re_i(r#"(?:ウィンドウ|窓|画面)?の?(?:影|かげ|透明|エフェクト|アニメーション|コンポジ|compositor|視覚効果)"#).is_match(c)
        && re_i(r#"消|切|オフ|off|やめ|なし|無効|軽く|つけ|付け|入れ|オン|on|有効|戻|出"#).is_match(c)
    {
        let off = re_i(OFF).is_match(c) || Regex::new(r#"消|やめ|なし|無効|軽く"#).unwrap().is_match(c);
        return vec![intent("compositor", if off { "off" } else { "on" })];
    }
    if re_i(r#"ダーク|dark ?(?:mode|theme)?|夜モード|暗いテーマ|黒い画面|ライトモード|light ?mode|明るいテーマ|白い画面"#).is_match(c) {
        let light = re_i(r#"ライト|light|明るいテーマ|白い画面"#).is_match(c);
        if light && !re_i(r#"ダーク|dark"#).is_match(c) {
            let v = if Regex::new(OFF).unwrap().is_match(c) && c.contains("ライト") && Regex::new(r#"やめ|解除"#).unwrap().is_match(c) { "on" } else { "off" };
            return vec![intent("dark_mode", v)];
        }
        let v = if re_i(OFF).is_match(c) || Regex::new(r#"戻"#).unwrap().is_match(c) { "off" } else { "on" };
        return vec![intent("dark_mode", v)];
    }
    if re_i(r#"拡大率|スケーリング|スケール|scaling|DPI|画面(?:の)?表示(?:サイズ)?(?:を)?(?:大きく|拡大)|HiDPI"#).is_match(c) {
        if let Some(n) = num(c) { return vec![intent("scaling", &n.to_string())]; }
        if re_i(UP).is_match(c) { return vec![intent("scaling", "150")]; }
        if re_i(DOWN).is_match(c) { return vec![intent("scaling", "100")]; }
    }
    if re_i(r#"フォント|書体|font|文字の形|字体"#).is_match(c) {
        let mono = re_i(r#"ターミナル|端末|等幅|コード|プログラ|terminal|mono"#).is_match(c);
        if re_i(r#"dejavu|デジャヴ|デジャブ"#).is_match(c) && mono {
            return vec![intent("mono_font", "DejaVu Sans Mono")];
        }
        if re_i(r#"noto|ノト|ノート"#).is_match(c) {
            return vec![intent(if mono { "mono_font" } else { "font_family" }, if mono { "Noto Sans Mono CJK JP" } else { "Noto Sans CJK JP" })];
        }
        if re_i(r#"biz|ud|ユニバーサル|ビズ|読みやすい|見やすい|標準|デフォルト|おすすめ|初期"#).is_match(c)
            && !re_i(r#"サイズ|大き|小さ|\d+\s*(?:pt|ポイント)"#).is_match(c)
        {
            return vec![intent(if mono { "mono_font" } else { "font_family" }, if mono { "BIZ UDGothic" } else { "BIZ UDPGothic" })];
        }
    }
    if re_i(r#"フォント|文字(?:の)?(?:サイズ|大きさ)?|font"#).is_match(c) && re_i(r#"サイズ|大き|小さ|size|pt|ポイント|\d"#).is_match(c) {
        let n = num(c);
        let r = rel(c, 1, 2, 4);
        if n.is_some() && r.is_none() { return vec![intent("font_size", &n.unwrap().to_string())]; }
        if let Some(r) = r { return vec![intent("font_size", &r)]; }
    }
    if let Some(m) = Regex::new(r#"(\d{3,5})\s*[x×]\s*(\d{3,5})"#).unwrap().captures(c) {
        if re_i(r#"解像度|resolution|画面|ディスプレイ"#).is_match(c) {
            return vec![intent("resolution", &format!("{}x{}", &m[1], &m[2]))];
        }
    }
    if re_i(r#"ナイトライト|夜間モード|ブルーライト|night ?light|目に優しい|暖色"#).is_match(c) {
        if re_i(OFF).is_match(c) { return vec![intent("night_light", "off")]; }
        let lvl = if re_i(r#"強|strong"#).is_match(c) { "strong" } else if re_i(r#"弱|weak"#).is_match(c) { "weak" } else { "medium" };
        return vec![intent("night_light", lvl)];
    }
    if re_i(r#"bluetooth|ブルートゥース"#).is_match(c) {
        return vec![intent("bluetooth", &onoff(c, "on"))];
    }
    if re_i(r#"wi-?fi|ワイファイ|無線LAN"#).is_match(c) {
        let cap = Regex::new(r##"[「"'](.+?)[」"']"##).unwrap().captures(c)
            .or_else(|| re_i(r#"(?:SSID|ssid)\s*[:=は]?\s*(\S+)"#).captures(c))
            .or_else(|| Regex::new(r#"(\S+?)\s*(?:に|へ)\s*接続"#).unwrap().captures(c));
        if let Some(m) = cap {
            if re_i(r#"接続|つなげ|繋げ|つなぎ|connect|join"#).is_match(c) {
                let ssid = m.get(1).unwrap().as_str();
                let pw = re_i(r##"(?:パスワード|password|pw|パス)\s*(?:は|:|=)?\s*[「"\']?([^\s「」"\']+)"##).captures(c);
                let v = if let Some(p) = pw { format!("{ssid}\t{}", &p[1]) } else { ssid.to_string() };
                return vec![intent("wifi_connect", &v)];
            }
        }
        return vec![intent("wifi", &onoff(c, "on"))];
    }
    if re_i(r#"キーボード|配列|keyboard|layout"#).is_match(c) {
        if re_i(r#"日本語|jp|106"#).is_match(c) { return vec![intent("keyboard", "jp")]; }
        if re_i(r#"英語|us|101|104|english"#).is_match(c) { return vec![intent("keyboard", "us")]; }
    }
    if re_i(r#"日本語入力|IME|かな入力|漢字入力"#).is_match(c) && re_i(&format!("{ON}|{OFF}")).is_match(c) {
        return vec![intent("ime", &onoff(c, "on"))];
    }
    if re_i(r#"スリープ|サスペンド|待機|sleep|suspend"#).is_match(c) {
        if re_i(r#"ロック|lock"#).is_match(c) { return vec![intent("lock_on_sleep", &onoff(c, "on"))]; }
        let n = num(c);
        if re_i(r#"しない|無効|オフ|never|off"#).is_match(c) { return vec![intent("sleep_after", "0")]; }
        if let Some(n) = n { return vec![intent("sleep_after", &n.to_string())]; }
    }
    if re_i(r#"画面(?:を|が)?(?:消|暗|オフ|切)|ディスプレイ(?:を|が)?(?:消|オフ|切)|モニター(?:を|が)?(?:消|オフ)|screen ?(?:off|blank|timeout)|消灯"#).is_match(c) {
        if re_i(r#"消さない|しない|never|無効"#).is_match(c) { return vec![intent("screen_off", "0")]; }
        if let Some(n) = num(c) { return vec![intent("screen_off", &n.to_string())]; }
    }
    if let Some(m) = re_i(r#"(標準|デフォルト|既定|default)(?:の)?(ブラウザ|webブラウザ|pdf|メール|mail|ファイルマネージャー|フォルダ)"#).captures(c) {
        let what = m[2].to_lowercase();
        let key = match what.as_str() {
            "ブラウザ" | "webブラウザ" => "default_browser",
            "pdf" => "default_pdf",
            "メール" | "mail" => "default_mail",
            "ファイルマネージャー" | "フォルダ" => "default_files",
            _ => "",
        };
        if !key.is_empty() {
            let rest = &c[m.get(0).unwrap().end()..];
            let rest_l = rest.to_lowercase();
            if let Some(app) = APP_WORDS.iter().find(|w| rest_l.contains(&w.to_lowercase())) {
                return vec![intent(key, app)];
            }
        }
    }
    if Regex::new(r#"(?:起動時|ログイン時|スタートアップ|自動起動)"#).unwrap().is_match(c) {
        if let Some(app) = APP_WORDS.iter().find(|w| low.contains(&w.to_lowercase())) {
            let st = if re_i(&format!("{OFF}|外")).is_match(c) { "off" } else { "on" };
            return vec![intent("startup_app", &format!("{app}={st}"))];
        }
    }
    if re_i(r#"タイムゾーン|時間帯|time ?zone|標準時"#).is_match(c) {
        for (w, z) in TZ_WORDS {
            if low.contains(&w.to_lowercase()) { return vec![intent("timezone", z)]; }
        }
        if let Some(m) = Regex::new(r#"[A-Z][A-Za-z_]+/[A-Za-z_+-]+"#).unwrap().find(c) {
            return vec![intent("timezone", m.as_str())];
        }
    }
    if re_i(r#"zram|圧縮メモリ"#).is_match(c) {
        if let Some(n) = num(c) {
            let v = if re_i(r#"GB|ギガ"#).is_match(c) { n * 1024 } else { n };
            return vec![intent("zram", &v.to_string())];
        }
    }
    if re_i(r#"AI.*(?:文脈|コンテキスト)|context"#).is_match(c) {
        if let Some(n) = num(c) { return vec![intent("ai_context", &n.to_string())]; }
    }
    out
}

/// Python SPLIT has して(?=.{2,}?(?:を|は|も|に))
fn split_clauses(text: &str) -> Vec<String> {
    static BASE: Lazy<Regex> = Lazy::new(|| Regex::new(r#"[、,。;；\n]|そして|それから|あと(?:は)?|および|\band\b|ついでに"#).unwrap());
    let mut parts: Vec<String> = vec![];
    let mut rest = text;
    loop {
        let base = BASE.find(rest);
        let shite = {
            let mut found = None;
            let mut s = rest;
            let mut off = 0usize;
            while let Some(i) = s.find("して") {
                let after = &s[i + "して".len()..];
                // (?=.{2,}?(?:を|は|も|に))
                let chars: Vec<char> = after.chars().collect();
                if chars.len() >= 2 {
                    let slice: String = chars.iter().collect();
                    if Regex::new(r#"^.{2,}?(?:を|は|も|に)"#).unwrap().is_match(&slice) {
                        found = Some(off + i);
                        break;
                    }
                }
                let step = i + "して".len();
                off += step;
                s = &s[step..];
            }
            found
        };
        let cut = match (base, shite) {
            (Some(b), Some(s)) if b.start() <= s => Some((b.start(), b.end())),
            (Some(b), None) => Some((b.start(), b.end())),
            (None, Some(s)) => Some((s, s + "して".len())),
            (Some(b), Some(_)) => Some((b.start(), b.end())),
            (None, None) => None,
        };
        match cut {
            Some((st, en)) => {
                let piece = &rest[..st];
                if !piece.trim().is_empty() { parts.push(piece.to_string()); }
                rest = &rest[en..];
            }
            None => {
                if !rest.is_empty() { parts.push(rest.to_string()); }
                break;
            }
        }
    }
    parts.into_iter().filter(|p| !p.trim().is_empty()).map(|p| p.trim().to_string()).collect()
}

pub fn parse_rules(text: &str) -> Vec<Intent> {
    let text = norm(text);
    let mut found: Vec<Intent> = vec![];
    let mut seen = std::collections::HashSet::new();
    let whole = parse_clause(&text);
    if !whole.is_empty() && whole[0].0.starts_with('@') {
        return whole;
    }
    let clauses = split_clauses(&text);
    let clauses = if clauses.is_empty() { vec![text.clone()] } else { clauses };
    for cl in &clauses {
        for it in parse_clause(cl) {
            if seen.insert(it.0.clone()) {
                found.push(it);
            }
        }
    }
    if found.is_empty() && clauses.len() > 1 {
        found = whole;
    }
    found
}

static HINT: Lazy<Regex> = Lazy::new(|| {
    Regex::new(r#"(?i)設定|にして|にする|変えて|変更|オン|オフ|切って|つけて|増や|減ら|上げ|下げ|大きく|小さく|モード|自動|分後|分で|接続|したい|直して|戻して|表示|ずっと|消さない|暗|明る|うるさ|静か|見にくい|見づらい|まぶし|疲れ|暖か|ほしい|欲しい|フォント|書体|font"#).unwrap()
});
static NOT_SETTINGS: Lazy<Regex> = Lazy::new(|| {
    Regex::new(r#"(?i)探|開いて|調べ|教えて|検索|インストール|削除|消して|作成|書いて|読んで|ファイル|フォルダ|アプリ|起動して|天気|ニュース|翻訳|要約"#).unwrap()
});

pub fn looks_like_settings_request(text: &str) -> bool {
    HINT.is_match(text) && !NOT_SETTINGS.is_match(text)
}

pub fn parse_llm_output(raw: &str) -> Vec<Intent> {
    let m = Regex::new(r#"(?s)\{.*\}"#).unwrap().find(raw);
    let data: serde_json::Value = match m.and_then(|m| serde_json::from_str(m.as_str()).ok()) {
        Some(v) => v,
        None => return vec![],
    };
    let mut out = vec![];
    if let Some(arr) = data.get("actions").and_then(|a| a.as_array()) {
        for a in arr.iter().take(4) {
            let k = a.get("key").and_then(|v| v.as_str());
            let v = a.get("value");
            if let (Some(k), Some(v)) = (k, v) {
                if settings_actions::is_registered(k) && k != "wifi_connect" && k != "startup_app" {
                    let vs = if let Some(s) = v.as_str() { s.to_string() } else { v.to_string() };
                    out.push(intent(k, &vs));
                }
            }
        }
    }
    out
}

pub fn parse(text: &str, use_llm: bool) -> (Vec<Intent>, &'static str) {
    let r = parse_rules(text);
    if !r.is_empty() { return (r, "rules"); }
    if use_llm && looks_like_settings_request(text) {
        if let Ok(l) = parse_llm(text) {
            if !l.is_empty() { return (l, "llm"); }
        }
    }
    (vec![], "none")
}

fn parse_llm(text: &str) -> Result<Vec<Intent>, crate::ollama_client::OllamaError> {
    let opts = serde_json::json!({"num_predict": 80, "temperature": 0.0, "num_ctx": 1536});
    // プロンプトは短く: ユーザー文だけ渡し、JSON で返させる
    let msgs = vec![
        serde_json::json!({"role":"system","content":"あなたはPC設定の意図解析器です。該当する設定が無ければ {\"actions\": []}。JSONだけを出力します。出力形式: {\"actions\": [{\"key\": \"...\", \"value\": \"...\"}]}"}),
        serde_json::json!({"role":"user","content": text}),
    ];
    let (content, _) = crate::ollama_client::chat_stream(&msgs, None, None, None, Some(opts), Some("json"))?;
    Ok(parse_llm_output(&content))
}
