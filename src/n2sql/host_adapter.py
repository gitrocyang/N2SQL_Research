"""宿主语法树授权边界；不内置权限策略，也不插入任何数据值。"""

import re
from collections import Counter
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, replace
from types import MappingProxyType

import sqlglot
from sqlglot import exp

from .models import QueryPlan, RequestContext, Scalar

_NAME = re.compile(r"[A-Za-z_][A-Za-z_0-9]*")


@dataclass(frozen=True)
class HostApproval:
    """授权器返回的改写树与新增行权限参数，不复制候选业务/身份值。"""

    tree: exp.Query
    policy_parameters: Mapping[str, Scalar]


HostPolicy = Callable[
    [exp.Query, RequestContext, Mapping[str, Scalar]], Awaitable[HostApproval | None]
]


@dataclass(frozen=True)
class HostAdapter:
    """供 generate 外部执行与 query 授权回调共同使用的契约。"""

    dialect: str
    policy: HostPolicy

    async def authorize(self, plan: QueryPlan, context: RequestContext) -> QueryPlan | None:
        if plan.status != "ok" or plan.source_id != context.source_id:
            return None
        try:
            parsed = sqlglot.parse(plan.sql, read=self.dialect)
            if len(parsed) != 1 or not isinstance(parsed[0], exp.Query):
                return None
            tree = parsed[0]
            original = Counter(p.name for p in tree.find_all(exp.Placeholder))
            candidate = dict(plan.parameters)
            if set(original) != candidate.keys() or any(not _NAME.fullmatch(k) for k in candidate):
                return None
            # 授权器必须自行验证整个查询树；占位符为独立节点，绝不能当 SQL 文本。
            approved = await self.policy(tree, context, MappingProxyType(candidate))
            if approved is None or not isinstance(approved.tree, exp.Query):
                return None
            policy_params = dict(approved.policy_parameters)
            if candidate.keys() & policy_params.keys():
                return None
            if any(not _NAME.fullmatch(k) for k in policy_params):
                return None
            params = candidate | policy_params
            approved_tree = approved.tree.copy()
            bound = Counter(p.name for p in approved_tree.find_all(exp.Placeholder))
            if set(bound) != params.keys() or any(bound[name] < n for name, n in original.items()):
                return None
            for node in tuple(approved_tree.find_all(exp.Placeholder)):
                node.replace(exp.Var(this=":" + node.name))
            return replace(
                plan,
                sql=approved_tree.sql(
                    dialect=self.dialect, unsupported_level=sqlglot.ErrorLevel.RAISE
                ),
                parameters=params,
            )
        except (sqlglot.errors.SqlglotError, PermissionError):
            return None
