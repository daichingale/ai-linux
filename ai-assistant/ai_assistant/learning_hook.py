"""設定変更の利用回数を learning に渡す薄い仲介(循環importを避ける)。"""


def note_setting(key: str, value: str) -> None:
    try:
        from . import learning
        learning.note("setting", f"{key}={value}")
    except Exception:  # noqa: BLE001 - 学習の失敗で設定変更を止めない
        pass


def note_batch(items) -> None:
    try:
        from . import learning
        learning.note_batch(items)
    except Exception:  # noqa: BLE001
        pass
