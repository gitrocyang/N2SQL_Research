# 第二轮：字典导入、授权裁剪与资产向量复用

## 宿主字典适配入口

`n2sql.dictionary.import_host_dictionary(sources, tables)` 接受由宿主准备的结构化数据，不直接拉取案上数据。表及字段的稳定 ID 在统一结构中保留为字符串，不以物理表名覆盖；同名表按数据源隔离。下例是完整可导入的合成调用：

```python
from n2sql import Source
from n2sql.dictionary import import_host_dictionary, project_host_dictionary

catalog = import_host_dictionary(
    (Source("synthetic", "postgres", "16"),),
    ({
        "sourceId": "synthetic", "tableId": 42,
        "tableSchema": "sales", "tableName": "orders",
        "tableComment": "订单事实", "grain": "一行一笔订单",
        "version": "2026-01", "confirmed": True,
        "columns": [
            {"columnId": 4, "columnName": "tenant_id", "dataType": "INT",
             "commentText": "业务主体"},
            {"columnId": 5, "columnName": "id", "dataType": "INT",
             "commentText": "订单编号"},
            {"columnId": 6, "columnName": "amount", "dataType": "DECIMAL(12,2)",
             "commentText": "销售金额"},
        ],
        "indexes": [{"indexId": "pk", "columnIds": [4, 5], "primary": True}],
        "foreignKeys": [],
    },),
)
visibility = {"42": frozenset({"6"})}
model_catalog = project_host_dictionary(catalog, "synthetic", visibility)
assert model_catalog.assets[0].columns[0].description == "销售金额"
assert model_catalog.assets[0].primary_key == ()
```

- 索引用 `indexId/columnIds/primary/unique`；外键用 `foreignKeyId/columnIds/targetTableId/targetColumnIds/cardinality`（可选 `targetSourceId`，但必须与当前数据源一致）。双方列数组按键顺序配对，复合外键只在整组两端授权列都可读取时提交给模型。未定义的字段、跨源外键及重复标识明确拒绝。
- 案上宿主应先将实际字段形式映射到上述契约，再以稳定列 ID 裁剪字典；宿主仍负责行权限及最终执行。也可用 `RequestContext.allowed_columns` 直接传入表 ID → 可见物理列名集合；显式指定时遗漏默认拒绝，`None` 保留老 API 行为。
- 表说明、业务表名、粒度及自由文本规则没有声明列依赖，部分列获准时保守省略这些内容；列级确认的注释及仍完整可见的关联可保留。用独立裁剪后的 Catalog 供调用侧传入时，也必须按原授权范围单独裁剪外部规则、例题、指标，不可把裁剪后的字段集合误当作原表的完整授权证明。
- DDL 支持 `CREATE TABLE` 显式列、常见字段行内块注释、MySQL `COMMENT`、PostgreSQL `COMMENT ON TABLE/COLUMN`。输入非表/列注释语句、非显式建表或引用未声明的表列会报错；其他数据库专有注释、视图定义、动态建表及对宿主 JSON 未确认的变体不在此契约内。字段注释中不应存放秘密或跨权限自由文本。

## 向量成本与上下文预算

按引擎配置有界 LRU，键包括当前回调对象、显式模型版本、请求用户、数据源、稳定资产 ID、资产版本、实际可见元数据的摘要。候选每次重新从当前权限计算，撤权或删除使该资产立即退出候选；过时缓存不参与查询，并按上限淘汰。宿主更换同一回调背后的模型，须更新 `embedding_model_version`。问题向量单计，不缓存。

合成计数替身（并非模型性能）：

| 表数 | 冷启动资产编码 | 同范围重复 | 改一表后 | 各轮问题编码 |
|---:|---:|---:|---:|---:|
| 10 | 10 | 0 | 1 | 1 |
| 40 | 40 | 0 | 1 | 1 |
| 150 | 150 | 0 | 1 | 1 |

实测批次及时长见 `benchmarks/results/round2-catalog-vector-cost.json`；以 `python -m benchmarks.evaluators.catalog_vector_cost` 重跑。预算超限先舍弃低优先级 SQL 示例，再尝试精简表示；字段、必要关联与已选规则保留。仍放不下则要求澄清，不裁掉必要结构后继续生成。

基线 `9d07746` 两表 DDL 真实执行得到字段描述为空且没有发现资产；同一个引擎两次请求的向量批次 `[1, 2, 1, 2]`。新版断言对应为「销售金额」、发现 `sales.orders`、向量批次 `[1, 2, 1]`。
