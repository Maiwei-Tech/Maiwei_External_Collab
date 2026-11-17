"""店铺 → NAS 目录的解析。跑批和配置页读的是同一个函数,页面上看到的路径就是跑批会用的路径。

影刀的做法是每个店铺单独 `SELECT user_folder_path FROM nas_account WHERE user_name=%s`,
一次跑批查 20 多回;这里按运营名批量查一次。归一化照 `restock_board/jingpu_observation.py`
—— 老数据里有把反斜杠转义成字面量存进去的,收敛成单个再补回 UNC 前缀。
"""
from __future__ import annotations

import platform
import re
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from sqlalchemy import bindparam, create_engine, text

from db_url import build_board_db_url

_business_engine = None


SOURCE_OVERRIDE = "override"
SOURCE_NAS = "nas_account"
SOURCE_MISSING = "missing"
SOURCE_AMBIGUOUS = "ambiguous"


def get_business_engine():
    global _business_engine
    if _business_engine is None:
        _business_engine = create_engine(
            build_board_db_url(charset=True), pool_pre_ping=True, pool_recycle=1800
        )
    return _business_engine


def _normalize_unc(raw: str) -> str:
    """`\\\\192.0.2.1\\\\MaiStarfish\\\\MaiStarfish_01` → `\\\\192.0.2.1\\MaiStarfish\\MaiStarfish_01`"""
    folder = re.sub(r"\\+", lambda _: "\\", str(raw)).lstrip("\\")
    return "\\\\" + folder


def load_operator_folders(operators: Iterable[str]) -> Dict[str, List[str]]:
    """运营名 → 该运营名下所有 user_folder_path(已归一化)。查不到的键不出现。"""
    names = sorted({(o or "").strip() for o in operators if (o or "").strip()})
    if not names:
        return {}
    sql = text(
        "SELECT user_name, user_folder_path FROM nas_account "
        "WHERE user_name IN :names AND user_folder_path IS NOT NULL AND user_folder_path <> ''"
    ).bindparams(bindparam("names", expanding=True))
    result: Dict[str, List[str]] = {}
    with get_business_engine().connect() as conn:
        for row in conn.execute(sql, {"names": names}).mappings():
            folder = _normalize_unc(row["user_folder_path"])
            bucket = result.setdefault(str(row["user_name"]).strip(), [])
            if folder not in bucket:
                bucket.append(folder)
    return result


def resolve_folder(
    folder_override: Optional[str],
    operator_name: str,
    folder_map: Dict[str, List[str]],
) -> Tuple[Optional[str], str]:
    """返回 (目录, 来源)。目录为 None 时跑批必然找不到文件,来源说明是哪种找不到。"""
    if (folder_override or "").strip():
        return folder_override.strip(), SOURCE_OVERRIDE
    folders = folder_map.get((operator_name or "").strip()) or []
    if not folders:
        return None, SOURCE_MISSING
    if len(folders) > 1:
        return None, SOURCE_AMBIGUOUS
    return folders[0], SOURCE_NAS


def list_nas_operators() -> List[str]:
    """nas_account 里有个人目录的运营名 —— 配置页的运营下拉用,免得手打错字。"""
    with get_business_engine().connect() as conn:
        rows = conn.execute(
            text(
                "SELECT DISTINCT user_name FROM nas_account "
                "WHERE user_name IS NOT NULL AND user_name <> '' "
                "  AND user_folder_path IS NOT NULL AND user_folder_path <> '' "
                "ORDER BY user_name"
            )
        ).scalars().all()
    return [str(r).strip() for r in rows if str(r or "").strip()]




def nas_config() -> Dict[str, Any]:
    from config import config

    return dict(config.get("amz_daily_sheet") or {})


def nas_write_enabled() -> bool:
    """写回运营原文件的总闸；未配置时保持关闭。"""
    return bool(nas_config().get("nas_write_enabled") is True)


def configured_output_dir() -> Path:
    """只解析配置路径；页面读状态不访问共享盘。"""
    raw = str(nas_config().get("output_dir") or "").strip()
    if not raw:
        raise NasError("amz_daily_sheet.output_dir 没配,不知道该把产出放哪")
    return to_local_path(raw)


def output_dir() -> Path:
    """产出目录 —— 在 NAS 上。配置里写 UNC(`\\\\192.0.2.1\\r\\...`),跟店铺目录一个规则:
    Windows 直接用,174 上由 `unc_mounts` 换成挂载点。总闸关着时产出只落这里,开了之后备份也在这里。
    写不进去要当场报错,不要静默丢结果。"""
    path = configured_output_dir()
    path.mkdir(parents=True, exist_ok=True)
    return path


