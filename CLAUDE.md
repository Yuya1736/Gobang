# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## 项目概述

计算机网络课程设计（题目 12）：Python 标准库实现的 C/S 架构五子棋网络对战系统。
一个服务器进程 + 多个 Tkinter 客户端，仅通过回环地址通信。**服务器是唯一规则裁判与状态权威**，
客户端只渲染服务器下发的完整房间快照并上报用户操作——不要在客户端实现任何规则判定或状态推断。

## 常用命令

Windows 下用 `py` 启动器（`python` 可能是应用商店占位程序）：

```bash
# 运行（先服务器后客户端，客户端可开多个）
py run_server.py                          # 默认 127.0.0.1:9527
py run_server.py --host 127.0.0.1 --port 9527 --db data/gomoku.json
py run_client.py

# 测试（每个脚本自带起停服务器，不是 pytest）
py tests/smoke_test.py                    # 全功能冒烟测试，固定端口 9611
py tests/concurrency_test.py              # 并发测试，默认 4 桌、端口 9620
py tests/concurrency_test.py --tables 8 --port 9620
# 并发测试报告写入 tests/results/concurrency_report.json

# 说明书生成（需要额外的 pillow / python-docx，非运行依赖）
py docs/make_diagrams.py
py -X utf8 docs/make_report.py            # -X utf8 避免 Windows 控制台编码问题
```

无 lint / 格式化工具配置。运行依赖仅标准库：`socket`、`threading`、`json`、`tkinter`。

## 架构

### 通信协议（common/protocol.py）

单行 JSON + `\n` 分帧，三种报文：

```
请求  {"type":"game.move","id":7,"data":{...}}
响应  {"type":"resp","id":7,"ok":true,"data":{...},"error":null}
事件  {"type":"event","event":"room_state","data":{...}}      # 无 id，服务器主动推送
```

常量（棋盘 15×15、黑白/平局=1/2/3、房间状态、60 秒重连宽限、心跳间隔）都定义在此，客户端与服务器共用。

### 服务器（server/）

- **app.py** — 并发模型：主线程 `accept`，每连接一个处理线程。`handlers` 字典按 `type` 分发；
  `AUTH_FREE` 集合里的请求免登录。业务错误抛 `ServerError`/`MoveError`，统一转成 `ok:false` 响应。
- **锁纪律（必须遵守）**：服务器锁 `self.lock` 保护 `rooms/sessions/online/conn_sessions` 四张表，
  房间锁 `room.lock` 保护房间内部状态；**加锁顺序固定为「先服务器锁，后房间锁」**。
  `_can_start` / `_start_game` / `_settle_if_needed` 等内部方法要求调用方已持有 `room.lock`。
- **状态同步**：任何状态变化都调用 `push_room()` 向每个成员推送完整快照（`room_state` 事件，
  不含聊天历史），并递增 `room.revision`；同时 `broadcast_lobby()` 推送房间列表。
  `room.create` 和 `room.join` 的响应里附带首份房间快照（`room.join` 含聊天历史）。
- **会话与断线重连**：`Session` 绑定 token，可跨 TCP 连接存活。TCP 断开只 `mark_offline()` 并保留席位；
  巡检线程每 5 秒清理超过 `GRACE_SECONDS`(60s) 未重连的会话。`_destroy_session` 负责退出房间、
  对局中判负、结算、清理表项。`resume` 请求凭 token 绑定新连接并返回房间快照。
- **结算**：`_settle_if_needed` 用 `game.settled` 保证每局只结算一次；积分规则为胜 +1、平/负 +0。
- **room.py** — 2 个玩家席位 + 观战者 + 当前对局 + 聊天。席位号始终连续 0..n-1；
  `remove_member` 移除玩家后会重排席位并清空当前对局。`status` 由 `game` 推导，不单独存储。
  `game_serial` 决定下一局执黑席位（奇数局 0 号执黑，偶数局 1 号执黑）。
- **game.py** — `GomokuGame` 负责落子校验、轮流、五连/平局/认输判定；`snapshot()` 生成客户端渲染数据。
- **session.py** — `send()` 用 `send_lock` 串行化同一连接的写操作（服务器多线程会并发推送）。
- **database.py** — 整个 JSON 文件的原子写回（临时文件 + `os.replace`），PBKDF2-HMAC-SHA256 加盐。
  **同一数据文件只能由一个服务器进程使用**，多进程会互相覆盖。

### 客户端（client/）

- **net.py — `NetClient`**：接收线程把带 `id` 的响应交给阻塞等待的 `request()`，其余事件放入
  `events` 队列；断线时放入哨兵事件 `{"type":"__disconnected__"}` 并唤醒所有等待者；
  心跳线程每 `HEARTBEAT_INTERVAL` 发 `ping`。
- **ui.py — Tkinter**：`GomokuApp` 管理连接、视图切换（LoginView / LobbyView / RoomView）与事件。
  **Tk 只能在主线程操作**：所有后台请求回调和服务器事件都经 `ui_queue`，由 `_pump()` 每 50ms 在主线程消费。
  房间视图按 `room_id` 复用，收到 `room_state` 时 `apply()` 整屏重绘。
- 客户端配置（host/port/username/token）保存在 `~/.gomoku_client.json`，启动时用保存的 token 自动
  `resume`；连接断开后在 `RECONNECT_SECONDS`(45s) 内反复重连，失败则回到登录页。

## 改动时的注意事项

- **协议变更需同时改三处**：`common/protocol.py`、`server/app.py` 的 handlers、`client/net.py`/`client/ui.py`。
  测试脚本 `tests/agent.py` 也依赖协议，改请求/事件格式时同步检查 `tests/`。
- 新增服务器请求：在 `GameServer.handlers` 注册，并确认是否需要加入 `AUTH_FREE`；
  参数校验统一用 `_text` / `_int`，业务错误抛 `ServerError`。
- 状态变化后必须 `push_room(room)`，否则客户端不会刷新；跨房间广播用 `broadcast_lobby()`。
- **`.bat` 批处理文件是 GBK 编码 + CRLF**，用于 cmd.exe；用 UTF-8 编辑器改写会让中文提示乱码，
  修改时保持原编码。
- 重置所有账号与积分：删除 `data/gomoku.json`。`data/gomoku.json` 是运行数据，可能出现在 git 状态中。
- 文档内容（正文、截图、架构/时序图）由 `docs/make_report.py` 和 `docs/make_diagrams.py` 生成，
  `docs/_template.docx` 是版式模板；改设计描述时优先改生成脚本而非直接编辑 .docx。

## 测试辅助

`tests/agent.py` 的 `Agent` 是测试用无界面客户端：内部线程持续消费事件流，提供
`request()`、`wait_state(predicate, since)`、`wait_event(name, since)`、`mark()`、`disconnect()`
（直接关 socket 模拟掉线）等原语。`tests/demo_client.py`、`demo_launch.py`、`capture_window.py`
仅用于自动截图演示（默认端口 9600），不属于正常运行路径。