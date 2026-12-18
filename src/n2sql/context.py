"""同一批授权元数据的多种表示；DDL 仅供模型阅读，不作为执行输入。"""

import json
from dataclasses import asdict
from typing import Literal

from sqlglot import exp

from .models import Asset, Metric, QueryExample, Source

ContextFormat = Literal["json", "ddl", "markdown", "semantic", "hybrid"]
CONTEXT_FORMATS: tuple[ContextFormat, ...] = ("json", "ddl", "markdown", "semantic", "hybrid")


def _json(data: object) -> str:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def _compact(data: object) -> object:
    if isinstance(data, dict):
        return {k: _compact(v) for k, v in data.items() if v not in ("", (), [], {}, None)}
    if isinstance(data, (tuple, list)):
        return [_compact(v) for v in data]
    return data


def render_context(
    kind: ContextFormat,
    source: Source,
    question: str,
    assets: tuple[Asset, ...],
    rules: list[str],
    metrics: list[Metric],
    examples: list[QueryExample],
) -> str:
    header = {"方言": source.dialect, "版本": source.version, "问题": question}
    semantic = {
        "业务规则": rules,
        "指标": [asdict(m) for m in metrics],
        "示例": [{"问": e.question, "SQL": e.sql} for e in examples],
    }
    dictionary = [asdict(a) for a in assets]
    if kind == "json":
        return json.dumps(
            {**header, "可选资产": dictionary, **semantic},
            ensure_ascii=False,
        )
    if kind == "hybrid":
        # 将结构和业务约束分开表示，避免重复提供完整 Schema。
        return (
            _json(header)
            + "\n"
            + "\n".join(_asset_ddl(a, source) for a in assets)
            + "\n"
            + _json(_compact(semantic))
        )
    prefix = "\n".join(f"{label}：{_json(value)}" for label, value in header.items())
    suffix = "\n".join(f"{label}：{_json(_compact(value))}" for label, value in semantic.items())
    if kind == "ddl":
        return prefix + "\n" + "\n".join(_asset_ddl(a, source) for a in assets) + "\n" + suffix
    if kind == "markdown":
        sections = []
        for a in assets:
            details = asdict(a)
            details.pop("columns")
            sections.append("### 资产 " + _json(a.id) + "\n" + _json(_compact(details)))
            sections.extend("- 字段 " + _json(_compact(asdict(c))) for c in a.columns)
        return prefix + "\n" + "\n".join(sections) + "\n" + suffix
    if kind == "semantic":
        return (
            prefix
            + "\n"
            + "\n".join("资产 " + _json(_compact(a)) for a in dictionary)
            + "\n"
            + suffix
        )
    raise ValueError("未知的上下文表示")


def _asset_ddl(asset: Asset, source: Source) -> str:
    def identifier(name: str) -> str:
        return exp.to_identifier(name, quoted=True).sql(dialect=source.dialect)

    table = ".".join(identifier(x) for x in (asset.schema, asset.table) if x)
    columns = [identifier(c.name) + " " + (c.type or "UNKNOWN") for c in asset.columns]
    if asset.primary_key:
        columns.append("PRIMARY KEY (" + ", ".join(identifier(c) for c in asset.primary_key) + ")")
    details = asdict(asset)
    # 字段业务含义、枚举、单位、关联及粒度不能因选择 DDL 形式丢失。
    details["columns"] = [
        {key: value for key, value in asdict(c).items() if key != "type"} for c in asset.columns
    ]
    return (
        f"CREATE TABLE {table} (" + ", ".join(columns) + ");\n注释数据：" + _json(_compact(details))
    )


def budgeted_context(
    kind: ContextFormat,
    source: Source,
    question: str,
    assets: tuple[Asset, ...],
    rules: list[str],
    metrics: list[Metric],
    examples: list[QueryExample],
    budget: int,
) -> str:
    """优先保留授权字段、关联、指标和规则；仅先舍弃示例与冗余格式。"""
    content = render_context(kind, source, question, assets, rules, metrics, examples)
    if len(content) <= budget:
        return content
    for count in range(len(examples) - 1, -1, -1):
        content = render_context(kind, source, question, assets, rules, metrics, examples[:count])
        if len(content) <= budget:
            return content
    content = render_context("semantic", source, question, assets, rules, metrics, [])
    if len(content) <= budget:
        return content
    raise ValueError("上下文预算无法容纳必要字段、关联及业务规则，请缩小查询范围")
