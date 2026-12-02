//! 初回起動時の機種判定。RAM・コア・AVX2・GPU を見てモデルと設定を選ぶ。
use serde::{Deserialize, Serialize};
use std::fs;
use std::path::{Path, PathBuf};

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct Gpu {
    pub vendor: String,
    pub name: String,
    #[serde(default)]
    pub vram_mib: Option<u64>,
    #[serde(default)]
    pub driver: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct Hardware {
    pub mem_kib: u64,
    pub mem_gb: u64,
    pub physical_cores: usize,
    pub logical_cpus: usize,
    pub avx2: bool,
    pub gpus: Vec<Gpu>,
    pub vulkan: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct Choice {
    pub model: String,
    pub quant_note: String,
    pub num_ctx: i64,
    pub num_thread: usize,
    pub gpu_offload: bool,
    pub num_gpu: i64,
    pub reason: String,
    pub alt_model: String,
    pub need_pull: bool,
    /// 音声入力(whisper.cpp)に勧めるモデル。同梱は base-q5_1、他はアプリとアップデートから取得
    #[serde(default)]
    pub voice_model: String,
    /// メモリに余裕がある機種に勧める、より賢い LLM(ダウンロード)
    #[serde(default)]
    pub upgrade_llm: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct Profile {
    pub generated_at: String,
    pub hardware: Hardware,
    pub choice: Choice,
    #[serde(default)]
    pub overrides: Vec<String>,
}

pub fn default_path() -> PathBuf {
    if let Some(p) = std::env::var_os("AI_LINUX_HWPROFILE") {
        return PathBuf::from(p);
    }
    PathBuf::from("/var/lib/ai-linux/hwprofile.json")
}

pub fn user_override_path() -> PathBuf {
    if let Some(p) = std::env::var_os("AI_LINUX_LLM_JSON") {
        return PathBuf::from(p);
    }
    let base = std::env::var_os("XDG_CONFIG_HOME")
        .map(PathBuf::from)
        .unwrap_or_else(|| {
            std::env::var_os("HOME").map(PathBuf::from).unwrap_or_else(|| PathBuf::from("/tmp")).join(".config")
        });
    base.join("ai-linux/llm.json")
}

pub fn mem_kib() -> u64 {
    if let Ok(s) = fs::read_to_string("/proc/meminfo") {
        for line in s.lines() {
            if let Some(rest) = line.strip_prefix("MemTotal:") {
                let n: String = rest.chars().filter(|c| c.is_ascii_digit()).collect();
                if let Ok(v) = n.parse() { return v; }
            }
        }
    }
    0
}

pub fn physical_cores() -> usize {
    let mut cores = std::collections::HashSet::new();
    let mut cur_pkg = "0".to_string();
    if let Ok(s) = fs::read_to_string("/proc/cpuinfo") {
        for line in s.lines() {
            if let Some(v) = line.strip_prefix("physical id") {
                cur_pkg = v.split(':').last().unwrap_or("0").trim().to_string();
            } else if let Some(v) = line.strip_prefix("core id") {
                cores.insert((cur_pkg.clone(), v.split(':').last().unwrap_or("0").trim().to_string()));
            }
        }
    }
    if !cores.is_empty() { return cores.len(); }
    logical_cpus().max(1)
}

pub fn logical_cpus() -> usize {
    std::thread::available_parallelism().map(|n| n.get()).unwrap_or(2)
}

pub fn has_avx2() -> bool {
    if let Ok(s) = fs::read_to_string("/proc/cpuinfo") {
        for line in s.lines() {
            if line.starts_with("flags") || line.starts_with("Features") {
                return line.split_whitespace().any(|f| f == "avx2");
            }
        }
    }
    false
}

fn parse_pci_gpus() -> Vec<Gpu> {
    let mut out = vec![];
    let Ok(rd) = fs::read_dir("/sys/bus/pci/devices") else { return out };
    for ent in rd.flatten() {
        let cls = fs::read_to_string(ent.path().join("class")).unwrap_or_default();
        // 0x030000 VGA, 0x030200 3D
        let c = cls.trim().trim_start_matches("0x");
        if !(c.starts_with("0300") || c.starts_with("0302")) { continue; }
        let vendor = fs::read_to_string(ent.path().join("vendor")).unwrap_or_default();
        let vendor = vendor.trim().to_lowercase();
        let vendor = match vendor.as_str() {
            "0x10de" => "nvidia",
            "0x1002" => "amd",
            "0x8086" => "intel",
            other => other.trim_start_matches("0x"),
        };
        let mut name = String::new();
        let uevent = fs::read_to_string(ent.path().join("uevent")).unwrap_or_default();
        for line in uevent.lines() {
            if let Some(v) = line.strip_prefix("DRIVER=") { name = v.to_string(); }
        }
        let driver = fs::read_link(ent.path().join("driver")).ok()
            .and_then(|p| p.file_name().map(|s| s.to_string_lossy().into_owned()))
            .unwrap_or_default();
        if name.is_empty() { name = format!("{vendor} gpu"); }
        let mut vram_mib = None;
        for cand in [
            ent.path().join("mem_info_vram_total"),
            ent.path().join("drm").join("card0").join("device").join("mem_info_vram_total"),
        ] {
            if let Ok(s) = fs::read_to_string(cand) {
                if let Ok(b) = s.trim().parse::<u64>() { vram_mib = Some(b / 1024 / 1024); }
            }
        }
        // nvidia-smi if present
        if vendor == "nvidia" && vram_mib.is_none() {
            if let Ok(o) = std::process::Command::new("nvidia-smi")
                .args(["--query-gpu=name,memory.total", "--format=csv,noheader,nounits"])
                .output()
            {
                if o.status.success() {
                    let line = String::from_utf8_lossy(&o.stdout);
                    if let Some((n, m)) = line.trim().split_once(',') {
                        name = n.trim().into();
                        vram_mib = m.trim().parse().ok();
                    }
                }
            }
        }
        out.push(Gpu { vendor: vendor.into(), name, vram_mib, driver });
    }
    out
}

fn vulkan_available() -> bool {
    // 軽く見る。vulkaninfo は遅いことがあるのでデバイスノードと ICD だけ。
    Path::new("/dev/dri/renderD128").exists()
        && (Path::new("/usr/share/vulkan/icd.d").is_dir()
            || Path::new("/etc/vulkan/icd.d").is_dir()
            || fs::read_dir("/usr/share/vulkan/icd.d").map(|rd| rd.count() > 0).unwrap_or(false))
}

pub fn probe_hardware() -> Hardware {
    let mem = mem_kib();
    Hardware {
        mem_kib: mem,
        mem_gb: ((mem as f64) / 1024.0 / 1024.0).round() as u64,
        physical_cores: physical_cores(),
        logical_cpus: logical_cpus(),
        avx2: has_avx2(),
        gpus: parse_pci_gpus(),
        vulkan: vulkan_available(),
    }
}

/// 音声モデルの目安: 7GB 未満は base(同梱)、8GB 級は small、14GB 以上は large-v3-turbo。
pub fn voice_model_for(mem_gb: u64) -> &'static str {
    if mem_gb >= 14 { "large-v3-turbo-q5_0" } else if mem_gb >= 7 { "small-q5_1" } else { "base-q5_1" }
}

/// 同梱は qwen2.5:3b。1.5b はネットで取る必要があるので、弱い機種では推奨しつつフォールバックする。
pub fn choose(hw: &Hardware, installed: &[String]) -> Choice {
    let mut c = Choice {
        model: "qwen2.5:3b".into(),
        quant_note: "Ollama 既定(Q4_K_M 相当)".into(),
        num_ctx: 2048,
        num_thread: hw.physical_cores.max(1),
        gpu_offload: false,
        num_gpu: 0,
        reason: String::new(),
        alt_model: "qwen2.5:1.5b".into(),
        need_pull: false,
        voice_model: voice_model_for(hw.mem_gb).into(),
        upgrade_llm: if hw.mem_gb >= 14 && hw.avx2 { "qwen2.5:7b".into() } else { String::new() },
    };
    let weak = hw.mem_gb < 6 || !hw.avx2;
    if weak {
        c.model = "qwen2.5:1.5b".into();
        c.num_ctx = 1024;
        c.need_pull = !installed.iter().any(|m| m.starts_with("qwen2.5:1.5b") || m == "qwen2.5:1.5b");
        if c.need_pull && installed.iter().any(|m| m.contains("qwen2.5:3b")) {
            // 未取得なら同梱の 3b を小さめの文脈で使う
            c.model = "qwen2.5:3b".into();
            c.reason = format!(
                "メモリ約{}GB・AVX2={} のため 1.5b が向きますが、未取得なので同梱の 3b を文脈{}で使います。ネット接続後に「1.5bを入れて」と頼めます。",
                hw.mem_gb, hw.avx2, c.num_ctx
            );
        } else {
            c.reason = format!("メモリ約{}GB・AVX2={} のため qwen2.5:1.5b、文脈{} を選びました。", hw.mem_gb, hw.avx2, c.num_ctx);
        }
    } else if hw.mem_gb >= 12 {
        c.num_ctx = 4096;
        c.reason = format!("メモリ約{}GB あるので同梱の qwen2.5:3b、文脈{} を使います。", hw.mem_gb, c.num_ctx);
    } else {
        c.reason = format!("メモリ約{}GB・AVX2 あり。同梱の qwen2.5:3b、文脈{} を使います。", hw.mem_gb, c.num_ctx);
    }
    // GPU: NVIDIA 公式または十分な VRAM の Vulkan
    let usable = hw.gpus.iter().find(|g| {
        let vram_ok = g.vram_mib.unwrap_or(0) >= 2048 || (g.vram_mib.is_none() && g.vendor == "nvidia" && g.driver != "nouveau");
        (g.vendor == "nvidia" && g.driver != "nouveau" && vram_ok) || (hw.vulkan && vram_ok && g.vendor != "intel")
    });
    if let Some(g) = usable {
        c.gpu_offload = true;
        c.num_gpu = -1; // Ollama: 可能な層を任せる
        c.reason.push_str(&format!(" GPU ({}/{}/VRAM {:?}MiB) へオフロードします。", g.vendor, g.driver, g.vram_mib));
    } else if hw.gpus.iter().any(|g| g.vendor == "nvidia" && g.driver == "nouveau") {
        c.reason.push_str(" NVIDIA は nouveau のため GPU オフロードはしません(公式ドライバは確認のうえ入れられます)。");
    }
    c
}

pub fn apply_overrides(mut profile: Profile) -> Profile {
    profile.overrides.clear();
    if let Ok(m) = std::env::var("AI_ASSISTANT_MODEL") {
        if !m.trim().is_empty() {
            profile.choice.model = m;
            profile.choice.need_pull = false;
            profile.overrides.push("AI_ASSISTANT_MODEL".into());
        }
    }
    if let Ok(s) = std::env::var("AI_ASSISTANT_NUM_CTX") {
        if let Ok(n) = s.parse::<i64>() {
            profile.choice.num_ctx = n;
            profile.overrides.push("AI_ASSISTANT_NUM_CTX".into());
        }
    }
    if let Ok(s) = std::env::var("AI_ASSISTANT_NUM_THREAD") {
        if let Ok(n) = s.parse::<usize>() {
            profile.choice.num_thread = n.max(1);
            profile.overrides.push("AI_ASSISTANT_NUM_THREAD".into());
        }
    }
    if let Ok(s) = std::env::var("AI_ASSISTANT_NUM_GPU") {
        if let Ok(n) = s.parse::<i64>() {
            profile.choice.num_gpu = n;
            profile.choice.gpu_offload = n != 0;
            profile.overrides.push("AI_ASSISTANT_NUM_GPU".into());
        }
    }
    if let Ok(s) = fs::read_to_string(user_override_path()) {
        if let Ok(v) = serde_json::from_str::<serde_json::Value>(&s) {
            if let Some(m) = v.get("model").and_then(|x| x.as_str()) {
                if !profile.overrides.iter().any(|x| x == "AI_ASSISTANT_MODEL") {
                    profile.choice.model = m.to_string();
                    profile.overrides.push("llm.json:model".into());
                }
            }
            if let Some(n) = v.get("num_ctx").and_then(|x| x.as_i64()) {
                if !profile.overrides.iter().any(|x| x == "AI_ASSISTANT_NUM_CTX") {
                    profile.choice.num_ctx = n;
                    profile.overrides.push("llm.json:num_ctx".into());
                }
            }
        }
    }
    profile
}

pub fn build_profile(installed: &[String]) -> Profile {
    let hardware = probe_hardware();
    let choice = choose(&hardware, installed);
    let p = Profile {
        generated_at: chrono::Local::now().to_rfc3339(),
        hardware,
        choice,
        overrides: vec![],
    };
    apply_overrides(p)
}

pub fn write_profile(path: &Path, p: &Profile) -> Result<(), String> {
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent).map_err(|e| e.to_string())?;
    }
    fs::write(path, serde_json::to_string_pretty(p).map_err(|e| e.to_string())?).map_err(|e| e.to_string())
}

