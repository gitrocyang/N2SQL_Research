"""元数据构建及授权资产检索。"""

import hashlib
import json
import math
import re
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import asdict, dataclass, replace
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
        eligible = tuple(
            a
            for a in self.assets
            if a.source_id == context.source_id and a.id in context.allowed_assets
        )

        selected = {
            a.id: tuple(
                c
                for c in a.columns
                if context.allowed_columns is None
                or c.name in context.allowed_columns.get(a.id, frozenset())
            )
            for a in eligible
        }
        visible = {aid: {c.name for c in cols} for aid, cols in selected.items()}
        projected = []
        for asset in eligible:
            cols = selected[asset.id]
            if not cols:
                continue
            names = visible[asset.id]
            partial = len(cols) != len(asset.columns)

            def can_link(r: Relation) -> bool:
                return r.column in names and r.target_column in visible.get(r.target_asset, set())

            invalid_keys = {
                (r.target_asset, r.constraint_id)
                for r in asset.relations
                if r.constraint_id and not can_link(r)
            }
            relations = tuple(
                r
                for r in asset.relations
                if can_link(r) and (r.target_asset, r.constraint_id) not in invalid_keys
            )
            projected.append(
                replace(
                    asset,
                    columns=cols,
                    relations=relations,
                    primary_key=asset.primary_key if set(asset.primary_key) <= names else (),
                    indexes=tuple(i for i in asset.indexes if set(i.columns) <= names),
                    description="" if partial else asset.description,
                    name="" if partial else asset.name,
                    synonyms=() if partial else asset.synonyms,
                    grain="" if partial else asset.grain,
                    rules=() if context.allowed_columns is not None else asset.rules,
                )
            )
        return tuple(projected)

    @classmethod
    def from_ddl(
        cls, ddl: str, source_id: str, dialect: Literal["mysql", "postgres"], version: str = ""
    ) -> "Catalog":
        if dialect not in ("mysql", "postgres"):
            raise ValueError("不支持该数据源方言")
        assets = []
        statements = parse(ddl, read=dialect)
        comments = []
        for node in statements:
            if isinstance(node, exp.Comment):
                comments.append(node)
                continue
            if isinstance(node, exp.Semicolon):
                continue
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
            for entry_index, entry in enumerate(node.this.expressions):
                if isinstance(entry, exp.ColumnDef):
                    columns.append(
                        Column(
                            entry.name,
                            entry.kind.sql(dialect=dialect) if entry.kind else "",
                            next(
                                (
                                    str(c.kind.this.this)
                                    for c in entry.constraints
                                    if isinstance(c.kind, exp.CommentColumnConstraint)
                                ),
                                " ".join(c.strip() for c in (entry.comments or ()) if c.strip()),
                            ),
                        )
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
                                if len(constraint.expressions) != len(reference.this.expressions):
                                    raise ValueError("外键两端列数不一致")
                                constraint_id = f"ddl-{entry_index}"
                                relations.extend(
                                    Relation(key, c.name, tc.name, constraint_id=constraint_id)
                                    for c, tc in zip(
                                        constraint.expressions,
                                        reference.this.expressions,
                                        strict=True,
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
                    description=next(
                        (
                            str(p.this.this)
                            for p in node.args["properties"].expressions
                            if isinstance(p, exp.SchemaCommentProperty)
                        ),
                        "",
                    )
                    if node.args.get("properties")
                    else "",
                    primary_key=tuple(primary),
                    relations=tuple(relations),
                )
            )
        by_id = {asset.id: asset for asset in assets}
        for comment in comments:
            target = comment.this
            expression = comment.args.get("expression")
            if not isinstance(expression, (exp.Literal, exp.Null)):
                raise ValueError("不支持非字面量 COMMENT ON")
            value = "" if isinstance(expression, exp.Null) else str(expression.this)
            if (
                comment.args.get("kind") == "TABLE"
                and isinstance(target, exp.Table)
                and not target.catalog
            ):
                key = f"{target.db}.{target.name}" if target.db else target.name
                if key not in by_id:
                    raise ValueError("COMMENT ON 引用了未定义的表")
                by_id[key] = replace(by_id[key], description=value)
            elif (
                comment.args.get("kind") == "COLUMN"
                and isinstance(target, exp.Column)
                and not target.catalog
            ):
                key = f"{target.db}.{target.table}" if target.db else target.table
                asset = by_id.get(key)
                if not asset or not any(c.name == target.name for c in asset.columns):
                    raise ValueError("COMMENT ON 引用了未定义的字段")
                by_id[key] = replace(
                    asset,
                    columns=tuple(
                        replace(c, description=value) if c.name == target.name else c
                        for c in asset.columns
                    ),
                )
            else:
                raise ValueError("仅支持表和字段的 COMMENT ON")
        return cls((Source(source_id, dialect, version),), tuple(by_id.values()))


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


class AssetVectorCache:
    """单引擎有界向量缓存；只缓存已经裁剪的资产，不缓存问题。"""

    def __init__(self, capacity: int = 512) -> None:
        if capacity < 1:
            raise ValueError("向量缓存容量必须大于零")
        self.capacity = capacity
        self._vectors: OrderedDict[tuple[object, ...], tuple[float, ...]] = OrderedDict()
        self._embedding: Embedding | None = None

    def bind(self, embedding: Embedding) -> None:
        if embedding is not self._embedding:
            self._vectors.clear()
            self._embedding = embedding

    def get(self, key: tuple[object, ...]) -> tuple[float, ...] | None:
        value = self._vectors.get(key)
        if value is not None:
            self._vectors.move_to_end(key)
        return value

    def put(self, key: tuple[object, ...], value: Sequence[float]) -> None:
        self._vectors[key] = tuple(value)
        self._vectors.move_to_end(key)
        if len(self._vectors) > self.capacity:
            self._vectors.popitem(last=False)


async def discover(
    catalog: Catalog,
    context: RequestContext,
    question: str,
    *,
    embedding: Embedding | None = None,
    limit: int = 8,
    cache: AssetVectorCache | None = None,
    model_version: str = "",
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
        if cache is not None:
            cache.bind(embedding)
        pending: list[tuple[Asset, tuple[object, ...]]] = []

        def apply_score(asset: Asset, vector: Sequence[float]) -> None:
            score = cosine(q[0], vector)
            if score >= 0.30:
                scores[asset.id] += 2 * score

        for asset in eligible:
            digest = hashlib.sha256(
                json.dumps(asdict(asset), ensure_ascii=False, sort_keys=True).encode()
            ).digest()
            key: tuple[object, ...] = (
                id(embedding),
                model_version,
                context.user_id,
                asset.source_id,
                asset.id,
                asset.version,
                digest,
            )
            cached = cache.get(key) if cache is not None else None
            if cached is None:
                pending.append((asset, key))
            else:
                apply_score(asset, cached)
        for i in range(0, len(pending), 32):
            batch = pending[i : i + 32]
            vectors = await embedding([asset_description(a) for a, _ in batch])
            if len(vectors) != len(batch):
                raise ValueError("Embedding 返回数量不一致")
            for (a, key), v in zip(batch, vectors, strict=True):
                apply_score(a, v)
                if cache is not None:
                    cache.put(key, v)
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
