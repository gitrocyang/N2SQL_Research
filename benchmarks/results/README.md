# 合成业务评测记录

题库固定种子 1729，120 道中文问题，20 类各 6 题，例题 20、开发题 40、留出题 60。同一场景的相邻变体按员工标识隔开；例题不会读测试集答案。此分割主要测参数和查询改写泛化，并非全新企业域。SQLite 测试库含 10、40、150 表，后两档增加合成干扰表。当前种子为复现而公开，不用于模型无泄漏盲测。金额以分计。

- `reference-holdout.json`：10 表留出集 60/60。Python 内存计算由独立参数化参考 SQL 对账，非引擎模型准确率。三种表规模、三个分割均对账通过，总计 360 题次；拒绝／澄清契约不是数据库执行用例。
- `structured-holdout.json`：C 结构化确定性基线覆盖 9 个有结构化输入的类别。60 题中 27 题成功执行且结果全正确，另 6 题正确标记不支持，共计 33/60。时间题仅在业务口径明确说明无行返回零时，结构化查询显式传入空集默认值 0；其他指标仍保留原 SQL 空值语义。其余是结构化基线的覆盖边界，不作为同成本模型结论。两方案返回的毫秒数是本次合成运行，不是部署性能。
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

## 原生数据库预检和独立复现

`native-preflight.json` 只记录已实际完成的环境检查。云端从隔离依赖取得 PG 16.2 与 MySQL Community 8.4.9，分别初始化独立测试目录成功，但服务器创建专用 Unix socket 时均被环境拒绝（`Operation not permitted`）。重复的 PG 窄范围授权请求没有解除限制；没有执行原生 SQL。MySQL 5.7 只通过目标语法检查，未试原生服务器。未接入外部或正式服务。

在支持私有 Unix socket 的 Linux 用户环境，提供各版本已安装的 bin 目录。Python 环境安装核心包与选定驱动（PG: `psycopg[binary]`；MySQL: `pymysql`）。测试用独立临时目录、禁用 TCP、只读执行事务，安装和管理服务不在脚本范围内。

```sh
bash scripts/benchmark_native.sh postgres /path/to/postgresql/bin /path/to/test-venv/bin/python
bash scripts/benchmark_native.sh mysql /path/to/mysql/bin /path/to/test-venv/bin/python
```

脚本覆盖结构化参数查询、宿主身份模板绑定、模型替身生成后原生聚合，以及无授权资源时拒绝四条路径；它不等价于全量原生数据集评测。

## 上下文构建与表发现消融

`context-holdout.json` 使用当前生产构建器，逐题记录 10、40、150 表规模、五种表示、发现后和全授权两种集合的字符数/UTF-8 字节数，以及标准相关表与选择结果。每档 60 题；其中 45 题有正向参考表，三档各 45/45 完整覆盖、54/54 相关表命中。干扰表是无业务描述的历史表，不代表同义或高干扰企业目录。未评价模型选择精度、模型 Token 或 SQL 准确率。150 表时 JSON 平均 2,460/63,264 字符（筛选/全授权），语义简写平均 1,214/24,796 字符。不能仅据长度断言质量胜负。

```sh
python -m benchmarks.evaluators.context_report --output /tmp/context-holdout.json
```
