from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, List, Sequence
from urllib.parse import unquote

from fastapi.routing import APIRoute

sys.path.insert(0, str(Path(__file__).resolve().parent))

import main  # noqa: E402


BACKEND_DIR = Path(__file__).resolve().parent
LEGACY_APP_DIR = BACKEND_DIR / "mwkj2_app"

LEGACY_ACTIVE_FILES = [
    "ads-overview.html",
    "ads_collab_guide.html",
    "duopingtai.html",
    "index.html",
    "inventory.html",
    "merchandising.html",
    "ops_guide_margin_stock.html",
    "person.html",
    "scheduler.html",
    "js/auth-helper.js",
    "js/index.js",
]

LEGACY_MIN_PATHS = 60
REQUIRED_ROUTE_PATHS = [
    "/api/ads-overview/products",
    "/api/merchandising-scope-options",
    "/api/member-day-comparison",
    "/api/prime-day-bi",
]

QUOTED_STRING_RE = re.compile(r"""(?P<quote>["'])(?P<value>(?:\\.|[^\\\r\n])*?)(?P=quote)""")
TEMPLATE_STRING_RE = re.compile(r"`(?P<value>(?:\\.|[^`])*?)`", re.DOTALL)
INTERPOLATION_RE = re.compile(r"\$\{[^}]*\}")
TRAILING_RE = re.compile(r"[\s\)\]\},;]+$")


@dataclass(frozen=True)
class ContractRef:
    path: str
    source: str


def _read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="ignore")


def _route_paths() -> Sequence[str]:
    return [route.path for route in _iter_api_routes(main.app.routes)]


def _iter_api_routes(routes: Iterable[object]) -> Iterable[APIRoute]:
    """Yield APIRoute objects, including routers deferred by newer FastAPI."""

    for route in routes:
        if isinstance(route, APIRoute):
            yield route
            continue
        original_router = getattr(route, "original_router", None)
        nested_routes = getattr(original_router, "routes", None)
        if nested_routes:
            yield from _iter_api_routes(nested_routes)


def _normalize_static_path(raw: str) -> str | None:
    value = unquote(raw.strip())
    value = value.replace("\\/", "/")
    value = INTERPOLATION_RE.sub("{param}", value)
    value = value.split("?", 1)[0].split("#", 1)[0]
    value = TRAILING_RE.sub("", value)
    value = value.strip()
    if not value:
        return None
    if value.startswith("http://") or value.startswith("https://"):
        return None
    if not value.startswith("/"):
        value = "/" + value
    while "//" in value:
        value = value.replace("//", "/")
    return value


def _line_for(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def _literal_values(text: str) -> Iterable[tuple[str, int]]:
    for match in QUOTED_STRING_RE.finditer(text):
        yield match.group("value"), match.start()
    for match in TEMPLATE_STRING_RE.finditer(text):
        value = match.group("value")
        if "\n" in value and "/api/" not in value:
            continue
        yield value, match.start()


def extract_legacy_contracts() -> List[ContractRef]:
    refs: dict[str, ContractRef] = {}
    for rel_name in LEGACY_ACTIVE_FILES:
        path = LEGACY_APP_DIR / rel_name
        text = _read_text(path)
        for raw, offset in _literal_values(text):
            if "/api/" not in raw:
                continue
            normalized = _normalize_static_path(raw[raw.find("/api/"):])
            if not normalized:
                continue
            source = f"{path.relative_to(BACKEND_DIR)}:{_line_for(text, offset)}"
            refs.setdefault(normalized, ContractRef(normalized, source))
    return sorted(refs.values(), key=lambda ref: ref.path)


def _path_matches_route(path: str, route: APIRoute) -> bool:
    if route.path_regex.match(path):
        return True
    if path.endswith("/") and route.path.startswith(path):
        return True
    return False


def find_unmatched(refs: Sequence[ContractRef]) -> List[ContractRef]:
    routes = list(_iter_api_routes(main.app.routes))
    missing: List[ContractRef] = []
    for ref in refs:
        if not any(_path_matches_route(ref.path, route) for route in routes):
            missing.append(ref)
    return missing


def _print_section(name: str, refs: Sequence[ContractRef], missing: Sequence[ContractRef]) -> None:
    print(f"{name}_PATHS {len(refs)}")
    print(f"{name}_UNMATCHED {len(missing)}")
    for ref in missing[:30]:
        print(f"  MISSING {ref.path} ({ref.source})")


def run_contract_smoke() -> None:
    routes = _route_paths()
    legacy_refs = extract_legacy_contracts()
    legacy_missing = find_unmatched(legacy_refs)

    _print_section("LEGACY_API", legacy_refs, legacy_missing)

    errors: list[str] = []
    if len(legacy_refs) < LEGACY_MIN_PATHS:
        errors.append(f"legacy parser found only {len(legacy_refs)} paths; expected at least {LEGACY_MIN_PATHS}")
    route_paths = set(routes)
    missing_required = [path for path in REQUIRED_ROUTE_PATHS if path not in route_paths]
    if missing_required:
        errors.append(f"required routes are not registered: {', '.join(missing_required)}")
    if legacy_missing:
        errors.append(f"{len(legacy_missing)} legacy API paths do not match a registered route")
    if errors:
        raise SystemExit("MWKJ2_CONTRACT_SMOKE_FAILED: " + "; ".join(errors))
    print("MWKJ2_CONTRACT_SMOKE_OK")


if __name__ == "__main__":
    run_contract_smoke()
