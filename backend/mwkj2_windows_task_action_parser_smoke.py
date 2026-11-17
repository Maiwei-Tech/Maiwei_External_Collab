from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from mwkj2_windows_task_action_parser import (  # noqa: E402
    build_windows_task_action_parse_packet,
    parse_windows_task_xml,
)


SAMPLE_TASK_XML = """<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.4" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <URI>\\每日美工图片同步</URI>
    <Author>MWKJ2</Author>
  </RegistrationInfo>
  <Triggers>
    <CalendarTrigger>
      <StartBoundary>2026-06-09T08:30:00</StartBoundary>
      <Enabled>true</Enabled>
      <ScheduleByDay>
        <DaysInterval>1</DaysInterval>
      </ScheduleByDay>
    </CalendarTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <UserId>MWKJ\\scheduler</UserId>
      <LogonType>Password</LogonType>
      <RunLevel>HighestAvailable</RunLevel>
    </Principal>
  </Principals>
  <Actions Context="Author">
    <Exec>
      <Command>C:\\Users\\Administrator\\anaconda3\\python.exe</Command>
      <Arguments>C:\\mwkj2\\scripts\\sync_artwork_images.py --dry-run</Arguments>
      <WorkingDirectory>C:\\mwkj2</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"""


def run_windows_task_action_parser_smoke() -> None:
    parsed = parse_windows_task_xml(SAMPLE_TASK_XML)
    primary_action = parsed["primaryAction"]
    evidence = parsed["wrapperEvidence"]
    principal = parsed["principals"][0]
    trigger = parsed["triggers"][0]
    packet = build_windows_task_action_parse_packet(parsed)

    with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".xml", delete=False) as handle:
        handle.write(SAMPLE_TASK_XML)
        task_xml_path = Path(handle.name)

    try:
        completed = subprocess.run(
            [
                sys.executable,
                str(Path(__file__).with_name("mwkj2_windows_task_action_parser.py")),
                str(task_xml_path),
            ],
            check=False,
            capture_output=True,
            text=True,
        )
    finally:
        task_xml_path.unlink(missing_ok=True)

    cli_payload = json.loads(completed.stdout) if completed.returncode == 0 else {}
    checks = {
        "task_uri": parsed["taskUri"] == "\\每日美工图片同步",
        "primary_command": primary_action["command"].endswith("python.exe"),
        "primary_arguments": "sync_artwork_images.py --dry-run" in primary_action["arguments"],
        "working_directory": primary_action["workingDirectory"] == "C:\\mwkj2",
        "principal": principal["userId"] == "MWKJ\\scheduler"
        and principal["runLevel"] == "HighestAvailable",
        "trigger": trigger["type"] == "CalendarTrigger"
        and trigger["startBoundary"] == "2026-06-09T08:30:00",
        "required_artifacts": evidence["readyForWrapperMapping"] is True
        and evidence["missingRequiredArtifacts"] == []
        and {
            "Task XML",
            "TaskPath",
            "Actions.Execute",
            "Actions.Arguments",
            "Principal.UserId",
            "Principal.RunLevel",
            "Triggers",
        }.issubset(set(evidence["requiredArtifactsPresent"])),
        "packet_no_side_effects": packet["ok"] is True
        and packet["readOnly"] is True
        and packet["legacyRunnerStarted"] is False
        and packet["externalWrites"]["scripts"] is False
        and packet["externalWrites"]["businessDb"] is False
        and packet["externalWrites"]["amazonAds"] is False
        and packet["externalWrites"]["feishu"] is False
        and packet["externalWrites"]["nas"] is False
        and packet["parserReport"] is parsed,
        "cli_json": completed.returncode == 0
        and cli_payload["readOnly"] is True
        and cli_payload["legacyRunnerStarted"] is False
        and cli_payload["externalWrites"]["scripts"] is False
        and cli_payload["externalWrites"]["businessDb"] is False
        and cli_payload["externalWrites"]["amazonAds"] is False
        and cli_payload["externalWrites"]["feishu"] is False
        and cli_payload["externalWrites"]["nas"] is False
        and cli_payload["parserReport"]["primaryAction"]["command"].endswith("python.exe")
        and cli_payload["parserReport"]["wrapperEvidence"]["readyForWrapperMapping"] is True,
    }
    for name, ok in checks.items():
        print(f"MWKJ2_WINDOWS_TASK_ACTION_PARSER_CHECK {name} {str(ok).lower()}")
    if not all(checks.values()):
        raise SystemExit("MWKJ2_WINDOWS_TASK_ACTION_PARSER_SMOKE_FAILED")
    print("MWKJ2_WINDOWS_TASK_ACTION_PARSER_SMOKE_OK")


if __name__ == "__main__":
    run_windows_task_action_parser_smoke()
