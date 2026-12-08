# -*- coding: utf-8 -*-
"""连珠规则测试：三三 / 四四 / 长连禁手、五连优先、白棋双活三 / 双活四获胜。

包含两部分：
1. 直接对 GomokuGame 落子，覆盖各种棋形；
2. 启动真实服务器，验证禁手判负会通过协议同步给双方并正确结算积分。

运行方式：
    py tests/rules_test.py
"""
import os
import subprocess
import sys
import time

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

from common.protocol import BLACK, WHITE  # noqa: E402
from server.game import (  # noqa: E402
    GomokuGame,
    REASON_BLACK_DOUBLE_FOUR,
    REASON_BLACK_DOUBLE_THREE,
    REASON_BLACK_OVERLINE,
    REASON_FIVE,
    REASON_WHITE_DOUBLE_FOUR,
    REASON_WHITE_DOUBLE_THREE,
    REASON_WHITE_OVERLINE,
)
from tests.agent import Agent  # noqa: E402

HOST = "127.0.0.1"
PORT = 9612


def make_game(black_cells=(), white_cells=(), turn=BLACK):
    """按坐标摆好棋盘，用于直接测试规则。"""
    game = GomokuGame(black_seat=0, serial=1)
    for row, col in black_cells:
        game.board[row][col] = BLACK
    for row, col in white_cells:
        game.board[row][col] = WHITE
    game.turn = turn
    return game


def play(game, row, col):
    stone = game.turn
    seat = 0 if game.stone_of(0) == stone else 1
    game.apply_move(seat, row, col)
    return game


def test_five_and_overline():
    game = make_game(black_cells=[(7, 3), (7, 4), (7, 5), (7, 6)])
    play(game, 7, 7)
    assert game.finished and game.winner == BLACK
    assert game.reason == REASON_FIVE
    assert len(game.win_line) == 5 and game.foul is None
    print("[rules] 黑棋正好五连获胜 OK")

    game = make_game(black_cells=[(7, 3), (7, 4), (7, 5), (7, 6), (7, 8)])
    play(game, 7, 7)
    assert game.finished and game.winner == WHITE
    assert game.reason == REASON_BLACK_OVERLINE
    assert game.foul and game.foul["type"] == "overline"
    assert len(game.foul["lines"][0]) == 6
    print("[rules] 黑棋长连判负 OK")

    game = make_game(white_cells=[(7, 3), (7, 4), (7, 5), (7, 6), (7, 8)],
                     turn=WHITE)
    play(game, 7, 7)
    assert game.finished and game.winner == WHITE
    assert game.reason == REASON_WHITE_OVERLINE
    assert game.foul is None
    print("[rules] 白棋长连获胜 OK")


def test_double_three():
    # 横向活三 + 纵向活三，交点 (7,7) 为三三禁手
    game = make_game(black_cells=[(7, 5), (7, 6), (5, 7), (6, 7)])
    assert game.is_forbidden_point(7, 7)
    assert [7, 7] in game.forbidden_points()
    play(game, 7, 7)
    assert game.finished and game.winner == WHITE
    assert game.reason == REASON_BLACK_DOUBLE_THREE
    assert game.foul and game.foul["type"] == "double_three"
    assert len(game.foul["lines"]) >= 2
    assert game.board[7][7] == BLACK, "禁手落子仍然落在棋盘上"
    print("[rules] 黑棋三三禁手判负 OK")


def test_double_four():
    # 横向冲四 + 纵向冲四，交点 (7,7) 为四四禁手
    game = make_game(black_cells=[(7, 4), (7, 5), (7, 6),
                                  (4, 7), (5, 7), (6, 7)])
    assert game.is_forbidden_point(7, 7)
    play(game, 7, 7)
    assert game.finished and game.winner == WHITE
    assert game.reason == REASON_BLACK_DOUBLE_FOUR
    assert game.foul and game.foul["type"] == "double_four"
    assert len(game.foul["lines"]) >= 2
    print("[rules] 黑棋四四禁手判负 OK")


def test_allowed_shapes():
    # 活四只包含一个“四”，不能误判为四四
    game = make_game(black_cells=[(7, 4), (7, 5), (7, 6)])
    play(game, 7, 7)
    assert not game.finished and game.foul is None
    assert game.turn == WHITE
    print("[rules] 活四不判四四 OK")

    # 四三（一个四 + 一个三）是合法进攻，不能判禁手
    game = make_game(black_cells=[(7, 4), (7, 5), (7, 6),
                                  (5, 7), (6, 7)])
    play(game, 7, 7)
    assert not game.finished and game.foul is None
    assert game.turn == WHITE
    print("[rules] 四三进攻合法 OK")


def test_five_priority():
    # 同时形成纵向正好五连与横向长连：五连优先，判黑胜
    game = make_game(black_cells=[(7, 3), (7, 4), (7, 5), (7, 6), (7, 8),
                                  (3, 7), (4, 7), (5, 7), (6, 7)])
    play(game, 7, 7)
    assert game.winner == BLACK
    assert game.reason == REASON_FIVE
    assert game.foul is None
    print("[rules] 五连优先于禁手 OK")


def test_white_winning_shapes():
    # 白棋摆出双活三：直接获胜，而不是按黑棋禁手判负。
    game = make_game(white_cells=[(7, 5), (7, 6), (5, 7), (6, 7)],
                     turn=WHITE)
    play(game, 7, 7)
    assert game.finished and game.winner == WHITE
    assert game.foul is None
    assert game.reason == REASON_WHITE_DOUBLE_THREE
    assert game.result_info()["banner"] == "白子\u3000双活三\u3000获胜"
    print("[rules] 白棋双活三获胜 OK")

    # 白棋摆出双活四：直接获胜。
    game = make_game(white_cells=[(7, 4), (7, 5), (7, 6),
                                  (4, 7), (5, 7), (6, 7)],
                     turn=WHITE)
    play(game, 7, 7)
    assert game.finished and game.winner == WHITE
    assert game.foul is None
    assert game.reason == REASON_WHITE_DOUBLE_FOUR
    assert game.result_info()["banner"] == "白子\u3000双活四\u3000获胜"
    print("[rules] 白棋双活四获胜 OK")


