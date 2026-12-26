"""本地模型客户端：连接 LM Studio（OpenAI 兼容接口），失败时自动返回 None 以便回退。"""
from __future__ import annotations

import json
import os
import time
import urllib.request

DEFAULT_BASE = os.environ.get("LMSTUDIO_BASE", "http://127.0.0.1:1234/v1")


def _pick_model(models):
    """优先选对话模型，跳过 embedding 模型。"""
    ids = [m.get("id", "") for m in models if isinstance(m, dict)]
    chat = [i for i in ids if "embed" not in i.lower()]
    for pref in ("qwen", "deepseek", "llama", "gemma", "mistral"):
        for i in chat:
            if pref in i.lower():
                return i
    return chat[0] if chat else (ids[0] if ids else "")


class LocalLLM:
    def __init__(self, base_url=None, model=None):
        self.base_url = (base_url or DEFAULT_BASE).rstrip("/")
        self.model = model or os.environ.get("LMSTUDIO_MODEL", "")
        self.available = False
        self.last_error = ""
        self.last_latency_ms = 0
        self._probe()

    def _probe(self):
        try:
            with urllib.request.urlopen(self.base_url + "/models", timeout=3) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            models = data.get("data", [])
            if not self.model:
                self.model = _pick_model(models)
            self.available = bool(self.model)
        except Exception as exc:  # 服务未启动时静默回退
            self.available = False
            self.last_error = f"{type(exc).__name__}: {exc}"

    def refresh(self):
        self._probe()
        return self.available

    def chat(self, messages, max_tokens=96, temperature=0.6, timeout=20):
        """调用本地模型对话。失败返回 None，不抛异常。"""
        if not self.available:
            return None
        payload = {
            "model": self.model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "stream": False,
        }
        req = urllib.request.Request(
            self.base_url + "/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            return (data["choices"][0]["message"].get("content") or "").strip()
        except Exception as exc:
            self.last_error = f"{type(exc).__name__}: {exc}"
            self.available = False
            return None

    def commentate(self, event):
        """本地模型生成消行/终局短评，并把耗时记录到 last_latency_ms。"""
        start = time.monotonic()
        text = self.chat(
            [
                {"role": "system", "content": "你是俄罗斯方块解说员，用不超过18个字的中文给出俏皮短评。"},
                {"role": "user", "content": event},
            ],
            max_tokens=48,
            temperature=0.8,
            timeout=15,
        )
        self.last_latency_ms = int((time.monotonic() - start) * 1000)
        return (text or "").strip().replace("\n", " ")[:36]


if __name__ == "__main__":
    llm = LocalLLM()
    print("available:", llm.available, "| model:", llm.model, "| err:", llm.last_error)
    if llm.available:
        print("comment:", llm.commentate("玩家一次消掉了4行，完成四连消"))
