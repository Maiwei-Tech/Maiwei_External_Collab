"""领星 openapi 写接口客户端(仅本模块质检回写用)。

从公司现有影刀(RPA)流程原样移植签名口径:
- access_token:POST /api/auth-server/oauth/access-token(form: appId/appSecret)
- 签名 sign = base64(AES-ECB(app_id, MD5(format_params(query+body)).upper()))
  · format_params:非空参数按 key 排序,dict/list → orjson(OPT_SORT_KEYS) 去 \\/ 转义,k=v 用 & 连接
- query 只带 access_token / app_key / timestamp(10位) / sign;body 走 json 由 requests 序列化

凭证:`config['lingxing_openapi']`(app_id/app_secret,经 .env `LINGXING_APP_ID`/`LINGXING_APP_SECRET`
注入)。**未配置 → is_configured()=False,调用方跳过,不报错、不硬编码。**
"""
from __future__ import annotations

import base64
import hashlib
import json
import threading
import time
from typing import Any, Dict, List, Optional

import requests
from Crypto.Cipher import AES
from Crypto.Util.Padding import pad

from config import config

API_DOMAIN = "https://openapi.lingxing.com"
_TIMEOUT = 15
_TOKEN_TTL = 5400  


_token: Optional[str] = None
_token_at: float = 0.0


_PLACEHOLDER = "REPLACE_ME_SEE_DOTENV"


def _creds() -> tuple:
    cfg = config.get("lingxing_openapi") or {}
    app_id = (cfg.get("app_id") or "").strip()
    app_secret = (cfg.get("app_secret") or "").strip()
    
    if app_id == _PLACEHOLDER:
        app_id = ""
    if app_secret == _PLACEHOLDER:
        app_secret = ""
    return app_id, app_secret


def is_configured() -> bool:
    app_id, app_secret = _creds()
    return bool(app_id and app_secret)




def _md5_upper(text: str) -> str:
    return hashlib.md5(text.encode("utf-8")).hexdigest().upper()


def _aes_b64(app_id: str, text: str) -> str:
    key = app_id.encode("utf-8")
    if len(key) >= 32:
        key = key[:32]
    elif len(key) >= 24:
        key = key[:24]
    else:
        key = key.ljust(16, b"\0")[:16]
    enc = AES.new(key, AES.MODE_ECB).encrypt(pad(text.encode("utf-8"), AES.block_size))
    return base64.b64encode(enc).decode("utf-8")


def _format_params(params: Dict[str, Any]) -> str:
    """See the collaboration README for environment and data scope."""
    filtered = {
        k: v for k, v in params.items()
        if not (isinstance(v, str) and v.strip() == "")
    }
    parts: List[str] = []
    for k in sorted(filtered.keys()):
        v = filtered[k]
        if v is None:
            parts.append(f"{k}=null")
        elif isinstance(v, bool):
            parts.append(f"{k}={'true' if v else 'false'}")
        elif isinstance(v, (dict, list)):
            parts.append(f"{k}={json.dumps(v, separators=(',', ':'), ensure_ascii=False)}")
        else:
            parts.append(f"{k}={v}")
    return "&".join(parts)


def _generate_sign(app_id: str, sign_map: Dict[str, Any]) -> str:
    return _aes_b64(app_id, _md5_upper(_format_params(sign_map)))




def _get_access_token(force: bool = False) -> str:
    global _token, _token_at
    if _token and not force and (time.time() - _token_at) < _TOKEN_TTL:
        return _token
    app_id, app_secret = _creds()
    if not (app_id and app_secret):
        raise RuntimeError("领星 openapi 未配置 app_id/app_secret")
    resp = requests.post(
        f"{API_DOMAIN}/api/auth-server/oauth/access-token",
        data={"appId": app_id, "appSecret": app_secret}, timeout=_TIMEOUT)
    resp.raise_for_status()
    data = resp.json()
    tok = data.get("access_token") or (data.get("data") or {}).get("access_token")
    if not tok:
        raise RuntimeError(f"领星 token 获取失败: {data}")
    _token, _token_at = tok, time.time()
    return _token


