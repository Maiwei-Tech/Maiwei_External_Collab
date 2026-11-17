"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import hashlib
import logging
import time
from dataclasses import dataclass, field, replace
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import requests
from sqlalchemy import text
from sqlalchemy.engine import Engine

log = logging.getLogger(__name__)

SOURCE_AMAZON = "amazon"
SOURCE_LINGXING = "lingxing"
SOURCE_MANUAL = "manual"

MANUAL_TABLE = "fba_manual_address"


class FbaAddressError(ValueError):
    """选中的发货地址不能用。消息直接给运营看。"""




_CN_PROVINCES = frozenset(
    p.casefold()
    for p in (
        "Anhui", "Beijing", "Chongqing", "Fujian", "Gansu", "Guangdong", "Guangxi",
        "Guizhou", "Hainan", "Hebei", "Heilongjiang", "Henan", "Hubei", "Hunan",
        "Jiangsu", "Jiangxi", "Jilin", "Liaoning", "Nei Mongol", "Inner Mongolia",
        "Ningxia", "Qinghai", "Shaanxi", "Shandong", "Shanghai", "Shanxi", "Sichuan",
        "Tianjin", "Tibet", "Xizang", "Xinjiang", "Yunnan", "Zhejiang",
    )
)


_CN_PROVINCES_ZH = {
    **{p: p + "省" for p in (
        "安徽", "福建", "甘肃", "甘肅", "广东", "廣東", "贵州", "貴州", "海南", "河北",
        "黑龙江", "黑龍江", "河南", "湖北", "湖南", "江苏", "江蘇", "江西", "吉林",
        "辽宁", "遼寧", "青海", "陕西", "陝西", "山东", "山東", "山西", "四川", "云南", "雲南", "浙江",
    )},
    **{p: p + "市" for p in ("北京", "天津", "上海", "重庆", "重慶")},
    "内蒙古": "内蒙古自治区", "內蒙古": "內蒙古自治區",
    "广西": "广西壮族自治区", "廣西": "廣西壯族自治區",
    "宁夏": "宁夏回族自治区", "寧夏": "寧夏回族自治區",
    "新疆": "新疆维吾尔自治区", "新疆維吾爾": "新疆維吾爾自治區",
    "西藏": "西藏自治区", "西藏自治區": "西藏自治區",
}


def _looks_like_mainland_china(*parts: str) -> str:
    """这些字段像不像中国大陆的地址?像就返回命中的理由,不像返回空串。"""
    for raw in parts:
        text = str(raw or "").strip()
        if not text:
            continue
        for short, full in _CN_PROVINCES_ZH.items():
            if text == short or full in text:
                return f"「{full if full in text else short}」是中国大陆的省 / 直辖市 / 自治区"
        
        words = [w.strip(",.") for w in text.split()]
        for size in (2, 1):
            for start in range(len(words) - size + 1):
                piece = " ".join(words[start:start + size]).casefold()
                if piece in _CN_PROVINCES:
                    
                    
                    return f"「{' '.join(words[start:start + size])}」是中国的省 / 直辖市"
    return ""


