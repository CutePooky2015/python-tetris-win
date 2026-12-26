"""俄罗斯方块核心逻辑（纯 Python，无界面依赖，便于测试与自动落块）。"""
from __future__ import annotations

import random

COLS, ROWS = 10, 20
LOCK_DELAY_MS = 450   # 落地后的锁定延迟（毫秒）
MAX_LOCK_RESETS = 8   # 落地后移动/旋转最多刷新锁定延迟的次数
NEXT_QUEUE_SIZE = 3   # 预览队列长度

PIECES = {
    "I": [[(0, 1), (1, 1), (2, 1), (3, 1)], [(2, 0), (2, 1), (2, 2), (2, 3)]],
    "O": [[(0, 0), (1, 0), (0, 1), (1, 1)]],
    "T": [[(1, 0), (0, 1), (1, 1), (2, 1)], [(1, 0), (1, 1), (2, 1), (1, 2)],
          [(0, 1), (1, 1), (2, 1), (1, 2)], [(1, 0), (0, 1), (1, 1), (1, 2)]],
    "S": [[(1, 0), (2, 0), (0, 1), (1, 1)], [(1, 0), (1, 1), (2, 1), (2, 2)]],
    "Z": [[(0, 0), (1, 0), (1, 1), (2, 1)], [(2, 0), (1, 1), (2, 1), (1, 2)]],
    "J": [[(0, 0), (0, 1), (1, 1), (2, 1)], [(1, 0), (2, 0), (1, 1), (1, 2)],
          [(0, 1), (1, 1), (2, 1), (2, 2)], [(1, 0), (1, 1), (0, 2), (1, 2)]],
    "L": [[(2, 0), (0, 1), (1, 1), (2, 1)], [(1, 0), (1, 1), (1, 2), (2, 2)],
          [(0, 1), (1, 1), (2, 1), (0, 2)], [(0, 0), (1, 0), (1, 1), (1, 2)]],
}

COLORS = {
    "I": "#22d3ee", "O": "#facc15", "T": "#c084fc",
    "S": "#4ade80", "Z": "#f87171", "J": "#60a5fa", "L": "#fb923c",
}

# 旋转受阻时依次尝试的偏移量（简易踢墙）
KICKS = [(0, 0), (-1, 0), (1, 0), (-2, 0), (2, 0), (0, -1), (-1, -1), (1, -1)]

# ---- 自动落块评估（El-Tetris 六特征） ----
FULL = (1 << COLS) - 1
ROW_TRANS_MASK = (1 << (COLS + 1)) - 1
W_LANDING = -4.500158825082766      # 落点高度
W_ROWS = 3.4181268101392694         # 消行数
W_ROW_TRANS = -3.2178882868487753   # 行内变化次数
W_COL_TRANS = -9.348695305445199    # 列内变化次数
W_HOLES = -7.899265427351652        # 空洞数
W_WELLS = -3.3855972247263626       # 井深总和


def _collides(board, cells, ox, oy):
    for x, y in cells:
        nx, ny = ox + x, oy + y
        if nx < 0 or nx >= COLS or ny >= ROWS:
            return True
        if ny >= 0 and board[ny][nx] != " ":
            return True
    return False


def _full_rows(board):
    return [r for r in range(ROWS) if all(board[r][c] != " " for c in range(COLS))]


