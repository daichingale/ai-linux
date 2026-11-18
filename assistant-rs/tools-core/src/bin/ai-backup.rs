use ai_linux_tools::backup;
use std::env;
use std::process::ExitCode;

fn main() -> ExitCode {
    let mut args: Vec<String> = env::args().skip(1).collect();
    if args.is_empty() || args[0] == "-h" || args[0] == "--help" {
        eprintln!("使い方: ai-backup status|set-target <path>|run|list|preview <いつ> [--delete-extra]|restore <いつ> [--delete-extra]");
        return ExitCode::from(2);
    }
    let cmd = args.remove(0);
    let delete_extra = args.iter().any(|a| a == "--delete-extra");
    let rest: Vec<String> = args.into_iter().filter(|a| a != "--delete-extra").collect();
    let r = match cmd.as_str() {
        "status" => {
            let c = backup::load_config();
            let snaps = backup::list_snaps(Some(&c));
            println!("保存先: {}", if c.target.is_empty() { "(未設定)".into() } else { c.target.clone() });
            println!("対象: {}", c.sources.join(", "));
            println!("スナップショット: {} 件", snaps.len());
            for s in snaps.iter().take(10) { println!("  ・{}", s.id); }
            Ok(())
        }
        "set-target" => {
            let p = rest.join(" ");
            backup::set_target(&p).map(|c| { println!("バックアップ先を {} にしました。", c.target); })
        }
        "run" => match backup::run_backup() {
            Ok(s) => { println!("保存しました: {}", s.id); Ok(()) }
            Err(e) if e.contains("まだ決まっていません") => { println!("{e}"); Ok(()) }
            Err(e) => Err(e)
        },
        "list" => { for s in backup::list_snaps(None) { println!("{}", s.id); } Ok(()) }
        "preview" => {
            let when = rest.join(" ");
            let snaps = backup::list_snaps(None);
            let Some(s) = backup::resolve_when(&when, &snaps) else { return fail("該当するバックアップがありません"); };
            backup::preview(&s.id, delete_extra).map(|pv| println!("{}", backup::format_preview(&pv, delete_extra)))
        }
        "restore" => {
            let when = rest.join(" ");
            let snaps = backup::list_snaps(None);
            let Some(s) = backup::resolve_when(&when, &snaps) else { return fail("該当するバックアップがありません"); };
            backup::restore(&s.id, delete_extra).map(|m| println!("{m}"))
        }
        "targets" => { for t in backup::list_candidate_targets() { println!("{t}"); } Ok(()) }
        _ => { eprintln!("不明なコマンド: {cmd}"); return ExitCode::from(2); }
    };
    match r {
        Ok(()) => ExitCode::SUCCESS,
        Err(e) => { eprintln!("{e}"); ExitCode::from(1) }
    }
}

fn fail(s: &str) -> ExitCode { eprintln!("{s}"); ExitCode::from(1) }
