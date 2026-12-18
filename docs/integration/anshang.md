# 案上迁移适配指南

## 责任与替换位置

迁移前先并行验证，不直接删除原路径。宿主保持数据源、连接池、身份、表字段行级权限、SQL 改写及审计、结果图表等现有边界。部署只替换查询助手内部的候选 SQL 生成和相关语义检索，不改变知识问答、通用对话及正式库结构。

1. 从数据字典构建 Catalog。提供数据源、目标方言和真实版本，使用稳定资产 ID、物理名、版本和关联规则；身份与资源范围按本轮宿主授权计算。
2. 逐步将原先训练记录中的 DDL、说明、问题/SQL 分别迁入元数据、Rule、QueryExample。历史示例先审查并去除历史人员条件，不作为可执行模板。
3. 采用 generate 获得候选，由宿主现有 SQL 权限校验和改写链处理，再由宿主绑定参数、在只读事务内执行。禁止因 N2SQL 的校验通过而跳过这一步。
4. 若用 query 封装，authorization 回调调用现行授权器，未通过返回 None；executor 使用相应数据源只读账号、绑定参数、执行超时及最大行数。运行失败仅传公开错误类别，不传凭据、真实数据值或原始错误堆栈。
5. 给指标和验证通过的模板分配版本，发布时校验依赖；改变字段语义或结构时重新验证。身份参数只取可信会话中的 RequestContext.identity，外部业务参数与该对象严格分开。

## 切换门禁

在隔离合成数据环境对照原 Vanna 与新路径：结果正确率、业务口径、方言、权限、延迟及成本。真实模型和目标数据库版本都应验证；保留原路径开关和回退方式。不要把模拟模型或 SQLite 的通用语法试跑当成生产替换证据。示例中的等值资产授权只为解释接口，不构成完整的表字段行级授权实现。

## SQLAlchemy 受控执行示例

MySQL 与 PostgreSQL 候选计划都使用 `:name` 命名占位符，参数保存在 `plan.parameters`。SQLAlchemy 的 `text(plan.sql)` 和 `dict(plan.parameters)` 会交给目标驱动处理参数风格。不要用字符串插值或手动替换占位符。若直接使用原生驱动，由驱动适配层处理参数风格。

```python
from sqlalchemy import text
from n2sql import ExecutionData

# 这些对象由宿主提供；本示例不包含任何实际连接配置。
async def authorize(plan, context):
    # 宿主校验可信身份、字段和行级约束，未授权时返回 None。
    return await host_policy.authorize_or_rewrite(plan, context)

async def execute(plan, context):
    # 返回低权限且具备服务端限时的只读连接池，不接受用户直接提供连接配置。
    pool = host_read_only_pools[plan.source_id]
    async with pool.connect() as conn:
        async with conn.stream(text(plan.sql), dict(plan.parameters)) as cursor:
            columns = tuple(cursor.keys())
            rows = await cursor.fetchmany(row_cap + 1)
            return ExecutionData(
                columns, tuple(tuple(row) for row in rows[:row_cap]),
                truncated=len(rows) > row_cap,
            )
```

设 `row_cap` 与引擎的 `max_rows` 一致。结果行数恰好达到上限并不等于截断；执行器确认还有更多行时应明确标注。宿主还应限制查询复杂度、执行时间和资源消耗；本示例不替代这些限制。

## 第二轮：参数化授权桥接（宿主联调未通过）

当前案上旧入口若不接受占位符节点，单独接上 SQLAlchemy 不能解决。最小宿主变更：保留现有全树白名单、表列校验和行权限改写，增加一个接收已解析查询树和已验证命名参数定义的入口；仅允许在既有支持参数的值位置识别 `exp.Placeholder`，不将其当标识符、函数名或选择字段。行权限条件由宿主按可信用户会话添加，返回查询树和新增绑定映射。原纯 SQL 入口可保持不变。没有采用该新契约的现有宿主不能被描述为兼容。

`HostAdapter(dialect, policy).authorize(plan, context)` 支持 `generate` 后由宿主显式调用，以及 `query` 的授权回调。输入参数保留业务/可信模板身份的既有绑定，身份来自宿主而非自行推断；适配器将该映射只读交给宿主。宿主对同一授权上下文返回 `HostApproval(tree, policy_parameters)`，只提供新增行权限值。重名、缺参、多余参及丢失原参数引用均拒绝；重复引用无需重复传值。不要把适配器参数检查误当完整的行列权限或语义证明。适配器输出目标方言和绑定映射，驱动适配层再按原生驱动格式绑定，不插值。

运行 `uv run python examples/host_adapter_sqlite.py`；测试 `uv run pytest -q tests/integration/test_host_adapter.py`。合成宿主双入口和 MySQL/PostgreSQL 方言用 SQLite 验证结果，涵盖金额筛选、无参、日期标签模板、引号/百分号、参数冲突、重复引用、缺参、多余参、列权限拒绝与撤权。两种 SQLGlot 环境（锁定 30.41.0、宿主版本 30.27.0）各 10 项通过。未获准使用真实案上授权器副本，未重跑案上原错误，也未执行目标库原生驱动；真实宿主联调仍未通过。
