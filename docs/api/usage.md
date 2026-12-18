# Python 接口

- `await engine.discover(request)` 返回候选资产；`engine.build_context(request, assets)` 返回候选上下文。候选范围以宿主授权及数据源为准。
- `await engine.generate(request)` 产出 QueryPlan（状态、候选 SQL、参数、数据源、资产、澄清内容、公开错误、令牌计量和路径）。它不意味着授权执行。
- `await engine.query(request)` 需要同时配置授权器和执行器。授权返回放行或改写后的 QueryPlan，拒绝返回 None；执行器接收计划和可信请求上下文，返回 ExecutionData。宿主须对 SQL 改写、绑定参数、字段和行级权限、只读数据库角色负责。
- QueryResult 包含执行状态、计划、列、行、数据类型、是否截断、耗时和重试次数。可通过 row_count 和 complete 检查结果；数据类型由执行器提供。仅结构化查询可不调用语言模型。

## 数据字典与模型

Catalog 可由 Source 和 Asset 组成，也可使用 `Catalog.from_ddl(ddl, source_id, dialect, version)` 导入常见 DDL。业务名称、同义词、描述、字段枚举、业务规则、关联基数、资产版本需由调用方核准及补足；不要将原始业务数据作为字典。一个请求绑定一个数据源，不在引擎内执行跨库联邦查询。

语言模型实现异步 `complete(prompt)`，返回字符串或 ModelResponse；Embedding 提供异步 `embed(texts)`。可使用 OpenAICompatible 将已获准的服务地址、模型、凭据与请求超时配置交给引擎；凭据从宿主环境或密码保管服务读取。无 Embedding 时走词法发现；并非必须运行向量库。

## 建立已验证模板

Template 包含稳定编号、数据源、SQL、资产及各自版本、参数定义、可选匹配问句和模板版本。由宿主验证后才标记 verified，调用时可通过 QueryRequest.template_id 指定。使用命名绑定参数，不将请求值拼入 SQL。Parameter.source 为 identity 时只读宿主的 RequestContext.identity；business 从 QueryRequest.parameters 取值。还可定义 constant、month_start 和 previous_month_start。字段或资产语义变更时更新元数据版本并重新核准模板。模板命中也不能跳过宿主权限检查。

MySQL 与 PostgreSQL 均输出 `:name` 命名参数，可交给 SQLAlchemy `text(plan.sql)` 并传入 `dict(plan.parameters)`。恰好返回最大行数不会自动标记截断；只有执行器明确报告截断或引擎收到超额行才标记。详见[宿主执行示例](../integration/anshang.md#sqlalchemy-受控执行示例)。

## 查询上下文格式

`N2SQL(..., context_format="json")` 默认输出 JSON；也可选 `ddl`、`markdown`、`semantic`（精简语义）及 `hybrid`（DDL 加紧凑 JSON 语义）。DDL 形式只是给模型阅读的结构摘要，不能作为部署脚本执行。各种格式都受统一的 `max_context_chars` 字符预算约束；上下文无法在预算内构造时以 `invalid` 返回。