def test_forbidden_query_consistency():
    """禁手点查询结果必须与实际落子判定一致。"""
    game = make_game(black_cells=[(7, 5), (7, 6), (5, 7), (6, 7)])
    point_forbidden = game.is_forbidden_point(7, 7)
    # 服务器仍能查询禁手点，但快照不再下发提示落点。
    assert point_forbidden
    assert game.snapshot()["forbidden"] == []
    play(game, 7, 7)
    assert point_forbidden == (game.foul is not None)
    print("[rules] 禁手点查询与落子判定一致 OK")


def test_result_banners():
    """服务器生成严格对齐的终局横幅，客户端直接渲染。"""
    game = make_game(black_cells=[(7, 3), (7, 4), (7, 5), (7, 6)])
    play(game, 7, 7)
    assert game.result_info()["banner"] == "黑子\u3000五连珠\u3000获胜"

    game = make_game(white_cells=[(7, 3), (7, 4), (7, 5), (7, 6), (7, 8)],
                     turn=WHITE)
    play(game, 7, 7)
    assert game.result_info()["banner"] == "白子\u3000长连\u3000\u3000获胜"

    game = make_game(black_cells=[(7, 5), (7, 6), (5, 7), (6, 7)])
    play(game, 7, 7)
    assert game.result_info()["banner"] == "黑子\u3000三三禁手判负"

    game = make_game(black_cells=[(7, 5), (7, 6), (5, 7), (6, 7)],
                     white_cells=[(0, 0), (0, 1)], turn=BLACK)
    game.forfeit(0, "对手认输", "resign")
    info = game.result_info()
    assert info["banner"] == "黑子认输\u3000白子获胜"
    assert sorted(info["points"]) == [[5, 7], [6, 7], [7, 5], [7, 6]]
    assert all(game.board[r][c] == BLACK for r, c in info["points"])

    game = make_game(black_cells=[(7, 7)])
    game.winner = 3
    game.reason = "棋盘已满"
    game.last_move = (7, 7)
    assert game.result_info()["banner"] == "平局\u3000\u3000\u3000满盘\u3000\u3000"
    assert game.result_info()["points"] == [[7, 7]]

    game.reason = "无子可落"
    assert game.result_info()["banner"] == "平局\u3000\u3000握手言和\u3000"
    print("[rules] 终局横幅格式 OK")


def test_server_foul_settlement():
    """真实服务器：黑棋走出三三禁手，双方收到同一份终局快照并结算积分。"""
    db_path = os.path.join(BASE, "data", "rules.json")
    for suffix in ("", ".tmp"):
        try:
            os.remove(db_path + suffix)
        except OSError:
            pass
    server = subprocess.Popen(
        [sys.executable, os.path.join(BASE, "run_server.py"),
         "--port", str(PORT), "--db", db_path],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        encoding="utf-8", errors="replace")
    time.sleep(1.0)
    agents = []
    try:
        a = Agent(HOST, PORT, "禁手甲")
        b = Agent(HOST, PORT, "禁手乙")
        agents += [a, b]
        room_id = a.request("room.create", {"name": "禁手测试房"})["room_id"]
        b.request("room.join", {"room_id": room_id, "as": "player"})
        a.request("room.ready", {"ready": True})
        b.request("room.ready", {"ready": True})
        state = a.wait_state(lambda s: s["status"] == "playing")
        black_name = next(p["username"] for p in state["players"]
                          if p["stone"] == BLACK)
        black, white = (a, b) if black_name == "禁手甲" else (b, a)

        mark = a.mark()
        # 黑棋在 (7,7) 形成横竖两个活三；白棋在远处连成四子但不成五
        script = [((7, 5), (0, 0)), ((7, 6), (0, 1)), ((5, 7), (0, 2)),
                  ((6, 7), (0, 3)), ((7, 7), None)]
        for black_move, white_move in script:
            black.request("game.move", {"row": black_move[0],
                                        "col": black_move[1]})
            if white_move is not None:
                white.request("game.move", {"row": white_move[0],
                                            "col": white_move[1]})

        over = a.wait_event("game_over", since=mark)
        assert over["winner_stone"] == WHITE, over
        assert "三三禁手" in over["reason"], over
        assert over["scores"]["禁手乙"]["delta"] == 1, over["scores"]
        assert over["scores"]["禁手甲"]["delta"] == 0, over["scores"]
        state = a.wait_state(lambda s: s["status"] == "finished", since=mark)
        assert state["game"]["foul"]["type"] == "double_three"
        assert state["game"]["forbidden"] == []
        print("[rules] 服务器禁手判负/积分结算 OK")
    finally:
        for agent in agents:
            try:
                agent.close()
            except Exception:
                pass
        server.terminate()
        try:
            out = server.communicate(timeout=5)[0]
        except subprocess.TimeoutExpired:
            server.kill()
            out = ""
        if out and "Traceback" in out:
            print(out)


def main():
    test_five_and_overline()
    test_double_three()
    test_double_four()
    test_allowed_shapes()
    test_five_priority()
    test_white_winning_shapes()
    test_forbidden_query_consistency()
    test_result_banners()
    test_server_foul_settlement()
    print("\n全部连珠规则测试通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
