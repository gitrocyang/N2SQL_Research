# 第二轮独立基线复跑

基线：`9d07746e2f73f25d1a8f2c14c74f93d559bfe95b`。从该提交导出到独立目录，未切换工作树。Python 3.12.16；锁定 SQLGlot 30.41.0 和干净 Wheel 的 30.27.0 分开实际执行，附原始输出（仅脱敏环境路径）。

| 项目 | 实测 |
| --- | --- |
| 锁环境工程检查 | 29 项通过，Ruff 通过，mypy 8 文件无问题；0.1.0 Wheel 构建成功 |
| 干净安装与示例 | 安装包从虚拟环境导入，Vanna 不存在；SQLite 示例结果 50 |
| P0-01 | PostgreSQL/MySQL 无参和 `:p0=12` 候选均生成成功。未接入已获准只读案上授权器，宿主链路未验证 |
| P0-02 | 三行、上限二，旧版输出两行并误报完整：`truncated=False, complete=True` |
| P0-03 | “我的销售额”命中模板；加问号触发动态分支并失去本人约束。合成替身候选证据，不等于越过宿主最终授权 |
| P1-01 | DDL 注释缺失；“销售金额合计”未命中 |
| P1-02 | 两次请求重复编码资产批次：`[1, 2, 1, 2]` |
| 留出集参考对账 | 10 表，60/60；只是标准答案对账，不是实模成绩 |
| 留出集 C 组 | 10 表，27 道正确执行、6 道正确判不支持，33/60，模型调用 0；使用已知结构计划，不计入自然语言准确率 |

## 复现

从固定提交导出到临时目录。在导出的仓库根运行：

```sh
uv sync --locked
uv run --locked pytest -q
uv run --locked ruff check .
uv run --locked mypy src/n2sql
uv build --wheel
uv venv --python 3.12 .venv-audit
uv pip install --python .venv-audit/bin/python dist/n2sql-0.1.0-py3-none-any.whl 'sqlglot==30.27.0'
env -u ANSHANG_DATA_DIR .venv-audit/bin/python -IB /path/to/repro_round1.py
env -u ANSHANG_DATA_DIR .venv/bin/python -IB /path/to/repro_round1.py
.venv-audit/bin/python -IB examples/quickstart.py
uv run --locked python -m benchmarks.evaluators.runner --adapter benchmarks.evaluators.reference:evaluate --kind reference --label 参考答案对账 --scale 10 --output /tmp/reference.json
uv run --locked python -m benchmarks.evaluators.runner --adapter benchmarks.evaluators.strategies:c --kind reference --label C --scale 10 --output /tmp/structured.json
```

观察脚本退出成功只表明运行完成。各整改须另有能在旧版失败的断言。未运行真实模型、案上授权器或原生目标数据库，本结果不能证明生产替换资格。
