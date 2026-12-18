# 合成业务评测记录

题库固定种子 1729，120 道中文问题，20 类各 6 题，例题 20、开发题 40、留出题 60。同一场景的相邻变体按员工标识隔开；例题不会读测试集答案。此分割主要测参数和查询改写泛化，并非全新企业域。SQLite 测试库含 10、40、150 表，后两档增加合成干扰表。当前种子为复现而公开，不用于模型无泄漏盲测。金额以分计。

- `reference-holdout.json`：10 表留出集 60/60。Python 内存计算由独立参数化参考 SQL 对账，非引擎模型准确率。三种表规模、三个分割均对账通过，总计 360 题次；拒绝／澄清契约不是数据库执行用例。
- `structured-holdout.json`：C 结构化确定性基线只覆盖 4 个有结构化输入的类别。60 题中 12 题执行且结果正确，另 6 题正确标记不支持，共计 18/60；其余不支持，不作为同成本模型结论。两方案返回的毫秒数是本次合成运行，不是部署性能。
- D 端到端冒烟使用确定性模型替身：单表、宿主身份绑定、模板复用 3 条正确；仅单表调用一次替身，两类模板均零次。不能视为真实模型评测。
- 安装了 Vanna 2.0.2 的独立评测环境中，A、B 均已用一次替身模型返回候选，实际通过统一校验并在 SQLite 查出正确库存；这只证明对照接线可执行。
- A、B、D 实模准确率、Token、费用、上下文和召回消融未产出；无已获准且已验证的真实模型端点，不调用未知服务。未验证 PostgreSQL/MySQL 服务端行为；这里先核对目标方言，再转译到 SQLite 合成库运行，计算语义和能力不等同原生数据库。

## 运行

在仓库根目录和安装核心包的 Python 环境运行：

```sh
python -m unittest discover -s tests/benchmark -v
python -m benchmarks.evaluators.runner --adapter benchmarks.evaluators.reference:evaluate --kind reference --label 参考答案对账 --scale 150 --output /tmp/reference.json
python -m benchmarks.evaluators.runner --adapter benchmarks.evaluators.strategies:c --kind reference --label C --output /tmp/structured.json
```

A（Vanna）需另建评测环境安装 `benchmarks/baselines/vanna-requirements.txt`，不可加到正式依赖。经宿主授权、确认使用费用后设置 `N2SQL_BENCH_MODEL_URL`（包括兼容 API 版本前缀）、`N2SQL_BENCH_MODEL`，需要时通过环境注入 `N2SQL_BENCH_MODEL_KEY`（勿提交）。将下列方案标识替换为 `a`、`b` 或 `d`，输出保持彼此独立：

```sh
python -m benchmarks.evaluators.runner --adapter benchmarks.evaluators.strategies:a --kind live --label A --output /tmp/vanna-live.json
```

A 使用相同合成字典、规则、例题和模型接口，B 直接提示，D 经过 N2SQL 发现/上下文/模板/授权与执行。各题保留实际结果、状态、表选择、失败类与调用使用量；账单未配置时费用为空，不按猜测补值。C 需已结构化输入，所以不能把子集表现与 A/B/D 的端到端文本准确率直接比较。
