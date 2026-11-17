from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Dict, Iterable, Optional
from xml.etree import ElementTree as ET


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _children(parent: Optional[ET.Element], name: str) -> list[ET.Element]:
    if parent is None:
        return []
    return [child for child in list(parent) if _local_name(child.tag) == name]


def _first(parent: Optional[ET.Element], path: Iterable[str]) -> Optional[ET.Element]:
    node = parent
    for name in path:
        matches = _children(node, name)
        if not matches:
            return None
        node = matches[0]
    return node


def _text(parent: Optional[ET.Element], path: Iterable[str]) -> Optional[str]:
    node = _first(parent, path)
    if node is None:
        return None
    return (node.text or "").strip()


def _decode_task_xml(path: Path) -> str:
    raw = path.read_bytes()
    for encoding in ("utf-8-sig", "utf-16", "utf-16-le", "gb18030"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _default_external_writes() -> Dict[str, bool]:
    return {
        "scripts": False,
        "businessDb": False,
        "amazonAds": False,
        "feishu": False,
        "nas": False,
    }


def _parse_actions(root: ET.Element) -> list[Dict[str, Any]]:
    actions_parent = _first(root, ("Actions",))
    actions: list[Dict[str, Any]] = []
    for node in _children(actions_parent, "Exec"):
        action = {
            "type": "Exec",
            "command": _text(node, ("Command",)) or "",
            "arguments": _text(node, ("Arguments",)),
            "workingDirectory": _text(node, ("WorkingDirectory",)),
        }
        actions.append(action)
    return actions


def _parse_principals(root: ET.Element) -> list[Dict[str, Any]]:
    principals_parent = _first(root, ("Principals",))
    principals: list[Dict[str, Any]] = []
    for node in _children(principals_parent, "Principal"):
        principals.append(
            {
                "id": node.attrib.get("id"),
                "userId": _text(node, ("UserId",)),
                "logonType": _text(node, ("LogonType",)),
                "runLevel": _text(node, ("RunLevel",)),
            }
        )
    return principals


def _parse_triggers(root: ET.Element) -> list[Dict[str, Any]]:
    triggers_parent = _first(root, ("Triggers",))
    triggers: list[Dict[str, Any]] = []
    for node in list(triggers_parent or []):
        trigger = {
            "type": _local_name(node.tag),
            "startBoundary": _text(node, ("StartBoundary",)),
            "enabled": _text(node, ("Enabled",)),
        }
        triggers.append(trigger)
    return triggers


def _wrapper_evidence(task_uri: Optional[str], actions: list[Dict[str, Any]], principals: list[Dict[str, Any]], triggers: list[Dict[str, Any]]) -> Dict[str, Any]:
    present = ["Task XML"]
    if task_uri:
        present.append("TaskPath")
    primary_action = actions[0] if actions else {}
    if primary_action.get("command"):
        present.append("Actions.Execute")
    if primary_action.get("arguments") is not None:
        present.append("Actions.Arguments")
    if any(item.get("userId") for item in principals):
        present.append("Principal.UserId")
    if any(item.get("runLevel") for item in principals):
        present.append("Principal.RunLevel")
    if triggers:
        present.append("Triggers")

    required = [
        "Task XML",
        "TaskPath",
        "Actions.Execute",
        "Actions.Arguments",
        "Principal.UserId",
        "Principal.RunLevel",
        "Triggers",
    ]
    missing = [item for item in required if item not in present]
    return {
        "actionCount": len(actions),
        "requiredArtifactsPresent": present,
        "missingRequiredArtifacts": missing,
        "readyForWrapperMapping": not missing,
    }


def parse_windows_task_xml(task_xml: str) -> Dict[str, Any]:
    root = ET.fromstring(task_xml)
    task_uri = _text(root, ("RegistrationInfo", "URI"))
    actions = _parse_actions(root)
    principals = _parse_principals(root)
    triggers = _parse_triggers(root)
    return {
        "taskUri": task_uri,
        "actions": actions,
        "primaryAction": actions[0] if actions else None,
        "principals": principals,
        "triggers": triggers,
        "wrapperEvidence": _wrapper_evidence(task_uri, actions, principals, triggers),
    }


def parse_windows_task_xml_file(path: str | Path) -> Dict[str, Any]:
    task_xml_path = Path(path)
    return parse_windows_task_xml(_decode_task_xml(task_xml_path))


def build_windows_task_action_parse_packet(parser_report: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "ok": True,
        "readOnly": True,
        "legacyRunnerStarted": False,
        "externalWrites": _default_external_writes(),
        "parserReport": parser_report,
        "detail": "Parsed only. No Windows Task, script, Feishu notification, Amazon Ads write, business DB write, or NAS write was executed.",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Parse an exported Windows Task XML into mwkj2 wrapper evidence.")
    parser.add_argument("task_xml", help="Path to an Export-ScheduledTask or schtasks /XML file.")
    args = parser.parse_args()
    parser_report = parse_windows_task_xml_file(args.task_xml)
    print(json.dumps(build_windows_task_action_parse_packet(parser_report), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
