"""俄罗斯方块（tkinter 界面）：自动模式用纯 Python El-Tetris 策略，本地模型仅负责短评。

操作：←→/A D 移动，↑/W/空格 旋转，↓/S 硬降，C 暂存，
      H 自动演示，P 暂停，M 静音，R 重开，B 清除最高分，L 本地模型开关，
      Esc 退出（在游戏窗口内弹出确认框）。进入游戏后屏蔽中文输入法。
"""
from __future__ import annotations

import json
import queue
import sys
import threading
import time
import tkinter as tk
from pathlib import Path

try:
    import ctypes
    from ctypes import wintypes
except ImportError:  # 非 Windows 平台没有 ctypes.windll
    ctypes = None
    wintypes = None

import sounds
from llm_client import LocalLLM
from tetris_core import (COLORS, COLS, LOCK_DELAY_MS, MAX_LOCK_RESETS, PIECES,
                         ROWS, Tetris)

CELL = 30
PAD = 16
BOARD_W, BOARD_H = COLS * CELL, ROWS * CELL
PANEL_X = PAD + BOARD_W + PAD
PANEL_W = 230
WIN_W = PANEL_X + PANEL_W + PAD
WIN_H = BOARD_H + PAD * 2
BG = "#0b1220"
PANEL_BG = "#111c33"
GRID = "#1e293b"
TEXT = "#e2e8f0"
MUTED = "#8aa0c0"
ACCENT = "#38bdf8"
# 打包成 exe 后把存档放在 exe 同目录；源码运行时放在脚本同目录
if getattr(sys, "frozen", False):
    HIGH_FILE = Path(sys.executable).resolve().with_name("highscore.json")
else:
    HIGH_FILE = Path(__file__).with_name("highscore.json")

TICK_MS = 40        # 基础时钟间隔（约 25 帧/秒）
AI_STEP_MS = 45     # 自动模式下每个微操作的间隔
FLASH_MS = 160      # 消行闪烁时长
TRAIL_MS = 120      # 硬降拖影时长


