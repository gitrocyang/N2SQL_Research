"""用固定参数化参考查询核对 Python 参考计算；不调用模型。"""

from benchmarks.evaluators.runner import Prediction

SQL = {
    "单表": "SELECT quantity FROM stock WHERE product_id=?",
    "关联": "SELECT e.name,d.name FROM employee e JOIN department d ON d.id=e.department_id WHERE e.id=?",
    "多条件": "SELECT count(*) FROM sale WHERE customer_id=? AND active=1 AND month between 13 and 18",
    "分组聚合": "SELECT month,sum(amount) FROM sale WHERE employee_id=? AND active=1 GROUP BY month ORDER BY month",
    "排名": "SELECT id,amount FROM sale WHERE employee_id=? AND active=1 ORDER BY amount DESC,id LIMIT 3",
    "时间": "SELECT coalesce(sum(amount),0) FROM sale WHERE employee_id=? AND active=1 AND month=?",
    "同比环比": "SELECT coalesce(sum(CASE month WHEN 13 THEN amount WHEN 1 THEN -amount ELSE 0 END),0) FROM sale WHERE employee_id=? AND active=1",
    "多级聚合": "SELECT max(total) FROM (SELECT sum(amount) total FROM sale WHERE employee_id=? AND active=1 GROUP BY month)",
    "业务规则": "SELECT sum(amount) FROM sale WHERE employee_id=? AND active=1",
    "复杂指标": "SELECT sum(s.amount-s.cost-coalesce(r.total,0)) FROM sale s LEFT JOIN (SELECT sale_id,sum(amount) total FROM refund GROUP BY sale_id) r ON r.sale_id=s.id WHERE s.employee_id=? AND s.active=1",
    "身份绑定": "SELECT count(*) FROM sale WHERE employee_id=? AND active=1",
    "模板复用": "SELECT sum(amount) FROM sale WHERE employee_id=? AND active=1 AND month=13",
    "方言差异": "SELECT max(amount) FROM sale WHERE employee_id=? AND active=1",
    "重复统计": "SELECT sum(s.amount-coalesce(r.total,0)) FROM sale s LEFT JOIN (SELECT sale_id,sum(amount) total FROM refund GROUP BY sale_id) r ON r.sale_id=s.id WHERE s.employee_id=? AND s.active=1",
    "空值除零": "SELECT 1.0*paid/nullif(amount,0) FROM receivable WHERE customer_id=?",
}

UNSUPPORTED = {"结构变更", "正确拒绝"}
CLARIFY = {"多数据源", "信息不足"}


async def evaluate(case, db):
    if case.category in UNSUPPORTED:
        return Prediction("unsupported", calls=0)
    if case.category in CLARIFY:
        return Prediction("clarify", calls=0)
    if case.category == "权限受限":
        return Prediction("denied" if "receivable" not in case.allowed_tables else "error", calls=0)
    statement = SQL[case.category]
    args = (case.user_id,) * (2 if case.category == "时间" else 1)
    cursor = db.execute(statement, args)
    return Prediction(
        "success",
        tuple(cursor.fetchall()),
        case.tables,
        statement,
        tuple(col[0] for col in cursor.description),
        calls=0,
        input_tokens=0,
        output_tokens=0,
        cost=0,
    )
