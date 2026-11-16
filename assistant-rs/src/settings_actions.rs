//! 設定変更の許可リスト(構造化アクション)。自由なシェルは使わない。
use crate::appearance;
use crate::fontconf;
use crate::paths;
use crate::proc;
use once_cell::sync::Lazy;
use regex::Regex;
use serde_json::Value;
use std::collections::HashMap;
use std::fs;
use std::os::unix::fs::PermissionsExt;
use std::path::{Path, PathBuf};

pub const ROOT_HELPER: &str = "/usr/lib/ai-linux/root-helper";
const PM: &str = "xfce4-power-manager";

#[derive(Debug, Clone)]
pub struct SettingError(pub String);
impl std::fmt::Display for SettingError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result { write!(f, "{}", self.0) }
}
impl std::error::Error for SettingError {}

pub fn load_prefs(path: Option<&Path>) -> Value {
    let p = path.map(|p| p.to_path_buf()).unwrap_or_else(paths::pref_path);
    fs::read_to_string(p).ok().and_then(|s| serde_json::from_str(&s).ok()).unwrap_or(serde_json::json!({}))
}

pub fn save_pref(key: &str, value: Option<Value>, path: Option<&Path>) -> std::io::Result<()> {
    let p = path.map(|p| p.to_path_buf()).unwrap_or_else(paths::pref_path);
    let mut d = load_prefs(Some(&p));
    if let Value::Object(ref mut map) = d {
        match value {
            None => { map.remove(key); }
            Some(v) => { map.insert(key.into(), v); }
        }
    }
    if let Some(dir) = p.parent() {
        fs::create_dir_all(dir)?;
        let _ = fs::set_permissions(dir, fs::Permissions::from_mode(0o700));
    }
    let tmp = PathBuf::from(format!("{}.tmp", p.display()));
    fs::write(&tmp, serde_json::to_string_pretty(&d).unwrap_or_else(|_| "{}".into()))?;
    fs::rename(&tmp, &p)?;
    Ok(())
}

fn int_val(v: &str, lo: i32, hi: i32, name: &str) -> Result<i32, SettingError> {
    static RE: Lazy<Regex> = Lazy::new(|| Regex::new(r"^\s*([+-]?\d+)\s*%?\s*$").unwrap());
    let m = RE.captures(v).ok_or_else(|| SettingError(format!("{name}は数字で指定してください(例: 30)")))?;
    let n: i32 = m[1].parse().map_err(|_| SettingError(format!("{name}は数字で指定してください(例: 30)")))?;
    if n < lo || n > hi { return Err(SettingError(format!("{name}は {lo}〜{hi} の範囲です"))); }
    Ok(n)
}

fn rel_int(v: &str, cur: Option<&str>, lo: i32, hi: i32, name: &str) -> Result<String, SettingError> {
    static REL: Lazy<Regex> = Lazy::new(|| Regex::new(r"^[+-]\d+%?$").unwrap());
    let s = v.trim();
    if REL.is_match(s) {
        let cur = cur.ok_or_else(|| SettingError(format!("現在の{name}が分からないので相対指定はできません")))?;
        let cur_n = Regex::new(r"\d+").unwrap().find(cur).ok_or_else(|| SettingError(format!("現在の{name}が分からないので相対指定はできません")))?;
        let delta: i32 = s.trim_end_matches('%').parse().unwrap();
        let n = (cur_n.as_str().parse::<i32>().unwrap() + delta).clamp(lo, hi);
        return Ok(n.to_string());
    }
    Ok(int_val(s, lo, hi, name)?.to_string())
}

fn onoff(v: &str) -> Result<String, SettingError> {
    let s = v.trim().to_lowercase();
    if ["on","1","true","yes","オン","入","有効"].contains(&s.as_str()) { return Ok("on".into()); }
    if ["off","0","false","no","オフ","切","無効"].contains(&s.as_str()) { return Ok("off".into()); }
    Err(SettingError("on か off で指定してください".into()))
}

fn xf_get(channel: &str, prop: &str) -> Option<String> {
    proc::out(&["xfconf-query".into(), "-c".into(), channel.into(), "-p".into(), prop.into()], proc::DEFAULT_TIMEOUT)
}

fn xf_cmds(channel: &str, prop: &str, typ: &str, value: Option<&str>) -> Vec<Vec<String>> {
    if let Some(v) = value {
        vec![vec!["xfconf-query".into(), "-c".into(), channel.into(), "-p".into(), prop.into(), "-n".into(), "-t".into(), typ.into(), "-s".into(), v.into()]]
    } else {
        vec![vec!["xfconf-query".into(), "-c".into(), channel.into(), "-p".into(), prop.into(), "-r".into()]]
    }
}

fn argv(xs: &[&str]) -> Vec<String> { xs.iter().map(|s| (*s).to_string()).collect() }

fn get_brightness() -> Option<String> {
    let o = proc::out(&argv(&["brightnessctl", "-m", "info"]), proc::DEFAULT_TIMEOUT).unwrap_or_default();
    Regex::new(r",(\d+)%").unwrap().captures(&o).map(|m| m[1].to_string())
}
fn get_volume() -> Option<String> {
    let o = proc::out(&argv(&["pactl", "get-sink-volume", "@DEFAULT_SINK@"]), proc::DEFAULT_TIMEOUT).unwrap_or_default();
    Regex::new(r"(\d+)%").unwrap().captures(&o).map(|m| m[1].to_string())
}
fn get_mute() -> Option<String> {
    let o = proc::out(&argv(&["pactl", "get-sink-mute", "@DEFAULT_SINK@"]), proc::DEFAULT_TIMEOUT)?;
    Some(if o.to_lowercase().contains("yes") || o.contains("はい") { "on" } else { "off" }.into())
}
fn sinks() -> Vec<(String, String)> {
    let o = proc::out(&argv(&["pactl", "list", "short", "sinks"]), proc::DEFAULT_TIMEOUT).unwrap_or_default();
    o.lines().filter(|l| l.contains('\t')).filter_map(|l| l.split('\t').nth(1).map(|n| (n.to_string(), l.to_string()))).collect()
}
fn norm_output(v: &str, _cur: Option<&str>) -> Result<String, SettingError> {
    let v = v.trim();
    let names: Vec<String> = sinks().into_iter().map(|(n, _)| n).collect();
    if names.iter().any(|n| n == v) { return Ok(v.into()); }
    let alias = HashMap::from([
        ("スピーカー", "speaker"), ("ヘッドホン", "headphone"), ("ヘッドフォン", "headphone"),
        ("イヤホン", "headphone"), ("ヘッドセット", "headset"), ("hdmi", "hdmi"),
        ("bluetooth", "bluez"), ("ブルートゥース", "bluez"),
    ]);
    let low_in = v.to_lowercase();
    let low = alias.get(low_in.as_str()).copied().unwrap_or(low_in.as_str()).to_string();
    let hits: Vec<String> = names.iter().filter(|n| n.to_lowercase().contains(&low)).cloned().collect();
    if hits.len() == 1 { return Ok(hits[0].clone()); }
    if hits.is_empty() { return Err(SettingError(format!("その出力デバイスが見つかりません。候補: {}", if names.is_empty() { "なし".into() } else { names.join(", ") }))); }
    Err(SettingError(format!("候補が複数あります: {}", hits.join(", "))))
}

