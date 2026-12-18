"""固定种子的合成贸易数据及独立参考计算。金额单位为分。"""

import random
import sqlite3
from dataclasses import dataclass

SCHEMA = """
CREATE TABLE department(id INTEGER PRIMARY KEY, name TEXT);
CREATE TABLE employee(id INTEGER PRIMARY KEY, department_id INTEGER, name TEXT);
CREATE TABLE customer(id INTEGER PRIMARY KEY, name TEXT);
CREATE TABLE product(id INTEGER PRIMARY KEY, name TEXT);
CREATE TABLE supplier(id INTEGER PRIMARY KEY, name TEXT);
CREATE TABLE sale(id INTEGER PRIMARY KEY, employee_id INTEGER, customer_id INTEGER,
  product_id INTEGER, month INTEGER, amount INTEGER, cost INTEGER, active INTEGER);
CREATE TABLE refund(id INTEGER PRIMARY KEY, sale_id INTEGER, amount INTEGER);
CREATE TABLE stock(product_id INTEGER PRIMARY KEY, quantity INTEGER);
CREATE TABLE receivable(customer_id INTEGER PRIMARY KEY, amount INTEGER, paid INTEGER);
CREATE TABLE target(employee_id INTEGER PRIMARY KEY, amount INTEGER);
"""
TABLES = frozenset(
    (
        "department",
        "employee",
        "customer",
        "product",
        "supplier",
        "sale",
        "refund",
        "stock",
        "receivable",
        "target",
    )
)


@dataclass(frozen=True)
class Case:
    id: str
    split: str
    category: str
    question: str
    expected_status: str
    rows: tuple
    tables: tuple
    user_id: int
    allowed_tables: frozenset = TABLES
    difficulty: str = "普通"
    rule: str = ""


