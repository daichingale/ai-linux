use ai_linux_tools::filesearch;
use std::env;
use std::process::ExitCode;

fn main() -> ExitCode {
    let mut args: Vec<String> = env::args().skip(1).collect();
    if args.is_empty() || args[0] == "-h" || args[0] == "--help" {
        eprintln!("使い方: ai-filesearch index | query <言葉>");
        return ExitCode::from(2);
    }
    let cmd = args.remove(0);
    match cmd.as_str() {
        "index" => match filesearch::index(None) {
            Ok(st) => {
                println!("{}", serde_json::to_string_pretty(&st).unwrap_or_default());
                ExitCode::SUCCESS
            }
            Err(e) => { eprintln!("{e}"); ExitCode::from(1) }
        },
        "query" => {
            let q = args.join(" ");
            match filesearch::query(&q, None, 20) {
                Ok(hits) => {
                    if env::var("AI_LINUX_FILESEARCH_JSON").ok().as_deref() == Some("1") {
                        println!("{}", serde_json::to_string_pretty(&hits).unwrap_or_default());
                    } else {
                        println!("{}", filesearch::format_hits(&hits));
                    }
                    ExitCode::SUCCESS
                }
                Err(e) => { eprintln!("{e}"); ExitCode::from(1) }
            }
        }
        _ => { eprintln!("不明なコマンド: {cmd}"); ExitCode::from(2) }
    }
}
