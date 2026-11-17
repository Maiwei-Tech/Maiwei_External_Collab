from __future__ import annotations

import re
from pathlib import Path
from typing import List


ROOT = Path(__file__).resolve().parents[1]
VITE_CONFIG = ROOT / "pure-admin-thin" / "vite.config.ts"
BUILD_UTILS = ROOT / "pure-admin-thin" / "build" / "utils.ts"

REQUIRED_PROXY_PREFIXES = [
    "/api",
    "/get-async-routes",
    "/static",
    "/listing-app",
    "/mwkj2-app",
    "/sp",
    "/js",
]

REQUIRED_FRAME_ROOTS = [
    "/mwkj2-app",
    "/sp",
]


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="ignore")


def _proxy_uses_target(text: str, prefix: str) -> bool:
    pattern = re.compile(
        rf"""["']{re.escape(prefix)}["']\s*:\s*\{{(?P<body>.*?)\}}""",
        re.DOTALL,
    )
    match = pattern.search(text)
    if not match:
        return False
    body = match.group("body")
    return bool(re.search(r"target\s*:\s*VITE_API_TARGET", body))


def run_vite_proxy_smoke() -> None:
    vite_text = _read(VITE_CONFIG)
    utils_text = _read(BUILD_UTILS)

    failures: List[str] = []
    for prefix in REQUIRED_PROXY_PREFIXES:
        if not _proxy_uses_target(vite_text, prefix):
            failures.append(f"missing VITE_API_TARGET proxy for {prefix}")

    for root in REQUIRED_FRAME_ROOTS:
        if root not in REQUIRED_PROXY_PREFIXES:
            failures.append(f"frame root {root} is not covered by dev proxy list")

    if "internal.example.invalid" not in vite_text:
        failures.append("Vite allowedHosts does not include internal.example.invalid")
    if 'VITE_API_TARGET: "http://localhost:8008"' not in utils_text:
        failures.append("default VITE_API_TARGET is not http://localhost:8008")

    print(f"MWKJ2_VITE_PROXY_PREFIXES {len(REQUIRED_PROXY_PREFIXES)}")
    print(f"MWKJ2_VITE_PROXY_FAILED {len(failures)}")
    for failure in failures:
        print(f"  VITE_PROXY_FAIL {failure}")
    if failures:
        raise SystemExit("MWKJ2_VITE_PROXY_SMOKE_FAILED")
    print("MWKJ2_VITE_PROXY_SMOKE_OK")


if __name__ == "__main__":
    run_vite_proxy_smoke()
