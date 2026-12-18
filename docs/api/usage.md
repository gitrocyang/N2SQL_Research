# Python 接口

- `await engine.discover(request)` 返回候选资产；`engine.build_context(request, assets)` 返回候选上下文。候选范围以宿主授权及数据源为准。
- `await engine.generate(request)` 产出 QueryPlan（状态、候选 SQL、参数、数据源、资产、澄清内容、公开错误、令牌计量和路径）。它不意味着授权执行。
- `await engine.query(request)` 需要同时配置授权器和执行器。授权返回放行或改写后的 QueryPlan，拒绝返回 None；执行器接收计划和可信请求上下文，返回 ExecutionData。宿主须对 SQL 改写、绑定参数、字段和行级权限、只读数据库角色负责。
- QueryResult 包含执行状态、计划、列、行、数据类型、是否截断、耗时和重试次数。可通过 row_count、completeness、complete 与 target_satisfied 检查结果；数据类型由执行器提供。已验证模板、确定性结构化查询和已确认指标短路径可不调用语言模型。

## 数据字典与模型

Catalog 可由 Source 和 Asset 组成，也可使用 `Catalog.from_ddl(ddl, source_id, dialect, version)` 导入常见 DDL。业务名称、同义词、描述、字段枚举、业务规则、关联基数、资产版本需由调用方核准及补足；不要将原始业务数据作为字典。一个请求绑定一个数据源，不在引擎内执行跨库联邦查询。

语言模型实现异步 `complete(prompt)`，返回字符串或 ModelResponse；Embedding 提供异步 `embed(texts)`。可使用 OpenAICompatible 将已获准的服务地址、模型、凭据与请求超时配置交给引擎；凭据从宿主环境或密码保管服务读取。无 Embedding 时走词法发现；并非必须运行向量库。

## 建立已验证模板

Template 包含稳定编号、数据源、SQL、资产及各自版本、参数定义、可选匹配问句和模板版本。由宿主验证后才标记 verified，调用时可通过 QueryRequest.template_id 指定。使用命名绑定参数，不将请求值拼入 SQL。Parameter.source 为 identity 时只读宿主的 RequestContext.identity；business 从 QueryRequest.parameters 取值。还可定义 constant、month_start 和 previous_month_start。字段或资产语义变更时更新元数据版本并重新核准模板。模板命中也不能跳过宿主权限检查。

MySQL 与 PostgreSQL 均输出 `:name` 命名参数，可交给 SQLAlchemy `text(plan.sql)` 并传入 `dict(plan.parameters)`。结果数达到上限时不能直接断定完整或截断。详见[宿主执行示例](../integration/anshang.md#sqlalchemy-受控执行示例)。

## 查询上下文格式

`N2SQL(..., context_format="json")` 默认输出 JSON；也可选 `ddl`、`markdown`、`semantic`（精简语义）及 `hybrid`（DDL 加紧凑 JSON 语义）。DDL 形式只是给模型阅读的结构摘要，不能作为部署脚本执行。各种格式都受统一的 `max_context_chars` 字符预算约束；必要字段和口径无法在预算内保留时，生成接口返回 `clarify`。

## 0.2.0 结果完整性与兼容

`QueryRequest.limit` 表示用户明确的数量，`offset` 表示分页；已有 `StructuredQuery.limit` 仍有效，但只表示预览预算。没有用户数量或结构化预览预算时使用系统上限。不要把模型自行生成的 LIMIT 当作用户意图。构造 N2SQL 时以 `host_max_rows` 指定宿主接受的 SQL 硬上限（案上接口可配置为 1000）。`QueryPlan.row_limit` 记录来源、展示数量 `visible`、SQL 预算 `sql_limit`、用户请求数量 `requested` 与偏移。

- `probe` 为实际 SQL 预算大于展示数量，意味着允许探测额外一行，并不表明已执行或已发现更多数据。
- `completeness` 为 `complete`、`truncated` 或 `unknown`；`complete` 仅在执行成功且证明未截断的情况下成立。拿满 SQL 上限却无探测证据时为未知，不可用于全量统计。执行器若不能证明读到末尾，必须传 `ExecutionData.exhausted=False`，即使行数未达到 SQL 上限也不得宣称完整；旧调用默认 None，沿用回调交付全部查询结果或报告截断的契约。
- `target_satisfied` 可表示明确前 N 已足量取得，即使全集并未证明完整。不得用它取代 `complete`。有分页偏移时不应宣称返回了未经分页的全集。

`generate` 仍只产生候选；使用 `query` 由引擎裁剪探测行并计算完整性。外部执行器必须按下文迁移约定处理经宿主二次改写的真实上限与完整性。

## 0.2.0 字典、发现与自然语言规划

- `n2sql.dictionary.import_host_dictionary` 将宿主数据字典转换为 Catalog；`RequestContext.allowed_columns` 可提供本轮授权的资产→物理字段集合。若为 None，延续旧接口：资产视为完整可见，由宿主保证预裁剪。显式字段范围遗漏默认拒绝。详见[字典与缓存](../research/round2-catalog.md)。
- 可配置 `embedding_model_version`；宿主更换同一回调背后的模型时必须更新版本。缓存只包含当前授权投影的资产向量，不缓存问题。撤权或字段裁剪时重新计算候选。
- `QueryPlan.intent` 记录可识别主体、时间、粒度、维度和指标信号。模板匹配仅采用保守等价归一，不按模糊相似度自动执行；已确认指标可通过 `Metric.questions` 定义问句、`source_id` 及 `asset_version` 限定依赖、`time_field` 定义日期口径。
- 本人或部门范围由宿主提供可信 `RequestContext.identity` 和资产对应的 `employee_columns`、`department_columns`。模板仅在可验证的人员约束下执行；不安全或无法确认则澄清，不将身份交给模型推断。复杂的已确认多事实计算可注册验证模板，各事实须先按业务键聚合。
- `await engine.generate_sources(requests, requires_join=False)` 返回相互独立的单源候选；跨源关联需求若未由宿主确认则澄清。它不执行、不合并数据。自然语言规划仅覆盖明确规则与已确认元数据，不等同于任意业务问句的可靠理解；动态路径仍须通过宿主授权和实际业务正确性验收。
