//! 音声入力の GTK に依存しない部分(設定・モデル選び・無音判定・WAV・結果の整形)。テスト可能にしてある。
use serde::{Deserialize, Serialize};
use std::path::{Path, PathBuf};

pub const BUNDLED_DIR: &str = "/usr/share/ai-linux/whisper";
pub const DOWNLOAD_DIR: &str = "/var/lib/ai-linux/models/whisper";
pub const WHISPER_CLI: &str = "/usr/lib/ai-linux/whisper/whisper-cli";

/// 音声モデルの一覧(名前・大きさ・SHA-256・必要メモリの目安)。取得は root-helper whisper-pull が同じ値で検証する。
pub struct ModelInfo {
    pub name: &'static str,
    pub label: &'static str,
    pub bytes: u64,
    pub sha256: &'static str,
    pub min_mem_gb: u64,
    pub bundled: bool,
}

pub const MODELS: &[ModelInfo] = &[
    ModelInfo { name: "base-q5_1", label: "標準(base, 57MB, 速い)", bytes: 59_707_625,
        sha256: "422f1ae452ade6f30a004d7e5c6a43195e4433bc370bf23fac9cc591f01a8898", min_mem_gb: 0, bundled: true },
    ModelInfo { name: "small-q5_1", label: "高精度(small, 181MB)", bytes: 190_085_487,
        sha256: "ae85e4a935d7a567bd102fe55afc16bb595bdb618e11b2fc7591bc08120411bb", min_mem_gb: 7, bundled: false },
    ModelInfo { name: "large-v3-turbo-q5_0", label: "最高精度(large-v3-turbo, 547MB)", bytes: 574_041_195,
        sha256: "394221709cd5ad1f40c46e6031ca61bce88931e6e088c188294c6d5a55ffa7e2", min_mem_gb: 14, bundled: false },
];

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct VoiceConfig {
    /// 使うモデル名(空なら機種に合わせて自動)
    #[serde(default)]
    pub model: String,
    /// AI の返事を読み上げる(Open JTalk)
    #[serde(default)]
    pub tts: bool,
    /// 無音がこの秒数続いたら止める
    #[serde(default)]
    pub silence_sec: Option<f32>,
}

pub fn config_path() -> PathBuf {
    let base = std::env::var_os("XDG_CONFIG_HOME").map(PathBuf::from).unwrap_or_else(|| {
        std::env::var_os("HOME").map(PathBuf::from).unwrap_or_else(|| PathBuf::from("/tmp")).join(".config")
    });
    base.join("ai-linux/voice.json")
}

pub fn load_config() -> VoiceConfig {
    std::fs::read_to_string(config_path()).ok().and_then(|s| serde_json::from_str(&s).ok()).unwrap_or_default()
}

pub fn save_config(c: &VoiceConfig) -> std::io::Result<()> {
    let p = config_path();
    if let Some(d) = p.parent() { std::fs::create_dir_all(d)?; }
    std::fs::write(p, serde_json::to_string_pretty(c).unwrap_or_default())
}

pub fn model_path_in(dirs: &[&Path], name: &str) -> Option<PathBuf> {
    let file = format!("ggml-{name}.bin");
    dirs.iter().map(|d| d.join(&file)).find(|p| p.is_file())
}

pub fn installed_models(dirs: &[&Path]) -> Vec<&'static ModelInfo> {
    MODELS.iter().filter(|m| model_path_in(dirs, m.name).is_some()).collect()
}

/// 機種のメモリに合わせて、入っているモデルから選ぶ(LLM の機種判定と同じ考え方)。
pub fn choose_model(cfg: &VoiceConfig, mem_gb: u64, dirs: &[&Path]) -> Option<(String, PathBuf)> {
    if !cfg.model.is_empty() {
        if let Some(p) = model_path_in(dirs, &cfg.model) { return Some((cfg.model.clone(), p)); }
    }
    let mut best: Option<(String, PathBuf)> = None;
    for m in MODELS {
        if mem_gb >= m.min_mem_gb {
            if let Some(p) = model_path_in(dirs, m.name) { best = Some((m.name.to_string(), p)); }
        }
    }
    best.or_else(|| MODELS.iter().find_map(|m| model_path_in(dirs, m.name).map(|p| (m.name.to_string(), p))))
}

