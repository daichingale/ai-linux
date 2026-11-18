use ai_linux_tools::hwprobe;
use std::env;
use std::path::PathBuf;
use std::process::ExitCode;

fn main() -> ExitCode {
    let args: Vec<String> = env::args().skip(1).collect();
    let mut out = hwprobe::default_path();
    let mut i = 0;
    while i < args.len() {
        if args[i] == "--write" {
            if i + 1 < args.len() { out = PathBuf::from(&args[i+1]); i += 2; continue; }
        } else if args[i] == "--print" || args[i] == "-p" {
            // fallthrough
        }
        i += 1;
    }
    let installed = list_ollama_models();
    let p = hwprobe::build_profile(&installed);
    if let Err(e) = hwprobe::write_profile(&out, &p) {
        // /var/lib に書けないときはホームへ
        let fb = std::env::var_os("HOME").map(PathBuf::from).unwrap_or_else(|| PathBuf::from("/tmp"))
            .join(".config/ai-linux/hwprofile.json");
        if let Err(e2) = hwprobe::write_profile(&fb, &p) {
            eprintln!("書き込めません: {e} / {e2}");
            println!("{}", serde_json::to_string_pretty(&p).unwrap_or_default());
            return ExitCode::from(1);
        }
        println!("{}", serde_json::to_string_pretty(&p).unwrap_or_default());
        eprintln!("書き込み先: {}", fb.display());
        return ExitCode::SUCCESS;
    }
    println!("{}", serde_json::to_string_pretty(&p).unwrap_or_default());
    ExitCode::SUCCESS
}

fn list_ollama_models() -> Vec<String> {
    let host = std::env::var("OLLAMA_HOST").unwrap_or_else(|_| "127.0.0.1:11434".into());
    let url = if host.starts_with("http") { format!("{host}/api/tags") } else { format!("http://{host}/api/tags") };
    // 依存を増やさないので curl
    if let Ok(o) = std::process::Command::new("curl").args(["-fsS", "-m", "2", &url]).output() {
        if o.status.success() {
            if let Ok(v) = serde_json::from_slice::<serde_json::Value>(&o.stdout) {
                if let Some(arr) = v.get("models").and_then(|m| m.as_array()) {
                    return arr.iter().filter_map(|m| m.get("name").and_then(|n| n.as_str()).map(|s| s.to_string())).collect();
                }
            }
        }
    }
    vec!["qwen2.5:3b".into()]
}
