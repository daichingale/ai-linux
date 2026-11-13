"""操作の監査ログ (JSON Lines)。AIが何を実行/拒否したかを後から確認できる。"""
import json
import os
import time

LOG_DIR = os.path.join(os.environ.get("XDG_DATA_HOME", os.path.expanduser("~/.local/share")), "ai-assistant")
LOG_PATH = os.environ.get("AI_ASSISTANT_AUDIT_LOG", os.path.join(LOG_DIR, "audit.log"))


def log(event: str, **fields) -> None:
    rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "event": event}
    rec.update(fields)
    try:
        os.makedirs(os.path.dirname(LOG_PATH), mode=0o700, exist_ok=True)
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        os.chmod(LOG_PATH, 0o600)
    except OSError:
        pass