/// 機種に勧めるモデル(未導入でも返す)。実測(docs/progress-v1.0.md)では small は base より良くならなかったので、
/// 8GB 級は同梱の base のまま、14GB 以上だけ large-v3-turbo を勧める。
pub fn recommended_model(mem_gb: u64) -> &'static ModelInfo {
    let name = ai_linux_tools::hwprobe::voice_model_for(mem_gb);
    MODELS.iter().find(|m| m.name == name).unwrap_or(&MODELS[0])
}

pub fn rms(frame: &[i16]) -> f32 {
    if frame.is_empty() { return 0.0; }
    let s: f64 = frame.iter().map(|&x| (x as f64) * (x as f64)).sum();
    ((s / frame.len() as f64).sqrt()) as f32
}

/// 話し始めと、話し終わりの無音を見る簡単な判定器(30ms ごとに呼ぶ)。
#[derive(Debug)]
pub struct Vad {
    pub frame_ms: u32,
    noise: f32,
    calib_frames: u32,
    loud_run: u32,
    pub started: bool,
    silence_frames: u32,
    pub frames: u32,
    pub silence_ms_to_stop: u32,
    pub no_speech_timeout_ms: u32,
    pub max_ms: u32,
}

#[derive(Debug, PartialEq, Eq)]
pub enum VadEvent { Continue, Stop, NoSpeech, MaxLength }

impl Vad {
    pub fn new(silence_sec: f32) -> Self {
        Vad { frame_ms: 30, noise: 0.0, calib_frames: 0, loud_run: 0, started: false, silence_frames: 0, frames: 0,
              silence_ms_to_stop: (silence_sec * 1000.0) as u32, no_speech_timeout_ms: 8000, max_ms: 60000 }
    }
    pub fn threshold(&self) -> f32 { (self.noise * 2.5).max(250.0) }
    pub fn push(&mut self, level: f32) -> VadEvent {
        self.frames += 1;
        let elapsed = self.frames * self.frame_ms;
        if self.calib_frames < 10 {
            self.noise = (self.noise * self.calib_frames as f32 + level) / (self.calib_frames + 1) as f32;
            self.calib_frames += 1;
            return VadEvent::Continue;
        }
        let thr = self.threshold();
        if level > thr {
            self.loud_run += 1;
            self.silence_frames = 0;
            if self.loud_run >= 3 { self.started = true; }
        } else {
            self.loud_run = 0;
            if !self.started { self.noise = self.noise * 0.95 + level * 0.05; }
            self.silence_frames += 1;
        }
        if self.started && self.silence_frames * self.frame_ms >= self.silence_ms_to_stop { return VadEvent::Stop; }
        if !self.started && elapsed >= self.no_speech_timeout_ms { return VadEvent::NoSpeech; }
        if elapsed >= self.max_ms { return VadEvent::MaxLength; }
        VadEvent::Continue
    }
}

pub fn wav_bytes(samples: &[i16], rate: u32) -> Vec<u8> {
    let data_len = (samples.len() * 2) as u32;
    let mut v = Vec::with_capacity(44 + data_len as usize);
    v.extend_from_slice(b"RIFF");
    v.extend_from_slice(&(36 + data_len).to_le_bytes());
    v.extend_from_slice(b"WAVEfmt ");
    v.extend_from_slice(&16u32.to_le_bytes());
    v.extend_from_slice(&1u16.to_le_bytes());
    v.extend_from_slice(&1u16.to_le_bytes());
    v.extend_from_slice(&rate.to_le_bytes());
    v.extend_from_slice(&(rate * 2).to_le_bytes());
    v.extend_from_slice(&2u16.to_le_bytes());
    v.extend_from_slice(&16u16.to_le_bytes());
    v.extend_from_slice(b"data");
    v.extend_from_slice(&data_len.to_le_bytes());
    for s in samples { v.extend_from_slice(&s.to_le_bytes()); }
    v
}

/// whisper の出力を貼り付け用に整える。無音のときに出やすい決まり文句は捨てる。
pub fn clean_transcript(raw: &str) -> String {
    let mut s: String = raw.lines().map(|l| l.trim()).filter(|l| !l.is_empty()).collect::<Vec<_>>().join("");
    for junk in ["[BLANK_AUDIO]", "(音楽)", "[音楽]", "(拍手)", "(笑)", "♪"] { s = s.replace(junk, ""); }
    let s = s.trim().to_string();
    const HALLUCINATIONS: &[&str] = &["ご視聴ありがとうございました", "ご視聴ありがとうございました。", "チャンネル登録お願いします",
        "おやすみなさい", "以下は日本語の文章です。", "以下は日本語の文章です"];
    if HALLUCINATIONS.contains(&s.as_str()) { return String::new(); }
    s
}

