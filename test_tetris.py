"""俄罗斯方块核心逻辑单元测试：python -m unittest test_tetris -v"""
from __future__ import annotations

import random
import unittest

from tetris_core import COLS, ROWS, Tetris


def empty_board():
    return [[" "] * COLS for _ in range(ROWS)]


def fill_row(g, row, holes=()):
    for c in range(COLS):
        g.board[row][c] = " " if c in holes else "T"


class PieceFlowTest(unittest.TestCase):
    def test_reset_spawns_queue_of_three(self):
        g = Tetris(rng=random.Random(1))
        self.assertEqual(len(g.next_queue), 3)
        self.assertEqual(g.piece_count, 1)
        self.assertIsNotNone(g.kind)
        self.assertFalse(g.game_over)
        self.assertEqual(g.combo, -1)

    def test_hold_moves_current_and_only_once(self):
        g = Tetris(rng=random.Random(2))
        first, q = g.kind, list(g.next_queue)
        self.assertTrue(g.hold())
        self.assertEqual(g.hold_kind, first)
        self.assertEqual(g.kind, q[0])
        self.assertEqual(g.next_queue[:2], [q[1], q[2]])
        self.assertEqual(len(g.next_queue), 3)
        self.assertTrue(g.hold_used)
        # 同一块落地前不能再次暂存
        self.assertFalse(g.hold())
        self.assertEqual(g.kind, q[0])

    def test_hold_swaps_after_new_piece(self):
        g = Tetris(rng=random.Random(3))
        first = g.kind
        g.hold()
        g.hard_drop()
        self.assertFalse(g.hold_used)
        current = g.kind
        self.assertTrue(g.hold())
        self.assertEqual(g.kind, first)
        self.assertEqual(g.hold_kind, current)


