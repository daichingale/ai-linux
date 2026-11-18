//! ツール呼び出しループ。GUIから独立しているのでCLI/テストでも使える。
use crate::assistant_cmds;
use crate::audit;
use crate::ollama_client::{self, OllamaError};
use crate::request::Request;
use crate::tools;
use serde_json::{json, Value};

pub const SYSTEM_PROMPT: &str = "あなたはこのLinux PCに組み込まれたローカルAIアシスタントです。常に日本語で、短く分かりやすく答えてください。\n\
PCの操作が必要なときは、用意されたツールを使います。ファイル探しは find_files、ファイルを開くのは open_file、PCの状態は system_info、設定の確認は get_setting、変更は set_setting(音量・明るさ・ダークモード・Wi-Fi・解像度・拡大率・文字サイズ・ナイトライト・Bluetooth・電源など)、アプリ起動は open_app、アプリの追加は search_apps で調べてから install_app、それ以外は run_command を使います。\n\
削除・上書き・sudo・パッケージのインストール・設定変更・通信を伴う操作は、実行前にユーザーへ確認ダイアログが表示されます。ユーザーが拒否したら、無理に別の方法で同じことをせず、「実行しなかった」と正直に伝えてください(実行したと言ってはいけません)。\n\
よくある追加ソフト(LibreOffice、NVIDIA公式ドライバ、Steam、Timeshift)は最初から入っていません。頼まれたら確認のうえ apt または Flatpak(install_app)で入れられます。Windows のアプリの代わりは規則で案内します。「Wordの代わりは？」「昨日の状態に戻して」(文書バックアップ、確認と差分の予告あり)、「京都について書いたファイルを探して」(本文検索、読み取り専用)も使えます。自己改変は拒否します。\n\
推測でコマンドを作らず、不明なときはユーザーに質問してください。ツールの結果は要約して伝えてください。";

pub const MAX_STEPS: usize = 6;

pub struct Agent<C, T, U>
where
    C: FnMut(&Request) -> bool,
    T: FnMut(&str),
    U: FnMut(&str, &Value, &str),
{
    pub confirm: C,
    pub on_token: Option<T>,
    pub on_tool: Option<U>,
    pub model: Option<String>,
    pub messages: Vec<Value>,
}

impl<C, T, U> Agent<C, T, U>
where
    C: FnMut(&Request) -> bool,
    T: FnMut(&str),
    U: FnMut(&str, &Value, &str),
{
    pub fn new(confirm: C, on_token: Option<T>, on_tool: Option<U>, model: Option<String>) -> Self {
        Self {
            confirm,
            on_token,
            on_tool,
            model,
            messages: vec![json!({"role":"system","content": SYSTEM_PROMPT})],
        }
    }

    pub fn reset(&mut self) { self.messages.truncate(1); }

    pub fn ask(&mut self, text: &str) -> Result<String, OllamaError> {
        self.messages.push(json!({"role":"user","content": text}));
        audit::log_map("user_message", vec![("text", json!(text))]);
        let direct = assistant_cmds::handle(text, &mut self.confirm, true);
        if let Some(direct) = direct {
            if let Some(cb) = self.on_token.as_mut() { cb(&direct); }
            self.messages.push(json!({"role":"assistant","content": direct}));
            return Ok(direct);
        }
        let mut final_text = String::new();
        let mut reached_cap = true;
        for _ in 0..MAX_STEPS {
            let model = self.model.clone();
            let mut token_cb;
            let on_token: Option<&mut dyn FnMut(&str)> = if let Some(cb) = self.on_token.as_mut() {
                token_cb = cb;
                Some(&mut token_cb)
            } else { None };
            let (content, calls) = ollama_client::chat_stream(&self.messages, Some(&tools::TOOLS_SPEC), model.as_deref(), on_token, None, None)?;
            let mut msg = json!({"role":"assistant","content": content});
            if !calls.is_empty() { msg["tool_calls"] = json!(calls); }
            self.messages.push(msg);
            final_text = content;
            if calls.is_empty() { reached_cap = false; break; }
            for c in calls {
                let fnv = c.get("function").cloned().unwrap_or(json!({}));
                let name = fnv.get("name").and_then(|n| n.as_str()).unwrap_or("").to_string();
                let mut args = fnv.get("arguments").cloned().unwrap_or(json!({}));
                if let Value::String(s) = &args {
                    args = serde_json::from_str(s).unwrap_or(json!({}));
                }
                if !args.is_object() { args = json!({}); }
                let result = tools::execute(&name, &args, &mut self.confirm);
                if let Some(cb) = self.on_tool.as_mut() { cb(&name, &args, &result); }
                self.messages.push(json!({"role":"tool","tool_name": name, "content": result}));
            }
        }
        if reached_cap { final_text.push_str("\n(ツールの呼び出し回数の上限に達しました)"); }
        if self.messages.len() > 40 {
            let mut keep = vec![self.messages[0].clone()];
            keep.extend(self.messages.iter().rev().take(30).cloned().collect::<Vec<_>>().into_iter().rev());
            self.messages = keep;
        }
        Ok(final_text)
    }
}