class Tetris:
    """一局俄罗斯方块。board 用字符矩阵表示：' ' 为空，否则为方块类型字母。"""

    def __init__(self, rng=None):
        self.rng = rng or random.Random()
        self.board = [[" "] * COLS for _ in range(ROWS)]
        self.reset()

    # ---------- 开局与出块 ----------
    def reset(self):
        self.board = [[" "] * COLS for _ in range(ROWS)]
        self.bag = []
        self.score = 0
        self.lines = 0
        self.level = 1
        self.combo = -1          # 连续消行计数：-1 表示无连击
        self.game_over = False
        self.piece_count = 0     # 已出现的方块数（含暂存带出的新块）
        self.hold_kind = None
        self.hold_used = False
        self.last_cleared_rows = []   # 最近一次消行前的行号
        self.last_drop = None         # (kind, cells, x, start_y, dist)
        self.next_queue = [self._draw() for _ in range(NEXT_QUEUE_SIZE)]
        self.kind = None
        self.rot = 0
        self.x = self.y = 0
        self._spawn()

    def _draw(self):
        if not self.bag:
            self.bag = list(PIECES.keys())
            self.rng.shuffle(self.bag)
        return self.bag.pop()

    def _cells(self, kind=None, rot=None):
        k = kind or self.kind
        r = (self.rot if rot is None else rot) % len(PIECES[k])
        return PIECES[k][r]

    def _place_new(self, kind):
        self.kind = kind
        self.rot = 0
        self.x, self.y = COLS // 2 - 2, 0
        self.piece_count += 1
        if _collides(self.board, self._cells(), self.x, self.y):
            self.game_over = True

    def _spawn(self):
        self.hold_used = False
        self._place_new(self.next_queue.pop(0))
        self.next_queue.append(self._draw())

    def hold(self):
        """暂存当前方块；每个方块只能暂存一次，新块出生后恢复。"""
        if self.game_over or self.hold_used:
            return False
        current = self.kind
        if self.hold_kind is None:
            self.hold_kind = current
            self._place_new(self.next_queue.pop(0))
            self.next_queue.append(self._draw())
        else:
            self._place_new(self.hold_kind)
            self.hold_kind = current
        self.hold_used = True
        return True

    # ---------- 移动与旋转 ----------
    def _try_move(self, dx, dy):
        if not _collides(self.board, self._cells(), self.x + dx, self.y + dy):
            self.x += dx
            self.y += dy
            return True
        return False

    def move(self, dx):
        if not self.game_over:
            return self._try_move(dx, 0)
        return False

    def rotate(self, direction=1):
        if self.game_over:
            return False
        new_rot = (self.rot + direction) % len(PIECES[self.kind])
        cells = self._cells(rot=new_rot)
        for kx, ky in KICKS:
            if not _collides(self.board, cells, self.x + kx, self.y + ky):
                self.rot, self.x, self.y = new_rot, self.x + kx, self.y + ky
                return True
        return False

    def fall(self):
        """重力下落一格，成功返回 True。"""
        if self.game_over:
            return False
        return self._try_move(0, 1)

    def is_resting(self):
        """当前块是否已落到底（再往下会碰撞）。"""
        return (not self.game_over) and _collides(self.board, self._cells(), self.x, self.y + 1)

    def soft_drop(self):
        if not self.game_over and self._try_move(0, 1):
            self.score += 1
            return True
        return False

    # ---------- 锁定、消行与计分 ----------
    def _clear_lines(self):
        rows = _full_rows(self.board)
        self.last_cleared_rows = rows
        for r in rows:
            del self.board[r]
            self.board.insert(0, [" "] * COLS)
        n = len(rows)
        if n:
            # 计分整体为旧规则的 1/10（向下取整）：单行 10、双行 30、三行 50、四行 80
            table = {1: 10, 2: 30, 3: 50, 4: 80}
            base = table.get(n, 80 + (n - 4) * 40)
            self.combo += 1
            combo_bonus = 5 * self.combo * self.level if self.combo > 0 else 0
            self.score += base * self.level + combo_bonus
            self.lines += n
            self.level = self.lines // 10 + 1
        else:
            self.combo = -1
        return n

    def lock(self):
        """把当前块固定到棋盘并消行，返回本次消行数。"""
        for cx, cy in self._cells():
            nx, ny = self.x + cx, self.y + cy
            if 0 <= nx < COLS and 0 <= ny < ROWS:
                self.board[ny][nx] = self.kind
        cleared = self._clear_lines()
        self._spawn()
        return cleared

    def hard_drop(self):
        """硬降：直接落底并固定，返回 (落底行数, 本次消行数)。"""
        if self.game_over:
            return 0, 0
        start_y = self.y
        dist = 0
        while not _collides(self.board, self._cells(), self.x, self.y + 1):
            self.y += 1
            dist += 1
        self.score += dist * 2 // 10     # 原每格 2 分，整体 ÷10 取整（每 5 格 +1）
        self.last_drop = (self.kind, self._cells(), self.x, start_y, dist)
        cleared = self.lock()
        return dist, cleared

    def gravity_step(self):
        """重力下落一步：能落则落返回 (True, 0)，落不动则锁定返回 (False, 消行数)。"""
        if self.game_over:
            return False, 0
        if self._try_move(0, 1):
            return True, 0
        return False, self.lock()

    def ghost_y(self):
        y = self.y
        while not _collides(self.board, self._cells(), self.x, y + 1):
            y += 1
        return y

    def current_cells(self, x=None, y=None, rot=None):
        ox = self.x if x is None else x
        oy = self.y if y is None else y
        return [(ox + cx, oy + cy) for cx, cy in self._cells(rot=rot)]

    # ---------- 自动落块：El-Tetris 六特征评估 ----------
    def evaluate_action(self, target_rot, target_x):
        """模拟当前块落点并按 El-Tetris 六特征打分，不改变真实棋盘；非法返回 None。"""
        rows = _rows_to_bits(self.board)
        sim = _drop_on(rows, _heights_from_rows(rows), self.kind, target_rot, target_x)
        if sim is None:
            return None
        return _score_rows(*sim)

    def ranked_endings(self, top_k=6):
        """枚举当前块所有合法落点，按评分从高到低返回 [(score, rot, x), ...]。"""
        res = []
        for rot in range(len(PIECES[self.kind])):
            cols = [c for c, _ in PIECES[self.kind][rot]]
            for x in range(-min(cols), COLS - max(cols)):
                score = self.evaluate_action(rot, x)
                if score is not None:
                    res.append((score, rot, x))
        # 同分时优先靠近中间列，避免总是贴着右墙堆叠
        center = (COLS - 1) / 2.0
        res.sort(key=lambda t: (-t[0], abs(t[2] - center), t[1], t[2]))
        return res[:top_k]

    def plan_moves(self, rot, target_x):
        """把 (目标旋转态, 目标列) 翻译成实际可执行的微操作序列。"""
        ops = ["rotate"] * ((rot - self.rot) % len(PIECES[self.kind]))
        ops += ["right" if target_x > self.x else "left"] * abs(target_x - self.x)
        return ops