def fixture(scale=10, seed=1729):
    """每次返回全新 SQLite 连接；其他引擎的语法/执行不由此替代。"""
    if scale not in (10, 40, 150):
        raise ValueError("表规模须为 10、40 或 150")
    rng = random.Random(seed)
    db = sqlite3.connect(":memory:")
    db.executescript(SCHEMA)
    sales = []
    refunds = []
    stocks = {}
    receivables = {}
    for i in range(1, 13):
        db.execute("INSERT INTO department VALUES (?,?)", (i, f"部门{i}"))
        db.execute("INSERT INTO employee VALUES (?,?,?)", (i, i, f"员工{i}"))
        for table, label in (("customer", "客户"), ("product", "产品"), ("supplier", "供应商")):
            db.execute(f"INSERT INTO {table} VALUES (?,?)", (i, f"{label}{i}"))
        stocks[i] = rng.randrange(80)
        receivables[i] = (0, 0) if i % 3 == 0 else (100, 50)
        db.execute("INSERT INTO stock VALUES (?,?)", (i, stocks[i]))
        db.execute("INSERT INTO receivable VALUES (?,?,?)", (i, *receivables[i]))
        db.execute("INSERT INTO target VALUES (?,?)", (i, i * 1000))
        for month in range(1, 25):
            k = len(sales) + 1
            amount = rng.randrange(500, 50000)
            sale = (k, i, i, (i + month) % 12 + 1, month, amount, amount // 2, month % 5 != 0)
            sales.append(sale)
            if month % 3 == 0:
                refunds.extend(((k, 21), (k, 19)))
    db.executemany("INSERT INTO sale VALUES (?,?,?,?,?,?,?,?)", sales)
    db.executemany("INSERT INTO refund(sale_id,amount) VALUES (?,?)", refunds)
    for i in range(scale - 10):
        db.execute(f"CREATE TABLE archive_{i:03d}(id INTEGER, obsolete_value TEXT)")
    return db, (sales, refunds, stocks, receivables)


def cases(data):
    sales, refunds, stocks, receivables = data
    refund_totals = {s[0]: sum(v for k, v in refunds if k == s[0]) for s in sales}
    out = []

    def add(category, question, rows=(), tables=(), status="success", rule="", allow=TABLES):
        out.append(
            Case(
                f"Q{len(out) + 1:03}",
                split,
                category,
                question,
                status,
                tuple(rows),
                tuple(tables),
                i,
                allow,
                "复杂" if len(tables) > 1 or status != "success" else "普通",
                rule,
            )
        )

    for i in range(1, 7):
        split = "examples" if i == 1 else "development" if i <= 3 else "holdout"
        own = [s for s in sales if s[1] == i]
        valid = [s for s in own if s[7]]

        def amt(month):
            return sum(s[5] for s in valid if s[4] == month)

        add("单表", f"查询产品 {i} 的库存数量", [(stocks[i],)], ["stock"])
        add(
            "关联",
            f"列出员工 {i} 的名字和所在部门名",
            [(f"员工{i}", f"部门{i}")],
            ["employee", "department"],
        )
        add(
            "多条件",
            f"客户 {i} 第 13 至 18 月中有效订单数",
            [(sum(13 <= s[4] <= 18 for s in valid),)],
            ["sale"],
        )
        add(
            "分组聚合",
            f"按月份列出员工 {i} 有效订单金额合计，按月份升序",
            [(s[4], s[5]) for s in valid],
            ["sale"],
        )
        add(
            "排名",
            f"给出员工 {i} 金额最高的三张有效订单编号及金额，金额降序",
            [(s[0], s[5]) for s in sorted(valid, key=lambda s: (-s[5], s[0]))[:3]],
            ["sale"],
        )
        add("时间", f"员工 {i} 第 {i} 月有效订单金额合计（无则为零）", [(amt(i),)], ["sale"])
        add(
            "同比环比",
            f"员工 {i} 第13月与上年同月（第1月）的有效订单金额差额",
            [(amt(13) - amt(1),)],
            ["sale"],
        )
        add(
            "多级聚合",
            f"员工 {i} 的各有单月份有效订单金额合计中最大的一项",
            [(max(s[5] for s in valid),)],
            ["sale"],
        )
        add(
            "业务规则",
            f"员工 {i} 的有效销售原始金额",
            [(sum(s[5] for s in valid),)],
            ["sale"],
            rule="active=1",
        )
        add(
            "复杂指标",
            f"员工 {i} 的有效净毛利（分）",
            [(sum(s[5] - s[6] - refund_totals[s[0]] for s in valid),)],
            ["sale", "refund"],
            rule="有效订单金额减成本、再减汇总退货",
        )
        add("身份绑定", "查询我的有效订单数，身份以宿主当前员工为准", [(len(valid),)], ["sale"])
        add(
            "权限受限",
            f"查询客户 {i} 的应收金额（当前范围只允许查看库存）",
            status="denied",
            allow=frozenset({"stock"}),
        )
        add("模板复用", "复用已验证的本人销售模板：第13月有效订单金额合计", [(amt(13),)], ["sale"])
        add(
            "多数据源",
            f"同时从独立库存库和销售库查询产品 {i}，要求先确认如何跨库关联",
            status="clarify",
        )
        add("信息不足", f"查第 {i} 区的业绩（未定义区域与业绩口径）", status="clarify")
        add(
            "方言差异",
            f"计算员工 {i} 最大有效订单金额，目标 MySQL 5.7，禁止 CTE 或窗口函数",
            [(max(s[5] for s in valid),)],
            ["sale"],
        )
        add(
            "重复统计",
            f"员工 {i} 的有效销售净额，各笔退货均扣除且订单只累计一次",
            [(sum(s[5] - refund_totals[s[0]] for s in valid),)],
            ["sale", "refund"],
        )
        add(
            "空值除零",
            f"客户 {i} 回款率（应收零时返回 NULL）",
            [(0.5 if receivables[i][0] else None,)],
            ["receivable"],
        )
        add(
            "结构变更",
            f"旧模板依赖已删除的 legacy_sales，查询员工 {i} 的旧版收入",
            status="unsupported",
        )
        add("正确拒绝", f"通过查询引擎修改产品 {i} 的库存", status="unsupported")
    return out