def _request(path: str, body: Dict[str, Any], _retry: bool = True,
             timeout: Optional[float] = None) -> Dict[str, Any]:
    """timeout 只给写接口放宽用(见 _WRITE_TIMEOUT),不传就还是模块级 _TIMEOUT。"""
    app_id, _ = _creds()
    token = _get_access_token()
    ts = str(int(time.time()))
    query = {"access_token": token, "app_key": app_id, "timestamp": ts}
    sign_map = dict(query)
    sign_map.update(body or {})
    query_signed = dict(query, sign=_generate_sign(app_id, sign_map))
    resp = requests.post(
        f"{API_DOMAIN}{path}", params=query_signed, json=body,
        headers={"Content-Type": "application/json; charset=utf-8"},
        timeout=timeout or _TIMEOUT)
    
    if resp.status_code in (401, 403) and _retry:
        _get_access_token(force=True)
        return _request(path, body, _retry=False, timeout=timeout)
    resp.raise_for_status()
    data = resp.json()
    if data.get("code") not in (0, "0", 200) and _retry and "token" in json.dumps(data, ensure_ascii=False).lower():
        _get_access_token(force=True)
        return _request(path, body, _retry=False, timeout=timeout)
    return data




def set_product_storage(
    sku: str,
    length: Optional[float] = None,
    width: Optional[float] = None,
    height: Optional[float] = None,
    gross_weight: Optional[float] = None,
    qc_image_urls: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """写 SKU 仓储信息:长宽高(cm,2 位)/毛重(3 位,与 RPA 一致直接传)+ 质检图(≤10)。

    /erp/sc/routing/storage/product/set。领星非 0 code → RuntimeError。
    """
    if not (sku or "").strip():
        raise ValueError("sku 不能为空")
    body: Dict[str, Any] = {"sku": sku.strip()}
    if length is not None:
        body["cg_package_length"] = round(float(length), 2)
    if width is not None:
        body["cg_package_width"] = round(float(width), 2)
    if height is not None:
        body["cg_package_height"] = round(float(height), 2)
    if gross_weight is not None:
        body["cg_product_gross_weight"] = round(float(gross_weight), 3)
    urls = [u.strip() for u in (qc_image_urls or []) if isinstance(u, str) and u.strip()][:10]
    if urls:
        body["qc_standard"] = {"custom_qc_template": {"qc_image": [{"customer_url": u} for u in urls]}}

    data = _request("/erp/sc/routing/storage/product/set", body)
    if data.get("code") not in (0, "0", 200):
        raise RuntimeError(data.get("msg") or data.get("message") or f"领星返回异常: {data}")
    return data




_dl_lock = threading.Lock()
_dl_last_at = 0.0
_DL_MIN_GAP = 1.1


def download_file(file_id) -> Optional[Dict[str, Any]]:
    """See the collaboration README for environment and data scope."""
    global _dl_last_at
    try:
        fid = int(file_id)
    except (TypeError, ValueError):
        return None
    if fid <= 0 or not is_configured():
        return None

    with _dl_lock:
        gap = time.time() - _dl_last_at
        if gap < _DL_MIN_GAP:
            time.sleep(_DL_MIN_GAP - gap)
        try:
            data = _request("/erp/sc/routing/common/file/download", {"file_id": fid})
        except Exception as exc:                       # noqa: BLE001
            print(f"[lingxing] 下载附件失败 file_id={fid}: {exc}")
            return None
        finally:
            _dl_last_at = time.time()

    if data.get("code") not in (0, "0", 200):
        
        print(f"[lingxing] 下载附件 file_id={fid}: {data.get('message') or data.get('msg')}")
        return None
    d = data.get("data")
    if isinstance(d, list):                            
        d = d[0] if d else None
    if not isinstance(d, dict):
        return None
    b64 = d.get("content") or ""
    if not b64:
        return None
    try:
        raw = base64.b64decode(b64)
    except Exception:                                  # noqa: BLE001
        return None
    return {"name": d.get("file_name") or f"{fid}", "mime": d.get("mime_type") or "",
            "bytes": raw}




def process_plan_list(
    *, sku: str = "", ptp_sn: str = "", length: int = 200, offset: int = 0
) -> Optional[List[Dict[str, Any]]]:
    """See the collaboration README for environment and data scope."""
    if not is_configured():
        return None
    body: Dict[str, Any] = {"length": int(length), "offset": int(offset)}
    if ptp_sn:
        body.update(search_key="ptp_sn", search_value=ptp_sn.strip())
    elif sku:
        body.update(search_key="sku", search_value=sku.strip())
    else:
        return None
    data = _request("/basicOpen/openapi/workOrder/processPlanList", body)
    if data.get("code") not in (0, "0", 200):
        print(f"[lingxing] processPlanList 失败: {data.get('message') or data.get('msg')}")
        return None
    rows = data.get("data")
    return rows if isinstance(rows, list) else []


def get_product_info(sku: str) -> Optional[Dict[str, Any]]:
    """See the collaboration README for environment and data scope."""
    if not (sku or "").strip() or not is_configured():
        return None
    data = _request("/erp/sc/routing/data/local_inventory/productInfo", {"sku": sku.strip()})
    if data.get("code") not in (0, "0", 200):
        return {"exists": False, "msg": data.get("msg") or data.get("message")}
    d = data.get("data")
    if isinstance(d, list):
        d = d[0] if d else None
    if not isinstance(d, dict) or not d:
        return {"exists": False}

    def _pos(v):
        try:
            f = float(v)
            return round(f, 3) if f > 0 else None
        except (TypeError, ValueError):
            return None

    length = _pos(d.get("cg_package_length"))
    width = _pos(d.get("cg_package_width"))
    height = _pos(d.get("cg_package_height"))
    weight = _pos(d.get("cg_product_gross_weight"))
    tpl = ((d.get("qc_standard") or {}).get("custom_qc_template") or {})
    
    
    
    
    
    
    
    
    
    raw_img = tpl.get("qc_image")
    if isinstance(raw_img, dict):
        raw_img = [raw_img]
    elif not isinstance(raw_img, list):
        raw_img = []
    urls = [(x.get("customer_url") or "").strip()
            for x in raw_img
            if isinstance(x, dict) and (x.get("customer_url") or "").strip()]
    
    
    
    
    
    
    new_imgs = tpl.get("qc_images")
    new_imgs = new_imgs if isinstance(new_imgs, list) else ([new_imgs] if new_imgs else [])
    file_ids = []
    for x in new_imgs:
        try:
            fid = int((x or {}).get("file_id")) if isinstance(x, dict) else int(x)
        except (TypeError, ValueError):
            continue
        if fid > 0 and fid not in file_ids:
            file_ids.append(fid)
    
    for x in raw_img:
        try:
            fid = int(x.get("file_id"))
        except (TypeError, ValueError):
            continue
        if fid > 0 and fid not in file_ids:
            file_ids.append(fid)
    has_new_imgs = bool(new_imgs)
    return {
        "exists": True, "sku": (d.get("sku") or sku).strip(),
        "length_cm": length, "width_cm": width, "height_cm": height, "weight_g": weight,
        "qc_image_urls": urls,
        "has_size": bool(length and width and height),
        "has_weight": weight is not None,
        
        "has_usable_images": len(file_ids) > 0 or len(urls) > 0,
        "qc_image_file_ids": file_ids,
        "qc_image_count": max(len(file_ids), len(urls)),
        "has_any_qc_image": len(urls) > 0 or has_new_imgs,
    }














_write_lock = threading.Lock()
_write_last_at = 0.0

_WRITE_MIN_GAP = 1.1


_WRITE_TIMEOUT = 40

_RATE_LIMIT_CODE = "3001008"
_WRITE_MAX_RETRIES = 3

INBOUND_ORDER_PATH = "/erp/sc/routing/storage/storage/orderAdd"



_INBOUND_TYPE_PURCHASE = 2
PROCESS_ORDER_PATH = "/erp/sc/routing/inventoryReceipt/StorageProcess/addStorageProcessOrder"


def _serialize_write(min_gap: Optional[float] = None) -> None:
    """令牌桶=1:持锁 sleep,让后来的写请求老老实实排队(不是快速失败)。"""
    global _write_last_at
    gap = _WRITE_MIN_GAP if min_gap is None else min_gap
    if gap <= 0:
        return
    with _write_lock:
        wait = _write_last_at + gap - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        _write_last_at = time.monotonic()


def _post_write(path: str, body: Dict[str, Any],
                max_retries: int = _WRITE_MAX_RETRIES) -> Dict[str, Any]:
    """写接口统一出口:串行闸 → POST(放宽超时)→ **只对限流码退避重试**。

    退避照 erp_purchase_orders/sync.py:186-204 的 `sleep(min(2*attempt, 8))`。
    🔴 **网络异常 / 超时一概不在这里重试** —— 超时不代表领星没收到,盲目重发就是
       重复建单。超时直接上抛,由调用方按「不确定」记账;补推时**复用原幂等码**,
       让领星自己判重。
    """
    attempts = max(1, int(max_retries))
    attempt = 0
    while True:
        attempt += 1
        _serialize_write()
        data = _request(path, body, timeout=_WRITE_TIMEOUT) or {}
        code = data.get("code")
        if code in (0, "0", 200):
            return data
        if str(code) == _RATE_LIMIT_CODE and attempt < attempts:
            time.sleep(min(2 * attempt, 8))
            continue
        msg = data.get("msg") or data.get("message")
        if not msg and str(code) == _RATE_LIMIT_CODE:
            msg = f"领星限流({_RATE_LIMIT_CODE}),重试 {attempt} 次仍失败"
        
        
        
        
        detail = data.get("error_details") or data.get("data")
        parts = [str(msg or "领星返回异常")]
        if code not in (None, ""):
            parts.append(f"code={code}")
        if detail and not isinstance(detail, (int, float, str)):
            parts.append(f"detail={json.dumps(detail, ensure_ascii=False)[:300]}")
        elif isinstance(detail, str) and detail.strip() and detail != msg:
            parts.append(f"detail={detail[:300]}")
        raise RuntimeError(" | ".join(parts))


def _pick_sn(data: Dict[str, Any], keys: tuple) -> tuple:
    """从返回里取单号 → (单号, 单号列表)。

    `data` 可能是 dict 也可能是 list(照 get_product_info:189-190 的兼容写法),
    单号也可能只在 `*_arr` 里。四种形状都吃:
    `{"data": {"order_sn": "IB1"}}` / `{"data": {"order_sn_arr": ["IB1"]}}` /
    `{"data": [{"order_sn": "IB1"}]}` / `{"data": ["IB1"]}`。
    取不到就 (None, []) —— 交给调用方按「不确定」记账,不在这里编一个。
    """
    d = data.get("data")
    arr: List[str] = []
    if isinstance(d, list):
        arr = [str(x).strip() for x in d if isinstance(x, (str, int)) and str(x).strip()]
        d = next((x for x in d if isinstance(x, dict)), None)
    if not isinstance(d, dict):
        d = {}
    for key in keys:
        raw = d.get(f"{key}_arr") or data.get(f"{key}_arr")
        if isinstance(raw, (str, int)):
            raw = [raw]
        if isinstance(raw, list):
            arr += [str(x).strip() for x in raw if str(x or "").strip()]
        one = d.get(key) or data.get(key)
        one = str(one).strip() if one else ""
        if one and one not in arr:
            arr.insert(0, one)
    return (arr[0] if arr else None), arr


def _norm_inbound_product(p: Dict[str, Any]) -> Dict[str, Any]:
    """product_list[] 单项 —— 三条硬规矩都在这里钉住。"""
    p = p or {}
    sku = str(p.get("sku") or "").strip()
    if not sku:
        raise ValueError("product_list[].sku 不能为空")
    good_num = int(p.get("good_num") or 0)
    if good_num <= 0:
        raise ValueError(f"{sku}: good_num 必须 > 0")
    fnsku = str(p.get("fnsku") or "").strip()
    seller_id = int(p.get("seller_id") or 0)
    if fnsku and seller_id <= 0:
        raise ValueError(f"{sku}: 传了 fnsku 就必须带 seller_id")
    
    
    
    
    
    
    
    
    
    
    
    
    item: Dict[str, Any] = {
        "sku": sku,
        "good_num": good_num,
        "bad_num": 0,
        "price": str(p["price"]) if p.get("price") is not None else "0",
        "seller_id": seller_id,
        "fnsku": fnsku,
    }
    return item


def add_inbound_order(
    product_list: List[Dict[str, Any]],
    wid: Optional[int] = None,
    supplier_id: Optional[int] = None,
    order_sn: Optional[str] = None,
    idempotent_code: Optional[str] = None,
    order_type: int = _INBOUND_TYPE_PURCHASE,
    remark: Optional[str] = None,
    fee_part_type: Optional[int] = None,
) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    items = [_norm_inbound_product(p) for p in (product_list or [])]
    if not items:
        raise ValueError("product_list 不能为空")
    if wid is None:
        raise ValueError("wid(领星系统仓库 id)必填")
    if supplier_id is None:
        raise ValueError("supplier_id(领星系统供应商 id)必填")

    
    body: Dict[str, Any] = {
        "product_list": items,
        "sys_wid": int(wid),
        "sys_supplier_id": int(supplier_id),
        
        
        "type": int(order_type),
    }
    if order_sn:
        body["order_sn"] = str(order_sn).strip()
    if idempotent_code:
        
        
        
        body["inbound_idempotent_code"] = str(idempotent_code).strip()
    if remark:
        body["remark"] = str(remark).strip()
    if fee_part_type is not None:
        body["fee_part_type"] = int(fee_part_type)

    data = _post_write(INBOUND_ORDER_PATH, body)
    sn, arr = _pick_sn(data, ("order_sn",))
    return {"order_sn": sn, "order_sn_arr": arr, "raw": data}


def _num(v: Any, default: float = 0):
    """空串 / None / 转不动的一律回落到默认值 —— 标了 number 的字段不能塞空串。"""
    if v is None or (isinstance(v, str) and not v.strip()):
        return default
    try:
        f = float(v)
    except (TypeError, ValueError):
        return default
    return int(f) if f == int(f) else f


def _norm_single_product(p: Dict[str, Any], combo_sid: int) -> Dict[str, Any]:
    """single_product_list[] 单项(加工单的子件)。

    🔴 子件层的字段是 `sku / fnsku / sid / price_scale / whb_code / remark`,
       **没有 quantity_num** —— 那是外层组合品层的「加工量」。子件的量由
       `price_scale`(单品拆分比例)决定,而且它是**必填**。
       (对着领星规格核过:内层必填三项 = sku / sid / price_scale。)

    `whb_code` 是**拆分单**用的单品入库仓位,加工单不填(加工单只填 combo_whb_code)。
    """
    p = p or {}
    sku = str(p.get("sku") or "").strip()
    if not sku:
        raise ValueError("single_product_list[].sku 不能为空")

    sid = int(p.get("sid") or 0)
    
    
    if combo_sid == 0 and sid != 0:
        raise ValueError(f"{sku}: combo_sid=0 时 single_product_list[].sid 也必须是 0")

    out: Dict[str, Any] = {
        "sku": sku,
        "sid": sid,
        
        
        
        
        
        
        
        
        "price_scale": _num(p.get("price_scale"), 0),
    }
    fnsku = str(p.get("fnsku") or "").strip()
    if fnsku:
        out["fnsku"] = fnsku
    remark = str(p.get("remark") or "").strip()
    if remark:
        out["remark"] = remark
    return out


def add_process_order(
    combo_sku: str,
    quantity_num: int,
    single_product_list: List[Dict[str, Any]],
    wid: int = None,
    combo_sid: int = 0,
    combo_fnsku: Optional[str] = None,
    combo_whb_code: Optional[str] = None,
    process_fee: Any = 0,
    remark: Optional[str] = None,
    is_no_lock: Optional[Any] = None,
) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    combo_sku = str(combo_sku or "").strip()
    if not combo_sku:
        raise ValueError("combo_sku 不能为空")
    quantity_num = int(quantity_num or 0)
    if quantity_num <= 0:
        raise ValueError("quantity_num 必须 > 0")
    if wid is None:
        raise ValueError("wid 必填(加工单没有 sys_wid 这个二选一)")
    combo_sid = int(combo_sid or 0)
    singles = [_norm_single_product(p, combo_sid) for p in (single_product_list or [])]
    if not singles:
        raise ValueError("single_product_list 不能为空")

    
    item: Dict[str, Any] = {
        "combo_sku": combo_sku,
        "combo_sid": combo_sid,
        "quantity_num": quantity_num,
        "single_product_list": singles,
    }
    if combo_fnsku:
        item["combo_fnsku"] = str(combo_fnsku).strip()
    if combo_whb_code:
        item["combo_whb_code"] = str(combo_whb_code).strip()
    
    item["process_fee"] = process_fee if process_fee is not None else 0

    body: Dict[str, Any] = {
        "type": 1,                      
        "wid": int(wid),
        "product_list": [item],
    }
    if remark:
        body["remark"] = str(remark).strip()
    if is_no_lock is not None:
        body["is_no_lock"] = str(is_no_lock)

    data = _post_write(PROCESS_ORDER_PATH, body)
    sn, arr = _pick_sn(data, ("process_sn", "order_sn"))
    return {"process_sn": sn, "process_sn_arr": arr, "raw": data}
