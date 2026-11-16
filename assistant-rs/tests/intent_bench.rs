//! 規則による意図解析は、コンパイル済み正規表現で 1ms 未満であること。
use ai_assistant::media_intent;
use ai_assistant::regex_cache;
use ai_assistant::settings_intent;
use std::time::Instant;

const TEXTS: &[&str] = &[
    "音量を30%にして",
    "この動画をmp4にして",
    "Firefoxを開いて",
    "履歴書を探して",
    "画面全体のスクリーンショットを撮って",
    "ダークモードにして",
];

#[test]
fn test_intent_parse_under_1ms_after_warmup() {
    regex_cache::precompile_all();
    for t in TEXTS {
        let _ = settings_intent::parse_rules(t);
        let _ = media_intent::parse_rules(t);
    }
    let mut times_ms = Vec::new();
    for _ in 0..80 {
        for t in TEXTS {
            let a = Instant::now();
            let _ = settings_intent::parse_rules(t);
            let _ = media_intent::parse_rules(t);
            times_ms.push(a.elapsed().as_secs_f64() * 1000.0);
        }
    }
    times_ms.sort_by(|a, b| a.partial_cmp(b).unwrap());
    let n = times_ms.len();
    let median = times_ms[n / 2];
    let p99 = times_ms[n * 99 / 100];
    let max = times_ms[n - 1];
    eprintln!("intent parse after warmup: median={median:.3}ms p99={p99:.3}ms max={max:.3}ms (n={n})");
    assert!(
        p99 < 1.0,
        "規則解析が遅い: p99={p99:.3}ms max={max:.3}ms median={median:.3}ms (目標: p99 < 1ms)"
    );
}