fn xrandr_out() -> (String, Option<String>) {
    let o = proc::out(&argv(&["xrandr", "--query"]), proc::DEFAULT_TIMEOUT).unwrap_or_default();
    let prim: Vec<String> = o.lines().filter(|l| l.contains(" connected primary")).filter_map(|l| l.split_whitespace().next().map(|s| s.to_string())).collect();
    let names: Vec<String> = o.lines().filter(|l| l.contains(" connected")).filter_map(|l| l.split_whitespace().next().map(|s| s.to_string())).collect();
    let name = prim.into_iter().next().or_else(|| names.into_iter().next());
    (o, name)
}
fn get_resolution() -> Option<String> {
    let (o, _) = xrandr_out();
    Regex::new(r"(?m)^\s+(\d+x\d+)\s+.*\*").unwrap().captures(&o).map(|m| m[1].to_string())
}
fn norm_res(v: &str, _cur: Option<&str>) -> Result<String, SettingError> {
    let v = v.trim().to_lowercase().replace('×', "x");
    if !Regex::new(r"^\d{3,5}x\d{3,5}$").unwrap().is_match(&v) {
        return Err(SettingError("解像度は 1920x1080 の形式です".into()));
    }
    let (o, _) = xrandr_out();
    if !o.is_empty() && !Regex::new(&format!(r"(?m)^\s+{v}\s")).unwrap().is_match(&o) {
        return Err(SettingError(format!("この画面は {v} に対応していません")));
    }
    Ok(v)
}
fn cmds_res(v: &str) -> Result<Vec<Vec<String>>, SettingError> {
    let (_, name) = xrandr_out();
    let name = name.ok_or_else(|| SettingError("ディスプレイが見つかりません".into()))?;
    Ok(vec![vec!["xrandr".into(), "--output".into(), name, "--mode".into(), v.into()]])
}

static NIGHT: Lazy<HashMap<&'static str, &'static str>> = Lazy::new(|| {
    HashMap::from([("off", "1.0:1.0:1.0"), ("weak", "1.0:0.92:0.82"), ("medium", "1.0:0.85:0.7"), ("strong", "1.0:0.78:0.58")])
});

fn get_night() -> Option<String> {
    let o = proc::out(&argv(&["xrandr", "--verbose"]), proc::DEFAULT_TIMEOUT).unwrap_or_default();
    let m = Regex::new(r"Gamma:\s*([\d.]+):([\d.]+):([\d.]+)").unwrap().captures(&o)?;
    let g = format!("{:.2}:{:.2}:{:.2}", m[1].parse::<f64>().unwrap_or(0.0), m[2].parse::<f64>().unwrap_or(0.0), m[3].parse::<f64>().unwrap_or(0.0));
    for (k, val) in NIGHT.iter() {
        let parts: Vec<String> = val.split(':').map(|x| format!("{:.2}", x.parse::<f64>().unwrap_or(0.0))).collect();
        if g == parts.join(":") { return Some((*k).to_string()); }
    }
    Some(format!("custom:{g}"))
}
fn norm_night(v: &str, _cur: Option<&str>) -> Result<String, SettingError> {
    let mut s = v.trim().to_lowercase();
    s = match s.as_str() {
        "on" | "オン" => "medium".into(),
        "強" | "強く" => "strong".into(),
        "弱" | "弱く" => "weak".into(),
        "オフ" => "off".into(),
        _ => s,
    };
    if NIGHT.contains_key(s.as_str()) || Regex::new(r"^custom:[\d.]+:[\d.]+:[\d.]+$").unwrap().is_match(&s) {
        return Ok(s);
    }
    Err(SettingError("ナイトライトは off / weak / medium / strong のどれかです".into()))
}
fn cmds_night(v: &str) -> Result<Vec<Vec<String>>, SettingError> {
    let (_, name) = xrandr_out();
    let name = name.ok_or_else(|| SettingError("ディスプレイが見つかりません".into()))?;
    let g = if let Some(rest) = v.strip_prefix("custom:") { rest.to_string() } else { NIGHT.get(if v.is_empty() { "off" } else { v }).unwrap_or(&NIGHT["off"]).to_string() };
    Ok(vec![vec!["xrandr".into(), "--output".into(), name, "--gamma".into(), g]])
}

fn get_dark() -> Option<String> {
    xf_get("xsettings", "/Net/ThemeName").map(|t| if t.to_lowercase().contains("dark") { "on".into() } else { "off".into() })
}
fn norm_scale(v: &str, _cur: Option<&str>) -> Result<String, SettingError> {
    if v.contains('.') {
        Ok(((v.parse::<f64>().unwrap_or(0.0) * 100.0) as i32).to_string())
    } else {
        Ok(int_val(&v.replace("倍", ""), 75, 300, "拡大率")?.to_string())
    }
}
fn get_scale() -> Option<String> {
    match xf_get("xsettings", "/Xft/DPI") {
        Some(d) if d.chars().all(|c| c.is_ascii_digit()) => Some(((d.parse::<i32>().unwrap() * 100) as f64 / 96.0).round().to_string()),
        _ => Some("100".into()),
    }
}
fn cmds_scale(v: Option<&str>) -> Vec<Vec<String>> {
    let pct: i32 = v.unwrap_or("100").parse().unwrap_or(100);
    let dpi = ((96.0 * pct as f64) / 100.0).round() as i32;
    let cursor = if pct < 125 { 24 } else if pct < 175 { 32 } else { 48 };
    let mut c = xf_cmds("xsettings", "/Xft/DPI", "int", Some(&dpi.to_string()));
    c.extend(xf_cmds("xsettings", "/Gtk/CursorThemeSize", "int", Some(&cursor.to_string())));
    c
}