@dataclass(frozen=True)
class FbaAddress:
    id: int
    source: str
    alias_name: str
    sender_name: str
    country_code: str
    province: str
    city: str
    region: str
    street_detail1: str
    street_detail2: str
    zip_code: str
    phone: str
    is_default: bool
    
    amazon_fields: Dict[str, str] = field(default_factory=dict, repr=False, compare=False)

    @property
    def display(self) -> str:
        location = ", ".join(
            v
            for v in (
                self.region, self.street_detail1, self.street_detail2,
                self.city, self.province, self.zip_code, self.country_code,
            )
            if v
        )
        return f"{self.alias_name}｜{self.sender_name}｜{location}"

    @property
    def amazon_address(self) -> Dict[str, str]:
        """转成 SP-API 的 sourceAddress。两处是硬约束,别「简化」:

        ★ 领星和手工来源沿用 `addressLine1 = region + ", " + street_detail1`。
          Amazon 历史来源单独保留 districtOrCounty。region 为空时用 join 过滤,
          不能留一个前导逗号。
        ★ `addressLine2` **只在非空时才放进 dict**。没有这个键、和有一个空串的键,
          对 Amazon 是两回事 —— 给空串会被拒。
        """
        result = {
            "name": self.sender_name,
            "addressLine1": ", ".join(
                v for v in (self.region, self.street_detail1) if v
            ),
            "city": self.city,
            "postalCode": self.zip_code,
            "countryCode": self.country_code,
            "phoneNumber": self.phone,
        }
        if self.province or self.source != SOURCE_AMAZON:
            result["stateOrProvinceCode"] = self.province
        if self.street_detail2:
            result["addressLine2"] = self.street_detail2
        result.update(self.amazon_fields)
        return result

    @property
    def issues(self) -> Tuple[str, ...]:
        """See the collaboration README for environment and data scope."""
        found: List[str] = []
        country = (self.country_code or "").strip().upper()
        why = _looks_like_mainland_china(
            self.province, self.city, self.region, self.street_detail1, self.street_detail2
        )
        if why and country and country != "CN":
            found.append(
                f"地址里{why}，但国家/地区代码是 {country}，两者不一致。"
                "请核对实际发货地；中国大陆地址应填写 CN。"
            )
        if not country:
            found.append("没有国家代码。")
        elif len(country) != 2 or not country.isalpha():
            found.append(f"国家代码 {country!r} 不是两位字母。")
        return tuple(found)

    def to_json(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "source": self.source,
            "aliasName": self.alias_name,
            "senderName": self.sender_name,
            "countryCode": self.country_code,
            "province": self.province,
            "city": self.city,
            "region": self.region,
            "streetDetail1": self.street_detail1,
            "streetDetail2": self.street_detail2,
            "zipCode": self.zip_code,
            "phone": self.phone,
            "isDefault": self.is_default,
            "display": self.display,
            
            "issues": list(self.issues),
        }





def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _stable_id(key: str) -> int:
    """算一个重新拉取后仍然不变的 id —— Amazon 的历史地址**没有任何 id**。

    ★ 截到 32 位是为了当成普通表单值。撞了会让 `resolve` 找到两条 → 拒绝 → fail closed。
    ★ **算法一个字符都不能改**:改了等于所有已经渲染在前端页面上的 id 全部失效。
    """
    return int(hashlib.sha256(key.encode("utf-8")).hexdigest()[:8], 16)


def _alias(company: str, city: str) -> str:
    return f"{company} · {city}" if city else company


def _parse_amazon_address(raw: Mapping[str, Any]) -> Optional[Tuple[str, FbaAddress]]:
    company = _text(raw.get("companyName")) or _text(raw.get("name"))
    street = _text(raw.get("addressLine1"))
    city = _text(raw.get("city"))
    postal = _text(raw.get("postalCode"))
    country = _text(raw.get("countryCode"))
    phone = _text(raw.get("phoneNumber"))
    
    
    
    if not all((company, street, city, postal, country, phone)):
        return None
    province = _text(raw.get("stateOrProvinceCode"))
    street2 = _text(raw.get("addressLine2"))
    key = "\x1f".join(
        v.casefold()
        for v in (company, street, street2, city, province, postal, country, phone)
    )
    return key, FbaAddress(
        id=_stable_id(key),
        source=SOURCE_AMAZON,
        alias_name=_alias(company, city),
        sender_name=company,
        country_code=country,
        province=province,
        city=city,
        
        region="",
        street_detail1=street,
        street_detail2=street2,
        zip_code=postal,
        phone=phone,
        is_default=False,
        amazon_fields={k: _text(raw[k]) for k in ("name", "companyName", "districtOrCounty", "email")
                       if _text(raw.get(k))},
    )


def collect_source_addresses(plans: Any) -> Tuple[FbaAddress, ...]:
    """把历史入仓计划上的发货地址去重,最近用过的排前面。

    ★ 调用方传进来的计划必须**已按 last-updated 降序排**(客户端的
      `list_inbound_plans` 里写死了 `sortBy=LAST_UPDATED_TIME&sortOrder=DESC`)。
      「第一次出现 = 最近一次使用」这条只有在那个前提下才成立,所以这里用
      `setdefault` 保留首次出现的那条 —— 改成覆盖式赋值,默认地址会变成**最老的**那个。
    """
    if not isinstance(plans, list):
        return ()
    collected: Dict[str, FbaAddress] = {}
    for plan in plans:
        if not isinstance(plan, Mapping):
            continue
        raw = plan.get("sourceAddress")
        if not isinstance(raw, Mapping):
            continue
        parsed = _parse_amazon_address(raw)
        if parsed is None:
            continue
        key, address = parsed
        collected.setdefault(key, address)
    return tuple(
        replace(address, is_default=(index == 0))
        for index, address in enumerate(collected.values())
    )