def output_keep_days() -> int:
    """产出目录留几天。<= 0 表示不清。"""
    try:
        return int(nas_config().get("output_keep_days") or 14)
    except (TypeError, ValueError):
        return 14


class NasError(RuntimeError):
    """目录不可达 / 找不到文件。消息要能直接给运营看。"""


class SheetFileNotFoundError(NasError):
    """目录可达,但没有匹配的表;与权限或挂载错误区分,供跑批有限重试。"""


def to_local_path(unc: str) -> Path:
    """UNC → 本机路径。Windows 直接用 UNC;Linux 按 `unc_mounts` 换成挂载点。

    174 上要在 config.yaml 里配,例如
    `{'\\\\192.0.2.1\\MaiStarfish': '/mnt/nas-maistarfish'}`。
    没配就原样返回 —— 后面 `exists()` 会失败,错误消息里带着这个路径,一眼看得出是没挂。
    """
    text = str(unc or "").strip()
    if platform.system() == "Windows":
        return Path(text)
    mounts = nas_config().get("unc_mounts") or {}
    for prefix, mount in mounts.items():
        p = str(prefix).rstrip("\\/")
        
        if text.upper().startswith(p.upper()) and text[len(p):len(p) + 1] in ("", "\\", "/"):
            rest = text[len(p):].lstrip("\\/").replace("\\", "/")
            return Path(mount) / rest
    return Path(text.replace("\\", "/"))







FILE_PATTERNS = ("{shop}*单量明细表.xlsx", "{shop}*明细表.xlsx")


def parse_patterns(raw: Optional[str]) -> Tuple[str, ...]:
    """`"{shop}*A.xlsx|{shop}*B.xlsx"` → 两条模式,按顺序找。留空用默认的两级规则。"""
    parts = [p.strip() for p in str(raw or "").split("|") if p.strip()]
    return tuple(parts) or FILE_PATTERNS


def find_sheet_file(folder: str, shop_name: str, patterns: Optional[str] = None) -> Path:
    """在运营目录里找这个店铺的单量明细表。找不到 / 目录不可达都抛 NasError,不返回 None ——
    调用方拿到 None 很容易顺手当成「跳过」,而这其实是要被看见的失败。"""
    base = to_local_path(folder)
    try:
        if not base.is_dir():
            raise NasError(f"目录不可达:{base}(共享没挂?)")
    except OSError as exc:
        raise NasError(f"目录不可达:{base}({exc})") from exc

    for pattern in parse_patterns(patterns):
        hits = sorted(
            p for p in base.glob(pattern.format(shop=shop_name))
            if p.is_file() and not p.name.startswith("~$")   
        )
        if hits:
            return hits[0]
    raise SheetFileNotFoundError(f"{base} 下没找到 {shop_name} 的单量明细表")


def load_shop_teams(shop_names: Iterable[str]) -> Dict[str, str]:
    """See the collaboration README for environment and data scope."""
    names = sorted({(s or "").strip() for s in shop_names if (s or "").strip()})
    if not names:
        return {}
    sql = text(
        "SELECT Shop_Name AS shop, Marketing_Team AS team FROM amz_shop_list "
        "WHERE Shop_Name IN :shops AND Marketing_Team IS NOT NULL AND Marketing_Team <> ''"
    ).bindparams(bindparam("shops", expanding=True))
    with get_business_engine().connect() as conn:
        return {
            str(row["shop"]).strip(): str(row["team"]).strip()
            for row in conn.execute(sql, {"shops": names}).mappings()
        }


def load_warehouses() -> Dict[str, str]:
    """See the collaboration README for environment and data scope."""
    sql = text(
        "SELECT wid, cangku_name, COUNT(*) AS n FROM cangku "
        "WHERE wid IS NOT NULL AND wid <> '' AND cangku_name IS NOT NULL AND cangku_name <> '' "
        "GROUP BY wid, cangku_name ORDER BY n DESC"
    )
    result: Dict[str, str] = {}
    with get_business_engine().connect() as conn:
        for row in conn.execute(sql).mappings():
            
            result.setdefault(str(row["wid"]).strip(), str(row["cangku_name"]).strip())
    return result





LINE_JINGPU = "精铺"
LINE_PUHUO = "铺货"


def business_line(warehouse_name: Optional[str]) -> Optional[str]:
    """仓库名 → 业务线。认不出来返回 None,页面上如实显示「未归类」,不硬塞进某一边。"""
    name = str(warehouse_name or "")
    if LINE_JINGPU in name:
        return LINE_JINGPU
    if LINE_PUHUO in name:
        return LINE_PUHUO
    return None
