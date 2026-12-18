"""元数据构建及授权资产检索。"""

import math
import re
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Literal

from sqlglot import exp, parse

from .models import Asset, Column, Relation, RequestContext, Source

Embedding = Callable[[Sequence[str]], Awaitable[Sequence[Sequence[float]]]]


@dataclass(frozen=True)
class Catalog:
    sources: tuple[Source, ...]
    assets: tuple[Asset, ...]

    def __post_init__(self) -> None:
        sources = {s.id for s in self.sources}
        keys = {(a.source_id, a.id) for a in self.assets}
        physical = {(a.source_id, a.physical_name.casefold()) for a in self.assets}
        if (
            len(sources) != len(self.sources)
            or len(keys) != len(self.assets)
            or len(physical) != len(self.assets)
        ):
            raise ValueError("数据源或资产标识重复")
        for a in self.assets:
            names = {c.name.casefold() for c in a.columns}
            if a.source_id not in sources or not names or len(names) != len(a.columns):
                raise ValueError("资产缺少有效数据源或字段")

    def source(self, source_id: str) -> Source:
        for source in self.sources:
            if source.id == source_id:
                return source
        raise ValueError("数据源不存在")

    def allowed(self, context: RequestContext) -> tuple[Asset, ...]:
        return tuple(
            a
            for a in self.assets
            if a.source_id == context.source_id and a.id in context.allowed_assets
        )

    @classmethod
    def from_ddl(
        cls, ddl: str, source_id: str, dialect: Literal["mysql", "postgres"], version: str = ""
    ) -> "Catalog":
        if dialect not in ("mysql", "postgres"):
            raise ValueError("不支持该数据源方言")
        assets = []
        for node in parse(ddl, read=dialect):
            if (
                not isinstance(node, exp.Create)
                or node.kind != "TABLE"
                or not isinstance(node.this, exp.Schema)
            ):
                raise ValueError("仅支持显式 CREATE TABLE 字段定义")
            table = node.this.this
            if not isinstance(table, exp.Table) or table.catalog:
                raise ValueError("不支持跨数据库元数据")
            columns: list[Column] = []
            primary: list[str] = []
            relations: list[Relation] = []
            for entry in node.this.expressions:
                if isinstance(entry, exp.ColumnDef):
                    columns.append(
                        Column(entry.name, entry.kind.sql(dialect=dialect) if entry.kind else "")
                    )
                    if any(
                        isinstance(c.kind, exp.PrimaryKeyColumnConstraint)
                        for c in entry.constraints
                    ):
                        primary.append(entry.name)
                constraints = entry.expressions if isinstance(entry, exp.Constraint) else [entry]
                for constraint in constraints:
                    if isinstance(constraint, exp.PrimaryKey):
                        primary.extend(c.name for c in constraint.expressions)
                    if isinstance(constraint, exp.ForeignKey):
                        reference = constraint.args.get("reference")
                        if isinstance(reference, exp.Reference) and isinstance(
                            reference.this, exp.Schema
                        ):
                            target = reference.this.this
                            if isinstance(target, exp.Table):
                                key = f"{target.db}.{target.name}" if target.db else target.name
                                relations.extend(
                                    Relation(key, c.name, tc.name)
                                    for c, tc in zip(
                                        constraint.expressions, reference.this.expressions
                                    )
                                )
            key = f"{table.db}.{table.name}" if table.db else table.name
            assets.append(
                Asset(
                    key,
                    source_id,
                    table.name,
                    tuple(columns),
                    schema=table.db,
                    primary_key=tuple(primary),
                    relations=tuple(relations),
                )
            )
        return cls((Source(source_id, dialect, version),), tuple(assets))


def words(text: str) -> set[str]:
    terms = set(re.findall(r"[a-z0-9]+", text.lower()))
    for part in re.findall(r"[\u3400-\u9fff]+", text):
        terms.update(part[i : i + 2] for i in range(len(part) - 1))
    return terms


def asset_description(asset: Asset) -> str:
    return " ".join(
        (
            asset.physical_name,
            asset.name,
            asset.description,
            asset.grain,
            *asset.synonyms,
            *(
                " ".join((c.name, c.description, *c.synonyms, *c.enums.keys()))
                for c in asset.columns
            ),
        )
    )


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    if not a or len(a) != len(b):
        raise ValueError("Embedding 维度不一致")
    divisor = math.sqrt(sum(x * x for x in a) * sum(x * x for x in b))
    result = sum(x * y for x, y in zip(a, b)) / divisor if divisor else 0.0
    if not math.isfinite(result):
        raise ValueError("Embedding 含无效数值")
    return result


async def discover(
    catalog: Catalog,
    context: RequestContext,
    question: str,
    *,
    embedding: Embedding | None = None,
    limit: int = 8,
) -> tuple[Asset, ...]:
    eligible = catalog.allowed(context)
    terms = words(question)
    scores = {a.id: float(len(terms & words(asset_description(a)))) for a in eligible}
    for asset in eligible:
        for term in (asset.name, asset.table, *asset.synonyms):
            if len(term) >= 2 and term.casefold() in question.casefold():
                scores[asset.id] += 4
    # 向量只处理经过宿主授权的资产，并按批量限制请求尺寸。
    if embedding and eligible:
        q = await embedding([question])
        if len(q) != 1:
            raise ValueError("Embedding 返回数量不一致")
        for i in range(0, len(eligible), 32):
            batch = eligible[i : i + 32]
            vectors = await embedding([asset_description(a) for a in batch])
            if len(vectors) != len(batch):
                raise ValueError("Embedding 返回数量不一致")
            for a, v in zip(batch, vectors):
                score = cosine(q[0], v)
                if score >= 0.30:
                    scores[a.id] += 2 * score
    ranked = sorted(eligible, key=lambda a: (-scores[a.id], a.id))
    matched = [a for a in ranked if scores[a.id] > 0]
    if not matched:
        return eligible if len(eligible) == 1 else ()
    # 预留上下文容量给已授权的桥表及外键目标。
    chosen = {a.id for a in matched[: max(1, (limit * 3) // 4)]}
    for asset in ranked:
        if len(chosen) >= limit:
            break
        if asset.id in chosen:
            continue
        if any(r.target_asset in chosen for r in asset.relations) or any(
            r.target_asset == asset.id for a in eligible if a.id in chosen for r in a.relations
        ):
            chosen.add(asset.id)
    return tuple(a for a in ranked if a.id in chosen)[:limit]
