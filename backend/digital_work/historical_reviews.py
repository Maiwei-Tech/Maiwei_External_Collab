"""历史审批保留原口径，不以现行公式重算，不修改来源。"""
import json
import re

EMPLOYEE_APPROVAL = "00000000-0000-4000-8000-5e3b2345c900"
DIMENSIONS = ("工作效率", "项目交付", "流程规范", "团队协作", "沟通反馈")


def historical_fields(source):
    if source.get("definition_code") != EMPLOYEE_APPROVAL or source.get("status") != "APPROVED":
        raise ValueError("仅可导入已通过的员工绩效审批")
    fields = json.loads(source["form"])
    def value(label):
        matches = [field.get("value") for field in fields if field.get("name") == label]
        if len(matches) != 1:
            raise ValueError(f"历史字段缺失或重复: {label}")
        return matches[0]
    month = str(value("绩效日期"))[:7]
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", month):
        raise ValueError("历史绩效月份不明确")
    def scores(label):
        rows = value(label)
        if len(rows) != 1:
            raise ValueError("评分明细必须恰有一行")
        result = {f["name"]: f.get("value") for f in rows[0] if f["name"] in DIMENSIONS}
        if set(result) != set(DIMENSIONS) or any(
            not isinstance(v, (int, float)) or isinstance(v, bool) or not 0 <= v <= 2
            for v in result.values()
        ):
            raise ValueError("历史五项评分不完整")
        return result
    totals = [f for f in fields if f["name"].startswith("员工总绩效")]
    if len(totals) != 1 or not isinstance(totals[0].get("value"), (int, float)):
        raise ValueError("缺少原始绩效结果")
    return {"month": month, "self_scores": scores("员工自评打分"),
            "reviewer_scores": scores("主管评分"),
            "self_comment": value("员工自评评语"),
            "reviewer_comment": value("主管自评评语"),
            "original_value": totals[0]["value"], "original_rule": totals[0]["name"],
            "serial_number": source["serial_number"], "approved_at": source["end_time"]}
