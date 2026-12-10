# FIX-19：SSE 断开路径的真实集成验证（P0）

> 对应提示词：`docs/design/后端遗留修复提示词集_v1.0.md` → FIX-19
> 基线提交：`a744fd9`

## 一、结论先说

1. **补上了真实运行时验证**：新增 `server/tests/test_fix19_sse_disconnect.py`（5 条用例），
   真的把 `POST /conversations/{id}/messages` 的 SSE 生成器跑起来、读到指定事件后断开，
   再回查数据库。原有 8 条源码守卫用例**全部保留**，两者分工见下。
2. **验证过程中发现并修复了一个真实缺陷**（提示词未列出，实测才暴露）：
   `aclose()` 断开时，`AgentFSM.run` 的 `finally` 里 `_fsm_context.reset(token)` 抛
   `ValueError`，被 asyncio 记成 `Task exception was never retrieved`。
   已修（`app/agent/fsm.py`），并加断言防止回归。
3. **反向验证通过**：把 `rollback()` 改成 `commit()` 后，新用例 **2 条变红**并给出精确原因；
   还原后 **5 条全绿**。实测记录见第五节。
4. **反向验证也纠正了一处"看起来对、其实恒真"的断言**：详见第四节，这是本次最有价值的发现。

## 二、改动清单

| 文件 | 改动 |
|---|---|
| `server/tests/test_fix19_sse_disconnect.py` | **新增**，5 条用例 |
| `server/app/agent/fsm.py` | 修复断开路径 contextvar reset 抛 `ValueError` |
| `server/README.md` | 测试计数 359→364、无 PG 计数 351/8→352/12，补 FIX-19 说明 |
| `server/tests/test_fix12_sse_commit.py` | **未改动**（按提示词要求保留源码守卫） |

## 三、两条断开路径的覆盖

| # | 用例 | 路径 | 断言 |
|---|---|---|---|
| a | `test_aclose_keeps_user_message_and_drops_partial_assistant` | `gen.aclose()` → `GeneratorExit` | 用户消息在、无 assistant、断开期无未取回异常 |
| b | `test_cancel_keeps_user_message_and_drops_partial_assistant` | `task.cancel()` → `CancelledError` | 同上，且先断言"确实在流中途" |
| c | `test_disconnect_after_done_rolls_back_second_segment` | 收到 `done` 后断开 | 第二段（含 audit trace）确实被回滚 |
| d | `test_normal_completion_persists_assistant_message` | 不中断读完 | 对照组：assistant **必须**落库 |
| e | `test_stream_db_commits_first_segment_then_rolls_back_second` | `FakeSession` 记录调用序列 | 第一段 commit 发生、断开后 rollback 且不再 commit |

关于 b：`fsm.run` 对规则轮次只需十几毫秒，直接 `cancel()` 很可能赶在流结束之后
（此时任务已正常完成，`cancel()` 返回 `False`，测的就不是断开路径了）。
因此用例 b 在 EXTRACT 阶段插入可控阻塞点，并显式断言 `not task.done()`。

关于 c 和 d：没有 d 这条对照，"assistant 不存在"可能只是因为 assistant 从来不落库。
c/d 互为对照，证明断言确实在区分两条路径。

## 四、反向验证暴露的问题（重要）

按验收要求做"把 rollback 改成 commit"的变异测试时，**第一次结果不符合预期**：

```
..F.F    ← 只有 2 条红，a/b 两条"中途断开"用例仍然是绿的
```

原因：`run_stream` 里的 assistant 消息是在**流末尾**才 `append_message` 的。
客户端在第 2~3 个事件就断开时，assistant 消息**压根还没写入**，
所以"断言 assistant 不存在"在那个时点**恒真**——把 rollback 改成 commit 也照样通过。

这正是提示词里担心的"恒真测试"。修正方式：新增用例 c，把断开点移到 `done` **之后**。
此时 `run_stream` 的 done 分支已经 `db.add(AuditLog(...))` + `flush()`（进事务、未 commit），
`gen()` 的 else 分支还没执行。于是：

- 正确实现（rollback）→ audit 被丢弃，库里查不到 `agent_trace`；
- 错误实现（commit）→ audit 落库，用例 c 失败。

用例 e 同理，从"调用序列"角度守卫同一条语义。

## 五、反向验证实测记录

### 5.1 变异内容

`server/app/api/v1/chat.py` 的 `gen()`，两处 `stream_db.rollback()` 改为 `stream_db.commit()`：

