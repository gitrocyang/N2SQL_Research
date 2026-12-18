"""确定性查询规划和可信参数绑定。"""

import math
from datetime import date, timedelta

from sqlglot import exp

from .models import (
    Asset,
    Filter,
    Measure,
    Metric,
    RequestContext,
    Scalar,
    Source,
    StructuredQuery,
    Template,
)
from .validation import InvalidQuery


def compile_structured(
    query: StructuredQuery, asset: Asset, source: Source, metrics: tuple[Metric, ...]
) -> tuple[str, dict[str, Scalar]]:
    fields = {c.name for c in asset.columns}
    functions = {"sum": exp.Sum, "avg": exp.Avg, "min": exp.Min, "max": exp.Max, "count": exp.Count}
    selected = {m.id: m for m in metrics if m.asset_id == asset.id}
    definitions = []
    for metric_id in query.metric_ids:
        if metric_id not in selected:
            raise InvalidQuery("指标不可用")
        metric = selected[metric_id]
        if metric.grain and metric.grain != asset.grain:
            raise InvalidQuery("指标粒度与资产不一致")
        definitions.append(metric)
    keys = query.fields or query.group_by
    if set(keys) - fields or set(query.group_by) - fields:
        raise InvalidQuery("结构化请求包含未知字段")
    if (query.measures or definitions) and set(keys) - set(query.group_by):
        raise InvalidQuery("聚合查询的明细字段必须在分组范围内")
    cols: list[exp.Expr] = [exp.column(k, quoted=True) for k in keys]
    aliases: set[str] = set()
    values: dict[str, Scalar] = {}
    filters_ops = {
        "=": exp.EQ,
        "!=": exp.NEQ,
        "<": exp.LT,
        "<=": exp.LTE,
        ">": exp.GT,
        ">=": exp.GTE,
        "like": exp.Like,
    }

    def condition(f: Filter) -> exp.Expr:
        if f.field not in fields:
            raise InvalidQuery("筛选字段不存在")
        col = exp.column(f.field, quoted=True)
        op = f.operator.lower()
        if op in {"is null", "is not null"}:
            expr = exp.Is(this=col, expression=exp.Null())
            return exp.Not(this=expr) if op == "is not null" else expr
        predicate = filters_ops.get(op)
        if not predicate or f.value is None:
            raise InvalidQuery("筛选运算或值不受支持")
        name = f"p{len(values)}"
        values[name] = f.value
        return predicate(this=col, expression=exp.Placeholder(this=name))

    def aggregate(m: Measure, filtered: tuple[Filter, ...] = ()) -> exp.Expr:
        fn = functions.get(m.function.lower())
        if not fn or (m.field not in fields and not (m.field == "*" and fn is exp.Count)):
            raise InvalidQuery("不支持该聚合定义")
        arg: exp.Expr = exp.Star() if m.field == "*" else exp.column(m.field, quoted=True)
        if filtered:
            # 各指标口径互不污染；仅请求级过滤作用于整张结果。
            predicate = exp.and_(*(condition(f) for f in filtered))
            arg = exp.Case(
                ifs=[exp.If(this=predicate, true=exp.Literal.number(1) if m.field == "*" else arg)]
            )
        result: exp.Expr = fn(this=arg)
        if m.default_if_empty is not None:
            if type(m.default_if_empty) not in {int, float} or not math.isfinite(
                m.default_if_empty
            ):
                raise InvalidQuery("空集合缺省值必须是有限数量")
            name = f"p{len(values)}"
            values[name] = m.default_if_empty
            result = exp.Coalesce(this=result, expressions=[exp.Placeholder(this=name)])
        return result

    def output(alias: str, expression: exp.Expr) -> None:
        if not alias or alias in set(keys) | aliases:
            raise InvalidQuery("聚合别名无效或重复")
        aliases.add(alias)
        cols.append(exp.alias_(expression, alias, quoted=True))

    for measure in query.measures:
        output(measure.alias, aggregate(measure))
    for metric in definitions:
        value = aggregate(metric.measure, metric.filters)
        if metric.subtract:
            value = exp.Sub(
                this=value, expression=aggregate(metric.subtract, metric.subtract_filters)
            )
        if metric.denominator:
            value = exp.Div(
                this=exp.Paren(this=exp.Mul(this=exp.Literal.number("1.0"), expression=value)),
                expression=exp.Nullif(
                    this=aggregate(metric.denominator, metric.denominator_filters),
                    expression=exp.Literal.number(0),
                ),
            )
        output(metric.measure.alias, value)
    if not cols or not 1 <= query.limit <= 100000:
        raise InvalidQuery("必须指定查询字段和有效数量")
    table = exp.Table(
        this=exp.to_identifier(asset.table, quoted=True),
        db=exp.to_identifier(asset.schema, quoted=True) if asset.schema else None,
    )
    sql = exp.select(*cols).from_(table).limit(query.limit)
    for f in query.filters:
        sql = sql.where(condition(f))
    if query.group_by:
        sql = sql.group_by(*(exp.column(c, quoted=True) for c in query.group_by))
    for name, desc in query.order_by:
        if name not in set(keys) | aliases:
            raise InvalidQuery("排序字段必须属于输出字段")
        sql = sql.order_by(exp.Ordered(this=exp.column(name, quoted=True), desc=desc))
    return sql.sql(dialect=source.dialect), values


def bind_template(
    template: Template,
    context: RequestContext,
    business: dict[str, Scalar],
    assets: tuple[Asset, ...],
    today: date,
) -> dict[str, Scalar]:
    versions = {a.id: a.version for a in assets}
    if not template.verified or template.source_id != context.source_id or not template.versions:
        raise InvalidQuery("模板未验证或不属于当前数据源")
    if any(versions.get(k) != version for k, version in template.versions.items()):
        raise InvalidQuery("模板依赖已变化或不可用，需重新验证")
    bound: dict[str, Scalar] = {}
    types = {"str": str, "int": int, "float": float, "bool": bool}
    start = today.replace(day=1)
    for p in template.parameters:
        if p.name in bound:
            raise InvalidQuery("重复模板参数")
        key = p.key or p.name
        if p.source == "identity":
            value = context.identity.get(key)
        elif p.source == "business":
            value = business.get(key)
        elif p.source == "constant":
            value = p.constant
        elif p.source == "month_start":
            value = start.isoformat()
        elif p.source == "previous_month_start":
            value = (start - timedelta(days=1)).replace(day=1).isoformat()
        else:
            raise InvalidQuery("参数来源无效")
        if type(value) is not types[p.kind] or (
            isinstance(value, float) and not math.isfinite(value)
        ):
            raise InvalidQuery("缺少模板所需的有效参数")
        bound[p.name] = value
    return bound
