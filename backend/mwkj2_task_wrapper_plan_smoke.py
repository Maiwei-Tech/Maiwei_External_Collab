from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from mwkj2_tasks.wrapper_plan import (  # noqa: E402
    build_legacy_task_wrapper_plan,
    task_wrapper_execution_enabled,
)
from mwkj2_tasks.registry import list_registry  # noqa: E402


def run_smoke() -> None:
    env_name = "MWKJ2_TASK_A92BIDBOOSTSCHEDULER_CUTOVER"
    old_env = os.environ.pop(env_name, None)
    try:
        assert task_wrapper_execution_enabled("A92BidBoostScheduler") is False

        plan = build_legacy_task_wrapper_plan("A92BidBoostScheduler")
        assert plan["known"] is True
        assert plan["taskName"] == "A92BidBoostScheduler"
        assert plan["source"] == "pm2-scheduler"
        assert plan["executionEnabled"] is False
        assert plan["currentPortalBehavior"] == "http-409-blocked"
        assert plan["enableEnvVar"] == f"{env_name}=enabled"
        assert plan["legacyRunnerStartedByDefault"] is False
        assert "scripts/a92_bid_boost_exposed_no_conversion.py" in plan["legacyRunner"]
        assert plan["legacyRunnerResolution"]["hasFileReference"] is True
        assert plan["legacyRunnerResolution"]["allReferencedFilesExist"] is True
        plan_files = {item["fragment"]: item for item in plan["legacyRunnerFiles"]}
        assert "routes.js" in plan_files
        assert plan_files["scripts/a92_bid_boost_exposed_no_conversion.py"]["exists"] is True
        assert plan["externalWritesNow"] == {
            "scripts": False,
            "businessDb": False,
            "amazonAds": False,
            "feishu": False,
            "nas": False,
        }
        assert plan["externalWritesIfEnabled"]["scripts"] is True
        assert plan["externalWritesIfEnabled"]["businessDb"] is True
        assert plan["externalWritesIfEnabled"]["amazonAds"] is True
        assert plan["externalWritesIfEnabled"]["feishu"] is False
        assert plan["requiresOldRunnerStop"] is True
        assert plan["requiresUserDecision"] is True
        assert plan["phase2Audit"]["start"] == "record_execution_start"
        assert plan["phase2Audit"]["finish"] == "finish_execution"
        assert plan["wrapperImplementationBlockers"] == []
        assert plan["readyForWrapperImplementation"] is True

        unresolved_plan = build_legacy_task_wrapper_plan("FbaSyncScheduler")
        assert unresolved_plan["legacyRunnerResolution"]["hasFileReference"] is True
        assert unresolved_plan["legacyRunnerResolution"]["allReferencedFilesExist"] is True
        assert {item["fragment"] for item in unresolved_plan["legacyRunnerFiles"]} == {"routes.js"}
        assert unresolved_plan["wrapperImplementationBlockers"] == []
        assert unresolved_plan["readyForWrapperImplementation"] is True

        monitor_plan = build_legacy_task_wrapper_plan("MonitorScheduler")
        assert monitor_plan["legacyRunnerResolution"]["allReferencedFilesExist"] is True
        assert {item["fragment"] for item in monitor_plan["legacyRunnerFiles"]} == {"routes.js", "new_arrival_notify.js"}
        assert monitor_plan["wrapperImplementationBlockers"] == []

        monitor_evening_plan = build_legacy_task_wrapper_plan("MonitorEveningScheduler")
        assert {item["fragment"] for item in monitor_evening_plan["legacyRunnerFiles"]} == {"routes.js"}
        assert monitor_evening_plan["wrapperImplementationBlockers"] == []

        monitor_backfill_plan = build_legacy_task_wrapper_plan("MonitorBackfillScheduler")
        assert {item["fragment"] for item in monitor_backfill_plan["legacyRunnerFiles"]} == {"routes.js"}
        assert monitor_backfill_plan["wrapperImplementationBlockers"] == []

        windows_plan = build_legacy_task_wrapper_plan("MWKJ2_DailyBackup")
        assert windows_plan["source"] == "windows-task"
        assert windows_plan["externalWritesIfEnabled"]["nas"] is True
        assert windows_plan["legacyStopInstruction"] == "Disable or pause the matching Windows Task before enabling portal execution."
        assert windows_plan["legacyRunnerFiles"][0]["fragment"] == "scripts/daily_backup.ps1"
        assert windows_plan["legacyRunnerFiles"][0]["exists"] is True

        weekly_backup_plan = build_legacy_task_wrapper_plan("每周广告备份到G盘")
        assert weekly_backup_plan["legacyRunnerCommands"] == [
            'robocopy "H:\\亚马逊\\每周广告" "G:\\亚马逊\\每周广告" /MIR'
        ]
        assert weekly_backup_plan["legacyRunnerResolution"]["hasExternalCommand"] is True
        assert weekly_backup_plan["wrapperImplementationBlockers"] == []

        artwork_sync_plan = build_legacy_task_wrapper_plan("每日美工图片同步")
        assert artwork_sync_plan["portalStage"] == "retired"
        assert artwork_sync_plan["retiredFromCutover"] is True
        assert artwork_sync_plan["retirementDecision"]["decision"] == "retire-task"
        assert artwork_sync_plan["wrapperImplementationBlockers"] == []
        assert artwork_sync_plan["readyForWrapperImplementation"] is False

        os.environ[env_name] = "enabled"
        enabled_plan = build_legacy_task_wrapper_plan("A92BidBoostScheduler")
        assert task_wrapper_execution_enabled("A92BidBoostScheduler") is True
        assert enabled_plan["executionEnabled"] is True
        assert enabled_plan["currentPortalBehavior"] == "ready-for-single-task-cutover"
        assert enabled_plan["portalRealExecutionEnabled"] is False

        unknown_plan = build_legacy_task_wrapper_plan("missing-task")
        assert unknown_plan["known"] is False
        assert unknown_plan["requiresUserDecision"] is True
        assert unknown_plan["currentPortalBehavior"] == "unknown-task-blocked"

        for registry_item in list_registry():
            registry_plan = build_legacy_task_wrapper_plan(registry_item["name"])
            assert registry_plan["known"] is True
            assert registry_plan["portalRealExecutionEnabled"] is False
            assert registry_plan["externalWritesNow"] == {
                "scripts": False,
                "businessDb": False,
                "amazonAds": False,
                "feishu": False,
                "nas": False,
            }
            if registry_plan["requiresOldRunnerStop"]:
                assert registry_plan["legacyStopInstruction"]
            resolution = registry_plan["legacyRunnerResolution"]
            blockers = set(registry_plan["wrapperImplementationBlockers"])
            if registry_plan["portalStage"] != "safe-file-generation":
                if registry_plan.get("retiredFromCutover"):
                    assert blockers == set()
                    assert registry_plan["readyForWrapperImplementation"] is False
                    continue
                if not (resolution["hasFileReference"] or resolution["hasExternalCommand"]):
                    assert "legacy-runner-reference-unresolved" in blockers
                if resolution["missingFragments"]:
                    assert "legacy-runner-file-missing" in blockers
            assert registry_plan["readyForWrapperImplementation"] is (not blockers)
    finally:
        if old_env is None:
            os.environ.pop(env_name, None)
        else:
            os.environ[env_name] = old_env

    print("MWKJ2_TASK_WRAPPER_PLAN_SMOKE_OK")


if __name__ == "__main__":
    run_smoke()
