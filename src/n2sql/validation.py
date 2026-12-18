"""候选 SQL 核对，不替代宿主授权器或数据库只读角色。"""

import re
from typing import Mapping

import sqlglot
from sqlglot import exp
from sqlglot.optimizer.qualify import qualify
from sqlglot.optimizer.scope import traverse_scope

from .models import Asset, Scalar, Source


class InvalidQuery(ValueError):
    """候选查询不满足契约。"""


def validate_sql(
    sql: str,
    source: Source,
    assets: tuple[Asset, ...],
    parameters: Mapping[str, Scalar],
    max_rows: int,
    *,
    replace_limit: bool = False,
    offset: int | None = None,
) -> tuple[str, tuple[str, ...]]:
    if not sql or len(sql) > 40000 or not 1 <= max_rows <= 100000:
        raise InvalidQuery("SQL 长度或行数限制无效")
    try:
        nodes = sqlglot.parse(sql, read=source.dialect)
        if len(nodes) != 1 or not isinstance(nodes[0], (exp.Select, exp.SetOperation)):
            raise InvalidQuery("仅允许单条 SELECT 查询")
        root = nodes[0]
        if any(
            n.key
            in {
                "insert",
                "update",
                "delete",
                "merge",
                "into",
                "lock",
                "command",
                "create",
                "drop",
                "transaction",
                "copy",
                "set",
                "execute",
                "use",
            }
            for n in root.walk()
        ):
            raise InvalidQuery("查询含非只读结构")
        if source.dialect == "mysql" and re.match(r"^5(?:\.|$)", source.version):
            if any(
                isinstance(n, (exp.With, exp.Window, exp.Intersect, exp.Except))
                for n in root.walk()
            ):
                raise InvalidQuery("MySQL 5.7 不支持该查询结构")
        placeholders = {n.name for n in root.find_all(exp.Placeholder)}
        if placeholders != set(parameters) or any(
            not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", name) for name in placeholders
        ):
            raise InvalidQuery("SQL 参数与绑定定义不匹配")
        known = {a.physical_name.casefold(): a for a in assets}
        referenced: set[str] = set()
        for scope in traverse_scope(root):
            for _, candidate in scope.selected_sources.values():
                if not isinstance(candidate, exp.Table):
                    continue
                if not isinstance(candidate.this, exp.Identifier) or candidate.catalog:
                    raise InvalidQuery("不支持该数据表引用")
                name = f"{candidate.db}.{candidate.name}" if candidate.db else candidate.name
                item = known.get(name.casefold())
                if item is None and not candidate.db:
                    matches = [a for a in assets if a.table.casefold() == candidate.name.casefold()]
                    item = matches[0] if len(matches) == 1 else None
                if item is None:
                    raise InvalidQuery("查询引用了不在当前上下文的数据资产")
                if item.schema and not candidate.db:
                    candidate.set("db", exp.to_identifier(item.schema, quoted=True))
                referenced.add(item.id)
        if not referenced:
            raise InvalidQuery("未引用已授权的数据资产")
        schema: dict = {}
        for a in assets:
            cols = {c.name: c.type or "UNKNOWN" for c in a.columns}
            if a.schema:
                schema.setdefault(a.schema, {})[a.table] = cols
            else:
                schema.setdefault("", {})[a.table] = cols
        if set(schema) == {""}:
            schema = schema[""]
        elif "" in schema:
            raise InvalidQuery("同一数据源请统一显式提供 Schema")
        qualify(
            root.copy(),
            dialect=source.dialect,
            schema=schema,
            validate_qualify_columns=True,
            expand_stars=True,
            quote_identifiers=False,
        )
        limit = root.args.get("limit")
        if replace_limit:
            root.limit(max_rows, copy=False)
        elif limit:
            count = limit.expression
            if not isinstance(count, exp.Literal) or not count.is_int or int(count.this) < 0:
                raise InvalidQuery("仅支持固定非负的 LIMIT")
            if int(count.this) > max_rows:
                root.limit(max_rows, copy=False)
        else:
            root.limit(max_rows, copy=False)
        if offset is not None:
            root.set("offset", None)
            if offset:
                if root.args.get("order") is None:
                    raise InvalidQuery("分页需要明确且稳定的排序")
                root.offset(offset, copy=False)
        # 只转换 AST 已验证的命名标记，不改字符串常量，也不拼接实际参数值。
        for placeholder in tuple(root.find_all(exp.Placeholder)):
            placeholder.replace(exp.Var(this=":" + placeholder.name))
        return root.sql(dialect=source.dialect, unsupported_level=sqlglot.ErrorLevel.RAISE), tuple(
            sorted(referenced)
        )
    except sqlglot.errors.SqlglotError as exc:
        raise InvalidQuery("SQL 语法、字段或目标方言校验失败") from exc


def sql_row_limit(sql: str, source: Source) -> int:
    """从已经校验过的查询读取宿主实际保留的上限。"""
    root = sqlglot.parse_one(sql, read=source.dialect)
    limit = root.args.get("limit")
    if limit is None or not isinstance(limit.expression, exp.Literal):
        raise InvalidQuery("执行 SQL 缺少固定上限")
    return int(limit.expression.this)


def binds_identity(sql: str, source: Source, parameter_names: set[str], field: str) -> bool:
    """只接受能够静态证明为必需的单事实表身份等值条件。"""
    try:
        root = sqlglot.parse_one(sql, read=source.dialect)
    except sqlglot.errors.SqlglotError:
        return False
    if not isinstance(root, exp.Select) or len(tuple(root.find_all(exp.Table))) != 1:
        return False
    where = root.args.get("where")
    if where is None:
        return False

    def has_guard(node: exp.Expr) -> bool:
        if isinstance(node, exp.Paren):
            return has_guard(node.this)
        if isinstance(node, exp.And):
            return has_guard(node.left) or has_guard(node.right)
        if not isinstance(node, exp.EQ):
            return False
        return any(
            isinstance(left, exp.Column)
            and left.name == field
            and isinstance(right, exp.Placeholder)
            and right.name in parameter_names
            for left, right in ((node.left, node.right), (node.right, node.left))
        )

    return has_guard(where.this)