def list_amazon_addresses(client: Any, shop_name: str) -> Tuple[FbaAddress, ...]:
    from .errors import human_fba_error

    try:
        payload = client.list_inbound_plans()
        found = collect_source_addresses(payload.get("inboundPlans") or [])
        if found:
            return found
        
        
        payload = client.list_inbound_plans(status="SHIPPED")
    except Exception as error:
        raise FbaAddressError(
            f"读取 Amazon 历史发货地址失败：{human_fba_error(error, operation='listInboundPlans')}"
        ) from None
    return collect_source_addresses(payload.get("inboundPlans") or [])




_LINGXING_BASE = "https://openapi.lingxing.com"
_LINGXING_TIMEOUT = 30


def lingxing_configured() -> bool:
    try:
        from purchase_warehouse.lingxing_openapi import is_configured

        return bool(is_configured())
    except Exception:
        return False


def _lingxing_call(
    method: str, path: str, body: Optional[Dict[str, Any]] = None
) -> Dict[str, Any]:
    """调领星 OpenAPI。复用门户既有客户端的凭证/签名/token,不改那个文件。

    ★ 门户的 `lingxing_openapi._request` 只发 POST,而店铺列表是 GET,所以这里
      自己发请求,但签名和 token 一律走它的实现,免得两套签名逻辑漂移。
    """
    from purchase_warehouse.lingxing_openapi import (
        _creds,
        _generate_sign,
        _get_access_token,
    )

    app_id, _ = _creds()
    token = _get_access_token()
    query = {"access_token": token, "app_key": app_id, "timestamp": str(int(time.time()))}
    sign_map = dict(query)
    sign_map.update(body or {})
    query_signed = dict(query, sign=_generate_sign(app_id, sign_map))
    response = requests.request(
        method.upper(),
        f"{_LINGXING_BASE}{path}",
        params=query_signed,
        json=body if method.upper() != "GET" else None,
        headers={"Content-Type": "application/json; charset=utf-8"},
        timeout=_LINGXING_TIMEOUT,
    )
    response.raise_for_status()
    return response.json()


def _parse_lingxing_address(row: Any) -> FbaAddress:
    if not isinstance(row, Mapping):
        raise FbaAddressError("领星地址格式无效")
    required = (
        "id", "alias_name", "sender_name", "country_code",
        "province", "city", "street_detail1", "zip_code", "phone",
    )
    
    
    
    if any(row.get(key) in (None, "") for key in required):
        raise FbaAddressError("领星地址缺少公司、街道、邮编或电话")
    return FbaAddress(
        id=int(row["id"]),
        source=SOURCE_LINGXING,
        alias_name=str(row["alias_name"]).strip(),
        sender_name=str(row["sender_name"]).strip(),
        country_code=str(row["country_code"]).strip(),
        province=str(row["province"]).strip(),
        city=str(row["city"]).strip(),
        region=str(row.get("region") or "").strip(),
        street_detail1=str(row["street_detail1"]).strip(),
        street_detail2=str(row.get("street_detail2") or "").strip(),
        zip_code=str(row["zip_code"]).strip(),
        phone=str(row["phone"]).strip(),
        is_default=row.get("is_default") == 1,
    )


def list_lingxing_addresses(shop_name: str) -> Tuple[FbaAddress, ...]:
    if not lingxing_configured():
        raise FbaAddressError("领星AppID或AppSecret尚未配置")
    try:
        sellers = _lingxing_call("GET", "/erp/sc/data/seller/lists")
    except requests.RequestException as error:
        raise FbaAddressError(f"读取领星店铺列表失败：{error}") from None
    matches = [
        shop
        for shop in (sellers.get("data") or [])
        if isinstance(shop, Mapping)
        and str(shop.get("name", "")).casefold() == shop_name.casefold()
        and shop.get("status") == 1
    ]
    if len(matches) != 1:
        raise FbaAddressError(f"领星店铺 {shop_name} 没有唯一匹配的启用店铺")
    sid = matches[0].get("sid")
    if isinstance(sid, bool) or not isinstance(sid, int):
        raise FbaAddressError("领星店铺缺少有效sid")
    try:
        payload = _lingxing_call(
            "POST",
            "/erp/sc/routing/fba/shipment/shipFromAddressList",
            {"sid": [sid], "offset": 0, "length": 100},
        )
    except requests.RequestException as error:
        raise FbaAddressError(f"读取领星发货地址失败：{error}") from None
    addresses = tuple(_parse_lingxing_address(row) for row in (payload.get("data") or []))
    if not addresses:
        raise FbaAddressError(f"领星店铺 {shop_name} 没有FBA发货地址")
    return addresses




