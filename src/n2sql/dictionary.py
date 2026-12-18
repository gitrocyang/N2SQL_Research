"""将宿主的结构化字典转换为稳定资产；不读取数据库或宿主私有代码。"""

from collections.abc import Mapping, Sequence
from typing import Any

from .catalog import Catalog
from .models import Asset, Column, Index, Relation, RequestContext, Source


def _id(value: object) -> str:
    if not isinstance(value, (str, int)) or isinstance(value, bool) or not str(value).strip():
        raise ValueError("字典标识必须为非空字符串或整数")
    return str(value)


def import_host_dictionary(
    sources: Sequence[Source], tables: Sequence[Mapping[str, Any]]
) -> Catalog:
    """导入稳定表/列 ID、有序索引及有序复合关联；仅接受同源外键。"""
    by_key = {(_id(table["sourceId"]), _id(table["tableId"])): table for table in tables}
    if len(by_key) != len(tables):
        raise ValueError("数据字典表标识重复")
    fields: dict[tuple[str, str], dict[str, str]] = {}
    for key, table in by_key.items():
        columns = table["columns"]
        fields[key] = {_id(c["columnId"]): str(c["columnName"]) for c in columns}
        if len(fields[key]) != len(columns):
            raise ValueError("数据字典字段标识重复")
    assets = []
    for key, table in by_key.items():
        source_id, asset_id = key

        def column_names(values: Sequence[object], scope: tuple[str, str] = key) -> tuple[str, ...]:
            try:
                return tuple(fields[scope][_id(value)] for value in values)
            except KeyError as exc:
                raise ValueError("索引或外键引用未定义的字段") from exc

        indexes = []
        primary: tuple[str, ...] = ()
        for index in table.get("indexes", ()):
            names = column_names(index["columnIds"])
            if not names:
                raise ValueError("索引必须包含至少一列")
            is_primary = index.get("primary") is True
            if is_primary:
                if primary:
                    raise ValueError("字典不能有多个主键")
                primary = names
            indexes.append(
                Index(_id(index["indexId"]), names, is_primary or index.get("unique") is True)
            )

        relations: list[Relation] = []
        foreign_ids: set[str] = set()
        for fk in table.get("foreignKeys", ()):
            fk_id = _id(fk["foreignKeyId"])
            if fk_id in foreign_ids or _id(fk.get("targetSourceId", source_id)) != source_id:
                raise ValueError("不支持重复外键或跨源外键")
            foreign_ids.add(fk_id)
            target = _id(fk["targetTableId"])
            left, right = (
                column_names(fk["columnIds"]),
                column_names(fk["targetColumnIds"], (source_id, target)),
            )
            if not left or len(left) != len(right):
                raise ValueError("外键两端列数须一致且非空")
            relations.extend(
                Relation(target, local, remote, str(fk.get("cardinality", "many-to-one")), fk_id)
                for local, remote in zip(left, right, strict=True)
            )

        confirmed = table.get("confirmed")
        if confirmed is not None and not isinstance(confirmed, bool):
            raise ValueError("人工确认状态须为布尔值或缺省")
        assets.append(
            Asset(
                id=asset_id,
                source_id=source_id,
                table=str(table["tableName"]),
                schema=str(table.get("tableSchema") or ""),
                name=str(table.get("businessName") or ""),
                description=str(table.get("tableComment") or ""),
                grain=str(table.get("grain") or ""),
                version=_id(table["version"]),
                confirmed=confirmed,
                columns=tuple(
                    Column(
                        name=str(c["columnName"]),
                        type=str(c.get("dataType") or ""),
                        description=str(c.get("commentText") or ""),
                        id=_id(c["columnId"]),
                        unit=str(c.get("unit") or ""),
                        enums=c.get("enums") or {},
                        synonyms=tuple(c.get("synonyms") or ()),
                    )
                    for c in table["columns"]
                ),
                synonyms=tuple(table.get("synonyms") or ()),
                rules=tuple(table.get("rules") or ()),
                primary_key=primary,
                indexes=tuple(indexes),
                relations=tuple(relations),
            )
        )
    return Catalog(tuple(sources), tuple(assets))


def project_host_dictionary(
    catalog: Catalog,
    source_id: str,
    visible_column_ids: Mapping[str, frozenset[str]],
) -> Catalog:
    """显式把宿主许可的稳定列 ID 投影到单源字典，遗漏表和列默认不可见。"""
    field_names = {
        asset.id: frozenset(
            c.name for c in asset.columns if c.id and c.id in visible_column_ids.get(asset.id, ())
        )
        for asset in catalog.assets
        if asset.source_id == source_id
    }
    scope = RequestContext(
        source_id,
        frozenset(visible_column_ids),
        allowed_columns=field_names,
    )
    return Catalog((catalog.source(source_id),), catalog.allowed(scope))