```diff
  except (asyncio.CancelledError, GeneratorExit):
-     stream_db.rollback()
+     stream_db.commit()   # MUTATION: rollback->commit
      chat_svc.clear_stream_log(conv_id)
      raise
  except Exception:
-     stream_db.rollback()
+     stream_db.commit()   # MUTATION: rollback->commit
      raise
```

### 5.2 变异后（必须变红 → 实际变红）

```
$ python -m pytest tests/test_fix19_sse_disconnect.py -p no:warnings --tb=line
..F.F                                                                    [100%]
================================== FAILURES ===================================
...test_fix19_sse_disconnect.py:284: AssertionError: 第二段未被回滚：done 分支 flush 的
    audit 记录落库了（rollback 被改成了 commit？），实际 audit=['agent_trace']
...test_fix19_sse_disconnect.py:375: AssertionError: 断开路径必须 rollback 第二段
=========================== short test summary info ============================
FAILED tests/test_fix19_sse_disconnect.py::test_disconnect_after_done_rolls_back_second_segment
FAILED tests/test_fix19_sse_disconnect.py::test_stream_db_commits_first_segment_then_rolls_back_second
2 failed, 3 passed in 2.69s
```

### 5.3 还原后（必须全绿 → 实际全绿）

```
$ python -m pytest tests/test_fix19_sse_disconnect.py -q
.....                                                                    [100%]
5 passed in 2.64s
```

### 5.4 全量回归

```
$ python -m pytest tests -q
364 passed in 10.62s          # 基线 359 + 新增 5

$ python -m ruff check app tests
All checks passed!
```

> 注：`a`/`b` 两条"中途断开"用例在变异下仍为绿，这是**符合预期**的——
> 它们验证的是"断开后用户消息没被回滚"，而把 rollback 改成 commit 不会破坏这一点。
> 对 rollback/commit 的敏感性由 c/e 两条负责。

## 六、顺带修复的真实缺陷

**现象**：`aclose()` 断开后，事件循环的 asyncgen finalizer 在**另一个 Context** 里执行
`AgentFSM.run` 的 `finally`，`_fsm_context.reset(token)` 抛
`ValueError: Token was created in a different Context`，被 asyncio 记为
`Task exception was never retrieved`。

**为什么之前没被发现**：现有 8 条用例全是 `inspect.getsource` 源码断言，从不真正断开流。

**修复**（`app/agent/fsm.py`）：

```python
finally:
    try:
        _fsm_context.reset(_ctx_token)
    except ValueError:
        # 断开时生成器被孤儿化，finalizer 在另一个 Context 执行本段；
        # 直接置回默认值即可（ContextVar 是 per-Context 的，不会污染其他请求）。
        _fsm_context.set(None)
```

**验证**：用例 a 显式捕获 `loop.set_exception_handler` 里的未取回异常并断言为空。
修复前该断言失败，修复后通过（实测：修复前 `errors after gc: [ValueError...]`，
修复后 `errors after gc: []`）。

## 七、环境与复现

```powershell
cd server
$env:APP_SECRET   = "dev-secret-for-local-testing-32bytes"
$env:DATABASE_URL = (python scripts/dev_pg.py url)     # 需先 python scripts/dev_pg.py up
$env:REDIS_URL    = "redis://localhost:6379/0"

python -m pytest tests/test_fix19_sse_disconnect.py -v
python -m pytest tests -q
python -m ruff check app tests
```

无 PG 时：`352 passed, 12 skipped`（新增用例里 4 条 DB 用例跳过，`FakeSession` 那条仍执行）。

## 八、遗留与说明

1. **`done` 之后断开时，`sessions.commit_state` 的写入也会被回滚**。
   这是两段式提交的既定语义（第二段整体回滚），不是缺陷；但它意味着
   "客户端收到 done 后立刻断网"会让本轮的 `active_state` / `ask_round` 不落库。
   如需保留，应把状态提交移进第一段或改成独立事务——**这属于设计决策，本次未改**，
   仅在此记录，建议单独立项评估。
2. 用例 a/b 的"中途断开"断言（assistant 不存在）在当轮恒真，已由 c/e 补上敏感性；
   保留它们是因为它们分别覆盖 `GeneratorExit` 与 `CancelledError` 两条**代码分支**
   （c 走的是 `GeneratorExit`，但断开点在 done 之后，分支覆盖与 a/b 不完全等价）。
3. 本次只做 FIX-19。FIX-20~25 未触碰。