_MANUAL_COLUMNS = """
    id, shop_name, alias_name, sender_name, country_code, province, city,
    region, street_detail1, street_detail2, zip_code, phone, is_default
"""


def _row_to_manual(row: Mapping[str, Any]) -> FbaAddress:
    return FbaAddress(
        id=int(row["id"]),
        source=SOURCE_MANUAL,
        alias_name=row["alias_name"],
        sender_name=row["sender_name"],
        country_code=row["country_code"],
        province=row["province"],
        city=row["city"],
        region=row["region"],
        street_detail1=row["street_detail1"],
        street_detail2=row["street_detail2"],
        zip_code=row["zip_code"],
        phone=row["phone"],
        is_default=bool(row["is_default"]),
    )


def list_manual_addresses(engine: Engine, shop_name: str) -> Tuple[FbaAddress, ...]:
    """See the collaboration README for environment and data scope."""
    with engine.connect() as conn:
        rows = (
            conn.execute(
                text(
                    f"SELECT {_MANUAL_COLUMNS} FROM {MANUAL_TABLE}"
                    " WHERE shop_name = :shop AND is_active = 1"
                    " ORDER BY is_default DESC, updated_at DESC, id DESC"
                ),
                {"shop": shop_name},
            )
            .mappings()
            .all()
        )
    return tuple(_row_to_manual(r) for r in rows)


def get_manual_address(
    engine: Engine, shop_name: str, address_id: int
) -> Optional[FbaAddress]:
    with engine.connect() as conn:
        row = (
            conn.execute(
                text(
                    f"SELECT {_MANUAL_COLUMNS} FROM {MANUAL_TABLE}"
                    " WHERE shop_name = :shop AND id = :id AND is_active = 1"
                ),
                {"shop": shop_name, "id": address_id},
            )
            .mappings()
            .first()
        )
    return _row_to_manual(row) if row else None


def create_manual_address(engine: Engine, values: Dict[str, Any]) -> FbaAddress:
    required = (
        "shop_name", "alias_name", "sender_name", "country_code",
        "province", "city", "street_detail1", "zip_code", "phone",
    )
    missing = [k for k in required if not str(values.get(k) or "").strip()]
    if missing:
        raise FbaAddressError(
            "发货地址缺少必填项：" + "、".join(missing) + "。"
            "Amazon 缺这些字段会直接拒收整个入仓计划。"
        )
    params = {
        "shop_name": values["shop_name"].strip(),
        "alias_name": values["alias_name"].strip(),
        "sender_name": values["sender_name"].strip(),
        "country_code": values["country_code"].strip().upper()[:2],
        "province": (values.get("province") or "").strip(),
        "city": values["city"].strip(),
        "region": (values.get("region") or "").strip(),
        "street_detail1": values["street_detail1"].strip(),
        "street_detail2": (values.get("street_detail2") or "").strip(),
        "zip_code": values["zip_code"].strip(),
        "phone": values["phone"].strip(),
        "is_default": 1 if values.get("is_default") else 0,
    }
    with engine.begin() as conn:
        if params["is_default"]:
            
            conn.execute(
                text(
                    f"UPDATE {MANUAL_TABLE} SET is_default = 0"
                    " WHERE shop_name = :shop_name AND is_active = 1 AND is_default = 1"
                ),
                {"shop_name": params["shop_name"]},
            )
        result = conn.execute(
            text(
                f"INSERT INTO {MANUAL_TABLE}"
                " (shop_name, alias_name, sender_name, country_code, province, city,"
                "  region, street_detail1, street_detail2, zip_code, phone,"
                "  is_default, is_active, created_at, updated_at)"
                " VALUES"
                " (:shop_name, :alias_name, :sender_name, :country_code, :province, :city,"
                "  :region, :street_detail1, :street_detail2, :zip_code, :phone,"
                "  :is_default, 1, NOW(6), NOW(6))"
            ),
            params,
        )
        new_id = int(result.lastrowid)
    address = get_manual_address(engine, params["shop_name"], new_id)
    if address is None:  
        raise FbaAddressError("发货地址保存后读取失败")
    return address





