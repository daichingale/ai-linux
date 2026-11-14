"""Ollama (http://127.0.0.1:11434) との通信。標準ライブラリだけで動く。"""
import json
import os
import urllib.error
import urllib.request

HOST = os.environ.get("OLLAMA_HOST", "127.0.0.1:11434")
if not HOST.startswith("http"):
    HOST = "http://" + HOST
MODEL = os.environ.get("AI_ASSISTANT_MODEL", "qwen2.5:3b")
NUM_CTX = int(os.environ.get("AI_ASSISTANT_NUM_CTX", "4096"))
KEEP_ALIVE = os.environ.get("AI_ASSISTANT_KEEP_ALIVE", "30m")


class OllamaError(Exception):
    pass


def _open(path, payload=None, timeout=600):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(HOST + path, data=data, headers={"Content-Type": "application/json"})
    try:
        return urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        body = ""
        try:
            body = json.loads(e.read().decode()).get("error", "")
        except Exception:  # noqa: BLE001
            pass
        if e.code == 404 or "not found" in body:
            raise OllamaError(f"モデル {MODEL} が見つかりません。ターミナルで ai-linux-model-pull {MODEL} を実行してください(ネット接続が必要)。") from e
        raise OllamaError(f"Ollama がエラーを返しました ({e.code}): {body or e.reason}") from e
    except (urllib.error.URLError, ConnectionError, TimeoutError) as e:
        raise OllamaError("Ollama(ローカルAI)に接続できません。起動直後なら数十秒待ってください。"
                          "改善しない場合は端末で systemctl status ollama を確認してください。") from e


def list_models():
    with _open("/api/tags", timeout=5) as r:
        return [m["name"] for m in json.load(r).get("models", [])]


def chat_stream(messages, tools=None, model=None, on_token=None, options=None):
    """ストリーミングで応答を受け取り、(content, tool_calls) を返す。"""
    payload = {
        "model": model or MODEL, "messages": messages, "stream": True,
        "keep_alive": KEEP_ALIVE,
        "options": {"num_ctx": NUM_CTX, "temperature": 0.2},
    }
    if options:
        payload["options"].update(options)
    if tools:
        payload["tools"] = tools
    content, calls = "", []
    with _open("/api/chat", payload) as r:
        for line in r:
            if not line.strip():
                continue
            chunk = json.loads(line)
            if "error" in chunk:
                raise OllamaError(chunk["error"])
            msg = chunk.get("message", {})
            if msg.get("content"):
                content += msg["content"]
                if on_token:
                    on_token(msg["content"])
            calls.extend(msg.get("tool_calls") or [])
            if chunk.get("done"):
                break
    return content, calls


def preload(model=None, tries=40):
    """モデルをメモリに読み込み、システムプロンプト+ツール定義の計算結果(KVキャッシュ)も温めておく。
    最初の質問の応答が数秒速くなる。失敗しても無視。"""
    import time
    from . import tools
    from .agent import SYSTEM_PROMPT
    for _ in range(tries):
        try:
            payload = {"model": model or MODEL, "stream": False, "keep_alive": KEEP_ALIVE,
                       "messages": [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": "こんにちは"}],
                       "tools": tools.TOOLS_SPEC, "options": {"num_ctx": NUM_CTX, "temperature": 0.2, "num_predict": 1}}
            with _open("/api/chat", payload, timeout=600) as r:
                r.read()
            return True
        except OllamaError:
            time.sleep(3)
    return False
