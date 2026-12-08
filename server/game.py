# -*- coding: utf-8 -*-
"""五子棋（连珠）规则与胜负判定（服务器裁定）。

采用正式连珠（Renju）规则：

* 黑棋必须正好五连才能获胜；
* 黑棋禁手：长连（六子及以上）、四四、三三，走出即判负；
* 白棋不受限制，五连、长连、双活三、双活四都算获胜；
* 五连优先于禁手：黑棋落子同时成五与形成禁手时，仍判黑胜（RIF 9.2）。

判定完全由服务器完成，客户端只渲染 ``snapshot()`` 的结果。
"""
from common.protocol import BLACK, BOARD_SIZE, EMPTY, WHITE

# 横、竖、主对角线、副对角线
DIRECTIONS = ((0, 1), (1, 0), (1, 1), (1, -1))

# 判定结果文字（服务器与测试共用）
REASON_FIVE = "五连获胜"
REASON_WHITE_OVERLINE = "白棋长连获胜"
REASON_WHITE_DOUBLE_FOUR = "白棋双活四获胜"
REASON_WHITE_DOUBLE_THREE = "白棋双活三获胜"
REASON_BLACK_OVERLINE = "黑棋长连禁手判负"
REASON_BLACK_DOUBLE_FOUR = "黑棋四四禁手判负"
REASON_BLACK_DOUBLE_THREE = "黑棋三三禁手判负"
REASON_DRAW_FULL = "棋盘已满"
REASON_RESIGN = "对手认输"
REASON_DISCONNECT = "对手掉线"

# 横幅文字中的全角空格，用于让各字段占据固定的展示宽度。
FULLWIDTH_SPACE = "\u3000"

# 一着棋最多影响以落点为中心、半径 4 的直线范围：
# 五连窗口、补成五连的落点、补成活四的落点都在这个范围内。
REACH = 4


def _in_bounds(row, col):
    return 0 <= row < BOARD_SIZE and 0 <= col < BOARD_SIZE


class MoveError(Exception):
    """非法落子。"""


