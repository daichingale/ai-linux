"""Ollama (http://127.0.0.1:11434) との通信。標準ライブラリだけで動く。"""
import json
import os
import urllib.error
import urllib.request

HOST = os.environ.get("OLLAMA_HOST", "127.0.0.1:11434")
if not HOST.startswith("http"):
    HOST = "http://" + HOST
MODEL = os.environ.get("AI_ASSISTANT_MODEL", "qwen2.5:3b")
_NUM_CTX_DEFAULT = int(os.environ.get("AI_ASSISTANT_NUM_CTX", "2048"))


def _prefs():
    try:
        from . import settings_actions
        return settings_actions.load_prefs()
    except Exception:  # noqa: BLE001
        return {}


def num_ctx():
    """文脈サイズ。提案の採用で保存された利用者設定があればそれを使う。"""
    v = _prefs().get("ai_context")
    return int(v) if isinstance(v, int) or (isinstance(v, str) and v.isdigit()) else _NUM_CTX_DEFAULT


def default_model():
    return _prefs().get("ai_model") or MODEL


def _physical_cores() -> int:
    """物理コア数。ハイパースレッドを含めない(llama.cpp は物理コア数が速いことが多い)。"""
    cores = set()
    try:
        cur_pkg = "0"
        with open("/proc/cpuinfo", encoding="utf-8", errors="replace") as f:
            for line in f:
                if line.startswith("physical id"):
                    cur_pkg = line.split(":", 1)[-1].strip()
                elif line.startswith("core id"):
                    cores.add((cur_pkg, line.split(":", 1)[-1].strip()))
    except OSError:
        cores = set()
    if cores:
        return len(cores)
    try:
        import glob
        ids = set()
        for path in glob.glob("/sys/devices/system/cpu/cpu[0-9]*/topology/core_id"):
            try:
                pkg_p = path.replace("core_id", "physical_package_id")
                pkg = open(pkg_p, encoding="utf-8").read().strip()
                cid = open(path, encoding="utf-8").read().strip()
                ids.add((pkg, cid))
            except OSError:
                continue
        if ids:
            return len(ids)
    except Exception:  # noqa: BLE001
        pass
    return os.cpu_count() or 2


def num_thread():
    """生成に使うスレッド数。物理コア数を使う。"""
    return max(1, _physical_cores())


NUM_CTX = _NUM_CTX_DEFAULT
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


def chat_stream(messages, tools=None, model=None, on_token=None, options=None, fmt=None):
    """ストリーミングで応答を受け取り、(content, tool_calls) を返す。"""
    payload = {
        "model": model or default_model(), "messages": messages, "stream": True,
        "keep_alive": KEEP_ALIVE,
        "options": {"num_ctx": num_ctx(), "temperature": 0.2, "num_thread": num_thread()},
    }
    if options:
        payload["options"].update(options)
    if tools:
        payload["tools"] = tools
    if fmt:
        payload["format"] = fmt
    content, calls = "", []
    import time as _t
    t0, ttft = _t.time(), None
    with _open("/api/chat", payload) as r:
        for line in r:
            if not line.strip():
                continue
            chunk = json.loads(line)
            if "error" in chunk:
                raise OllamaError(chunk["error"])
            msg = chunk.get("message", {})
            if msg.get("content"):
                if ttft is None:
                    ttft = _t.time() - t0
                content += msg["content"]
                if on_token:
                    on_token(msg["content"])
            calls.extend(msg.get("tool_calls") or [])
            if chunk.get("done"):
                _record(payload, chunk, ttft, _t.time() - t0)
                break
    return content, calls


def _record(payload, chunk, ttft, total):
    """応答速度を端末内に記録する(自己チューニング用)。失敗しても無視。"""
    try:
        n, d = chunk.get("eval_count") or 0, chunk.get("eval_duration") or 0
        if n >= 8 and d:
            from . import selftune
            selftune.record(payload["model"], payload["options"].get("num_ctx", 0), ttft or 0.0, n / (d / 1e9), total,
                            chunk.get("prompt_eval_count") or 0)
    except Exception:  # noqa: BLE001
        pass


def preload(model=None, tries=40):
    """モデルをメモリに読み込み、システムプロンプト+ツール定義の計算結果(KVキャッシュ)も温めておく。
    最初の質問の応答が数秒速くなる。失敗しても無視。"""
    import time
    from . import tools
    from .agent import SYSTEM_PROMPT
    for _ in range(tries):
        try:
            payload = {"model": model or default_model(), "stream": False, "keep_alive": KEEP_ALIVE,
                       "messages": [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": "こんにちは"}],
                       "tools": tools.TOOLS_SPEC, "options": {"num_ctx": num_ctx(), "temperature": 0.2, "num_predict": 1, "num_thread": num_thread()}}
            with _open("/api/chat", payload, timeout=600) as r:
                r.read()
            return True
        except OllamaError:
            time.sleep(3)
    return False
