//! 「〜について調べておいて」などの背景調査の言い回し。

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Cmd {
    Enqueue { topic: String },
    List,
    Cancel { id: Option<String> },
    Status { id: Option<String> },
}

fn trim_punct(s: &str) -> &str {
    s.trim().trim_matches(|c: char| matches!(c, '。' | '、' | '.' | '!' | '！' | '?' | '？' | '　'))
}

fn take_suffix<'a>(t: &'a str, suffixes: &[&str]) -> Option<&'a str> {
    let t = trim_punct(t);
    for sfx in suffixes {
        if let Some(head) = t.strip_suffix(sfx) {
            let topic = trim_punct(head).trim();
            if !topic.is_empty() {
                return Some(topic);
            }
        }
    }
    None
}

fn after_keyword<'a>(t: &'a str, keys: &[&str]) -> Option<Option<&'a str>> {
    let t = trim_punct(t);
    for k in keys {
        if let Some(rest) = t.strip_prefix(k) {
            let rest = rest
                .trim()
                .trim_start_matches(['を', 'の', 'は', '：', ':', ' ', '　']);
            let rest = trim_punct(rest);
            return Some(if rest.is_empty() { None } else { Some(rest) });
        }
        if t == *k {
            return Some(None);
        }
    }
    None
}

fn is_list(t: &str) -> bool {
    let t = trim_punct(t);
    matches!(
        t,
        "調べ物の状況"
            | "調べ物の状態"
            | "調べ物の一覧"
            | "調べ物一覧"
            | "調べ物を見せて"
            | "調べ物はできた"
            | "調べ物はどう"
            | "調査ジョブ"
            | "調べ物ジョブ"
            | "調査の状況"
            | "調査の一覧"
            | "調査一覧"
    )
}

const ENQUEUE_SUFFIXES: &[&str] = &[
    "について調べておいてください",
    "について調べておいてね",
    "について調べておいて",
    "について調べといてください",
    "について調べといて",
    "について後で調べておいて",
    "について後で調べて",
    "についてあとで調べておいて",
    "についてあとで調べて",
    "についてリサーチしておいて",
    "についてリサーチして",
    "を調べておいてください",
    "を調べておいてね",
    "を調べておいて",
    "を調べといてください",
    "を調べといて",
    "を後で調べておいて",
    "を後で調べて",
    "をあとで調べておいて",
    "をあとで調べて",
    "をバックグラウンドで調べておいて",
    "をバックグラウンドで調べて",
    "をリサーチしておいて",
    "をリサーチして",
];

pub fn parse(text: &str) -> Option<Cmd> {
    let t = trim_punct(text);
    if t.is_empty() {
        return None;
    }
    if is_list(t) {
        return Some(Cmd::List);
    }
    if let Some(id) = after_keyword(
        t,
        &[
            "調べ物をキャンセルして",
            "調べ物をキャンセル",
            "調査をキャンセルして",
            "調査をキャンセル",
            "調べ物をやめて",
            "調査をやめて",
            "調べ物ジョブをキャンセル",
        ],
    ) {
        return Some(Cmd::Cancel {
            id: id.map(|s| s.to_string()),
        });
    }
    if let Some(id) = after_keyword(t, &["調べ物の状況", "調査の状況", "調べ物ステータス"]) {
        // 「調べ物の状況」 alone is list; with an id it is status.
        if let Some(id) = id {
            return Some(Cmd::Status { id: Some(id.to_string()) });
        }
        return Some(Cmd::List);
    }
    if let Some(topic) = take_suffix(t, ENQUEUE_SUFFIXES) {
        return Some(Cmd::Enqueue {
            topic: topic.to_string(),
        });
    }
    None
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn enqueue_phrases() {
        assert_eq!(
            parse("Rustの所有権について調べておいて"),
            Some(Cmd::Enqueue {
                topic: "Rustの所有権".into()
            })
        );
        assert_eq!(
            parse("Debian 13を調べといて。"),
            Some(Cmd::Enqueue {
                topic: "Debian 13".into()
            })
        );
        assert_eq!(
            parse("量子コンピュータをリサーチして"),
            Some(Cmd::Enqueue {
                topic: "量子コンピュータ".into()
            })
        );
    }

    #[test]
    fn list_and_cancel() {
        assert_eq!(parse("調べ物の状況"), Some(Cmd::List));
        assert_eq!(
            parse("調べ物をキャンセルして a1"),
            Some(Cmd::Cancel { id: Some("a1".into()) })
        );
        assert_eq!(parse("調査をキャンセル"), Some(Cmd::Cancel { id: None }));
    }

    #[test]
    fn does_not_steal_plain_lookup_or_file_search() {
        assert_eq!(parse("履歴書を探して"), None);
        assert_eq!(parse("音量を30%にして"), None);
        assert_eq!(parse("Linuxの歴史を調べて"), None);
    }
}
