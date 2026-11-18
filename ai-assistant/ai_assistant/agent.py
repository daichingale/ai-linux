"""ツール呼び出しループ。GUIから独立しているのでCLI/テストでも使える。"""
from __future__ import annotations

import json

from . import assistant_cmds, audit, ollama_client, tools

SYSTEM_PROMPT = """あなたはこのLinux PCに組み込まれたローカルAIアシスタントです。常に日本語で、短く分かりやすく答えてください。
PCの操作が必要なときは、用意されたツールを使います。ファイル探しは find_files、ファイルを開くのは open_file、PCの状態は system_info、設定の確認は get_setting、変更は set_setting(音量・明るさ・ダークモード・Wi-Fi・解像度・拡大率・文字サイズ・ナイトライト・Bluetooth・電源など)、アプリ起動は open_app、アプリの追加は search_apps で調べてから install_app、それ以外は run_command を使います。
削除・上書き・sudo・パッケージのインストール・設定変更・通信を伴う操作は、実行前にユーザーへ確認ダイアログが表示されます。ユーザーが拒否したら、無理に別の方法で同じことをせず、「実行しなかった」と正直に伝えてください(実行したと言ってはいけません)。
よくある追加ソフト(LibreOffice、NVIDIA公式ドライバ、Steam、Timeshift)は最初から入っていません。頼まれたら確認のうえ apt または Flatpak(install_app)で入れられます。Windows のアプリの代わりは規則で案内します。「Wordの代わりは？」「昨日の状態に戻して」(文書バックアップ、確認と差分の予告あり)、「京都について書いたファイルを探して」(本文検索、読み取り専用)も使えます。自己改変は拒否します。
推測でコマンドを作らず、不明なときはユーザーに質問してください。ツールの結果は要約して伝えてください。"""

MAX_STEPS = 6


class Agent:
    def __init__(self, confirm, on_token=None, on_tool=None, model=None, ui=None):
        self.confirm = confirm
        self.ui = ui  # (name, *args): GUIのパネルを開く
        self.on_token = on_token
        self.on_tool = on_tool  # (name, args, result) を通知
        self.model = model
        self.messages = [{"role": "system", "content": SYSTEM_PROMPT}]

    def reset(self):
        self.messages = self.messages[:1]

    def ask(self, text: str) -> str:
        self.messages.append({"role": "user", "content": text})
        audit.log("user_message", text=text)
        # 設定変更・診断・提案・更新・元に戻す などは、規則/小さなJSON解析で直接処理(速い)。確認ダイアログは必ず出る
        try:
            direct = assistant_cmds.handle(text, self.confirm, self.ui)
        except ollama_client.OllamaError:
            direct = None
        if direct is not None:
            if self.on_token:
                self.on_token(direct)
            self.messages.append({"role": "assistant", "content": direct})
            return direct
        final = ""
        for _ in range(MAX_STEPS):
            content, calls = ollama_client.chat_stream(self.messages, tools=tools.TOOLS_SPEC, model=self.model,
                                                       on_token=self.on_token)
            msg = {"role": "assistant", "content": content}
            if calls:
                msg["tool_calls"] = calls
            self.messages.append(msg)
            final = content
            if not calls:
                break
            for c in calls:
                fn = c.get("function", {})
                name, args = fn.get("name", ""), fn.get("arguments") or {}
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except ValueError:
                        args = {}
                result = tools.execute(name, args, self.confirm)
                if self.on_tool:
                    self.on_tool(name, args, result)
                self.messages.append({"role": "tool", "tool_name": name, "content": result})
        else:
            final += "\n(ツールの呼び出し回数の上限に達しました)"
        # 会話が長くなりすぎないよう古いやり取りを捨てる
        if len(self.messages) > 40:
            self.messages = self.messages[:1] + self.messages[-30:]
        return final
