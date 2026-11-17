"""Approval template validation."""

from approval import constants as C


class TemplateValidationError(ValueError):
    """Raised when an approval template draft cannot be published."""


def validate_template_config(base_config: dict, form_schema: dict, flow_schema: dict, settings: dict) -> None:
    name = (base_config or {}).get("name", "").strip()
    if not name:
        raise TemplateValidationError("审批名称不能为空")

    fields = (form_schema or {}).get("fields") or []
    keys = [field.get("key") for field in fields if field.get("key")]
    if len(keys) != len(set(keys)):
        raise TemplateValidationError("表单字段 key 不能重复")

    nodes = (flow_schema or {}).get("nodes") or []
    node_types = [node.get("type") for node in nodes]
    if "submit" not in node_types:
        raise TemplateValidationError("流程必须包含提交节点")
    if "end" not in node_types:
        raise TemplateValidationError("流程必须包含结束节点")

    allowed_types = {
        C.NODE_SUBMIT,
        C.NODE_APPROVAL,
        C.NODE_HANDLER,
        C.NODE_CC,
        C.NODE_CONDITION,
        C.NODE_END,
    }
    allowed_strategies = {C.STRATEGY_ANY, C.STRATEGY_ALL, C.STRATEGY_SEQUENCE}
    node_keys = [node.get("key") for node in nodes if node.get("key")]
    if len(node_keys) != len(nodes) or len(node_keys) != len(set(node_keys)):
        raise TemplateValidationError("流程节点 key 不能为空且不能重复")
    node_key_set = set(node_keys)

    for node in nodes:
        key = node.get("key")
        node_type = node.get("type")
        node_name = node.get("name") or key
        if node_type not in allowed_types:
            raise TemplateValidationError(f"流程节点类型无效:{node_name}")

        if node_type in (C.NODE_APPROVAL, C.NODE_HANDLER):
            strategy = node.get("strategy") or C.STRATEGY_ANY
            if strategy not in allowed_strategies:
                raise TemplateValidationError(f"审批方式无效:{node_name}")

        if node_type in (C.NODE_APPROVAL, C.NODE_HANDLER, C.NODE_CC):
            _validate_assignee_rule(node.get("assignee_rule") or {}, node_name)

        if node_type == C.NODE_CONDITION:
            branches = node.get("branches") or []
            if not branches:
                raise TemplateValidationError(f"条件节点缺少分支:{node_name}")
            for branch in branches:
                if branch.get("next") not in node_key_set:
                    raise TemplateValidationError(f"条件分支下一节点无效:{node_name}")
                if branch.get("default"):
                    continue
                condition = branch.get("condition") or {}
                if not condition.get("field") or not condition.get("operator"):
                    raise TemplateValidationError(f"条件分支配置不完整:{node_name}")
            continue

        if node_type != C.NODE_END and node.get("next") not in node_key_set:
            raise TemplateValidationError(f"节点下一步无效:{node_name}")


def _validate_assignee_rule(rule: dict, node_name: str) -> None:
    kind = rule.get("type")
    if not kind:
        raise TemplateValidationError(f"节点缺少处理人:{node_name}")
    if kind == "users_by_name" and not rule.get("names"):
        raise TemplateValidationError(f"节点缺少处理人:{node_name}")
    if kind == "users" and not rule.get("user_ids"):
        raise TemplateValidationError(f"节点缺少处理人:{node_name}")
    if kind == "form_user_field" and not rule.get("field_key"):
        raise TemplateValidationError(f"节点缺少表单联系人字段:{node_name}")
    if kind == "role" and not (rule.get("role_ids") or rule.get("role_codes")):
        raise TemplateValidationError(f"节点缺少角色范围:{node_name}")
    if kind in ("department", "department_head") and not rule.get("department_ids"):
        raise TemplateValidationError(f"节点缺少部门范围:{node_name}")
