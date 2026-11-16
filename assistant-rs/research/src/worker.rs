//! 調べ物を1件ずつ処理する。PC 操作のツールは持たない。
use ai_research_core::prompt::{self, Source};
use ai_research_core::queue::{self, Job};
use ai_research_core::report;
use ai_research_core::throttle;
use std::fs;
use std::io::Write;

fn canceled(job: &Job) -> bool {
    queue::get(&job.id)
        .ok()
        .flatten()
        .map(|j| j.cancel_requested || j.status == "canceled")
        .unwrap_or(true)
}

fn apply_low_priority() {
    unsafe {
        libc::nice(15);
        // IOPRIO_WHO_PROCESS=1, IOPRIO_CLASS_IDLE=3 をビット13から
        libc::syscall(libc::SYS_ioprio_set, 1, 0, 3i64 << 13);
    }
}

fn fallback_summary(topic: &str, sources: &[Source<'_>]) -> String {
    let mut s = format!("# {topic}\n\n(ローカル LLM で要約できなかったため、出典と抜粋だけを残しています。)\n");
    for src in sources {
        s.push_str(&format!("\n## {}\n\n- {}\n\n{}\n", src.title, src.url, src.text));
    }
    s
}

pub fn run_job(job: &Job) -> Result<Job, String> {
    queue::update(&job.id, |j| {
        j.status = "running".into();
    })?;
    if canceled(job) {
        let j = queue::update(&job.id, |j| j.status = "canceled".into())?.unwrap();
        return Ok(j);
    }
    throttle::wait_for_pace(|| canceled(job)).map_err(|_| "canceled".to_string())?;

    let hits = crate::web::search_web(&job.topic)?;
    if canceled(job) {
        let j = queue::update(&job.id, |j| j.status = "canceled".into())?.unwrap();
        return Ok(j);
    }

    let mut pages: Vec<(String, String, String)> = Vec::new();
    for hit in hits.iter().take(4) {
        throttle::wait_for_pace(|| canceled(job)).map_err(|_| "canceled".to_string())?;
        if canceled(job) {
            break;
        }
        match crate::web::fetch_text(&hit.url, 1200) {
            Ok(text) => pages.push((hit.url.clone(), hit.title.clone(), text)),
            Err(_) => {
                if !hit.snippet.is_empty() {
                    pages.push((hit.url.clone(), hit.title.clone(), hit.snippet.clone()));
                }
            }
        }
        if pages.len() >= 3 {
            break;
        }
    }
    if pages.is_empty() {
        // 検索ヒットの題名だけでも残す
        for hit in hits.iter().take(3) {
            pages.push((
                hit.url.clone(),
                hit.title.clone(),
                hit.snippet.clone(),
            ));
        }
    }
    if pages.is_empty() {
        return Err("参照できるページがありませんでした".into());
    }

    let sources: Vec<Source<'_>> = pages
        .iter()
        .map(|(u, t, x)| Source {
            url: u,
            title: t,
            text: x,
        })
        .collect();
    let urls: Vec<String> = pages.iter().map(|(u, _, _)| u.clone()).collect();
    queue::update(&job.id, |j| {
        j.sources = urls.clone();
    })?;

    throttle::wait_for_pace(|| canceled(job)).map_err(|_| "canceled".to_string())?;
    let user = prompt::user_message(&job.topic, &sources);
    let body = match crate::ollama::chat(prompt::SYSTEM, &user) {
        Ok(t) => prompt::strip_tool_calls(&t),
        Err(e) => fallback_summary(&job.topic, &sources) + &format!("\n\n<!-- LLM: {e} -->\n"),
    };

    let path = report::report_path(&job.topic);
    if let Some(dir) = path.parent() {
        fs::create_dir_all(dir).map_err(|e| format!("保存先を作れません: {e}"))?;
    }
    let mut file = fs::File::create(&path).map_err(|e| format!("保存できません: {e}"))?;
    let header = format!(
        "<!-- AI Linux 調べ物。ウェブ本文は信頼せず、PC 操作は含みません。 -->\n\n"
    );
    file.write_all(header.as_bytes()).map_err(|e| e.to_string())?;
    file.write_all(body.trim().as_bytes()).map_err(|e| e.to_string())?;
    file.write_all(b"\n").ok();
    let path_s = path.display().to_string();

    let done = queue::update(&job.id, |j| {
        j.status = "done".into();
        j.report_path = Some(path_s.clone());
        j.sources = urls.clone();
    })?
    .ok_or_else(|| "ジョブが消えています".to_string())?;
    crate::notify::done(&job.topic, &path_s);
    Ok(done)
}

pub fn drain_queue() -> Result<usize, String> {
    apply_low_priority();
    let mut n = 0;
    loop {
        let Some(job) = queue::next_queued()? else {
            break;
        };
        match run_job(&job) {
            Ok(_) => n += 1,
            Err(e) => {
                if e == "canceled" {
                    queue::update(&job.id, |j| j.status = "canceled".into())?;
                } else {
                    queue::update(&job.id, |j| {
                        j.status = "failed".into();
                        j.error = Some(e.clone());
                    })?;
                    crate::notify::failed(&job.topic, &e);
                    n += 1;
                }
            }
        }
    }
    Ok(n)
}