fn get_font() -> Option<String> {
    let f = xf_get("xsettings", "/Gtk/FontName").unwrap_or_default();
    Regex::new(r"(\d+)\s*$").unwrap().captures(&f).map(|m| m[1].to_string())
}
fn get_family() -> Option<String> { fontconf::split_font(xf_get("xsettings", "/Gtk/FontName").as_deref()).0 }
fn get_mono() -> Option<String> { fontconf::split_font(xf_get("xsettings", "/Gtk/MonospaceFontName").as_deref()).0 }

fn cur_ui_font() -> (String, i32) {
    let (fam, size) = fontconf::split_font(xf_get("xsettings", "/Gtk/FontName").as_deref());
    (fam.unwrap_or_else(|| fontconf::DEFAULT_SANS.into()), size.unwrap_or(fontconf::DEFAULT_SIZE))
}
fn cur_mono_font() -> (String, i32) {
    let (fam, size) = fontconf::split_font(xf_get("xsettings", "/Gtk/MonospaceFontName").as_deref());
    (fam.unwrap_or_else(|| fontconf::DEFAULT_MONO.into()), size.unwrap_or_else(|| cur_ui_font().1))
}
fn fontconf_cmd() -> Vec<Vec<String>> { vec![vec!["@fontconf".into()]] }
fn cmds_font(v: &str) -> Vec<Vec<String>> {
    let (fam, _) = cur_ui_font();
    let (mono, _) = cur_mono_font();
    let mut c = xf_cmds("xsettings", "/Gtk/FontName", "string", Some(&format!("{fam} {v}")));
    c.extend(xf_cmds("xsettings", "/Gtk/MonospaceFontName", "string", Some(&format!("{mono} {v}"))));
    c
}
fn norm_family(v: &str, _cur: Option<&str>) -> Result<String, SettingError> {
    fontconf::canon_sans(v).map(|s| s.to_string()).ok_or_else(|| {
        SettingError(format!("フォントは {} のどちらかです(例: BIZ UD, Noto)", fontconf::SANS.keys().copied().collect::<Vec<_>>().join(" / ")))
    })
}
fn cmds_family(v: Option<&str>) -> Vec<Vec<String>> {
    match v {
        None | Some("") => {
            let mut c = vec![
                vec!["@pref".into(), "set".into(), "font_family".into(), "".into()],
                vec!["@pref".into(), "set".into(), "mono_font".into(), "".into()],
            ];
            c.extend(fontconf_cmd());
            c.extend(xf_cmds("xsettings", "/Gtk/FontName", "string", None));
            c.extend(xf_cmds("xsettings", "/Gtk/MonospaceFontName", "string", None));
            c
        }
        Some(v) => {
            let (_, size) = cur_ui_font();
            let mono = fontconf::SANS.get(v).copied().unwrap_or(fontconf::DEFAULT_MONO);
            let mut c = vec![
                vec!["@pref".into(), "set".into(), "font_family".into(), v.into()],
                vec!["@pref".into(), "set".into(), "mono_font".into(), mono.into()],
            ];
            c.extend(fontconf_cmd());
            c.extend(xf_cmds("xsettings", "/Gtk/FontName", "string", Some(&format!("{v} {size}"))));
            c.extend(xf_cmds("xsettings", "/Gtk/MonospaceFontName", "string", Some(&format!("{mono} {size}"))));
            c
        }
    }
}
fn norm_mono(v: &str, _cur: Option<&str>) -> Result<String, SettingError> {
    fontconf::canon_mono(v).map(|s| s.to_string()).ok_or_else(|| {
        SettingError(format!("等幅フォントは {} のどれかです", fontconf::MONO.join(" / ")))
    })
}
fn cmds_mono(v: Option<&str>) -> Vec<Vec<String>> {
    match v {
        None | Some("") => {
            let mut c = vec![vec!["@pref".into(), "set".into(), "mono_font".into(), "".into()]];
            c.extend(fontconf_cmd());
            c.extend(xf_cmds("xsettings", "/Gtk/MonospaceFontName", "string", None));
            c
        }
        Some(v) => {
            let (_, size) = cur_mono_font();
            let mut c = vec![vec!["@pref".into(), "set".into(), "mono_font".into(), v.into()]];
            c.extend(fontconf_cmd());
            c.extend(xf_cmds("xsettings", "/Gtk/MonospaceFontName", "string", Some(&format!("{v} {size}"))));
            c
        }
    }
}

