"""N2SQL 对外入口。"""

from .catalog import Catalog
from .context import CONTEXT_FORMATS, ContextFormat
from .engine import N2SQL, ExecutionError
from .intent import QueryIntent, parse_intent
from .models import (
    Asset,
    Column,
    ExecutionData,
    Filter,
    Measure,
    Metric,
    ModelResponse,
    Parameter,
    QueryExample,
    QueryPlan,
    QueryRequest,
    QueryResult,
    Relation,
    RequestContext,
    RowLimit,
    Rule,
    Source,
    SourcePlans,
    StructuredQuery,
    Template,
)
from .providers import OpenAICompatible

__all__ = [
    "CONTEXT_FORMATS",
    "ContextFormat",
    "Asset",
    "Catalog",
    "Column",
    "ExecutionData",
    "ExecutionError",
    "Filter",
    "Measure",
    "Metric",
    "ModelResponse",
    "N2SQL",
    "OpenAICompatible",
    "Parameter",
    "QueryExample",
    "QueryPlan",
    "QueryRequest",
    "QueryIntent",
    "parse_intent",
    "QueryResult",
    "Relation",
    "RequestContext",
    "RowLimit",
    "Rule",
    "Source",
    "SourcePlans",
    "StructuredQuery",
    "Template",
]
