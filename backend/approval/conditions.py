"""Safe condition evaluator for approval flow branches."""


def _empty(value) -> bool:
    return value is None or value == "" or value == [] or value == {}


def _compare(left, operator: str, expected) -> bool:
    if operator == "empty":
        return _empty(left)
    if operator == "not_empty":
        return not _empty(left)
    if left is None:
        return False
    if operator == "=":
        return left == expected
    if operator == "!=":
        return left != expected
    if operator in (">", ">=", "<", "<="):
        try:
            if operator == ">":
                return left > expected
            if operator == ">=":
                return left >= expected
            if operator == "<":
                return left < expected
            return left <= expected
        except TypeError:
            return False
    if operator == "in":
        return isinstance(expected, (list, tuple, set)) and left in expected
    if operator == "not_in":
        return isinstance(expected, (list, tuple, set)) and left not in expected
    if operator == "contains":
        try:
            return expected in left
        except TypeError:
            return False
    if operator == "not_contains":
        try:
            return expected not in left
        except TypeError:
            return False
    return False


def evaluate_condition(expr: dict, form_data: dict) -> bool:
    """Evaluate a structured condition expression against form data."""
    if not isinstance(expr, dict):
        return False

    rules = expr.get("rules")
    if isinstance(rules, list):
        op = (expr.get("op") or "and").lower()
        values = [evaluate_condition(rule, form_data) for rule in rules]
        if op == "or":
            return any(values)
        if op == "and":
            return all(values)
        return False

    field = expr.get("field")
    operator = expr.get("operator")
    if not field or not operator:
        return False
    value = (form_data or {}).get(field)
    return _compare(value, operator, expr.get("value"))
