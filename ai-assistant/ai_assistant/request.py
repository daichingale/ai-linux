"""ユーザーに見せる確認内容(確認ダイアログ/CLI共通)。"""
from dataclasses import dataclass, field


@dataclass
class Request:
    tool: str
    command: str
    reasons: list
    why: str = ""
    # 設定変更の「項目, 今の値, 変更後」。ダイアログに before→after の表で出す
    changes: list = field(default_factory=list)
    # 提案(進化)の差分・説明・テスト結果。ダイアログに表示する
    title: str = ""
    diff: str = ""
    explanation: str = ""
