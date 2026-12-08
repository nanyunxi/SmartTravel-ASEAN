# 智游东盟 后端（server/）

## 环境准备

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows
pip install -r requirements.txt -r requirements-dev.txt
```

运行时依赖在 `requirements.txt`，测试/lint 依赖在 `requirements-dev.txt`
（`pytest`、`pytest-asyncio`、`ruff`、`mypy`）。只装前者无法跑测试。

## 测试

```bash
python -m pytest tests -q
```

## Lint

```bash
ruff check app          # 配置见 ruff.toml（line-length=110，select E/F/W/I）
```

## mypy 基线（FIX-15）

不强制全量通过，仅记录基线以便后续收敛：

```bash
mypy --ignore-missing-imports app
```

> 当前基线：**未采集**。执行环境无法安装 mypy（`files.pythonhosted.org` DNS 不可达，
> 离线 wheel 缓存中亦无 mypy）。待网络可用后执行上述命令并把错误数记在此处。
> 已知影响面：SQLAlchemy 2.0 `Mapped[...]` 声明式模型与 `Session.query()` 旧式 API
> 混用，预计会有较多 `attr-defined` / `union-attr` 噪声，属预期。

## 代码风格约定

- 行宽 110；import 分组为 标准库 / 第三方 / 项目内。
- `app/agent/` 下禁止在事件循环里做同步 DB/求解重活，统一 `anyio.to_thread.run_sync`。
- LLM 调用唯一出口是 `app/llm/agent.py`（`complete()` 与 `run_extract()`），
  不要在别处直接构造模型客户端——否则会绕过熔断与并发信号量。
