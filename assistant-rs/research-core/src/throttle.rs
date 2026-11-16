//! 8GB 機向け: ユーザー操作中やメモリ不足では調べ物を止める・遅らせる。

pub const LOW_RAM_KIB: u64 = 512 * 1024; // MemAvailable が 512MiB 未満
pub const USER_ACTIVE_MS: u64 = 15_000;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Pace {
    Run,
    Slow,
    PauseRam,
}

pub fn parse_mem_available_kib(meminfo: &str) -> Option<u64> {
    for line in meminfo.lines() {
        if let Some(rest) = line.strip_prefix("MemAvailable:") {
            let n = rest.split_whitespace().next()?;
            return n.parse().ok();
        }
    }
    None
}

pub fn mem_available_kib() -> Option<u64> {
    std::fs::read_to_string("/proc/meminfo")
        .ok()
        .as_deref()
        .and_then(parse_mem_available_kib)
}

fn parse_idle_output(cmd: &str, args: &[&str]) -> Option<u64> {
    let out = std::process::Command::new(cmd)
        .args(args)
        .output()
        .ok()?;
    if !out.status.success() {
        return None;
    }
    let s = String::from_utf8_lossy(&out.stdout);
    let t = s.trim();
    if t.is_empty() {
        return None;
    }
    // xprintidle: milliseconds. xssstate -i: "12345 ms" or a number.
    let num = t
        .split_whitespace()
        .next()?
        .trim_end_matches("ms")
        .trim();
    num.parse().ok()
}

pub fn user_idle_ms() -> Option<u64> {
    if let Ok(v) = std::env::var("AI_RESEARCH_IDLE_MS") {
        return v.parse().ok();
    }
    parse_idle_output("xprintidle", &[])
        .or_else(|| parse_idle_output("xssstate", &["-i"]))
}

pub fn decide(mem_kib: Option<u64>, idle_ms: Option<u64>) -> Pace {
    if let Some(m) = mem_kib {
        if m < LOW_RAM_KIB {
            return Pace::PauseRam;
        }
    }
    if let Some(idle) = idle_ms {
        if idle < USER_ACTIVE_MS {
            return Pace::Slow;
        }
    }
    Pace::Run
}

pub fn current_pace() -> Pace {
    decide(mem_available_kib(), user_idle_ms())
}

/// ユーザー操作中は間隔を空け、RAM 不足なら回復まで待つ。キャンセル検査を挟む。
pub fn wait_for_pace(cancel: impl Fn() -> bool) -> Result<(), ()> {
    loop {
        if cancel() {
            return Err(());
        }
        match current_pace() {
            Pace::Run => return Ok(()),
            Pace::Slow => {
                std::thread::sleep(std::time::Duration::from_secs(3));
                if cancel() {
                    return Err(());
                }
                return Ok(());
            }
            Pace::PauseRam => {
                std::thread::sleep(std::time::Duration::from_secs(5));
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn meminfo_and_pace() {
        let sample = "MemTotal:    8000000 kB\nMemAvailable:  100000 kB\n";
        assert_eq!(parse_mem_available_kib(sample), Some(100000));
        assert_eq!(decide(Some(100000), Some(60_000)), Pace::PauseRam);
        assert_eq!(decide(Some(2_000_000), Some(1_000)), Pace::Slow);
        assert_eq!(decide(Some(2_000_000), Some(30_000)), Pace::Run);
        assert_eq!(decide(None, None), Pace::Run);
    }
}
