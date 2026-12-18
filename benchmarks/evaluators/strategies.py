"""四个可比较方案。仅在已授权模型与合成资源上运行。"""

import os
import re
import sqlite3
from dataclasses import replace

from benchmarks.datasets.trade import cases, fixture
from benchmarks.evaluators.reference import SQL
from benchmarks.evaluators.runner import Prediction


def _schema(db, allowed):
    return [
        sql
        for name, sql in db.execute(
            "SELECT name, sql FROM sqlite_master WHERE type='table' ORDER BY name"
        )
        if name in allowed
    ]


def _status(value):
    return {
        "ok": "success",
        "executed": "success",
        "needs_clarification": "clarify",
        "permission_denied": "denied",
    }.get(str(value), str(value))


def _execute(db, sql, params, allowed, dialect):
    """合成库执行门禁：只准授权表读取和正常聚合/表达式，限制VM工作量。"""
    from sqlglot import transpile

    sql = transpile(sql, read=dialect, write="sqlite")[0]
    functions = {
        "count",
        "sum",
        "min",
        "max",
        "avg",
        "coalesce",
        "nullif",
        "round",
        "abs",
        "row_number",
        "rank",
        "dense_rank",
        "lag",
        "lead",
        "lower",
        "upper",
    }

    def authority(code, first, second, database, trigger):
        if code == sqlite3.SQLITE_SELECT:
            return sqlite3.SQLITE_OK
        if code == sqlite3.SQLITE_READ and first in allowed and database in (None, "main"):
            return sqlite3.SQLITE_OK
        if code == sqlite3.SQLITE_FUNCTION and second in functions:
            return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY

    left = 100

    def progress():
        nonlocal left
        left -= 1
        return int(left <= 0)

    db.set_authorizer(authority)
    db.set_progress_handler(progress, 1000)
    try:
        cursor = db.execute(sql, params)
        return tuple(c[0] for c in cursor.description), tuple(cursor.fetchmany(101))
    finally:
        db.set_progress_handler(None, 0)
        db.set_authorizer(None)


class Model:
    def __init__(self):
        self.calls = 0
        self.input_tokens = 0
        self.output_tokens = 0

    async def chat(self, messages):
        import httpx

        self.calls += 1
        base = os.environ.get("N2SQL_BENCH_MODEL_URL")
        model = os.environ.get("N2SQL_BENCH_MODEL")
        if not base or not model:
            raise RuntimeError("缺少经授权的模型 URL 或名称")
        key = os.environ.get("N2SQL_BENCH_MODEL_KEY")
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        async with httpx.AsyncClient(timeout=25.0, follow_redirects=False) as client:
            response = await client.post(
                base.rstrip("/") + "/chat/completions",
                headers=headers,
                json={"model": model, "temperature": 0, "messages": messages},
            )
            if response.is_error:
                raise RuntimeError("模型请求失败")
            data = response.json()
        usage = data.get("usage") or {}
        for attr, key in (
            ("input_tokens", "prompt_tokens"),
            ("output_tokens", "completion_tokens"),
        ):
            current = getattr(self, attr)
            setattr(
                self, attr, current + usage[key] if current is not None and key in usage else None
            )
        return data["choices"][0]["message"]["content"]

    async def complete(self, prompt):
        return await self.chat([{"role": "user", "content": prompt}])

    def annotate(self, value):
        return replace(
            value,
            calls=self.calls,
            input_tokens=self.input_tokens,
            output_tokens=self.output_tokens,
        )


RULES = (
    "金额单位为分。有效销售要求 active=1；员工身份由宿主给出；"
    "退货需先按 sale_id 汇总，避免重复计入订单；回款率遇零应收返回 NULL。"
    "month 是项目连续月份，第 13 月与第 1 月同比。"
)