/// 貼り付けのキー。端末は Ctrl+Shift+V。
pub fn paste_keys(window_class: &str) -> &'static str {
    let c = window_class.to_lowercase();
    const TERMS: &[&str] = &["terminal", "xterm", "kitty", "alacritty", "konsole", "tilix", "urxvt", "wezterm", "foot"];
    if TERMS.iter().any(|t| c.contains(t)) { "ctrl+shift+v" } else { "ctrl+v" }
}

/// whisper に渡すヒント(語彙)。AI への話しかけでは操作の言葉を多めにする。
pub fn prompt_for(command: bool) -> &'static str {
    if command {
        "音量、明るさ、ダークモード、開いて、探して、インストール、入れて、ファイル、フォルダ、ダウンロード、スクリーンショット。"
    } else {
        "以下は日本語の文章です。句読点を付けて書きます。"
    }
}

pub fn threads() -> usize {
    ai_linux_tools::hwprobe::physical_cores().clamp(1, 8)
}

pub fn mem_gb() -> u64 {
    (ai_linux_tools::hwprobe::mem_kib() + 512 * 1024) / (1024 * 1024)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn vad_stops_after_silence() {
        let mut v = Vad::new(1.0);
        for _ in 0..10 { assert_eq!(v.push(50.0), VadEvent::Continue); }
        for _ in 0..20 { assert_eq!(v.push(3000.0), VadEvent::Continue); }
        assert!(v.started);
        let mut ev = VadEvent::Continue;
        for _ in 0..40 { ev = v.push(60.0); if ev != VadEvent::Continue { break; } }
        assert_eq!(ev, VadEvent::Stop);
    }

    #[test]
    fn vad_no_speech() {
        let mut v = Vad::new(1.0);
        let mut ev = VadEvent::Continue;
        for _ in 0..400 { ev = v.push(40.0); if ev != VadEvent::Continue { break; } }
        assert_eq!(ev, VadEvent::NoSpeech);
    }

    #[test]
    fn transcript_cleanup() {
        assert_eq!(clean_transcript(" こんにちは。\n元気です。\n"), "こんにちは。元気です。");
        assert_eq!(clean_transcript("ご視聴ありがとうございました"), "");
        assert_eq!(clean_transcript("[BLANK_AUDIO]"), "");
    }

    #[test]
    fn paste_key_for_terminal() {
        assert_eq!(paste_keys("Xfce4-terminal"), "ctrl+shift+v");
        assert_eq!(paste_keys("Mousepad"), "ctrl+v");
    }

    #[test]
    fn model_choice_by_memory() {
        assert_eq!(recommended_model(4).name, "base-q5_1");
        assert_eq!(recommended_model(8).name, "base-q5_1");
        assert_eq!(recommended_model(16).name, "large-v3-turbo-q5_0");
        let d = std::env::temp_dir().join(format!("aivoice-{}", std::process::id()));
        std::fs::create_dir_all(&d).unwrap();
        std::fs::write(d.join("ggml-base-q5_1.bin"), b"x").unwrap();
        let dirs = [d.as_path()];
        let (n, _) = choose_model(&VoiceConfig::default(), 16, &dirs).unwrap();
        assert_eq!(n, "base-q5_1");
        std::fs::write(d.join("ggml-small-q5_1.bin"), b"x").unwrap();
        assert_eq!(choose_model(&VoiceConfig::default(), 8, &dirs).unwrap().0, "small-q5_1");
        assert_eq!(choose_model(&VoiceConfig::default(), 4, &dirs).unwrap().0, "base-q5_1");
        let cfg = VoiceConfig { model: "base-q5_1".into(), ..Default::default() };
        assert_eq!(choose_model(&cfg, 16, &dirs).unwrap().0, "base-q5_1");
        let _ = std::fs::remove_dir_all(&d);
    }

    #[test]
    fn wav_header() {
        let w = wav_bytes(&[0, 1, -1], 16000);
        assert_eq!(&w[0..4], b"RIFF");
        assert_eq!(w.len(), 44 + 6);
    }
}
