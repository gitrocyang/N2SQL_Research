# M1：研究结论与对照方法

## 案上现有基线

- [Vanna 官方首页](https://vanna.ai/) 确认其托管服务已停止；[GitHub](https://github.com/vanna-ai/vanna) 标记为归档。托管停运不影响本地运行。
- [PyPI 2.0.2](https://pypi.org/project/vanna/2.0.2/) 仍可安装。实际在 Python 3.12.16 独立环境解包、阅读并调用 `vanna.legacy.base.VannaBase`；发行包标示 MIT。没有复制上游源码或为 N2SQL 选择许可证。
- 2.0 的新框架与实际使用的 legacy 路径并不相同。legacy 的 `generate_sql` 先召回 DDL、文档、例题，组装对话消息，提交模型，然后提取 SQL；`get_sql_prompt` 依据目标方言描述输出要求，动态插入候选材料和例题。提取阶段并非权限校验。PG_VectorStore 分开存取三类训练资产并计算相似度，可以替换存储而不改变提示接口。
- 宿主能力与主要比较对象是 legacy 检索、提示和提取，不是托管服务，也不是比较整个 Vanna 2.0 Agent 框架。待处理的 SQL 始终由双方共用的授权、校验、参数绑定与受控执行评测器处理。

## 纳入与舍弃

| 参考 | 可投入工程的策略 | 不直接引入 |
|---|---|---|
| [WrenAI](https://docs.getwren.ai/oss/overview/how_wrenai_works/) | 显式记录字段语义、关联和度量定义，版本随数据资产演进 | 专用语义运行平台、仪表板 |
| [DB-GPT](https://github.com/eosphoros-ai/DB-GPT/blob/main/docs/docs/getting-started/concepts/data-sources.md) | 动态收缩候选表结构，把存储适配与语义上下文分开 | Web 平台、全栈 Agent 框架 |
| [LangChain SQL agent](https://docs.langchain.com/oss/python/langchain/sql-agent)、[LlamaIndex SQL 示例](https://docs.llamaindex.ai/en/stable/examples/index_structs/struct_indices/SQLIndexDemo/) | 复杂查询允许有界反馈；明确 schema 由调用方限定 | 任意工具导航、直接给模型数据库权限、硬依赖框架 |
| [SQLCoder](https://github.com/defog-ai/sqlcoder) | 保留独立模型接口，可用同测试矩阵替换模型 | 强制特定权重，下载大型模型 |
| [DIN-SQL](https://arxiv.org/abs/2304.11015)、[MAC-SQL](https://arxiv.org/abs/2312.11242) | 把目标、范围、关联和修正分开设可观测阶段 | 让简单问题固定跑多代理、多次调用 |
| [CHESS](https://arxiv.org/abs/2405.16755)、[DAIL-SQL](https://arxiv.org/abs/2308.15363) | 对 schema filtering、样例召回、上下文长度做消融，先实现不依赖向量库的中文检索 | 将论文成绩当成本项目成绩 |
| [BIRD](https://arxiv.org/abs/2305.03111)、[Spider](https://yale-lily.github.io/spider)、[Spider 2.0](https://arxiv.org/abs/2411.07763) | 以标准结果、数据粒度、企业方言、澄清和资源成本为主，而非 SQL 可执行性 | 直接把英文竞赛题当中文企业标准答案 |

## 项目决策

1. 授权过滤在检索之前；来自调用方的资产标识不可仅以裸表名去重；关联只取明确定义。没有可信对象或口径则澄清。
2. 中文词法检索是零外部依赖的起点。已配置 Embedding 时才做向量/混合候选；记录选表与输入长度，观察干扰表规模。先给可解释合约，再比较 DDL、JSON、Markdown、精简描述及混合表达，而非一律塞满。
3. 可信参数、已验证模板和结构化计划优先。动态生成和修正均须经独立 AST 与宿主授权；限制模型预算，权限拒绝不修正。
4. A 基线使用 Vanna 2.0.2 的实际提示与 SQL 提取，可接受同一 Embedding；用内存相似度替代运行独立向量数据库，词法回退需标为不同设定。原项目的 PGVector 接入不是此基线的前提。为公平保持同模型、相同企业语义及可见资产、样例分割、重试上限。中间数据库探查默认关闭，不能给一方额外未授权的数据。
5. 成绩分开报：实际数据答案、候选生成/执行状态、澄清/拒绝、模型用量与时延。替身仅验证适配和流程，不能比较真实模型准确率或成本。

## 实际安装与可重复实验

在隔离环境安装 `benchmarks/baselines/vanna-requirements.txt`，项目根运行：

```bash
python -m unittest benchmarks.baselines.test_vanna_legacy -v
```

`VannaLegacyBaseline.generate(question, chat)` 接受共用的异步模型回调，返回候选而不直接执行。传入的示例只来自训练集，并应由宿主先以身份和资产范围筛选。使用合成数据库及经过批准的模型端点，替换模型回调后才能得到真实模型对照；本次上游包及提示/提取已实测，未将固定替身计为真实模型。