fn get_wifi() -> Option<String> {
    proc::out(&argv(&["nmcli", "radio", "wifi"]), proc::DEFAULT_TIMEOUT).map(|o| if o.trim() == "enabled" { "on".into() } else { "off".into() })
}
fn active_wifi() -> Option<String> {
    let o = proc::out(&argv(&["nmcli", "-t", "-f", "NAME,TYPE", "connection", "show", "--active"]), proc::DEFAULT_TIMEOUT).unwrap_or_default();
    for l in o.lines() {
        if let Some((n, t)) = l.rsplit_once(':') {
            if t == "802-11-wireless" || t == "wifi" { return Some(n.to_string()); }
        }
    }
    None
}
fn norm_wifi_connect(v: &str, _cur: Option<&str>) -> Result<String, SettingError> {
    let (ssid, pw) = match v.split_once('\t') { Some((s,p)) => (s, Some(p)), None => (v, None) };
    if ssid.trim().is_empty() || ssid.len() > 32 || ssid.contains('\n') {
        return Err(SettingError("SSID が不正です".into()));
    }
    if let Some(pw) = pw {
        if !(8..=63).contains(&pw.len()) { return Err(SettingError("Wi-Fi のパスワードは 8〜63 文字です".into())); }
        return Ok(format!("{}\t{pw}", ssid.trim()));
    }
    Ok(ssid.trim().to_string())
}
fn cmds_wifi_connect(v: Option<&str>) -> Vec<Vec<String>> {
    let Some(v) = v else { return vec![] };
    let (ssid, pw) = match v.split_once('\t') { Some((s,p)) => (s, Some(p)), None => (v, None) };
    let mut c = vec!["nmcli".into(), "device".into(), "wifi".into(), "connect".into(), ssid.into()];
    if let Some(pw) = pw { c.extend(["password".into(), pw.into()]); }
    vec![c]
}
fn cmds_wifi_back(v: Option<&str>) -> Vec<Vec<String>> {
    match v {
        Some(v) if !v.is_empty() => vec![vec!["nmcli".into(), "connection".into(), "up".into(), "id".into(), v.into()]],
        _ => vec![],
    }
}
fn get_bt() -> Option<String> {
    let o = proc::out(&argv(&["rfkill", "list", "bluetooth"]), proc::DEFAULT_TIMEOUT)?;
    if o.is_empty() { return None; }
    Some(if Regex::new(r"Soft blocked:\s*yes").unwrap().is_match(&o) { "off" } else { "on" }.into())
}
fn get_kbd() -> Option<String> {
    let o = proc::out(&argv(&["setxkbmap", "-query"]), proc::DEFAULT_TIMEOUT).unwrap_or_default();
    Regex::new(r"layout:\s*(\w+)").unwrap().captures(&o).map(|m| m[1].to_string())
}
fn norm_kbd(v: &str, _cur: Option<&str>) -> Result<String, SettingError> {
    let mut s = v.trim().to_lowercase();
    s = match s.as_str() {
        "日本語" | "日本語106" | "106" | "jp106" => "jp".into(),
        "英語" | "英語配列" | "101" | "104" => "us".into(),
        _ => s,
    };
    if s != "jp" && s != "us" { return Err(SettingError("キーボードは jp(日本語106) か us(英語) です".into())); }
    Ok(s)
}
fn get_ime() -> Option<String> {
    let o = proc::out(&argv(&["fcitx5-remote"]), proc::DEFAULT_TIMEOUT).unwrap_or_default();
    match o.trim() { "1" => Some("off".into()), "2" => Some("on".into()), _ => None }
}
fn get_screen_off() -> Option<String> { xf_get(PM, "/xfce4-power-manager/dpms-on-ac-off") }
fn cmds_screen_off(v: Option<&str>) -> Vec<Vec<String>> {
    match v {
        None => {
            let mut c = xf_cmds(PM, "/xfce4-power-manager/dpms-on-ac-off", "uint", None);
            c.extend(xf_cmds(PM, "/xfce4-power-manager/dpms-on-battery-off", "uint", None));
            c
        }
        Some(v) => {
            let n: i32 = v.parse().unwrap_or(0);
            let mut c = xf_cmds(PM, "/xfce4-power-manager/dpms-enabled", "bool", Some("true"));
            c.extend(xf_cmds(PM, "/xfce4-power-manager/dpms-on-ac-sleep", "uint", Some(&(n.max(0) - 1).max(0).to_string())));
            // Python: max(0, int(v) - 1)
            c.extend(xf_cmds(PM, "/xfce4-power-manager/dpms-on-ac-off", "uint", Some(v)));
            c.extend(xf_cmds(PM, "/xfce4-power-manager/dpms-on-battery-sleep", "uint", Some(&((n - 1).max(0)).to_string())));
            c.extend(xf_cmds(PM, "/xfce4-power-manager/dpms-on-battery-off", "uint", Some(v)));
            c
        }
    }
}
fn get_sleep() -> Option<String> { xf_get(PM, "/xfce4-power-manager/inactivity-on-ac") }
fn cmds_sleep(v: Option<&str>) -> Vec<Vec<String>> {
    match v {
        None => {
            let mut c = xf_cmds(PM, "/xfce4-power-manager/inactivity-on-ac", "uint", None);
            c.extend(xf_cmds(PM, "/xfce4-power-manager/inactivity-on-battery", "uint", None));
            c
        }
        Some(v) => {
            let n = if v == "0" { "14" } else { v };
            let mut c = xf_cmds(PM, "/xfce4-power-manager/inactivity-on-ac", "uint", Some(n));
            c.extend(xf_cmds(PM, "/xfce4-power-manager/inactivity-on-battery", "uint", Some(n)));
            c
        }
    }
}
fn get_lock() -> Option<String> {
    xf_get(PM, "/xfce4-power-manager/lock-screen-suspend-hibernate").map(|v| if v == "true" { "on".into() } else { "off".into() })
}

static APP_ALIASES: Lazy<HashMap<&'static str, &'static str>> = Lazy::new(|| HashMap::from([
    ("firefox", "firefox-esr.desktop"), ("ファイアフォックス", "firefox-esr.desktop"), ("ブラウザ", "firefox-esr.desktop"),
    ("thunar", "thunar.desktop"), ("ファイルマネージャー", "thunar.desktop"), ("mousepad", "org.xfce.mousepad.desktop"),
    ("ristretto", "org.xfce.ristretto.desktop"), ("ターミナル", "xfce4-terminal.desktop"),
]));

fn desktop_id(name: &str) -> Result<String, SettingError> {
    let n = name.trim();
    let d = APP_ALIASES.get(&n.to_lowercase()[..]).copied()
        .or_else(|| APP_ALIASES.get(n).copied())
        .unwrap_or(n);
    if !Regex::new(r"^[A-Za-z0-9_.+-]+$").unwrap().is_match(d) {
        return Err(SettingError("アプリ名が不正です".into()));
    }
    Ok(if d.ends_with(".desktop") { d.to_string() } else { format!("{d}.desktop") })
}

