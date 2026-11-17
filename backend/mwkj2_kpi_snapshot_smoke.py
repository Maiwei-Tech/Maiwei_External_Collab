from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any, List

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent))

import main  # noqa: E402
from auth.dependencies import get_current_active_user, require_admin  # noqa: E402
from mwkj2_kpi_snapshot_contract import SNAPSHOT_CASES, SnapshotCase  # noqa: E402


def _fake_admin_user():
    return SimpleNamespace(
        id=1,
        username="admin",
        full_name="Admin",
        hashed_password="",
        is_active=True,
        role=SimpleNamespace(code="admin", name="admin"),
    )


def _value_at(payload: Any, dotted_path: str) -> Any:
    value = payload
    for part in dotted_path.split("."):
        if isinstance(value, dict) and part in value:
            value = value[part]
        else:
            raise KeyError(dotted_path)
    return value


def _number(value: Any) -> float:
    if isinstance(value, bool) or value is None or value == "":
        raise ValueError(f"not a numeric KPI value: {value!r}")
    return float(value)


def _extract_value(payload: Any, extractor: str) -> float:
    if extractor == "sum_list_value":
        if not isinstance(payload, list):
            raise TypeError("expected list payload")
        return round(sum(_number(item.get("value")) for item in payload if isinstance(item, dict)), 4)
    if extractor.startswith("field:"):
        return _number(_value_at(payload, extractor[len("field:"):]))
    raise ValueError(f"unknown extractor {extractor!r}")


def _run_snapshot_cases(client: TestClient) -> List[str]:
    failures: List[str] = []
    payload_cache: dict[str, Any] = {}
    for case in SNAPSHOT_CASES:
        if case.path not in payload_cache:
            response = client.get(case.path)
            if response.status_code != 200:
                failures.append(f"{case.name}: HTTP {response.status_code} {response.text[:240]}")
                continue
            payload_cache[case.path] = response.json()
        try:
            actual = _extract_value(payload_cache[case.path], case.extractor)
        except (KeyError, TypeError, ValueError) as exc:
            failures.append(f"{case.name}: cannot extract {case.extractor}: {exc}")
            continue
        delta = abs(actual - case.expected)
        print(
            f"  SNAPSHOT_CASE {case.name} actual={actual:.4f} "
            f"expected={case.expected:.4f} tolerance={case.tolerance:g} {case.unit}"
        )
        if delta > case.tolerance:
            failures.append(
                f"{case.name}: actual {actual:.4f} {case.unit}, "
                f"expected {case.expected:.4f}, delta {delta:.4f} > tolerance {case.tolerance:g}"
            )
    return failures


def run_kpi_snapshot_smoke() -> None:
    admin = _fake_admin_user()
    main.app.dependency_overrides[get_current_active_user] = lambda: admin
    main.app.dependency_overrides[require_admin] = lambda: admin

    client = TestClient(main.app, raise_server_exceptions=False)
    failures = _run_snapshot_cases(client)
    print(f"MWKJ2_KPI_SNAPSHOT_CASES {len(SNAPSHOT_CASES)}")
    print(f"MWKJ2_KPI_SNAPSHOT_FAILED {len(failures)}")
    for failure in failures[:30]:
        print(f"  SNAPSHOT_FAIL {failure}")
    if failures:
        raise SystemExit(f"MWKJ2_KPI_SNAPSHOT_SMOKE_FAILED: {len(failures)} failures")
    print("MWKJ2_KPI_SNAPSHOT_SMOKE_OK")


if __name__ == "__main__":
    run_kpi_snapshot_smoke()