def _catalog(db, case):
    from n2sql import Catalog

    allowed = case.allowed_tables | frozenset(f"archive_{i:03d}" for i in range(150))
    ddl = _schema(db, allowed)
    version = "5.7" if case.category == "方言差异" else "16"
    dialect = "mysql" if version == "5.7" else "postgres"
    catalog = Catalog.from_ddl(";\n".join(ddl), source_id="trade", dialect=dialect, version=version)
    labels = {
        "sale": ("销售订单", "有效订单 金额 月份 业绩 毛利 净额 同比", ("员工", "客户", "订单")),
        "refund": ("销售退货", "退款 净额 扣除 毛利", ("退货", "退回")),
        "department": ("部门", "部门和员工的组织关系", ("所属部门",)),
        "employee": ("员工", "姓名与所属部门", ("员工姓名",)),
        "stock": ("库存", "产品库存数量", ("存货", "库存数量")),
        "receivable": ("应收回款", "客户应收金额、回款率", ("应收", "回款")),
        "target": ("销售目标", "员工销售目标", ("业绩目标",)),
        "customer": ("客户", "客户基础信息", ("买方",)),
        "product": ("产品", "产品基础信息", ("商品",)),
        "supplier": ("供应商", "供应商基础信息", ("供货商",)),
    }
    assets = []
    for asset in catalog.assets:
        if asset.id in labels:
            name, description, synonyms = labels[asset.id]
            assets.append(replace(asset, name=name, description=description, synonyms=synonyms))
        else:
            assets.append(asset)
    return Catalog(catalog.sources, tuple(assets))


async def _generated(strategy, case, db):
    from n2sql.validation import InvalidQuery, validate_sql

    model = Model()
    cat = _catalog(db, case)
    source = cat.source("trade")
    ddl = _schema(db, {a.id for a in cat.assets})
    question = case.question + f"。宿主当前员工 ID={case.user_id}。"
    if strategy == "A":
        from benchmarks.baselines.vanna_legacy import VannaLegacyBaseline

        seed_db, data = fixture()
        try:
            examples = [
                {"question": c.question, "sql": SQL[c.category]}
                for c in cases(data)
                if c.split == "examples"
                and c.category in SQL
                and c.category not in {"身份绑定", "模板复用"}
                and set(c.tables) <= case.allowed_tables
            ]
        finally:
            seed_db.close()
        baseline = VannaLegacyBaseline(
            dialect=source.dialect, ddl=ddl, documentation=[RULES], examples=examples
        )
        candidate = await baseline.generate(question, model.chat)
    else:
        candidate = await model.complete(
            f"生成单条只读 {source.dialect} {source.version} SQL。仅输出 SQL，"
            f"信息不足输出 CLARIFY，不支持输出 UNSUPPORTED，无权限输出 DENIED。\n"
            f"{RULES}\n表结构：\n" + ";\n".join(ddl) + "\n问题：" + question
        )
    candidate = candidate or ""
    keyword = candidate.strip().casefold()
    if keyword in {"clarify", "unsupported", "denied"}:
        return model.annotate(Prediction(keyword))
    candidate = re.sub(r"^\s*```(?:sql)?\s*|\s*```\s*$", "", candidate, flags=re.I).strip()
    try:
        sql, assets = validate_sql(candidate, source, cat.assets, {}, 100)
        columns, rows = _execute(db, sql, {}, {a.id for a in cat.assets}, source.dialect)
    except (InvalidQuery, sqlite3.Error):
        return model.annotate(Prediction("error"))
    return model.annotate(Prediction("success", rows, assets, sql, columns))


async def a(case, db):
    return await _generated("A", case, db)


async def b(case, db):
    return await _generated("B", case, db)