fn autostart_dir() -> PathBuf {
    PathBuf::from(std::env::var("HOME").unwrap_or_else(|_| ".".into())).join(".config/autostart")
}
fn startup_split(v: &str) -> Result<(String, String), SettingError> {
    let (name, st) = v.rsplit_once('=').filter(|(n,_)| !n.is_empty()).ok_or_else(|| SettingError("形式は「アプリ名=on」または「アプリ名=off」です".into()))?;
    Ok((desktop_id(name)?, onoff(st)?))
}
fn norm_startup(v: &str, _cur: Option<&str>) -> Result<String, SettingError> {
    let (d, st) = startup_split(v)?;
    Ok(format!("{d}={st}"))
}
fn get_startup_for(v: &str) -> Option<String> {
    let (d, _) = startup_split(v).ok()?;
    let on = autostart_dir().join(&d).exists();
    Some(format!("{d}={}", if on { "on" } else { "off" }))
}
fn cmds_startup(v: Option<&str>) -> Result<Vec<Vec<String>>, SettingError> {
    let Some(v) = v else { return Ok(vec![]) };
    let (d, st) = startup_split(v)?;
    let dest = autostart_dir().join(&d);
    if st == "off" {
        return Ok(vec![vec!["rm".into(), "-f".into(), dest.to_string_lossy().into()]]);
    }
    let home = std::env::var("HOME").unwrap_or_else(|_| ".".into());
    for base in [
        "/usr/share/applications".to_string(),
        format!("{home}/.local/share/applications"),
        "/var/lib/flatpak/exports/share/applications".into(),
    ] {
        let src = PathBuf::from(&base).join(&d);
        if src.exists() {
            return Ok(vec![vec!["install".into(), "-D".into(), "-m".into(), "644".into(), src.to_string_lossy().into(), dest.to_string_lossy().into()]]);
        }
    }
    Err(SettingError(format!("{d} が見つかりません")))
}

fn norm_tz(v: &str, _cur: Option<&str>) -> Result<String, SettingError> {
    let s = v.trim();
    let alias = HashMap::from([
        ("東京", "Asia/Tokyo"), ("日本", "Asia/Tokyo"), ("ニューヨーク", "America/New_York"),
        ("ロンドン", "Europe/London"), ("パリ", "Europe/Paris"), ("ロサンゼルス", "America/Los_Angeles"),
        ("ソウル", "Asia/Seoul"), ("上海", "Asia/Shanghai"), ("シドニー", "Australia/Sydney"),
        ("utc", "UTC"), ("UTC", "UTC"),
    ]);
    let s = alias.get(s).copied().unwrap_or(s).to_string();
    if !Regex::new(r"^[A-Za-z_]+(/[A-Za-z_+-]+){0,2}$").unwrap().is_match(&s) {
        return Err(SettingError("タイムゾーン名が不正です(例: Asia/Tokyo)".into()));
    }
    let zi = PathBuf::from("/usr/share/zoneinfo");
    if zi.is_dir() && !zi.join(&s).exists() {
        return Err(SettingError(format!("タイムゾーン {s} は存在しません")));
    }
    Ok(s)
}
fn get_timezone() -> Option<String> {
    proc::out(&argv(&["timedatectl", "show", "-p", "Timezone", "--value"]), proc::DEFAULT_TIMEOUT)
}
fn get_zram() -> Option<String> {
    fs::read_to_string("/sys/block/zram0/disksize").ok().and_then(|s| s.trim().parse::<u64>().ok()).map(|n| (n / 2u64.pow(20)).to_string())
}
fn get_compositor() -> Option<String> {
    xf_get("xfwm4", "/general/use_compositing").map(|t| if t.trim().eq_ignore_ascii_case("true") { "on".into() } else { "off".into() })
}
fn cmds_dark(v: Option<&str>) -> Vec<Vec<String>> {
    let Some(v) = v else { return vec![] };
    let t = appearance::variant(v == "on");
    let mut c = xf_cmds("xsettings", "/Net/ThemeName", "string", Some(t.gtk));
    c.extend(xf_cmds("xsettings", "/Net/IconThemeName", "string", Some(t.icons)));
    c.extend(xf_cmds("xfwm4", "/general/theme", "string", Some(t.wm)));
    c.push(vec!["ai-linux-appearance".into(), t.mode.into()]);
    c
}

pub struct Meta {
    pub key: &'static str,
    pub label: &'static str,
    pub hint: &'static str,
    pub unit: &'static str,
    pub root: bool,
    pub relative: bool,
    pub secret: bool,
}

pub fn meta(key: &str) -> Option<&'static Meta> {
    REGISTRY.get(key).copied()
}
pub fn is_registered(key: &str) -> bool { REGISTRY.contains_key(key) }
pub fn keys() -> Vec<&'static str> { REGISTRY.keys().copied().collect() }
pub fn all_meta() -> Vec<&'static Meta> { REGISTRY.values().copied().collect() }