class TetrisApp:
    def __init__(self, root: tk.Tk, use_model: bool = True):
        self.root = root
        root.title("俄罗斯方块 · 本地模型版")
        root.configure(bg=BG)
        root.resizable(False, False)
        self.canvas = tk.Canvas(root, width=WIN_W, height=WIN_H, bg=BG, highlightthickness=0)
        self.canvas.pack()
        self.ui = "Microsoft YaHei UI"
        self.mono = "Consolas"
        self.game = Tetris()
        self.auto_play = False
        self.paused = False
        self.seen_piece = -1
        self.grav_acc = self.rest_acc = self.rest_resets = self.op_acc = 0
        self.ai_plan = []
        self.flash_rows = []
        self.flash_until = 0.0
        self.trail_rects = []
        self.trail_until = 0.0
        self.comments = []
        self.msg_queue = queue.Queue()
        self.llm = LocalLLM() if use_model else None
        self.comment_count = 0
        self.comment_latency_ms = 0
        self.high_score = self._load_high()
        self.confirm_action = None      # 游戏窗口内确认框：None / "exit" / "clear_high"
        self._paused_before_dialog = False
        self._dialog_buttons = []
        self.notice_text = ""
        self.notice_until = 0.0
        self._ime_handles = []
        self._bind_keys()
        self._on_new_piece()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.after(TICK_MS, self._tick)
        self.root.after(50, self._poll_messages)
        self.root.update_idletasks()
        self._block_ime()
        self._draw()

    # ---------- 最高分持久化 ----------
    def _load_high(self):
        try:
            data = json.loads(HIGH_FILE.read_text(encoding="utf-8"))
            return max(0, int(data.get("best", 0)))
        except Exception:
            return 0

    def _save_high(self):
        try:
            HIGH_FILE.write_text(json.dumps({"best": self.high_score}), encoding="utf-8")
        except OSError:
            pass

    # ---------- 键盘绑定 ----------
    def _bind_keys(self):
        r = self.root
        r.bind("<Left>", lambda e: self._manual("move", -1))
        r.bind("a", lambda e: self._manual("move", -1))
        r.bind("A", lambda e: self._manual("move", -1))
        r.bind("<Right>", lambda e: self._manual("move", 1))
        r.bind("d", lambda e: self._manual("move", 1))
        r.bind("D", lambda e: self._manual("move", 1))
        r.bind("<Up>", lambda e: self._manual("rotate", 1))
        r.bind("w", lambda e: self._manual("rotate", 1))
        r.bind("W", lambda e: self._manual("rotate", 1))
        r.bind("<space>", lambda e: self._manual("rotate", 1))
        r.bind("<Down>", lambda e: self._manual("hard"))
        r.bind("s", lambda e: self._manual("hard"))
        r.bind("S", lambda e: self._manual("hard"))
        r.bind("c", lambda e: self._manual("hold"))
        r.bind("C", lambda e: self._manual("hold"))
        r.bind("h", lambda e: self._toggle_auto())
        r.bind("H", lambda e: self._toggle_auto())
        r.bind("p", lambda e: self._toggle_pause())
        r.bind("P", lambda e: self._toggle_pause())
        r.bind("m", lambda e: self._toggle_mute())
        r.bind("M", lambda e: self._toggle_mute())
        r.bind("r", lambda e: self._restart())
        r.bind("R", lambda e: self._restart())
        r.bind("l", lambda e: self._toggle_model())
        r.bind("L", lambda e: self._toggle_model())
        r.bind("b", lambda e: self._request_clear_high())
        r.bind("B", lambda e: self._request_clear_high())
        r.bind("<Escape>", lambda e: self._on_escape())
        r.bind("<Return>", lambda e: self._on_confirm_key())
        r.bind("y", lambda e: self._on_confirm_key())
        r.bind("Y", lambda e: self._on_confirm_key())
        r.bind("n", lambda e: self._on_cancel_key())
        r.bind("N", lambda e: self._on_cancel_key())
        self.canvas.bind("<Button-1>", self._on_click)
        r.focus_force()

    # ---------- 出块 ----------
    def _on_new_piece(self):
        self.seen_piece = self.game.piece_count
        self.grav_acc = self.rest_acc = self.rest_resets = self.op_acc = 0
        self.ai_plan = []

    def _sync_piece(self):
        if self.game.piece_count != self.seen_piece:
            self._on_new_piece()

    # ---------- 主时钟 ----------
    def _tick(self):
        g = self.game
        self._sync_piece()
        now = time.monotonic()
        if self.notice_until and now >= self.notice_until:
            self.notice_until = 0.0
            self._draw()
        if not self.paused and not g.game_over:
            if self.flash_until and now >= self.flash_until:
                self.flash_rows, self.flash_until = [], 0.0
            if self.trail_until and now >= self.trail_until:
                self.trail_rects, self.trail_until = [], 0.0
            if self.auto_play:
                self._step_auto()
            else:
                self._step_gravity()
            self._draw()
        self.root.after(TICK_MS, self._tick)

    def _step_gravity(self):
        g = self.game
        interval = max(90, 560 - (g.level - 1) * 45)
        self.grav_acc += TICK_MS
        if self.grav_acc >= interval:
            self.grav_acc = 0
            if g.fall():
                self.rest_acc = 0
        if g.is_resting():
            self.rest_acc += TICK_MS
            if self.rest_acc >= LOCK_DELAY_MS:
                cleared = g.lock()
                self._after_lock((0, cleared))
        else:
            self.rest_acc = 0

    # ---------- 自动落块：纯 Python El-Tetris 计算 ----------
    def _step_auto(self):
        g = self.game
        if self.ai_plan:
            self.op_acc += TICK_MS
            if self.op_acc < AI_STEP_MS:
                return
            self.op_acc = 0
            op = self.ai_plan.pop(0)
            if op == "rotate":
                g.rotate(1)
            elif op == "left":
                g.move(-1)
            elif op == "right":
                g.move(1)
            elif op == "hard":
                sounds.play("drop")
                self._after_lock(g.hard_drop(), silent_lock=True)
            return
        best = g.ranked_endings(1)
        if best:
            _score, rot, x = best[0]
            self.ai_plan = g.plan_moves(rot, x) + ["hard"]

    # ---------- 玩家操作 ----------
    def _manual(self, action, value=0):
        g = self.game
        if self.paused or g.game_over or self.auto_play or self.confirm_action:
            return
        refreshed = False
        if action == "move":
            if g.move(value):
                sounds.play("move")
                refreshed = True
        elif action == "rotate":
            if g.rotate(value):
                sounds.play("rotate")
                refreshed = True
        elif action == "hold":
            if g.hold():
                sounds.play("hold")
                self._on_new_piece()
                self._draw()
                return
        elif action == "hard":
            dist, cleared = g.hard_drop()
            if dist >= 3:
                self.trail_rects = self._trail_rects(g.last_drop)
                self.trail_until = time.monotonic() + TRAIL_MS / 1000
            sounds.play("drop")
            self._after_lock((dist, cleared), silent_lock=True)
        if refreshed and g.is_resting() and self.rest_resets < MAX_LOCK_RESETS:
            self.rest_acc = 0
            self.rest_resets += 1
        self._sync_piece()
        self._draw()

    def _trail_rects(self, drop):
        """根据硬降记录生成竖直拖影矩形列表。"""
        if not drop:
            return []
        kind, cells, x, start_y, dist = drop
        color = COLORS[kind]
        rects = []
        for cx, cy in cells:
            col = x + cx
            if not (0 <= col < COLS):
                continue
            top = max(0, start_y + cy)
            bottom = min(ROWS - 1, start_y + cy + dist)
            if bottom - top < 1:
                continue
            x0 = PAD + col * CELL
            rects.append((x0 + 3, PAD + top * CELL + 3, x0 + CELL - 3,
                          PAD + bottom * CELL + CELL - 3, color))
        return rects

    def _after_lock(self, result, silent_lock=False):
        _dist, cleared = result
        g = self.game
        self.rest_acc = self.grav_acc = 0
        if cleared:
            self.flash_rows = list(g.last_cleared_rows)
            self.flash_until = time.monotonic() + FLASH_MS / 1000
            sounds.play("tetris" if cleared >= 4 else "clear")
            combo_txt = f"，{g.combo + 1} 连击" if g.combo > 0 else ""
            who = "自动模式" if self.auto_play else "玩家"
            self._ask_comment(f"{who}一次消掉{cleared}行{combo_txt}，当前总分{g.score}")
        elif not silent_lock and not g.game_over:
            sounds.play("lock")
        if g.score > self.high_score:
            self.high_score = g.score
            self._save_high()
        if g.game_over:
            sounds.play("over")
            self._ask_comment(f"游戏结束，最终得分{g.score}，累计消除{g.lines}行")
        self._sync_piece()

    # ---------- 状态切换 ----------
    def _toggle_auto(self):
        if self.confirm_action:
            return
        self.auto_play = not self.auto_play
        self.paused = False
        self.ai_plan = []
        self.op_acc = self.grav_acc = self.rest_acc = self.rest_resets = 0
        self._draw()

    def _toggle_pause(self):
        if self.confirm_action:
            return
        if not self.game.game_over:
            self.paused = not self.paused
            self._draw()

    def _toggle_mute(self):
        sounds.toggle_mute()
        self._draw()

    def _toggle_model(self):
        if self.confirm_action:
            return
        if self.llm is None:
            self.llm = LocalLLM()
        else:
            self.llm = None
        self._draw()

    def _restart(self):
        if self.confirm_action:
            return
        self.game.reset()
        self.paused = False
        self.flash_rows, self.flash_until = [], 0.0
        self.trail_rects, self.trail_until = [], 0.0
        self.ai_plan = []
        self._on_new_piece()
        self._draw()

    # ---------- 游戏窗口内的确认框（Esc 退出 / B 清除最高分） ----------
    def _open_confirm(self, action):
        if self.confirm_action:
            return
        self.confirm_action = action
        self._paused_before_dialog = self.paused
        self.paused = True
        self._draw()

    def _on_escape(self):
        if self.confirm_action:
            self._confirm_cancel()
        else:
            self._open_confirm("exit")

    def _request_clear_high(self):
        if self.confirm_action:
            return
        if self.high_score <= 0:
            self._show_notice("最高分已是 0")
            return
        self._open_confirm("clear_high")

    def _on_confirm_key(self):
        if self.confirm_action:
            self._confirm_yes()

    def _on_cancel_key(self):
        if self.confirm_action:
            self._confirm_cancel()

    def _on_click(self, event):
        if not self.confirm_action:
            return
        for x0, y0, x1, y1, role in self._dialog_buttons:
            if x0 <= event.x <= x1 and y0 <= event.y <= y1:
                if role == "yes":
                    self._confirm_yes()
                else:
                    self._confirm_cancel()
                return

    def _confirm_yes(self):
        action = self.confirm_action
        if not action:
            return
        if action == "exit":
            self._on_close()
            return
        self.confirm_action = None
        self.high_score = 0
        self._save_high()
        self.paused = self._paused_before_dialog
        self._show_notice("最高分已清除")

    def _confirm_cancel(self):
        if not self.confirm_action:
            return
        self.confirm_action = None
        self.paused = self._paused_before_dialog
        self._draw()
        self.root.focus_force()

    def _show_notice(self, text):
        self.notice_text = text
        self.notice_until = time.monotonic() + 1.6
        self._draw()

    def _on_close(self):
        self._restore_ime()
        self.root.destroy()

    # ---------- 屏蔽中文输入法 ----------
    def _block_ime(self):
        """进入游戏后解除本窗口的输入法上下文，避免中文输入法截获按键。"""
        if ctypes is None:
            return
        try:
            user32 = ctypes.windll.user32
            imm32 = ctypes.windll.imm32
            imm32.ImmAssociateContext.argtypes = [wintypes.HWND, wintypes.HANDLE]
            imm32.ImmAssociateContext.restype = wintypes.HANDLE
            child = self.root.winfo_id()
            for hwnd in {child, user32.GetParent(child)}:
                if hwnd:
                    self._ime_handles.append((hwnd, imm32.ImmAssociateContext(hwnd, None)))
        except Exception:
            self._ime_handles = []

    def _restore_ime(self):
        if ctypes is None or not self._ime_handles:
            return
        try:
            imm32 = ctypes.windll.imm32
            imm32.ImmAssociateContext.argtypes = [wintypes.HWND, wintypes.HANDLE]
            imm32.ImmAssociateContext.restype = wintypes.HANDLE
            for hwnd, old in self._ime_handles:
                imm32.ImmAssociateContext(hwnd, old)
        except Exception:
            pass
        self._ime_handles = []

    # ---------- 本地模型：仅生成点评 ----------
    def _ask_comment(self, event):
        if not self.llm or not self.llm.available:
            return
        threading.Thread(target=self._comment_worker, args=(event,), daemon=True).start()

    def _comment_worker(self, event):
        llm = self.llm
        if llm is None:
            return
        text = llm.commentate(event)
        if text:
            self.msg_queue.put(("comment", (text, llm.last_latency_ms)))

    def _poll_messages(self):
        try:
            while True:
                kind, payload = self.msg_queue.get_nowait()
                if kind == "comment":
                    text, latency = payload
                    self.comments = (self.comments + [text])[-3:]
                    self.comment_count += 1
                    if latency:
                        self.comment_latency_ms = latency
                    sounds.play("model")
                self._draw()
        except queue.Empty:
            pass
        self.root.after(50, self._poll_messages)

    # ---------- 绘制 ----------
    def _draw(self):
        c = self.canvas
        c.delete("all")
        g = self.game
        c.create_rectangle(PAD - 2, PAD - 2, PAD + BOARD_W + 2, PAD + BOARD_H + 2,
                           fill="#0f172a", outline="#334155", width=2)
        for i in range(1, COLS):
            c.create_line(PAD + i * CELL, PAD, PAD + i * CELL, PAD + BOARD_H, fill=GRID)
        for j in range(1, ROWS):
            c.create_line(PAD, PAD + j * CELL, PAD + BOARD_W, PAD + j * CELL, fill=GRID)
        for r in range(ROWS):
            for col in range(COLS):
                if g.board[r][col] != " ":
                    self._block(PAD + col * CELL, PAD + r * CELL, COLORS[g.board[r][col]])
        for x0, y0, x1, y1, color in self.trail_rects:
            c.create_rectangle(x0, y0, x1, y1, fill=color, outline="", stipple="gray50")
        if not g.game_over:
            gy = g.ghost_y()
            for gx, gyy in g.current_cells(y=gy):
                if 0 <= gyy < ROWS:
                    x0, y0 = PAD + gx * CELL, PAD + gyy * CELL
                    c.create_rectangle(x0 + 2, y0 + 2, x0 + CELL - 2, y0 + CELL - 2,
                                       outline="#64748b", dash=(3, 2))
            for cx, cy in g.current_cells():
                if 0 <= cy < ROWS:
                    self._block(PAD + cx * CELL, PAD + cy * CELL, COLORS[g.kind])
        for r in self.flash_rows:
            if 0 <= r < ROWS:
                c.create_rectangle(PAD + 1, PAD + r * CELL + 1, PAD + BOARD_W - 1,
                                   PAD + (r + 1) * CELL - 1, fill="#ffffff", outline="",
                                   stipple="gray50")
        self._draw_panel()

    def _block(self, x0, y0, color, size=CELL):
        c = self.canvas
        c.create_rectangle(x0 + 1, y0 + 1, x0 + size - 1, y0 + size - 1,
                           fill=color, outline="#0b1220", width=1)
        light = max(2, int(size * 0.2))
        c.create_rectangle(x0 + 3, y0 + 3, x0 + size - 3, y0 + 3 + light,
                           fill="#ffffff", outline="", stipple="gray50")

    def _piece_box(self, x, y, w, h, kind, cell, placeholder=""):
        c = self.canvas
        c.create_rectangle(x, y, x + w, y + h, fill="#0f172a", outline="#334155")
        if not kind:
            if placeholder:
                c.create_text(x + w // 2, y + h // 2, text=placeholder, fill="#475569",
                              font=(self.ui, 8))
            return
        cells = PIECES[kind][0]
        min_c = min(cx for cx, _ in cells)
        max_c = max(cx for cx, _ in cells)
        min_r = min(cy for _, cy in cells)
        max_r = max(cy for _, cy in cells)
        bw, bh = (max_c - min_c + 1) * cell, (max_r - min_r + 1) * cell
        ox = x + (w - bw) // 2 - min_c * cell
        oy = y + (h - bh) // 2 - min_r * cell
        for cx, cy in cells:
            self._block(ox + cx * cell, oy + cy * cell, COLORS[kind], cell)

    def _draw_panel(self):
        c = self.canvas
        g = self.game
        x = PANEL_X
        c.create_rectangle(x, PAD, x + PANEL_W, WIN_H - PAD, fill=PANEL_BG, outline="#334155")
        c.create_text(x + 14, 28, anchor="nw", text="俄罗斯方块", fill=TEXT, font=(self.ui, 16, "bold"))
        c.create_text(x + 14, 56, anchor="nw", text="本地模型辅助版", fill=ACCENT, font=(self.ui, 9))
        # 得分与最高分
        c.create_text(x + 14, 84, anchor="nw", text="得分", fill=MUTED, font=(self.ui, 8))
        c.create_text(x + 14, 98, anchor="nw", text=f"{g.score}", fill=TEXT, font=(self.mono, 20, "bold"))
        c.create_text(x + PANEL_W - 14, 102, anchor="ne", text=f"最高 {max(self.high_score, g.score)}",
                      fill=MUTED, font=(self.mono, 8))
        # 消行 / 等级 / 连击
        c.create_text(x + 14, 134, anchor="nw", text="消行 / 等级 / 连击", fill=MUTED, font=(self.ui, 8))
        combo_txt = f"x{g.combo + 1}" if g.combo > 0 else "-"
        c.create_text(x + 14, 148, anchor="nw", text=f"{g.lines}  Lv.{g.level}  连击 {combo_txt}",
                      fill=TEXT, font=(self.mono, 11, "bold"))
        # 暂存与三个预览
        c.create_text(x + 14, 186, anchor="nw", text="暂存 [C]", fill=MUTED, font=(self.ui, 8))
        c.create_text(x + 104, 186, anchor="nw", text="下一个", fill=MUTED, font=(self.ui, 8))
        self._piece_box(x + 14, 202, 76, 54, g.hold_kind, 14, "空")
        nxt = g.next_queue
        self._piece_box(x + 104, 202, 112, 54, nxt[0] if len(nxt) > 0 else None, 16)
        self._piece_box(x + 104, 262, 112, 36, nxt[1] if len(nxt) > 1 else None, 11)
        self._piece_box(x + 104, 304, 112, 36, nxt[2] if len(nxt) > 2 else None, 11)
        # 模式与当前落块
        c.create_text(x + 14, 352, anchor="nw", text="模式  [H]自动  [P]暂停  [M]声音",
                      fill=MUTED, font=(self.ui, 8))
        mode_name = "自动演示 · Python 计算" if self.auto_play else "手动操作"
        c.create_text(x + 14, 366, anchor="nw", text=mode_name,
                      fill="#4ade80" if self.auto_play else TEXT, font=(self.ui, 10, "bold"))
        who = "自动（Python）" if self.auto_play else "玩家"
        c.create_text(x + 14, 386, anchor="nw",
                      text=f"当前落块：{who}   声音：{'关' if sounds.muted else '开'}",
                      fill=MUTED, font=(self.ui, 8))
        # 操作说明（“当前落块”之下、本地模型模块之上）
        hints = ("←→/A D 移动  ↑/W/空格 旋转\n"
                 "↓/S 硬降  C 暂存  H 自动\n"
                 "P 暂停  M 静音  R 重开\n"
                 "B 清最高分  Esc 退出")
        c.create_text(x + 14, 408, anchor="nw", text=hints, fill=MUTED, font=(self.ui, 8))
        # 本地模型（只负责短评）
        c.create_text(x + 14, 476, anchor="nw", text="本地模型  [L]开关", fill=MUTED, font=(self.ui, 8))
        if self.llm and self.llm.available:
            status, color = self.llm.model[:24], ACCENT
        elif self.llm:
            status, color = "未连接，点评已跳过", "#f87171"
        else:
            status, color = "已关闭，仅用 Python 策略", "#facc15"
        c.create_text(x + 14, 490, anchor="nw", text=status, fill=color, font=(self.mono, 8, "bold"))
        stats = f"点评 {self.comment_count} 次 · {self.comment_latency_ms}ms"
        c.create_text(x + 14, 506, anchor="nw", text=stats, fill=MUTED, font=(self.ui, 8))
        c.create_text(x + 14, 526, anchor="nw", text="模型点评", fill=MUTED, font=(self.ui, 8))
        if self.comments:
            for i, text in enumerate(reversed(self.comments)):
                shown = text if len(text) <= 16 else text[:15] + "…"
                c.create_text(x + 14, 540 + i * 18, anchor="nw", text=shown,
                              fill=TEXT if i == 0 else "#94a3b8", font=(self.ui, 9))
        else:
            c.create_text(x + 14, 540, anchor="nw", text="（消行或结束时由本地模型点评）",
                          fill="#64748b", font=(self.ui, 8))
        if self.confirm_action:
            self._draw_confirm()
        elif self.paused or g.game_over:
            c.create_rectangle(PAD, PAD + BOARD_H // 2 - 46, PAD + BOARD_W, PAD + BOARD_H // 2 + 46,
                               fill="#0b1220", outline="#334155")
            title = "游戏结束" if g.game_over else "已暂停"
            c.create_text(PAD + BOARD_W // 2, PAD + BOARD_H // 2 - 14, text=title,
                          fill="#f87171" if g.game_over else ACCENT, font=(self.ui, 22, "bold"))
            tip = (f"得分 {g.score} · 最高 {self.high_score}\n按 R 重新开始"
                   if g.game_over else "按 P 继续")
            c.create_text(PAD + BOARD_W // 2, PAD + BOARD_H // 2 + 20, text=tip, fill=TEXT,
                          font=(self.ui, 10), justify="center")
        if self.notice_until and time.monotonic() < self.notice_until:
            c.create_rectangle(PAD + 46, PAD + 10, PAD + BOARD_W - 46, PAD + 42,
                               fill="#0f172a", outline=ACCENT)
            c.create_text(PAD + BOARD_W // 2, PAD + 26, text=self.notice_text,
                          fill=TEXT, font=(self.ui, 10, "bold"))

    def _draw_confirm(self):
        """在游戏棋盘范围内绘制模态确认框，不弹出外部窗口。"""
        c = self.canvas
        action = self.confirm_action
        if action == "exit":
            title, body = "退出游戏？", "确定要退出俄罗斯方块吗？"
            yes_label, yes_color = "确定退出", "#dc2626"
        else:
            title, body = "清除最高分？", f"当前最高分 {self.high_score}，确定清零吗？"
            yes_label, yes_color = "确定清除", "#d97706"
        x0, y0, x1, y1 = PAD + 20, PAD + 212, PAD + BOARD_W - 20, PAD + 388
        cx = (x0 + x1) // 2
        c.create_rectangle(PAD, PAD, PAD + BOARD_W, PAD + BOARD_H,
                           fill="#000000", outline="", stipple="gray50")
        c.create_rectangle(x0 - 2, y0 - 2, x1 + 2, y1 + 2, fill="#334155", outline="")
        c.create_rectangle(x0, y0, x1, y1, fill="#0f172a", outline=ACCENT, width=2)
        c.create_text(cx, y0 + 30, text=title, fill=TEXT, font=(self.ui, 14, "bold"))
        c.create_text(cx, y0 + 68, text=body, fill=MUTED, font=(self.ui, 9), width=220,
                      justify="center")
        c.create_text(cx, y0 + 108, text="Enter/Y 确认    Esc/N 取消", fill="#64748b",
                      font=(self.ui, 8))
        by0, by1 = y1 - 48, y1 - 12
        yes_box = (x0 + 12, by0, x0 + 126, by1)
        no_box = (x1 - 126, by0, x1 - 12, by1)
        c.create_rectangle(*yes_box, fill=yes_color, outline="")
        c.create_text((yes_box[0] + yes_box[2]) // 2, (by0 + by1) // 2, text=yes_label,
                      fill="#ffffff", font=(self.ui, 9, "bold"))
        c.create_rectangle(*no_box, fill="#334155", outline="")
        c.create_text((no_box[0] + no_box[2]) // 2, (by0 + by1) // 2, text="取消",
                      fill=TEXT, font=(self.ui, 9, "bold"))
        self._dialog_buttons = [(*yes_box, "yes"), (*no_box, "no")]


def main():
    root = tk.Tk()
    TetrisApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()

