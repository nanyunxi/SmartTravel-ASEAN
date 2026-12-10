"""运维脚本包。

作为包存在是必要的：容器入口用 `python -m scripts.entrypoint` 启动，
没有 `__init__.py` 时 `-m` 在部分环境下无法解析为包（Python 3.11 对命名空间包的
行为依赖工作目录，容器里 WORKDIR=/app 时能跑，但显式声明更稳）。
"""