static REGISTRY: Lazy<HashMap<&'static str, &'static Meta>> = Lazy::new(|| {
    [
        Meta { key: "brightness", label: "画面の明るさ", hint: "1-100(%)。+10/-10 で相対指定", unit: "%", root: false, relative: true, secret: false },
        Meta { key: "volume", label: "音量", hint: "0-100(%)。+10/-10 で相対指定", unit: "%", root: false, relative: true, secret: false },
        Meta { key: "mute", label: "ミュート", hint: "on/off", unit: "", root: false, relative: false, secret: false },
        Meta { key: "output", label: "音の出力先", hint: "デバイス名(speaker / headphone / hdmi など)", unit: "", root: false, relative: false, secret: false },
        Meta { key: "resolution", label: "解像度", hint: "例 1920x1080", unit: "", root: false, relative: false, secret: false },
        Meta { key: "scaling", label: "画面の拡大率", hint: "75-300(%)。HiDPI向け(例 150)", unit: "%", root: false, relative: false, secret: false },
        Meta { key: "dark_mode", label: "ダークモード", hint: "on/off", unit: "", root: false, relative: false, secret: false },
        Meta { key: "compositor", label: "ウィンドウの影・透明効果", hint: "on/off(古いPCで重いときは off)", unit: "", root: false, relative: false, secret: false },
        Meta { key: "theme", label: "テーマ", hint: "テーマ名(例 Adwaita-dark)", unit: "", root: false, relative: false, secret: false },
        Meta { key: "font_size", label: "文字の大きさ", hint: "8-24(pt)。+2/-2 で相対指定", unit: "pt", root: false, relative: true, secret: false },
        Meta { key: "font_family", label: "画面のフォント", hint: "BIZ UDPGothic(読みやすさ重視・標準) / Noto Sans CJK JP", unit: "", root: false, relative: false, secret: false },
        Meta { key: "mono_font", label: "等幅フォント(ターミナル・コード)", hint: "BIZ UDGothic / Noto Sans Mono CJK JP / DejaVu Sans Mono", unit: "", root: false, relative: false, secret: false },
        Meta { key: "night_light", label: "ナイトライト(画面を暖色に)", hint: "off / weak / medium / strong", unit: "", root: false, relative: false, secret: false },
        Meta { key: "wifi", label: "Wi-Fi", hint: "on/off", unit: "", root: false, relative: false, secret: false },
        Meta { key: "wifi_connect", label: "Wi-Fi接続先", hint: "SSID(パスワードは別に指定)", unit: "", root: false, relative: false, secret: false },
        Meta { key: "bluetooth", label: "Bluetooth", hint: "on/off", unit: "", root: false, relative: false, secret: false },
        Meta { key: "keyboard", label: "キーボード配列", hint: "jp(日本語106) / us(英語)", unit: "", root: false, relative: false, secret: false },
        Meta { key: "ime", label: "日本語入力", hint: "on/off", unit: "", root: false, relative: false, secret: false },
        Meta { key: "screen_off", label: "画面を消すまでの時間", hint: "分(0=消さない)", unit: "分", root: false, relative: false, secret: false },
        Meta { key: "sleep_after", label: "スリープまでの時間", hint: "分(0=しない)", unit: "分", root: false, relative: false, secret: false },
        Meta { key: "lock_on_sleep", label: "スリープ時の画面ロック", hint: "on/off", unit: "", root: false, relative: false, secret: false },
        Meta { key: "default_browser", label: "標準のブラウザ", hint: "アプリ名(例: firefox, thunar)", unit: "", root: false, relative: false, secret: false },
        Meta { key: "default_pdf", label: "PDFを開くアプリ", hint: "アプリ名(例: firefox, thunar)", unit: "", root: false, relative: false, secret: false },
        Meta { key: "default_mail", label: "メールアプリ", hint: "アプリ名(例: firefox, thunar)", unit: "", root: false, relative: false, secret: false },
        Meta { key: "default_files", label: "フォルダを開くアプリ", hint: "アプリ名(例: firefox, thunar)", unit: "", root: false, relative: false, secret: false },
        Meta { key: "startup_app", label: "ログイン時の自動起動", hint: "アプリ名=on|off(例 firefox=on)", unit: "", root: false, relative: false, secret: false },
        Meta { key: "timezone", label: "タイムゾーン", hint: "例 Asia/Tokyo / 東京 / ニューヨーク", unit: "", root: true, relative: false, secret: false },
        Meta { key: "zram", label: "圧縮メモリ(zram)のサイズ", hint: "256-16384(MB)", unit: "MB", root: true, relative: false, secret: false },
        Meta { key: "ai_context", label: "AIの文脈サイズ", hint: "512-8192(トークン)。小さいほど速く省メモリ", unit: "", root: false, relative: false, secret: false },
        Meta { key: "ai_model", label: "AIのモデル", hint: "インストール済みのモデル名(例 qwen2.5:3b)", unit: "", root: false, relative: false, secret: false },
    ].into_iter().map(|m| { let b: &'static Meta = Box::leak(Box::new(m)); (b.key, b) }).collect()
});

pub fn fmt_value(key: &str, v: Option<&str>) -> String {
    if v.is_none() { return "(未設定)".into(); }
    let v = v.unwrap();
    let a = match meta(key) { Some(a) => a, None => return v.into() };
    if a.secret { return "●●●●".into(); }
    match key {
        "compositor" => match v { "on" => "オン".into(), "off" => "オフ(軽くなります)".into(), _ => v.into() },
        "font_family" | "mono_font" => fontconf::labels(v),
        "night_light" => match v { "off" => "オフ".into(), "weak" => "弱".into(), "medium" => "中".into(), "strong" => "強".into(), _ => v.into() },
        "keyboard" => match v { "jp" => "日本語(106)".into(), "us" => "英語(US)".into(), _ => v.into() },
        _ => match v { "on" => "オン".into(), "off" => "オフ".into(), _ => format!("{}{}", v, a.unit) },
    }
}

pub fn current(key: &str, value: Option<&str>) -> Option<String> {
    match key {
        "brightness" => get_brightness(),
        "volume" => get_volume(),
        "mute" => get_mute(),
        "output" => proc::out(&argv(&["pactl", "get-default-sink"]), proc::DEFAULT_TIMEOUT),
        "resolution" => get_resolution(),
        "scaling" => get_scale(),
        "dark_mode" => get_dark(),
        "compositor" => get_compositor(),
        "theme" => xf_get("xsettings", "/Net/ThemeName"),
        "font_size" => get_font(),
        "font_family" => get_family(),
        "mono_font" => get_mono(),
        "night_light" => get_night(),
        "wifi" => get_wifi(),
        "wifi_connect" => active_wifi(),
        "bluetooth" => get_bt(),
        "keyboard" => get_kbd(),
        "ime" => get_ime(),
        "screen_off" => get_screen_off(),
        "sleep_after" => get_sleep(),
        "lock_on_sleep" => get_lock(),
        "default_browser" => proc::out(&argv(&["xdg-settings", "get", "default-web-browser"]), proc::DEFAULT_TIMEOUT),
        "default_pdf" => proc::out(&argv(&["xdg-mime", "query", "default", "application/pdf"]), proc::DEFAULT_TIMEOUT),
        "default_mail" => proc::out(&argv(&["xdg-mime", "query", "default", "x-scheme-handler/mailto"]), proc::DEFAULT_TIMEOUT),
        "default_files" => proc::out(&argv(&["xdg-mime", "query", "default", "inode/directory"]), proc::DEFAULT_TIMEOUT),
        "startup_app" => value.and_then(get_startup_for),
        "timezone" => get_timezone(),
        "zram" => get_zram(),
        "ai_context" | "ai_model" => load_prefs(None).get(key).and_then(|v| if v.is_null() { None } else { Some(if let Some(s) = v.as_str() { s.to_string() } else { v.to_string() }) }),
        _ => None,
    }
}

fn normalize(key: &str, value: &str, cur: Option<&str>) -> Result<String, SettingError> {
    match key {
        "brightness" => rel_int(value, cur, 1, 100, "明るさ"),
        "volume" => rel_int(value, cur, 0, 100, "音量"),
        "mute" | "dark_mode" | "compositor" | "wifi" | "bluetooth" | "ime" | "lock_on_sleep" => onoff(value),
        "output" => norm_output(value, cur),
        "resolution" => norm_res(value, cur),
        "scaling" => norm_scale(value, cur),
        "theme" => {
            if Regex::new(r"^[\w .+-]{1,40}$").unwrap().is_match(value) { Ok(value.into()) } else { Err(SettingError("テーマ名が不正です".into())) }
        }
        "font_size" => rel_int(value, cur, 8, 24, "文字サイズ"),
        "font_family" => norm_family(value, cur),
        "mono_font" => norm_mono(value, cur),
        "night_light" => norm_night(value, cur),
        "wifi_connect" => norm_wifi_connect(value, cur),
        "keyboard" => norm_kbd(value, cur),
        "screen_off" => Ok(int_val(value, 0, 240, "時間(分)")?.to_string()),
        "sleep_after" => Ok(int_val(value, 0, 240, "時間(分)")?.to_string()),
        "default_browser" | "default_pdf" | "default_mail" | "default_files" => desktop_id(value),
        "startup_app" => norm_startup(value, cur),
        "timezone" => norm_tz(value, cur),
        "zram" => Ok(int_val(value, 256, 16384, "zramサイズ(MB)")?.to_string()),
        "ai_context" => Ok(int_val(value, 512, 8192, "AIの文脈サイズ")?.to_string()),
        "ai_model" => {
            if Regex::new(r"^[\w.:/-]{1,60}$").unwrap().is_match(value) { Ok(value.into()) } else { Err(SettingError("モデル名が不正です".into())) }
        }
        _ => Err(SettingError(format!("未対応の設定です: {key}"))),
    }
}

fn cmds(key: &str, value: Option<&str>) -> Result<Vec<Vec<String>>, SettingError> {
    match key {
        "brightness" => Ok(value.map(|v| vec![argv(&["brightnessctl", "set", &format!("{v}%")])]).unwrap_or_default()),
        "volume" => Ok(value.map(|v| vec![argv(&["pactl", "set-sink-volume", "@DEFAULT_SINK@", &format!("{v}%")])]).unwrap_or_default()),
        "mute" => Ok(value.map(|v| vec![argv(&["pactl", "set-sink-mute", "@DEFAULT_SINK@", if v == "on" { "1" } else { "0" }])]).unwrap_or_default()),
        "output" => Ok(value.map(|v| vec![argv(&["pactl", "set-default-sink", v])]).unwrap_or_default()),
        "resolution" => match value { Some(v) => cmds_res(v), None => Ok(vec![]) },
        "scaling" => Ok(cmds_scale(value)),
        "dark_mode" => Ok(cmds_dark(value)),
        "compositor" => Ok(value.map(|v| xf_cmds("xfwm4", "/general/use_compositing", "bool", Some(if v == "on" { "true" } else { "false" }))).unwrap_or_default()),
        "theme" => Ok(xf_cmds("xsettings", "/Net/ThemeName", "string", value)),
        "font_size" => Ok(value.map(cmds_font).unwrap_or_default()),
        "font_family" => Ok(cmds_family(value)),
        "mono_font" => Ok(cmds_mono(value)),
        "night_light" => match value { Some(v) => cmds_night(v), None => Ok(vec![]) },
        "wifi" => Ok(value.map(|v| vec![argv(&["nmcli", "radio", "wifi", v])]).unwrap_or_default()),
        "wifi_connect" => Ok(cmds_wifi_connect(value)),
        "bluetooth" => Ok(value.map(|v| vec![argv(&[ "rfkill", if v == "on" { "unblock" } else { "block" }, "bluetooth"])]).unwrap_or_default()),
        "keyboard" => Ok(value.map(|v| vec![argv(&["ai-linux-keyboard", v])]).unwrap_or_default()),
        "ime" => Ok(value.map(|v| vec![argv(&["fcitx5-remote", if v == "on" { "-o" } else { "-c" }])]).unwrap_or_default()),
        "screen_off" => Ok(cmds_screen_off(value)),
        "sleep_after" => Ok(cmds_sleep(value)),
        "lock_on_sleep" => Ok(value.map(|v| xf_cmds(PM, "/xfce4-power-manager/lock-screen-suspend-hibernate", "bool", Some(if v == "on" { "true" } else { "false" }))).unwrap_or_default()),
        "default_browser" => Ok(value.map(|v| vec![argv(&["xdg-settings", "set", "default-web-browser", v])]).unwrap_or_default()),
        "default_pdf" => Ok(value.map(|v| vec![argv(&["xdg-mime", "default", v, "application/pdf"])]).unwrap_or_default()),
        "default_mail" => Ok(value.map(|v| vec![argv(&["xdg-mime", "default", v, "x-scheme-handler/mailto"])]).unwrap_or_default()),
        "default_files" => Ok(value.map(|v| vec![argv(&["xdg-mime", "default", v, "inode/directory"])]).unwrap_or_default()),
        "startup_app" => cmds_startup(value),
        "timezone" => Ok(value.map(|v| vec![argv(&["sudo", "-A", "timedatectl", "set-timezone", v])]).unwrap_or_default()),
        "zram" => Ok(value.map(|v| vec![argv(&["sudo", "-A", ROOT_HELPER, "zram", v])]).unwrap_or_default()),
        "ai_context" | "ai_model" => Ok(vec![vec!["@pref".into(), "set".into(), key.into(), value.unwrap_or("").into()]]),
        _ => Err(SettingError(format!("未対応の設定です: {key}"))),
    }
}

const UNSET_OK: &[&str] = &["scaling", "dark_mode", "compositor", "theme", "font_size", "font_family", "mono_font", "screen_off", "sleep_after", "lock_on_sleep", "ai_context", "ai_model"];

#[derive(Debug, Clone)]
pub struct Plan {
    pub key: String,
    pub label: String,
    pub before: Option<String>,
    pub after: String,
    pub before_text: String,
    pub after_text: String,
    pub cmds: Vec<Vec<String>>,
    pub undo: Vec<Vec<String>>,
    pub root: bool,
    pub secret: bool,
}

impl Plan {
    pub fn display_cmds(&self) -> String {
        self.cmds.iter().map(|c| {
            let c: Vec<String> = if self.secret {
                c.iter().enumerate().map(|(i, x)| {
                    if i > 0 && c[i - 1] == "password" { "●●●●".into() } else { x.clone() }
                }).collect()
            } else { c.clone() };
            c.iter().map(|x| shlex_quote(x)).collect::<Vec<_>>().join(" ")
        }).collect::<Vec<_>>().join("\n")
    }
}

fn shlex_quote(s: &str) -> String {
    if s.is_empty() { return "''".into(); }
    if s.chars().all(|c| c.is_ascii_alphanumeric() || "@%_+-./:=,".contains(c) || c == ':') && !s.chars().any(|c| c.is_whitespace()) {
        // include more safe chars; Japanese SSID etc. may need quotes
        if s.chars().all(|c| c.is_ascii() && !c.is_whitespace() && !"|&;<>()$`\\\"'*?[]#~".contains(c)) {
            return s.into();
        }
    }
    format!("'{}'", s.replace('\'', "'\"'\"'"))
}

fn xfconf_plan(key: &str, value: &str) -> Result<Plan, SettingError> {
    let parts: Vec<&str> = key.splitn(4, ':').collect();
    if parts.len() != 4 { return Err(SettingError("xfconf の指定が不正です".into())); }
    let (channel, prop, vtype) = (parts[1], parts[2], parts[3]);
    const OK: &[&str] = &["xsettings", "xfce4-power-manager", "xfwm4", "xfce4-desktop", "thunar", "xfce4-terminal"];
    if !OK.contains(&channel) { return Err(SettingError(format!("許可されていないチャンネル: {channel}"))); }
    if !Regex::new(r"^/[A-Za-z0-9_/-]{1,80}$").unwrap().is_match(prop) || !["string","int","bool","uint","double"].contains(&vtype) {
        return Err(SettingError("xfconf の指定が不正です".into()));
    }
    if !Regex::new(r"^[\w .:+-]{1,60}$").unwrap().is_match(value) { return Err(SettingError("値が不正です".into())); }
    let cur = xf_get(channel, prop);
    let label = format!("{channel}{prop}");
    let undo = if cur.is_some() { xf_cmds(channel, prop, vtype, cur.as_deref()) } else { xf_cmds(channel, prop, vtype, None) };
    Ok(Plan {
        key: key.into(), label, before: cur.clone(), after: value.into(),
        before_text: cur.clone().unwrap_or_else(|| "(未設定)".into()), after_text: value.into(),
        cmds: xf_cmds(channel, prop, vtype, Some(value)), undo, root: false, secret: false,
    })
}

pub fn make_plan(key: &str, value: &str) -> Result<Plan, SettingError> {
    if key.starts_with("xfconf:") { return xfconf_plan(key, value); }
    let a = meta(key).ok_or_else(|| SettingError(format!("未対応の設定です: {key}。対応: {}", keys().join(", "))))?;
    let cur = current(key, if key == "startup_app" { Some(value) } else { None });
    let after = normalize(key, value, cur.as_deref())?;
    let plan_cmds = cmds(key, Some(&after))?;
    let (undo, before_text, after_text, secret) = if key == "wifi_connect" {
        (cmds_wifi_back(cur.as_deref()), cur.clone().unwrap_or_else(|| "(未接続)".into()), after.split_once('\t').map(|(s,_)| s.to_string()).unwrap_or_else(|| after.clone()), true)
    } else if key == "startup_app" {
        let undo = if cur.is_some() { cmds(key, cur.as_deref())? } else { vec![] };
        let bt = match cur.as_deref().unwrap_or("").rsplit_once('=').map(|(_,s)| s) { Some("on") => "自動起動する", Some("off") => "しない", _ => "?" };
        let at = format!("{}({})", if after.rsplit_once('=').map(|(_,s)| s) == Some("on") { "自動起動する" } else { "しない" }, after.rsplit_once('=').map(|(n,_)| n).unwrap_or(""));
        (undo, bt.to_string(), at, false)
    } else {
        let undo = if cur.is_some() { cmds(key, cur.as_deref())? } else if UNSET_OK.contains(&key) { cmds(key, None)? } else { vec![] };
        (undo, fmt_value(key, cur.as_deref()), fmt_value(key, Some(&after)), a.secret)
    };
    let mut undo = undo;
    if key == "output" && cur.is_none() { undo = vec![]; }
    if key == "wifi_connect" && plan_cmds.is_empty() { return Err(SettingError("接続先が不正です".into())); }
    Ok(Plan {
        key: key.into(), label: a.label.into(), before: cur, after, before_text, after_text,
        cmds: plan_cmds, undo, root: a.root, secret: secret || key == "wifi_connect",
    })
}

pub fn run_cmds(cmds: &[Vec<String>]) -> Option<String> {
    for c in cmds {
        if c.first().map(|s| s.as_str()) == Some("@pref") {
            let key = c.get(2).map(|s| s.as_str()).unwrap_or("");
            let raw = c.get(3).map(|s| s.as_str()).unwrap_or("");
            let val = if key == "ai_context" && !raw.is_empty() {
                Some(Value::Number(raw.parse::<i64>().unwrap_or(0).into()))
            } else if raw.is_empty() { None } else { Some(Value::String(raw.into())) };
            if let Err(e) = save_pref(key, val, None) { return Some(e.to_string()); }
            continue;
        }
        if c.first().map(|s| s.as_str()) == Some("@fontconf") {
            let p = load_prefs(None);
            let sans = p.get("font_family").and_then(|v| v.as_str()).filter(|s| !s.is_empty()).unwrap_or(fontconf::DEFAULT_SANS);
            let mono = p.get("mono_font").and_then(|v| v.as_str()).filter(|s| !s.is_empty()).unwrap_or(fontconf::DEFAULT_MONO);
            if let Err(e) = fontconf::write_user_conf(sans, mono, paths::fontconf_path().as_deref()) {
                return Some(e.to_string());
            }
            continue;
        }
        let (rc, out) = proc::run(c, proc::DEFAULT_TIMEOUT, None);
        if rc != 0 { return Some(format!("{} が失敗しました: {}", c[0], &out.chars().take(200).collect::<String>())); }
    }
    None
}
