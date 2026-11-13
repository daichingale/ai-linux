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


class OllamaError(Exception):
    pass


def _open(path, payload=None, timeout=600):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(HOST + path, data=data, headers={"Content-Type": "application/json"})
    try:
        return urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.URLError as e:
        raise OllamaError(f"Ollama に接続できません ({HOST}): {e.reason if hasattr(e, 'reason') else e}") from e


def list_models():
    with _open("/api/tags", timeout=5) as r:
        return [m["name"] for m in json.load(r).get("models", [])]


def chat_stream(messages, tools=None, model=None, on_token=None):
    """ストリーミングで応答を受け取り、(content, tool_calls) を返す。"""
    payload = {
        "model": model or MODEL, "messages": messages, "stream": True,
        "keep_alive": "10m",
        "options": {"num_ctx": NUM_CTX, "temperature": 0.2},
    }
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
