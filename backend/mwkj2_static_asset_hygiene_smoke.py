from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, List


BACKEND_DIR = Path(__file__).resolve().parent
LEGACY_APP_DIR = BACKEND_DIR / "mwkj2_app"

RETIRED_SHELL_FILES = ("login.html", "maiwei.html")
RETIRED_SHELL_MARKER = "MWKJ2_LEGACY_SHELL_RETIRED"

SKIP_FILES = {
    LEGACY_APP_DIR / "js" / "echarts.min.js",
}

OLD_HOST_PATTERNS = (
    re.compile(r"https?://(?:localhost|127\.0\.0\.1)(?::\d+)", re.IGNORECASE),
    re.compile(r"https?://1\.13\.18\.135(?::\d+)?", re.IGNORECASE),
    re.compile(r"https?://192\.168\.\d+\.\d+(?::\d+)?", re.IGNORECASE),
    re.compile(r"https?://ddns\.maiwei68\.cn(?::\d+)?", re.IGNORECASE),
)

SECRET_LIKE_PATTERNS = (
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"LTAI[0-9A-Za-z]{12,}"),
    re.compile(
        r"\b(?:client_secret|app_secret|access_key_secret|secret_key)\s*[:=]\s*['\"][^'\"\r\n]{8,}['\"]",
        re.IGNORECASE,
    ),
    re.compile(r"\b(?:password|passwd|pwd)\s*[:=]\s*['\"][^'\"\r\n]{8,}['\"]", re.IGNORECASE),
)

LEGACY_SHELL_UNSAFE_PATTERNS = (
    "/api/auth/login",
    "/api/auth/me",
    "/maiwei.html",
    "/login.html",
)


@dataclass(frozen=True)
class StaticHygieneReport:
    old_host_references: List[str]
    secret_like_references: List[str]
    legacy_shell_unsafe_references: List[str]
    portal_redirect_shells: List[str]


def _read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="ignore")


def _line_for(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def _scan_paths() -> Iterable[Path]:
    for path in LEGACY_APP_DIR.rglob("*"):
        if path.suffix.lower() not in {".html", ".js"}:
            continue
        if path in SKIP_FILES:
            continue
        yield path


def _rel(path: Path) -> str:
    return path.relative_to(BACKEND_DIR).as_posix()


def _pattern_refs(patterns: Iterable[re.Pattern[str]], paths: Iterable[Path]) -> List[str]:
    refs: list[str] = []
    for path in paths:
        text = _read_text(path)
        for pattern in patterns:
            for match in pattern.finditer(text):
                refs.append(f"{_rel(path)}:{_line_for(text, match.start())}:{match.group(0)[:80]}")
    return sorted(refs)


def _inspect_retired_shells() -> tuple[List[str], List[str]]:
    unsafe: list[str] = []
    retired: list[str] = []
    for name in RETIRED_SHELL_FILES:
        path = LEGACY_APP_DIR / name
        text = _read_text(path)
        if RETIRED_SHELL_MARKER in text and 'location.replace("/")' in text:
            retired.append(name)
        else:
            unsafe.append(f"{_rel(path)}:missing-retired-portal-redirect")
        for needle in LEGACY_SHELL_UNSAFE_PATTERNS:
            if needle in text:
                unsafe.append(f"{_rel(path)}:contains:{needle}")
    return sorted(unsafe), sorted(retired)


def inspect_static_hygiene() -> StaticHygieneReport:
    paths = list(_scan_paths())
    legacy_shell_unsafe_references, portal_redirect_shells = _inspect_retired_shells()
    return StaticHygieneReport(
        old_host_references=_pattern_refs(OLD_HOST_PATTERNS, paths),
        secret_like_references=_pattern_refs(SECRET_LIKE_PATTERNS, paths),
        legacy_shell_unsafe_references=legacy_shell_unsafe_references,
        portal_redirect_shells=portal_redirect_shells,
    )


def run_static_asset_hygiene_smoke() -> None:
    report = inspect_static_hygiene()
    print(f"MWKJ2_STATIC_OLD_HOST_REFERENCES {len(report.old_host_references)}")
    print(f"MWKJ2_STATIC_SECRET_LIKE_REFERENCES {len(report.secret_like_references)}")
    print(f"MWKJ2_STATIC_LEGACY_SHELL_UNSAFE_REFERENCES {len(report.legacy_shell_unsafe_references)}")
    print(f"MWKJ2_STATIC_PORTAL_REDIRECT_SHELLS {report.portal_redirect_shells}")

    for ref in report.old_host_references[:30]:
        print(f"  OLD_HOST {ref}")
    for ref in report.secret_like_references[:30]:
        print(f"  SECRET_LIKE {ref}")
    for ref in report.legacy_shell_unsafe_references[:30]:
        print(f"  LEGACY_SHELL_UNSAFE {ref}")

    if (
        report.old_host_references
        or report.secret_like_references
        or report.legacy_shell_unsafe_references
        or report.portal_redirect_shells != sorted(RETIRED_SHELL_FILES)
    ):
        raise SystemExit("MWKJ2_STATIC_ASSET_HYGIENE_FAILED")
    print("MWKJ2_STATIC_ASSET_HYGIENE_OK")


if __name__ == "__main__":
    run_static_asset_hygiene_smoke()
