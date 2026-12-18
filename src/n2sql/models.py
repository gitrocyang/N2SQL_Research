"""与宿主系统共享的请求及查询契约。"""

from dataclasses import dataclass, field
from typing import Any, Literal, Mapping

from .intent import QueryIntent

Scalar = str | int | float | bool | None
Status = Literal["ok", "clarify", "unsupported", "invalid", "denied", "failed", "timeout"]


@dataclass(frozen=True)
class Column:
    name: str
    type: str = ""
    description: str = ""
    enums: Mapping[str, Scalar] = field(default_factory=dict)
    unit: str = ""
    synonyms: tuple[str, ...] = ()
    id: str = ""


@dataclass(frozen=True)
class Relation:
    target_asset: str
    column: str
    target_column: str
    cardinality: str = "many-to-one"
    constraint_id: str = ""


@dataclass(frozen=True)
class Index:
    id: str
    columns: tuple[str, ...]
    unique: bool = False


@dataclass(frozen=True)
class Asset:
    id: str
    source_id: str
    table: str
    columns: tuple[Column, ...]
    schema: str = ""
    name: str = ""
    description: str = ""
    grain: str = ""
    primary_key: tuple[str, ...] = ()
    relations: tuple[Relation, ...] = ()
    synonyms: tuple[str, ...] = ()
    rules: tuple[str, ...] = ()
    version: str = "1"
    indexes: tuple[Index, ...] = ()
    confirmed: bool | None = None

    @property
    def physical_name(self) -> str:
        return f"{self.schema}.{self.table}" if self.schema else self.table


@dataclass(frozen=True)
class Source:
    id: str
    dialect: Literal["mysql", "postgres"]
    version: str = ""


@dataclass(frozen=True)
class RequestContext:
    source_id: str
    allowed_assets: frozenset[str]
    identity: Mapping[str, Scalar] = field(default_factory=dict)
    user_id: str | None = None
    employee_columns: Mapping[str, str] = field(default_factory=dict)
    department_columns: Mapping[str, str] = field(default_factory=dict)
    allowed_columns: Mapping[str, frozenset[str]] | None = None


@dataclass(frozen=True)
class Filter:
    field: str
    operator: str
    value: Scalar


@dataclass(frozen=True)
class Measure:
    function: str
    field: str
    alias: str
    default_if_empty: int | float | None = None


@dataclass(frozen=True)
class StructuredQuery:
    asset_id: str
    fields: tuple[str, ...] = ()
    measures: tuple[Measure, ...] = ()
    filters: tuple[Filter, ...] = ()
    group_by: tuple[str, ...] = ()
    order_by: tuple[tuple[str, bool], ...] = ()
    limit: int = 100
    metric_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class QueryRequest:
    question: str
    context: RequestContext
    structured: StructuredQuery | None = None
    parameters: Mapping[str, Scalar] = field(default_factory=dict)
    template_id: str | None = None
    limit: int | None = None
    offset: int = 0


@dataclass(frozen=True)
class RowLimit:
    """保留用户意图、返回预算及实际 SQL 上限。"""

    source: Literal["user", "preview", "system"]
    visible: int
    sql_limit: int
    requested: int | None = None
    offset: int = 0

    @property
    def probe(self) -> bool:
        return self.sql_limit > self.visible


@dataclass(frozen=True)
class QueryPlan:
    status: Status
    source_id: str
    sql: str = ""
    parameters: Mapping[str, Scalar] = field(default_factory=dict, repr=False)
    asset_ids: tuple[str, ...] = ()
    clarification: str = ""
    error: str = ""
    token_usage: int | None = None
    strategy: str = ""
    row_limit: RowLimit | None = None
    intent: QueryIntent | None = None


@dataclass(frozen=True)
class SourcePlans:
    status: Status
    plans: tuple[QueryPlan, ...]
    message: str = ""


@dataclass(frozen=True)
class ExecutionData:
    columns: tuple[str, ...]
    rows: tuple[tuple[Any, ...], ...]
    types: tuple[str, ...] = ()
    truncated: bool = False
    # False 表示宿主未能证明读取到游标末尾；None 沿用既有执行器契约。
    exhausted: bool | None = None


@dataclass(frozen=True)
class QueryResult:
    status: Status
    plan: QueryPlan
    columns: tuple[str, ...] = ()
    rows: tuple[tuple[Any, ...], ...] = field(default=(), repr=False)
    types: tuple[str, ...] = ()
    truncated: bool = False
    elapsed_ms: float = 0
    retries: int = 0
    error: str = ""
    completeness: Literal["complete", "truncated", "unknown"] = "unknown"

    @property
    def sql(self) -> str:
        return self.plan.sql

    @property
    def row_count(self) -> int:
        return len(self.rows)

    @property
    def complete(self) -> bool:
        return self.status == "ok" and self.completeness == "complete" and not self.truncated

    @property
    def target_satisfied(self) -> bool:
        bounds = self.plan.row_limit
        return self.complete or (
            self.status == "ok"
            and bounds is not None
            and bounds.source == "user"
            and bounds.requested is not None
            and len(self.rows) >= bounds.requested
        )


@dataclass(frozen=True)
class Rule:
    text: str
    asset_ids: frozenset[str]


@dataclass(frozen=True)
class QueryExample:
    question: str
    sql: str
    asset_ids: frozenset[str]
    source_id: str
    verified: bool = False


@dataclass(frozen=True)
class Metric:
    id: str
    asset_id: str
    measure: Measure
    filters: tuple[Filter, ...] = ()
    description: str = ""
    grain: str = ""
    denominator: Measure | None = None
    subtract: Measure | None = None
    denominator_filters: tuple[Filter, ...] = ()
    subtract_filters: tuple[Filter, ...] = ()
    questions: tuple[str, ...] = ()
    source_id: str | None = None
    asset_version: str | None = None
    time_field: str | None = None


@dataclass(frozen=True)
class Parameter:
    name: str
    kind: Literal["str", "int", "float", "bool"]
    source: Literal["business", "identity", "constant", "month_start", "previous_month_start"] = (
        "business"
    )
    key: str = ""
    constant: Scalar = None


@dataclass(frozen=True)
class Template:
    id: str
    source_id: str
    sql: str
    versions: Mapping[str, str]
    parameters: tuple[Parameter, ...] = ()
    questions: tuple[str, ...] = ()
    version: str = "1"
    verified: bool = False


@dataclass(frozen=True)
class ModelResponse:
    text: str
    token_usage: int | None = None
