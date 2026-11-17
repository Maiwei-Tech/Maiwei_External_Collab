"""See the collaboration README for environment and data scope."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from config import config
from purchase_warehouse.navigation import product_confirmation_url

import logging





logger = logging.getLogger(__name__)



MAX_CARD_IMAGES = 4


def _review_url(unit) -> str:
    base = ((config.get("app") or {}).get("portal_base_url") or "").rstrip("/")
    if not base:
        return ""
    
    return product_confirmation_url(base, unit.id)


def _upload_photos(urls: List[str]) -> List[str]:
    """图床 URL → 飞书 image_key。**逐张 fail-soft**,失败的那张跳过不占位。

    飞书只认 image_key 不认 URL,所以必须把字节流拉回来再传上去。
    任何一张失败都不影响其它张 —— 有三张总比一张都没有强。
    """
    from feishu.service import upload_image
    from listing.services.image_proxy import load_public_image_for_download

    keys: List[str] = []
    for u in urls[:MAX_CARD_IMAGES]:
        try:
            filename, buf = load_public_image_for_download(u)
        except Exception as e:                              # noqa: BLE001
            print(f"[qc-card] 取图失败,跳过这张: {u} {e}")
            continue
        k = upload_image(buf, filename=filename or "photo.jpg")
        if k:
            keys.append(k)
        else:
            print(f"[qc-card] 传飞书失败,跳过这张: {u}")
    return keys


def _recipients(db: Session, unit) -> List[Dict[str, Any]]:
    """See the collaboration README for environment and data scope."""
    from auth.models import User
    from feishu.service import get_open_id_by_user_id
    from feishu.user_map import get_feishu_uid

    from . import service as qc_service

    uids = qc_service.review_recipient_ids(db, unit)
    if not uids:
        
        logger.warning(
            "qc.review.card.no_recipient unit=%s sku=%s plan_sn=%s developer=%r "
            "plan_creator=%r plan_purchaser=%r",
            unit.id, unit.target_sku, unit.plan_sn, unit.product_developer,
            unit.plan_creator, unit.plan_purchaser)
        return []
    out: List[Dict[str, Any]] = []
    for u in db.query(User).filter(User.id.in_(uids)).all():
        fid = get_feishu_uid(u.username or "")
        if not fid:
            
            print(f"[qc-card] {u.username} 没有飞书 user_id,跳过发卡")
            continue
        out.append({
            "portal_uid": u.id,
            "feishu_uid": fid,
            
            "open_id": get_open_id_by_user_id(fid),
        })
    return out


def push_review_card(db: Session, unit) -> int:
    """See the collaboration README for environment and data scope."""
    from feishu.service import send_card

    from . import cards, service as qc_service
    from .models import WarehouseQcItem

    if unit.status != "待运营确认":
        logger.info("qc.review.card.skipped unit=%s status=%s", unit.id, unit.status)
        return 0
    people = _recipients(db, unit)
    if not people:
        return 0

    keys = _upload_photos(qc_service.photo_urls(unit.sample_photos_json))
    rows = (
        db.query(WarehouseQcItem)
        .filter(WarehouseQcItem.unit_id == unit.id)
        .all()
    )
    order_sns = sorted({r.order_sn for r in rows if r.order_sn})
    card = cards.review_card(
        unit,
        order_sns=order_sns,
        image_keys=keys,
        missing_kinds=qc_service.missing_photo_kinds(unit.sample_photos_json),
        review_url=_review_url(unit),
        round_token=qc_service.review_round(unit),
        reconfirm_note=qc_service.reconfirm_note(db, unit) or "",
    )

    sent: List[Dict[str, Any]] = []
    for p in people:
        res = send_card(p["feishu_uid"], card, receive_id_type="user_id")
        if res.get("ok") and res.get("message_id"):
            sent.append({**p, "message_id": res["message_id"]})
        else:
            
            print(f"[qc-card] 发卡失败 uid={p['feishu_uid']}: {res.get('error')}")
    if sent:
        
        unit.review_card_json = {"image_keys": keys, "sent": sent}
        db.flush()
    return len(sent)


def refresh_review_cards(db: Session, unit, *, approved: bool,
                         who: str = "", when: str = "", reason: str = "",
                         offline_by: str = "", offline_note: str = "",
                         lingxing_result=None) -> int:
    """把已发出的卡片改成「已处理」。返回改成功的张数。

    🔴 **网页处理完也要调这个。** 运营在网页上点了通过,飞书里那张卡还挂着按钮 ——
       不改的话他明天翻聊天记录分不清「还没处理」和「已经处理过」,只能再点一次;
       同一单发给多人时更要紧:A 点了,B 那张也得变,否则 B 会重复处理同一件事。

    fail-soft:改不动不影响业务状态(状态早就落库了),只是卡片停在旧样子。
    """
    from feishu.service import update_card

    from . import cards

    blob = unit.review_card_json or {}
    stored = list(blob.get("sent") or [])
    if not stored:
        return 0

    
    
    keys = list(blob.get("image_keys") or [])
    card = cards.reviewed_card(unit, image_keys=keys, approved=approved,
                               who=who, when=when, reason=reason,
                               offline_by=offline_by, offline_note=offline_note,
                               lingxing_result=lingxing_result)
    ok = 0
    for s in stored:
        mid = s.get("message_id")
        if not mid:
            continue
        res = update_card(mid, card)
        if res.get("ok"):
            ok += 1
        else:
            print(f"[qc-card] 更新卡片失败 mid={mid}: {res.get('error')}")
    return ok


def card_recipient(unit, *, open_id: str = "", user_id: str = "",
                   open_message_id: str = "") -> Optional[Dict[str, Any]]:
    """点这张卡的人,是不是我们发给的那个人?是就返回他那条记录,否则 None。

    🔴 **认人必须 fail-closed。** 卡片在飞书里可以被转发 —— 认不出来就不能让他
       替运营点头,那等于绕过整道闸门。认不出时调用方要拒绝,并让他去网页处理。

    三个线索按可信度用:
      open_message_id  飞书给的那张卡自己的 id —— 最硬,能确定是**哪一张**卡
      open_id          点击人身份;发卡时存过收件人的 open_id,对得上就是本人
      user_id          回调**不一定带**(取决于应用权限),带了就用

    ⚠️ 只有 open_id 没有 user_id 的情况是常态,所以两个都要能单独认人 ——
       假设一定有 user_id 会让功能上线后静默认不出任何人。
    """
    for s in ((unit.review_card_json or {}).get("sent") or []):
        if open_message_id and s.get("message_id") == open_message_id:
            
            if ((open_id and s.get("open_id") == open_id)
                    or (user_id and s.get("feishu_uid") == user_id)):
                return s
            
            return None
        if open_id and s.get("open_id") == open_id:
            return s
        if user_id and s.get("feishu_uid") == user_id:
            return s
    return None
