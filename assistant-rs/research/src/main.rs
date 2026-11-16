//! 調べ物ワーカーと、キュー操作の CLI。
use ai_research_core::intent::{self, Cmd};
use ai_research_core::queue;

fn print_help() {
    eprintln!(
        "ai-researchd: 読み取り専用の背景調べ物\n\
         --worker           キューを1件ずつ処理して終了\n\
         enqueue TOPIC      題目をキューに入れる\n\
         list               状況を表示\n\
         cancel [ID]        キャンセル\n\
         status [ID]        1件の状況\n\
         dispatch TEXT      口語の指示を解釈して実行"
    );
}

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    if args.is_empty() || args.iter().any(|a| a == "--help" || a == "-h") {
        print_help();
        std::process::exit(if args.is_empty() { 2 } else { 0 });
    }
    if args[0] == "--worker" || args[0] == "worker" {
        match ai_researchd::worker::drain_queue() {
            Ok(n) => {
                if n > 0 {
                    eprintln!("調べ物を {n} 件処理しました");
                }
            }
            Err(e) => {
                eprintln!("{e}");
                std::process::exit(1);
            }
        }
        return;
    }
    let text = if args[0] == "dispatch" {
        args[1..].join(" ")
    } else {
        String::new()
    };
    let cmd = if args[0] == "dispatch" {
        intent::parse(&text)
    } else {
        match args[0].as_str() {
            "enqueue" => {
                let topic = args[1..].join(" ");
                Some(Cmd::Enqueue { topic })
            }
            "list" => Some(Cmd::List),
            "cancel" => Some(Cmd::Cancel {
                id: args.get(1).cloned(),
            }),
            "status" => Some(Cmd::Status {
                id: args.get(1).cloned(),
            }),
            other => {
                eprintln!("不明な引数: {other}");
                print_help();
                std::process::exit(2);
            }
        }
    };
    let Some(cmd) = cmd else {
        eprintln!("調べ物の指示として理解できませんでした");
        std::process::exit(2);
    };
    match handle_cmd(cmd, true) {
        Ok(msg) => println!("{msg}"),
        Err(e) => {
            eprintln!("{e}");
            std::process::exit(1);
        }
    }
}

pub fn handle_cmd(cmd: Cmd, autostart: bool) -> Result<String, String> {
    match cmd {
        Cmd::Enqueue { topic } => {
            let job = queue::enqueue(&topic)?;
            if autostart && std::env::var("AI_RESEARCH_AUTOSTART").as_deref() != Ok("0") {
                start_hint();
            }
            Ok(format!(
                "「{}」について、バックグラウンドで調べておきます(ID: {})。終わり次第、~/調べ物 にメモを保存して通知します。途中の状況は「調べ物の状況」と聞いてください。",
                job.topic, job.id
            ))
        }
        Cmd::List => Ok(queue::format_list(&queue::list()?)),
        Cmd::Cancel { id } => match queue::cancel(id.as_deref())? {
            Some(j) => Ok(format!("調べ物「{}」({}) をキャンセルしました。", j.topic, j.id)),
            None => Ok("キャンセルできる調べ物がありません。".into()),
        },
        Cmd::Status { id } => {
            if let Some(id) = id {
                match queue::get(&id)? {
                    Some(j) => Ok(queue::format_list(std::slice::from_ref(&j))),
                    None => Ok(format!("調べ物 {id} は見つかりません。")),
                }
            } else {
                Ok(queue::format_list(&queue::list()?))
            }
        }
    }
}

fn start_hint() {
    let _ = std::process::Command::new("systemctl")
        .args(["--user", "start", "ai-linux-researchd.service"])
        .status();
    // systemd が使えないときは、低優先度で自分自身をワーカーとして起こす
    if std::process::Command::new("systemctl")
        .args(["--user", "is-active", "--quiet", "ai-linux-researchd.service"])
        .status()
        .map(|s| s.success())
        .unwrap_or(false)
    {
        return;
    }
    if let Ok(exe) = std::env::current_exe() {
        let mut cmd = std::process::Command::new(exe);
        cmd.arg("--worker")
            .stdin(std::process::Stdio::null())
            .stdout(std::process::Stdio::null())
            .stderr(std::process::Stdio::null());
        let _ = cmd.spawn();
    }
}