def _rows_to_bits(board):
    """把字符棋盘转成每行一个整数的位棋盘（第 c 位为 1 表示该格已填）。"""
    rows = []
    for r in range(ROWS):
        bits = 0
        row = board[r]
        for c in range(COLS):
            if row[c] != " ":
                bits |= 1 << c
        rows.append(bits)
    return rows


def _heights_from_rows(rows):
    """每列最高填充块所在行号；整列为空记 ROWS。"""
    heights = [ROWS] * COLS
    for r in range(ROWS):
        bits = rows[r]
        if bits:
            for c in range(COLS):
                if heights[c] == ROWS and (bits >> c) & 1:
                    heights[c] = r
    return heights


def _drop_on(rows, heights, kind, rot, x):
    """在位棋盘上把方块从顶部落下并消行，返回 (新棋盘, 消行数, 落点高度) 或 None。"""
    cells = PIECES[kind][rot]
    y = ROWS
    for cx, cy in cells:
        col = x + cx
        if col < 0 or col >= COLS:
            return None
        limit = heights[col] - 1 - cy
        if limit < y:
            y = limit
    if y < 0:
        return None
    new_rows = list(rows)
    landing = []
    for cx, cy in cells:
        nr = y + cy
        new_rows[nr] |= 1 << (x + cx)
        landing.append(nr)
    cleared_rows = {r for r in landing if new_rows[r] == FULL}
    cleared = len(cleared_rows)
    landing_height = ROWS - (min(landing) + max(landing)) / 2.0
    if cleared:
        new_rows = [r for i, r in enumerate(new_rows) if i not in cleared_rows]
        new_rows = [0] * cleared + new_rows
    return new_rows, cleared, landing_height


def _score_rows(rows, cleared, landing_height):
    """El-Tetris 六特征打分：落点高度、消行数、行列变化、空洞、井深。"""
    row_trans = sum(((r ^ (r << 1)) & ROW_TRANS_MASK).bit_count() for r in rows)
    col_trans = rows[0].bit_count() + rows[-1].bit_count()
    prev = rows[0]
    for r in rows[1:]:
        col_trans += (r ^ prev).bit_count()
        prev = r
    holes_mask = 0
    seen = 0
    for r in rows:
        holes_mask |= seen & (~r & FULL)
        seen |= r
    holes = holes_mask.bit_count()
    wells = 0
    run = [0] * COLS
    top_bit = 1 << (COLS - 1)
    for r in rows:
        empty = ~r & FULL
        left_ok = ((r << 1) | 1) & FULL
        right_ok = (r >> 1) | top_bit
        wm = empty & left_ok & right_ok
        for c in range(COLS):
            if (wm >> c) & 1:
                run[c] += 1
                wells += run[c]
            else:
                run[c] = 0
    return (W_LANDING * landing_height + W_ROWS * cleared + W_ROW_TRANS * row_trans
            + W_COL_TRANS * col_trans + W_HOLES * holes + W_WELLS * wells)