def list_amazon_addresses_cached(
    engine: Engine,
    client: Any,
    shop_name: str,
    seller_id: Optional[str],
    *,
    force_refresh: bool = False,
) -> Tuple[List[FbaAddress], List[str], Dict[str, Any]]:
    """See the collaboration README for environment and data scope."""
    from . import address_cache

    meta: Dict[str, Any] = {"source": "live", "refreshedAt": None}
    warnings: List[str] = []

    if not seller_id:
        return list(list_amazon_addresses(client, shop_name)), warnings, meta

    cached = None
    if not force_refresh:
        try:
            cached = address_cache.load(engine, seller_id)
        except Exception:  # noqa: BLE001
            log.warning("FBA 地址缓存读取失败,退回实时", exc_info=True)
        if cached is not None:
            addresses, refreshed_at, expired = cached
            if not expired and addresses:
                meta = {"source": "cache", "refreshedAt": refreshed_at}
                return addresses, warnings, meta

    try:
        live = list(list_amazon_addresses(client, shop_name))
    except FbaAddressError as error:
        
        if cached is not None and cached[0]:
            warnings.append(
                f"{error} 当前显示的是 {cached[1]:%m-%d %H:%M} 缓存的地址。"
            )
            return cached[0], warnings, {"source": "stale-cache", "refreshedAt": cached[1]}
        raise

    try:
        address_cache.store(engine, seller_id, live)
    except Exception:  # noqa: BLE001
        
        log.warning("FBA 地址缓存写入失败", exc_info=True)
    return live, warnings, meta


def list_for_shop(
    engine: Engine,
    shop_name: str,
    *,
    client: Any = None,
    seller_id: Optional[str] = None,
    include_manual: bool = True,
    force_refresh: bool = False,
) -> Tuple[Tuple[FbaAddress, ...], Tuple[str, ...], Dict[str, Any]]:
    """按 Amazon → 领星 → 手工 的顺序取地址,前一个有货就不看后一个。

    Returns:
        (地址列表, 提示信息列表, 缓存信息)。提示是给运营看的「为什么某个来源没出现」。
    """
    warnings: List[str] = []
    meta: Dict[str, Any] = {"source": "live", "refreshedAt": None}
    manual = list(list_manual_addresses(engine, shop_name))

    amazon: List[FbaAddress] = []
    if client is None:
        warnings.append("未配置 Amazon 历史发货地址读取")
    else:
        try:
            amazon, cache_warns, meta = list_amazon_addresses_cached(
                engine, client, shop_name, seller_id, force_refresh=force_refresh
            )
            warnings.extend(cache_warns)
        except FbaAddressError as error:
            warnings.append(str(error))
    if amazon:
        return tuple(amazon + (manual if include_manual else [])), tuple(warnings), meta

    lingxing: List[FbaAddress] = []
    try:
        lingxing = list(list_lingxing_addresses(shop_name))
    except FbaAddressError as error:
        warnings.append(str(error))
    if lingxing:
        return tuple(lingxing + (manual if include_manual else [])), tuple(warnings), meta

    return tuple(manual), tuple(warnings), meta


def resolve(
    engine: Engine, shop_name: str, source: str, address_id: int, *, client: Any = None
) -> FbaAddress:
    """把 (来源, id) 取回成一条确定的地址。

    ★ 「恰好一条」是硬判定:0 条和 2 条都拒。2 条意味着 `_stable_id` 的 32 位哈希撞了,
      那时**宁可拒绝也不能随便挑一个** —— 两条不同的地址挑错,就是把货发到另一家公司。
    """
    normalized = (source or "").strip().casefold()
    if normalized not in (SOURCE_AMAZON, SOURCE_LINGXING, SOURCE_MANUAL):
        raise FbaAddressError("发货地址来源无效")

    if normalized == SOURCE_MANUAL:
        address = get_manual_address(engine, shop_name, address_id)
        if address is None:
            raise FbaAddressError("选择的手工发货地址不存在或已停用")
        return address

    if normalized == SOURCE_AMAZON:
        if client is None:
            raise FbaAddressError("未配置 Amazon 历史发货地址读取")
        candidates: Sequence[FbaAddress] = list_amazon_addresses(client, shop_name)
        label = "选择的 Amazon 历史发货地址不存在"
    else:
        candidates = list_lingxing_addresses(shop_name)
        label = "选择的领星发货地址不存在"

    matches = [a for a in candidates if a.id == address_id]
    if len(matches) != 1:
        raise FbaAddressError(label)
    return matches[0]
