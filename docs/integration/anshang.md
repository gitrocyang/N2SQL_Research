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
