"""纯标准库合成短音效：winsound 不支持从内存异步播放，
因此把合成好的 WAV 写入系统临时目录后按文件异步播放；不依赖任何第三方库。"""
from __future__ import annotations

import io
import math
import struct
import tempfile
import wave
from pathlib import Path

try:
    import winsound
except ImportError:  # 非 Windows 平台静默降级为无声
    winsound = None

RATE = 22050
muted = False

# 每个音效由若干 (频率Hz, 时长ms, 音量0~1) 依次拼接而成
_RECIPES = {
    "move": [(320, 22, 0.10)],
    "rotate": [(500, 28, 0.12)],
    "hold": [(420, 40, 0.14)],
    "lock": [(180, 45, 0.16)],
    "drop": [(140, 60, 0.20)],
    "clear": [(523, 55, 0.18), (659, 55, 0.18), (784, 70, 0.20)],
    "tetris": [(523, 50, 0.18), (659, 50, 0.18), (784, 50, 0.18), (1047, 90, 0.22)],
    "comment": [(880, 35, 0.12)],
    "over": [(392, 90, 0.18), (311, 90, 0.18), (262, 110, 0.18), (196, 160, 0.20)],
}

_SOUND_DIR = Path(tempfile.gettempdir()) / "tetris_local_model_sounds"
_FILES = {}


def _synth(segments):
    """把若干音符合成为单声道 16 位 WAV 字节串。"""
    frames = bytearray()
    fade = max(1, int(RATE * 0.006))
    gap = b"\x00\x00" * int(RATE * 0.008)
    for freq, ms, vol in segments:
        n = int(RATE * ms / 1000)
        for i in range(n):
            env = min(1.0, i / fade, (n - 1 - i) / fade)
            v = int(32767 * vol * env * math.sin(2 * math.pi * freq * i / RATE))
            frames += struct.pack("<h", v)
        frames += gap
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(bytes(frames))
    return buf.getvalue()


def _prepare():
    """把全部音效写入临时目录；已存在且大小一致的直接复用。"""
    try:
        _SOUND_DIR.mkdir(parents=True, exist_ok=True)
        for name, segs in _RECIPES.items():
            data = _synth(segs)
            path = _SOUND_DIR / f"{name}.wav"
            if not path.exists() or path.stat().st_size != len(data):
                path.write_bytes(data)
            _FILES[name] = str(path)
    except OSError:
        _FILES.clear()


if winsound is not None:
    _prepare()


def play(name):
    """异步播放指定音效；静音、未准备或播放失败时静默跳过。"""
    if muted or winsound is None:
        return
    path = _FILES.get(name)
    if not path:
        return
    try:
        winsound.PlaySound(path, winsound.SND_FILENAME | winsound.SND_ASYNC)
    except RuntimeError:
        pass


def toggle_mute():
    """切换静音，返回切换后的静音状态。"""
    global muted
    muted = not muted
    if muted and winsound is not None:
        try:
            winsound.PlaySound(None, 0)
        except RuntimeError:
            pass
    return muted