class RulesTest(unittest.TestCase):
    def test_gravity_lock_clears_line(self):
        g = Tetris(rng=random.Random(4))
        g.board = empty_board()
        fill_row(g, ROWS - 1, holes=(0, 1))
        g.kind, g.rot, g.x, g.y = "O", 0, 0, 0
        self.assertTrue(g.fall())
        while g.fall():
            pass
        self.assertTrue(g.is_resting())
        cleared = g.lock()
        self.assertEqual(cleared, 1)
        self.assertEqual(g.last_cleared_rows, [ROWS - 1])
        self.assertEqual(g.score, 10)

    def test_tetris_scores_tetris_and_records_drop(self):
        g = Tetris(rng=random.Random(5))
        g.board = empty_board()
        for r in range(ROWS - 4, ROWS):
            fill_row(g, r, holes=(4,))
        g.kind, g.rot, g.x, g.y = "I", 1, 2, 0
        dist, cleared = g.hard_drop()
        self.assertEqual(cleared, 4)
        self.assertEqual(g.last_cleared_rows, [ROWS - 4, ROWS - 3, ROWS - 2, ROWS - 1])
        # 四连消 80（旧 800 的 1/10）+ 硬降每格 2 分 ÷10 取整
        self.assertEqual(g.score, 80 + dist * 2 // 10)
        kind, _cells, x, start_y, drop_dist = g.last_drop
        self.assertEqual((kind, x, start_y, drop_dist), ("I", 2, 0, dist))

    def test_combo_bonus_and_reset(self):
        g = Tetris(rng=random.Random(6))
        g.board = empty_board()
        fill_row(g, ROWS - 1, holes=(4,))
        g.kind, g.rot, g.x, g.y = "I", 1, 2, 0
        dist1, c1 = g.hard_drop()
        self.assertEqual(c1, 1)
        self.assertEqual(g.combo, 0)          # 第一次消行没有连击加成
        self.assertEqual(g.score, 10 + dist1 * 2 // 10)
        # 第二次连续消行：基础 10 + 连击 5*1*1（均为旧规则 ÷10）
        g.board = empty_board()
        fill_row(g, ROWS - 1, holes=(4,))
        g.kind, g.rot, g.x, g.y = "I", 1, 2, 0
        dist2, c2 = g.hard_drop()
        self.assertEqual(c2, 1)
        self.assertEqual(g.combo, 1)
        self.assertEqual(g.score, 10 + dist1 * 2 // 10 + 10 + 5 + dist2 * 2 // 10)
        # 未消行则连击清零
        g.board = empty_board()
        g.kind, g.rot, g.x, g.y = "O", 0, 8, 0
        _dist3, c3 = g.hard_drop()
        self.assertEqual(c3, 0)
        self.assertEqual(g.combo, -1)

    def test_wall_kick_on_rotate(self):
        g = Tetris(rng=random.Random(7))
        g.board = empty_board()
        g.kind, g.rot, g.x, g.y = "I", 1, -2, 0
        self.assertTrue(g.rotate(1))
        self.assertEqual(g.rot, 0)
        self.assertEqual(g.x, 0)

    def test_top_out_sets_game_over(self):
        g = Tetris(rng=random.Random(8))
        for r in range(ROWS):
            for c in range(1, COLS):
                g.board[r][c] = "T"
        g.kind, g.rot, g.x, g.y = "O", 0, 3, 0
        g.hard_drop()
        self.assertTrue(g.game_over)


class AiHelpersTest(unittest.TestCase):
    def test_ranked_endings_sorted_and_valid(self):
        g = Tetris(rng=random.Random(9))
        best = g.ranked_endings(6)
        self.assertEqual(len(best), 6)
        scores = [s for s, _, _ in best]
        self.assertEqual(scores, sorted(scores, reverse=True))
        for score, rot, x in best:
            self.assertAlmostEqual(score, g.evaluate_action(rot, x))

    def test_plan_moves_counts(self):
        g = Tetris(rng=random.Random(10))
        g.kind, g.rot, g.x, g.y = "T", 0, 3, 0
        self.assertEqual(g.plan_moves(2, 6), ["rotate", "rotate", "right", "right", "right"])

    def test_auto_strategy_plays_long_and_clears_lines(self):
        # 纯 Python El-Tetris 自动策略：连续落 150 块不顶死，并保持较高消行效率
        g = Tetris(rng=random.Random(11))
        placed = 0
        for _ in range(150):
            if g.game_over:
                break
            best = g.ranked_endings(1)
            self.assertTrue(best)
            _s, rot, x = best[0]
            for op in g.plan_moves(rot, x):
                if op == "rotate":
                    g.rotate(1)
                else:
                    g.move(1 if op == "right" else -1)
            g.hard_drop()
            placed += 1
        self.assertEqual(placed, 150)
        self.assertGreaterEqual(g.lines, 40)
        self.assertGreater(g.score, 0)

    def test_auto_prefers_clearing_line(self):
        g = Tetris(rng=random.Random(12))
        g.board = empty_board()
        fill_row(g, ROWS - 1, holes=(4,))
        g.kind, g.rot, g.x, g.y = "I", 1, 2, 0
        g.next_queue = ["O", "T", "S"]
        best = g.ranked_endings(1)[0]
        self.assertGreater(best[0], g.evaluate_action(1, 0))  # 消行的落点得分高于不消行的落点

    def test_high_score_record_with_time(self):
        # 最高分存档包含取得时间（24 小时制，精确到分）；旧存档用文件时间回填
        import tempfile
        from datetime import datetime
        from pathlib import Path
        from tetris import load_high_record, save_high_record
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "highscore.json"
            save_high_record(3902, "2026-12-26 23:05", p)
            self.assertEqual(load_high_record(p), (3902, "2026-12-26 23:05"))
            p.write_text('{"best": 500}', encoding="utf-8")
            best, at = load_high_record(p)
            self.assertEqual(best, 500)
            self.assertEqual(at, datetime.fromtimestamp(p.stat().st_mtime).strftime("%Y-%m-%d %H:%M"))
            save_high_record(0, "2026-12-26 23:05", p)
            self.assertEqual(load_high_record(p), (0, ""))

    def test_fixed_9_16_window(self):
        # 窗口分辨率固定为 576x1024（9:16 竖屏比例），为安卓移植预留
        from tetris import WIN_H, WIN_W
        self.assertEqual((WIN_W, WIN_H), (576, 1024))
        self.assertEqual(WIN_W * 16, WIN_H * 9)

    def test_python_comment_quips(self):
        # 点评完全由 Python 模板生成：按消行数、连击数、终局得分档位取池内文案
        from tetris import CLEAR_QUIPS, COMBO_QUIPS, OVER_QUIPS, game_over_quip, line_quip
        for cleared in (1, 2, 3, 4):
            for _ in range(5):
                self.assertIn(line_quip(cleared), CLEAR_QUIPS[cleared])
        self.assertIn(line_quip(1, combo=2), [t.format(n=3) for t in COMBO_QUIPS])
        self.assertIn(game_over_quip(99999), OVER_QUIPS[0][1])
        self.assertIn(game_over_quip(2000), OVER_QUIPS[1][1])
        self.assertIn(game_over_quip(500), OVER_QUIPS[2][1])
        self.assertIn(game_over_quip(10), OVER_QUIPS[3][1])
        a, b = line_quip(1), line_quip(1)
        self.assertNotEqual(a, b)  # 避免连续两次相同文案


if __name__ == "__main__":
    unittest.main()
