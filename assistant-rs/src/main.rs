//! AIアシスタントの入り口。常駐(--no-show)、ホットキー切替、CLI、入力支援。
use ai_assistant::agent::Agent;
use ai_assistant::media_intent;
use ai_assistant::request::Request;
use ai_assistant::settings_intent;
use std::io::{self, Write};
use std::time::Instant;

fn cli_confirm(req: &Request) -> bool {
    println!("\n⚠ 確認が必要な操作です");
    println!("  理由: {}", req.reasons.join(" / "));
    if !req.why.is_empty() { println!("  目的: {}", req.why); }
    for (name, before, after) in &req.changes {
        println!("  ・{name}: {before} → {after}");
    }
    if !req.diff.is_empty() { println!("{}", req.diff); }
    if !req.explanation.is_empty() { println!("{}", req.explanation); }
    println!("  コマンド: {}", req.command);
    print!("実行しますか? [y/N] ");
    let _ = io::stdout().flush();
    let mut s = String::new();
    let _ = io::stdin().read_line(&mut s);
    matches!(s.trim().to_lowercase().as_str(), "y" | "yes")
}


fn daemon_path() -> Option<std::path::PathBuf> {
    if let Ok(exe) = std::env::current_exe() {
        if let Some(dir) = exe.parent() {
            let p = dir.join("ai-assistant-daemon");
            if p.exists() { return Some(p); }
        }
    }
    let p = std::path::PathBuf::from("/usr/local/bin/ai-assistant-daemon");
    p.exists().then_some(p)
}

fn try_exec_daemon() {
    let Some(path) = daemon_path() else {
        eprintln!("ai-assistant-daemon が見つかりません。GUI プロセスで常駐します。");
        return;
    };
    #[cfg(unix)]
    {
        use std::os::unix::process::CommandExt;
        let err = std::process::Command::new(&path).exec();
        eprintln!("ai-assistant-daemon を起動できません: {err}");
        std::process::exit(1);
    }
}

fn bench_intent() {
    ai_assistant::regex_cache::precompile_all();
    let texts = [
        "音量を30%にして",
        "この動画をmp4にして",
        "Firefoxを開いて",
        "履歴書を探して",
        "画面全体のスクリーンショットを撮って",
        "ダークモードにして",
    ];
    for t in texts {
        let a = Instant::now();
        let _ = settings_intent::parse_rules(t);
        let _ = media_intent::parse_rules(t);
        let ms = a.elapsed().as_secs_f64() * 1000.0;
        println!("rules {t:?}: {ms:.3}ms");
    }
}

fn print_help() {
    eprintln!("ai-assistant: ローカルAIアシスタント\n  (指定なし)     ウィンドウを開く(常駐していれば開閉)\n  --no-show      起動時に窓を出さず常駐する\n  --cli PROMPT   端末で1回質問する\n  --panel        履歴パネルを開く\n  --ime          入力支援を開く\n  --setup        おまかせセットアップを始める\n  --bench-intent 規則による意図解析の時間を測る\n  --askpass      sudo -A 用のパスワード入力\n  --ask TEXT     音声入力などから文を渡して頼む(確認の流れは同じ)\n  --exec-tool NAME JSON  (検証用)AI のツール呼び出しと同じ判定・確認で 1 回実行");
}

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    if std::env::var_os("SUDO_ASKPASS").is_none() {
        std::env::set_var("SUDO_ASKPASS", "/usr/lib/ai-linux/askpass");
    }
    let mut show = true;
    let mut ime = false;
    let mut panel = false;
    let mut setup = false;
    let mut ask: Option<String> = None;
    let mut cli: Option<String> = None;
    let mut askpass: Option<String> = None;
    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--no-show" => { show = false; try_exec_daemon(); }
            "--panel" => panel = true,
            "--ime" => ime = true,
            "--setup" => setup = true,
            "--ask" => {
                i += 1;
                if i < args.len() { ask = Some(args[i].clone()); }
            }
            "--bench-intent" => { bench_intent(); return; }
            "--askpass" => {
                i += 1;
                askpass = Some(if i < args.len() { args[i].clone() } else { String::new() });
            }
            "--help" | "-h" => { print_help(); return; }
            // v1.1(検証用): AI がツールを呼んだときと同じ判定・確認の流れで 1 回だけ実行する。確認は端末の y/N(標準入力が無ければ「いいえ」)
            "--exec-tool" => {
                let name = args.get(i + 1).cloned().unwrap_or_default();
                let json = args.get(i + 2).cloned().unwrap_or_else(|| "{}".into());
                let v: serde_json::Value = serde_json::from_str(&json).unwrap_or(serde_json::json!({}));
                let level = if name == "run_command" { ai_assistant::classify(v["command"].as_str().unwrap_or("")).level } else { String::from("-") };
                println!("LEVEL {level}");
                println!("{}", ai_assistant::tools::execute(&name, &v, cli_confirm));
                return;
            }
            "--cli" => {
                i += 1;
                if i < args.len() { cli = Some(args[i].clone()); }
                else { eprintln!("--cli には質問文が必要です"); std::process::exit(2); }
            }
            other if other.starts_with("--cli=") => cli = Some(other[6..].into()),
            other => { eprintln!("不明な引数: {other}"); print_help(); std::process::exit(2); }
        }
        i += 1;
    }
    if let Some(prompt) = askpass {
        std::process::exit(ai_assistant::confirm_ui::askpass(&prompt));
    }
    if let Some(prompt) = cli {
        let on_token = |t: &str| { print!("{t}"); let _ = io::stdout().flush(); };
        let on_tool = |n: &str, args: &serde_json::Value, r: &str| { println!("\n[tool] {n} {args}\n{r}\n"); };
        let mut ag = Agent::new(cli_confirm, Some(on_token), Some(on_tool), None);
        match ag.ask(&prompt) {
            Ok(_) => println!(),
            Err(e) => { eprintln!("{e}"); std::process::exit(1); }
        }
        return;
    }
    if let Some(t) = ask {
        ai_assistant::gui::set_initial_ask(t);
        show = false;
    }
    let code = ai_assistant::gui::run(show && !ime && !panel, ime, panel, setup);
    std::process::exit(code);
}
