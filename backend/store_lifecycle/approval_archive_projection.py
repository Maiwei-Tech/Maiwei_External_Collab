"""Readable complete submitted fields for an authorized original applicant."""
import json

from auth.models import User
from .approval_archive import source_data


def submitted_fields(db, archive):
    snapshot = archive.form_snapshot or {}
    if archive.flow == "EXPENSE" and snapshot.get("shop_name"):
        result = [{"label": "店铺", "value": snapshot["shop_name"]},
                  {"label": "申请额度", "value": f"{snapshot['amount']} {snapshot['currency']}"},
                  {"label": "申请事由", "value": snapshot.get("reason", "")}]
        extended = snapshot.get("extended_fields") or {}
        definition = snapshot.get("category_definition") or {}
        for field in definition.get("fields", []):
            value = extended.get(field["key"])
            options = {item["value"]: item["label"] for item in field.get("options", [])}
            if value is not None:
                result.append({"label": field["label"], "value": str(options.get(value, value))})
        selected = snapshot.get("selected_approver") or {}
        if selected.get("label"):
            result.append({"label": "审批人", "value": selected["label"]})
        return result
    form = source_data(archive).get("form", [])
    if isinstance(form, str):
        try:
            form = json.loads(form)
        except ValueError:
            return []
    values = (archive.input_payload or {}).get("values") or {}
    departments = {item["id"]: item["name"] for item in snapshot.get("departments", [])}
    result = []

    def walk(controls, prefix=""):
        for control in controls if isinstance(controls, list) else []:
            if not isinstance(control, dict):
                continue
            name, kind, value = control.get("name"), control.get("type"), control.get("value")
            if kind == "fieldList":
                for index, row in enumerate(value or [], 1):
                    walk(row, f"{prefix}{name or '业务明细'}第 {index} 行 · ")
                continue
            if not name or kind in {"image", "attachmentV2", "text"} or value is None:
                continue
            if kind == "department":
                selected = values.get(control.get("id"))
                value = departments.get(selected) if isinstance(selected, str) else None
                if not value:
                    continue
            elif kind == "contact":
                selected = values.get(control.get("id"))
                selected = selected if isinstance(selected, list) else [selected]
                ids = [item for item in selected if type(item) is int]
                people = {person.id: person.full_name for person in db.query(User).filter(User.id.in_(ids))} if ids else {}
                value = "、".join(people[item] for item in ids if people.get(item))
                if not value:
                    continue
            elif isinstance(value, list):
                value = "、".join(str(item) for item in value if isinstance(item, (str, int, float)))
            elif isinstance(value, dict):
                continue
            if kind == "date":
                value = str(value)[:10]
            if kind in {"amount", "formula"}:
                currency = (control.get("ext") or {}).get("currency") or control.get("currency")
                if currency:
                    value = f"{value} {currency}"
            result.append({"label": prefix + str(name), "value": str(value)})

    walk(form)
    return result