pub fn load_profile(path: Option<&Path>) -> Option<Profile> {
    let p = path.map(Path::to_path_buf).unwrap_or_else(default_path);
    let s = fs::read_to_string(p).ok()?;
    serde_json::from_str(&s).ok()
}

pub fn effective_choice() -> Choice {
    if let Some(p) = load_profile(None) {
        return apply_overrides(p).choice;
    }
    build_profile(&["qwen2.5:3b".into()]).choice
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn weak_machine_prefers_15b_or_fallback() {
        let hw = Hardware { mem_kib: 4 * 1024 * 1024, mem_gb: 4, physical_cores: 2, logical_cpus: 2, avx2: false, gpus: vec![], vulkan: false };
        let c = choose(&hw, &["qwen2.5:3b".into()]);
        assert_eq!(c.model, "qwen2.5:3b");
        assert_eq!(c.num_ctx, 1024);
        assert!(c.need_pull);
        let c2 = choose(&hw, &["qwen2.5:1.5b".into()]);
        assert_eq!(c2.model, "qwen2.5:1.5b");
        assert!(!c2.need_pull);
    }
    #[test]
    fn eight_gb_uses_3b() {
        let hw = Hardware { mem_kib: 8 * 1024 * 1024, mem_gb: 8, physical_cores: 4, logical_cpus: 8, avx2: true, gpus: vec![], vulkan: false };
        let c = choose(&hw, &["qwen2.5:3b".into()]);
        assert_eq!(c.model, "qwen2.5:3b");
        assert_eq!(c.num_ctx, 2048);
        assert!(!c.gpu_offload);
    }
    #[test]
    fn plenty_ram_larger_ctx() {
        let hw = Hardware { mem_kib: 16 * 1024 * 1024, mem_gb: 16, physical_cores: 8, logical_cpus: 16, avx2: true, gpus: vec![], vulkan: false };
        let c = choose(&hw, &[]);
        assert_eq!(c.num_ctx, 4096);
    }
    #[test]
    fn env_override_wins() {
        std::env::set_var("AI_ASSISTANT_MODEL", "qwen2.5:1.5b");
        std::env::set_var("AI_ASSISTANT_NUM_CTX", "1536");
        let hw = Hardware { mem_kib: 8 * 1024 * 1024, mem_gb: 8, physical_cores: 4, logical_cpus: 8, avx2: true, gpus: vec![], vulkan: false };
        let p = apply_overrides(Profile { hardware: hw.clone(), choice: choose(&hw, &["qwen2.5:3b".into()]), generated_at: "t".into(), overrides: vec![] });
        assert_eq!(p.choice.model, "qwen2.5:1.5b");
        assert_eq!(p.choice.num_ctx, 1536);
        std::env::remove_var("AI_ASSISTANT_MODEL");
        std::env::remove_var("AI_ASSISTANT_NUM_CTX");
    }
    #[test]
    fn nouveau_no_offload() {
        let hw = Hardware {
            mem_kib: 8 * 1024 * 1024, mem_gb: 8, physical_cores: 6, logical_cpus: 12, avx2: true, vulkan: false,
            gpus: vec![Gpu { vendor: "nvidia".into(), name: "TU116".into(), vram_mib: Some(6144), driver: "nouveau".into() }],
        };
        let c = choose(&hw, &["qwen2.5:3b".into()]);
        assert!(!c.gpu_offload);
    }
}