class GomokuGame:
    """一局五子棋。seat 0/1 是固定席位，黑白颜色每局轮换。"""

    def __init__(self, black_seat, serial):
        self.board = [[EMPTY] * BOARD_SIZE for _ in range(BOARD_SIZE)]
        self.black_seat = black_seat
        self.serial = serial          # 房间内第几局
        self.turn = BLACK             # 黑棋先行
        self.moves = []               # [(row, col, stone), ...]
        self.last_move = None
        self.winner = 0               # 0=进行中 1=黑胜 2=白胜 3=平局
        self.win_line = []            # 构成五连/长连的坐标
        self.win_kind = ""            # five / overline / double_four / double_three / foul
        self.win_groups = []          # 成五、双活四或双活三的棋形分组
        self.reason = ""
        self.settled = False          # 积分是否已结算
        self.foul = None              # 黑棋禁手详情（无禁手时为 None）
        self.forfeit_seat = None      # 认输或掉线判负的席位
        self.forfeit_kind = ""        # resign / disconnect
        self._forbidden_cache = None  # 当前局面下黑棋禁手点缓存

    @property
    def finished(self):
        return self.winner != 0

    def stone_of(self, seat):
        return BLACK if seat == self.black_seat else WHITE

    # ==================== 落子与判定 ====================

    def apply_move(self, seat, row, col):
        """校验并落子；非法落子抛出 MoveError。

        禁手不是“非法落子”：黑棋走出禁手仍然落子，但立即判负。
        """
        if self.finished:
            raise MoveError("对局已结束")
        if seat not in (0, 1):
            raise MoveError("席位非法")
        if self.stone_of(seat) != self.turn:
            raise MoveError("还没轮到你落子")
        if not _in_bounds(row, col):
            raise MoveError("落子位置超出棋盘")
        if self.board[row][col] != EMPTY:
            raise MoveError("该位置已有棋子")

        stone = self.turn
        self.board[row][col] = stone
        self.moves.append((row, col, stone))
        self.last_move = (row, col)
        self._forbidden_cache = None

        if stone == BLACK:
            self._judge_black(row, col)
        else:
            self._judge_white(row, col)

        if not self.finished and len(self.moves) >= BOARD_SIZE * BOARD_SIZE:
            self.winner = 3
            self.reason = REASON_DRAW_FULL
            self.win_kind = "draw_full"
        if not self.finished:
            self.turn = WHITE if self.turn == BLACK else BLACK

    def forfeit(self, seat, reason, kind="resign"):
        """该席位判负（认输或掉线）；对局已结束时不做处理。"""
        if self.finished:
            return
        self.winner = self.stone_of(1 - seat)
        self.reason = reason
        self.forfeit_seat = seat
        self.forfeit_kind = kind

    # ==================== 黑棋规则 ====================

    def _judge_black(self, row, col):
        """黑棋：正好五连获胜，否则检查长连、四四、三三禁手。"""
        five = self._five_line(row, col, BLACK)
        if five:
            # 五连优先：即使同时形成长连/四四/三三，也判黑胜。
            self._win(BLACK, REASON_FIVE, five, "five")
            return

        overline = self._overline_line(row, col, BLACK)
        if overline:
            self._lose_by_foul("overline", REASON_BLACK_OVERLINE,
                               "长连禁手", [overline])
            return

        fours = self._fours(row, col, BLACK)
        if len(fours) >= 2:
            self._lose_by_foul("double_four", REASON_BLACK_DOUBLE_FOUR,
                               "四四禁手", self._sorted_groups(fours))
            return

        threes = self._threes(row, col, {(row, col)}, BLACK)
        if len(threes) >= 2:
            self._lose_by_foul("double_three", REASON_BLACK_DOUBLE_THREE,
                               "三三禁手", self._sorted_groups(threes))

    # ==================== 白棋规则 ====================

    def _judge_white(self, row, col):
        """白棋无禁手：五连、长连、双活四或双活三都获胜。"""
        line = self._at_least_five_line(row, col, WHITE)
        if line:
            if len(line) == 5:
                self._win(WHITE, REASON_FIVE, line, "five")
            else:
                self._win(WHITE, REASON_WHITE_OVERLINE, line, "overline")
            return

        live_fours = self._live_fours(row, col, WHITE)
        if len(live_fours) >= 2:
            groups = self._sorted_groups(live_fours)
            self._win(WHITE, REASON_WHITE_DOUBLE_FOUR,
                      self._flatten_groups(groups), "double_four", groups)
            return

        threes = self._threes(row, col, set(), WHITE)
        if len(threes) >= 2:
            groups = self._sorted_groups(threes)
            self._win(WHITE, REASON_WHITE_DOUBLE_THREE,
                      self._flatten_groups(groups), "double_three", groups)

    # ==================== 结果记录 ====================

    def _win(self, stone, reason, line, kind="five", groups=None):
        self.winner = stone
        self.reason = reason
        self.win_kind = kind
        self.win_line = list(line)
        self.win_groups = ([list(group) for group in groups]
                           if groups is not None else [list(line)])

    @staticmethod
    def _flatten_groups(groups):
        """把多个棋形分组整理为去重后的坐标序列。"""
        points = []
        seen = set()
        for group in groups:
            for point in group:
                point = tuple(point)
                if point not in seen:
                    seen.add(point)
                    points.append([point[0], point[1]])
        return points

    def _lose_by_foul(self, kind, reason, label, groups):
        """黑棋禁手：落子有效，但立即判白胜。"""
        self.winner = WHITE
        self.reason = reason
        self.win_kind = "foul"
        self.win_line = []
        self.win_groups = [[list(point) for point in group] for group in groups]
        points = []
        seen = set()
        for group in groups:
            for point in group:
                if point not in seen:
                    seen.add(point)
                    points.append([point[0], point[1]])
        self.foul = {
            "type": kind,
            "label": label,
            "lines": [[[r, c] for r, c in group] for group in groups],
            "points": points,
        }

    @staticmethod
    def _sorted_groups(groups):
        """把坐标集合整理成稳定的坐标序列，便于客户端绘制与测试断言。"""
        ordered = []
        for group in groups:
            ordered.append(sorted(tuple(p) for p in group))
        ordered.sort(key=lambda group: (group[0], group[-1]))
        return ordered

    # ==================== 棋形枚举 ====================

    @staticmethod
    def _line_cells(row, col, dr, dc, reach=REACH):
        """落点所在直线 reach 范围内的空交叉点。"""
        cells = []
        for step in range(-reach, reach + 1):
            if step == 0:
                continue
            r, c = row + dr * step, col + dc * step
            if _in_bounds(r, c):
                cells.append((r, c))
        return cells

    def _contiguous(self, row, col, stone, dr, dc):
        """从 (row, col) 沿一个方向向两侧延伸的连续同色棋子。"""
        cells = [(row, col)]
        r, c = row + dr, col + dc
        while _in_bounds(r, c) and self.board[r][c] == stone:
            cells.append((r, c))
            r, c = r + dr, c + dc
        r, c = row - dr, col - dc
        while _in_bounds(r, c) and self.board[r][c] == stone:
            cells.insert(0, (r, c))
            r, c = r - dr, c - dc
        return cells

    def _five_line(self, row, col, stone):
        """正好五连的坐标；长连不算五连。"""
        for dr, dc in DIRECTIONS:
            line = self._contiguous(row, col, stone, dr, dc)
            if len(line) == 5:
                return line
        return []

    def _at_least_five_line(self, row, col, stone):
        """五连或长连（白棋使用）。"""
        for dr, dc in DIRECTIONS:
            line = self._contiguous(row, col, stone, dr, dc)
            if len(line) >= 5:
                return line
        return []

    def _overline_line(self, row, col, stone):
        """长连（六子及以上）的坐标。"""
        for dr, dc in DIRECTIONS:
            line = self._contiguous(row, col, stone, dr, dc)
            if len(line) >= 6:
                return line
        return []

    def _ends_open_and_empty(self, line, dr, dc):
        """一条连续棋形两端是否都是棋盘内的空点（活四的必要条件）。"""
        ordered = sorted(line, key=lambda p: p[0] * dr + p[1] * dc)
        first, last = ordered[0], ordered[-1]
        before = (first[0] - dr, first[1] - dc)
        after = (last[0] + dr, last[1] + dc)
        return (_in_bounds(*before) and _in_bounds(*after)
                and self.board[before[0]][before[1]] == EMPTY
                and self.board[after[0]][after[1]] == EMPTY)

    def _four_completions(self, row, col, stone):
        """枚举落子后各个“四”及其成五点。

        一个“四”是四颗同色棋子，只需再落一子就能正好成五；返回
        ``{四颗棋子的坐标集合: 成五点集合}``。活四有两个成五点，冲四只有一个。
        """
        completions = {}
        for dr, dc in DIRECTIONS:
            for er, ec in self._line_cells(row, col, dr, dc):
                if self.board[er][ec] != EMPTY:
                    continue
                self.board[er][ec] = stone
                try:
                    line = self._contiguous(row, col, stone, dr, dc)
                    if len(line) == 5 and (er, ec) in line:
                        group = frozenset(line) - {(er, ec)}
                        completions.setdefault(group, set()).add((er, ec))
                finally:
                    self.board[er][ec] = EMPTY
        return completions

    def _fours(self, row, col, stone=BLACK):
        """落子后形成的“四”的集合（活四与冲四都算）。"""
        return set(self._four_completions(row, col, stone))

    def _live_fours(self, row, col, stone=BLACK):
        """落子后形成的“活四”的集合（必须有两个成五点）。"""
        return {group for group, points
                in self._four_completions(row, col, stone).items()
                if len(points) >= 2}

    def _threes(self, row, col, seen=None, stone=BLACK):
        """落子后形成的“活三”集合。

        一个“三”是三颗同色棋子，只需再落一子就能形成活四。黑棋的补点
        本身也必须是合法落点（不能是黑棋禁手），否则这个三是“假三”，
        不计入三三禁手（RIF 9.3）；白棋无禁手，补点全部计入。
        """
        if seen is None:
            seen = set()
        threes = set()
        for dr, dc in DIRECTIONS:
            for er, ec in self._line_cells(row, col, dr, dc):
                if self.board[er][ec] != EMPTY:
                    continue
                self.board[er][ec] = stone
                try:
                    line = self._contiguous(row, col, stone, dr, dc)
                    open_four = (len(line) == 4 and (er, ec) in line
                                 and self._ends_open_and_empty(line, dr, dc))
                    group = frozenset(line) - {(er, ec)} if open_four else None
                finally:
                    self.board[er][ec] = EMPTY
                if group is None:
                    continue
                if stone == BLACK and self._is_forbidden_point(er, ec, seen):
                    continue
                threes.add(group)
        return threes

    # ==================== 禁手判定 ====================

    def is_forbidden_point(self, row, col):
        """判断黑棋在空点落子是否为禁手（供规则测试与落子一致性校验）。"""
        if self.finished or not _in_bounds(row, col):
            return False
        if self.board[row][col] != EMPTY:
            return False
        return self._is_forbidden_point(row, col, set())

    def _is_forbidden_point(self, row, col, seen):
        """递归判断黑棋落子是否触发长连/四四/三三禁手。

        ``seen`` 记录正在判定的落点，用于打破“补成活四的落点又依赖原落点”
        造成的循环；循环处按“合法”处理，这与连珠规则中的判定惯例一致。
        """
        if not _in_bounds(row, col) or self.board[row][col] != EMPTY:
            return False
        if (row, col) in seen:
            return False

        self.board[row][col] = BLACK
        try:
            if self._five_line(row, col, BLACK):
                return False          # 成五优先，永远合法
            if self._overline_line(row, col, BLACK):
                return True
            if len(self._fours(row, col)) >= 2:
                return True
            if len(self._threes(row, col, seen | {(row, col)})) >= 2:
                return True
            return False
        finally:
            self.board[row][col] = EMPTY

    def forbidden_points(self):
        """当前局面下黑棋的所有禁手点（供规则测试与服务器判定使用）。

        客户端不再展示禁手提示点；此方法保留给规则查询和落子一致性测试。
        只有轮到黑棋且棋盘上至少有两颗黑子时才可能形成三三/四四/长连；
        其余情况直接返回空列表。结果按当前局面缓存，落子后失效。
        """
        if self.finished or self.turn != BLACK:
            return []
        if self._forbidden_cache is not None:
            return [list(p) for p in self._forbidden_cache]

        black_count = sum(
            1 for r in range(BOARD_SIZE) for c in range(BOARD_SIZE)
            if self.board[r][c] == BLACK)
        if black_count < 2:
            self._forbidden_cache = []
            return []

        candidates = set()
        for r in range(BOARD_SIZE):
            for c in range(BOARD_SIZE):
                if self.board[r][c] != BLACK:
                    continue
                for dr, dc in DIRECTIONS:
                    for er, ec in self._line_cells(r, c, dr, dc):
                        if self.board[er][ec] == EMPTY:
                            candidates.add((er, ec))
        points = []
        for row, col in sorted(candidates):
            if self._is_forbidden_point(row, col, set()):
                points.append((row, col))
        self._forbidden_cache = points
        return [list(p) for p in points]

    # ==================== 终局结果 ====================

    @staticmethod
    def _side_text(stone):
        return "黑" if stone == BLACK else "白"

    def result_info(self):
        """终局结果：横幅文字、闪烁目标以及结算类型。

        客户端只渲染本结构，不在客户端推断胜负或自行拼装横幅。
        """
        if not self.finished:
            return None
        if self.winner == 3:
            if self.reason == REASON_DRAW_FULL:
                banner = ("平局" + FULLWIDTH_SPACE * 3 + "满盘"
                          + FULLWIDTH_SPACE * 2)
                kind = "draw_full"
            else:
                banner = ("平局" + FULLWIDTH_SPACE * 2 + "握手言和"
                          + FULLWIDTH_SPACE)
                kind = "draw"
            points = [list(self.last_move)] if self.last_move else []
            return {"banner": banner, "kind": kind, "shape": kind,
                    "points": points, "side": None}

        if self.foul:
            points = [list(point) for point in self.foul.get("points") or []]
            return {"banner": "黑子%s%s判负" % (FULLWIDTH_SPACE,
                                              self.foul.get("label") or "禁手"),
                    "kind": "foul", "shape": self.foul.get("type") or "foul",
                    "points": points, "side": "black"}

        if self.forfeit_seat is not None:
            loser = self.stone_of(self.forfeit_seat)
            winner = self.stone_of(1 - self.forfeit_seat)
            word = "认输" if self.forfeit_kind == "resign" else "掉线"
            banner = "%s子%s%s%s子获胜" % (
                self._side_text(loser), word,
                FULLWIDTH_SPACE, self._side_text(winner))
            points = [[r, c] for r in range(BOARD_SIZE)
                      for c in range(BOARD_SIZE) if self.board[r][c] == loser]
            return {"banner": banner, "kind": self.forfeit_kind or "resign",
                    "shape": "forfeit", "points": points,
                    "side": "black" if loser == BLACK else "white"}

        side = self._side_text(self.winner)
        labels = {"five": "五连珠", "overline": "长连",
                  "double_four": "双活四", "double_three": "双活三"}
        label = labels.get(self.win_kind, "五连珠")
        # 三字棋形的两侧各留一个全角空格；两字棋形在右侧补一个，
        # 使「黑子　五连珠　获胜」「白子　长连　　获胜」等横幅对齐。
        banner = "%s子%s%s%s%s获胜" % (
            side, FULLWIDTH_SPACE, label,
            FULLWIDTH_SPACE if len(label) == 2 else "",
            FULLWIDTH_SPACE)
        if self.win_kind in ("double_four", "double_three"):
            points = self._flatten_groups(self.win_groups)
        else:
            points = [list(point) for point in self.win_line]
        return {"banner": banner, "kind": "win", "shape": self.win_kind,
                "points": points, "side": "black" if self.winner == BLACK else "white"}

    # ==================== 快照 ====================

    def snapshot(self):
        """导出给客户端渲染的对局快照。"""
        return {
            "board": self.board,
            "turn": self.turn,
            "black_seat": self.black_seat,
            "serial": self.serial,
            "last_move": list(self.last_move) if self.last_move else None,
            "winner": self.winner,
            "win_line": [list(p) for p in self.win_line],
            "moves": len(self.moves),
            "reason": self.reason,
            "finished": self.finished,
            "foul": self.foul,
            "result": self.result_info(),
            # 禁手点仍在服务器计算，但不再下发给客户端作提示落点；
            # 所有空点都以同样的悬停样式显示。
            "forbidden": [],
        }