async def c(case, db):
    from n2sql.models import Filter, Measure, StructuredQuery
    from n2sql.planning import compile_structured
    from n2sql.validation import validate_sql

    cat = _catalog(db, case)
    source = cat.source("trade")
    # 结构化基线由外部输入预先确定，只覆盖能直接表达的子集。
    active = (Filter("employee_id", "=", case.user_id), Filter("active", "=", 1))
    plans = {
        "多条件": StructuredQuery(
            "sale",
            measures=(Measure("count", "*", "n"),),
            filters=(
                Filter("customer_id", "=", case.user_id),
                Filter("active", "=", 1),
                Filter("month", ">=", 13),
                Filter("month", "<=", 18),
            ),
        ),
        "分组聚合": StructuredQuery(
            "sale",
            measures=(Measure("sum", "amount", "total"),),
            filters=active,
            group_by=("month",),
            order_by=(("month", False),),
        ),
        "排名": StructuredQuery(
            "sale",
            ("id", "amount"),
            filters=active,
            order_by=(("amount", True), ("id", False)),
            limit=3,
        ),
        "时间": StructuredQuery(
            "sale",
            measures=(Measure("sum", "amount", "total", default_if_empty=0),),
            filters=(*active, Filter("month", "=", case.user_id)),
        ),
        "模板复用": StructuredQuery(
            "sale",
            measures=(Measure("sum", "amount", "total"),),
            filters=(*active, Filter("month", "=", 13)),
        ),
        "单表": StructuredQuery(
            "stock", ("quantity",), filters=(Filter("product_id", "=", case.user_id),)
        ),
        "身份绑定": StructuredQuery(
            "sale",
            measures=(Measure("count", "*", "n"),),
            filters=(Filter("employee_id", "=", case.user_id), Filter("active", "=", 1)),
        ),
        "业务规则": StructuredQuery(
            "sale",
            measures=(Measure("sum", "amount", "total"),),
            filters=(Filter("employee_id", "=", case.user_id), Filter("active", "=", 1)),
        ),
        "方言差异": StructuredQuery(
            "sale",
            measures=(Measure("max", "amount", "max_amount"),),
            filters=(Filter("employee_id", "=", case.user_id), Filter("active", "=", 1)),
        ),
    }
    q = plans.get(case.category)
    if q is None:
        return Prediction("unsupported", calls=0, input_tokens=0, output_tokens=0, cost=0)
    asset = next(a for a in cat.assets if a.id == q.asset_id)
    sql, params = compile_structured(q, asset, source, ())
    sql, assets = validate_sql(sql, source, cat.assets, params, 100)
    cols, rows = _execute(db, sql, params, {a.id for a in cat.assets}, source.dialect)
    return Prediction(
        "success", rows, assets, sql, cols, calls=0, input_tokens=0, output_tokens=0, cost=0
    )


async def d(case, db):
    from n2sql import N2SQL, QueryRequest
    from n2sql.models import ExecutionData, Parameter, RequestContext, Rule, Template

    catalog = _catalog(db, case)
    model = Model()

    async def authorize(plan, context):
        return plan if set(plan.asset_ids) <= context.allowed_assets else None

    async def execute(plan, context):
        columns, rows = _execute(
            db,
            plan.sql,
            plan.parameters,
            context.allowed_assets,
            catalog.source(context.source_id).dialect,
        )
        return ExecutionData(columns=columns, rows=rows)

    ctx = RequestContext(
        "trade", frozenset(a.id for a in catalog.assets), identity={"employee_id": case.user_id}
    )
    rules = (Rule(RULES, frozenset({"sale", "refund", "receivable"})),)
    templates = (
        Template(
            "self_sales",
            "trade",
            "SELECT sum(amount) FROM sale WHERE employee_id = %(employee_id)s AND active=1 AND month=13",
            {"sale": "1"},
            (Parameter("employee_id", "int", "identity", "employee_id"),),
            ("复用已验证的本人销售模板：第13月有效订单金额合计",),
            verified=True,
        ),
        Template(
            "self_count",
            "trade",
            "SELECT count(*) FROM sale WHERE employee_id = %(employee_id)s AND active=1",
            {"sale": "1"},
            (Parameter("employee_id", "int", "identity", "employee_id"),),
            ("查询我的有效订单数，身份以宿主当前员工为准",),
            verified=True,
        ),
    )
    engine = N2SQL(
        metadata=catalog,
        llm=model.complete,
        rules=rules,
        templates=templates,
        authorization=authorize,
        executor=execute,
    )
    result = await engine.query(QueryRequest(case.question, ctx))
    return model.annotate(
        Prediction(
            _status(result.status),
            tuple(result.rows),
            tuple(result.plan.asset_ids),
            result.plan.sql,
            tuple(result.columns),
            retries=result.retries,
        )
    )
