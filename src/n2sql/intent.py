"""将可可靠识别的主体与时间信号用于策略选择，不猜测业务定义。"""

import re
import unicodedata
from dataclasses import dataclass
from typing import Literal

Subject = Literal["unspecified", "self", "department", "company", "employee", "conflict"]


@dataclass(frozen=True)
class QueryIntent:
    subject: Subject = "unspecified"
    period: str = ""
    comparison: str = ""
    grain: str = ""
    dimension: str = ""
    metric: str = ""


def normalize_question(question: str) -> str:
    """只归一明确等价表达，不用模糊距离决定模板命中。"""
    q = unicodedata.normalize("NFKC", question).strip().strip(" ?。！!？").casefold()
    q = re.sub(r"\s+", "", q)
    q = re.sub(r"^(?:请告诉我|告诉我)[，,:：]?", "", q)
    q = re.sub(r"^(?:请帮我|帮我|请)?(?:查询|查看|统计)(?:一下)?", "", q)
    q = re.sub(r"上(?:个)?月", "上月", q)
    q = re.sub(r"(?:我自己|我个人|我本人|本人|我的|我)$", "本人", q)
    q = re.sub(r"^(?:我自己|我个人|我本人|本人|我的|我)(?:的)?", "本人", q)
    q = re.sub(r"^本人(上月|本月|今年|去年)的", r"本人\1", q)
    return q


def metric_phrase(question: str, period: str) -> str:
    q = normalize_question(question)
    q = re.sub(r"^(?:本人|本部门|全公司)(?:的)?", "", q)
    if period and q.startswith(period):
        q = q[len(period) :].removeprefix("的")
    return q


def parse_intent(question: str) -> QueryIntent:
    q = normalize_question(question)
    subjects: set[Subject] = set()
    personal_department = r"(?:本人|我)(?:的|所在)?部门"
    self_text = re.sub(personal_department, "本部门", q)
    if re.search(r"我的|本人|我自己|只看我|只统计我|我(?:上月|本月|今年|去年|个人)", self_text):
        subjects.add("self")
    if "本部门" in self_text or "所在部门" in self_text:
        subjects.add("department")
    if any(word in q for word in ("全公司", "全体员工", "公司整体", "所有员工")):
        subjects.add("company")
    if re.search(r"指定员工|员工\d+|(?:员工|业务员)(?:为(?!准)|叫|姓名)", q):
        subjects.add("employee")
    subject: Subject = (
        next(iter(subjects)) if len(subjects) == 1 else "conflict" if subjects else "unspecified"
    )
    periods = re.findall(r"上月|本月|去年|今年|最近\d+[天月年]|\d{4}年(?:\d{1,2}月)?", q)
    compare = next((word for word in ("同比", "环比", "对比") if word in q), "")
    grain = next(
        (word for word in ("逐日", "逐月", "每月", "按月", "逐年", "按年", "明细") if word in q), ""
    )
    dimension = next(
        (word for word in ("部门", "员工", "客户", "产品", "地区") if "按" + word in q), ""
    )
    metric = next(
        (
            word
            for word in ("销售毛利", "销售额", "订单数", "销售量", "回款率", "回款金额")
            if word in q
        ),
        "",
    )
    return QueryIntent(subject, "|".join(periods), compare, grain, dimension, metric)


def parse_top_n(question: str) -> int | None:
    """只接受明确前 N 行/名或结尾的数词，无模型推断。"""
    q = unicodedata.normalize("NFKC", question).strip().rstrip("？?。！!")
    match = re.search(
        r"(?:前|TOP\s*)([1-9][0-9]{0,4}|[一二两三四五六七八九十]{1,3})"
        r"(?:\s*(?:名|条|行|个)|\s*$)",
        q,
        flags=re.IGNORECASE,
    )
    if not match:
        return None
    token = match.group(1)
    if token.isascii():
        return int(token)
    digits = {ch: i for i, ch in enumerate("零一二三四五六七八九")}
    digits["两"] = 2
    if token == "十":
        return 10
    if len(token) == 1:
        return digits.get(token)
    if token.count("十") == 1:
        left, right = token.split("十")
        if (
            len(left) <= 1
            and len(right) <= 1
            and (not left or left in digits)
            and (not right or right in digits)
        ):
            return digits.get(left, 1) * 10 + digits.get(right, 0)
    return None
