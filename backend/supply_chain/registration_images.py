"""Checkpoint native Lingxing image transfers without replaying uncertain writes."""
from copy import deepcopy

from supply_chain.registration_gateway import RegistrationError


def verified_payload(progress):
    payload = deepcopy(progress["payload"])
    transfer = progress.get("lingxing_images")
    if transfer:
        payload["picture_list"] = transfer["pictures"]
    return payload


def transfer_pictures(reply, sku, pictures):
    """Only the successful receipt may map submitted URLs to native URLs."""
    from listing.services.image_proxy import ImageProxyError, assert_allowed_public_image_url

    data = reply.get("data")
    rows = data.get("picture_list") if isinstance(data, dict) else None
    sources = [p["pic_url"] for p in pictures]
    if (reply.get("code") not in (0, "0") or not isinstance(data, dict)
            or data.get("sku") != sku or not isinstance(rows, list)
            or len(rows) != len(sources) or len(set(sources)) != len(sources)):
        raise RegistrationError("领星图片转存回执不完整，请先核查，不重复上传", status="verification_required")
    mapping = {}
    for row in rows:
        if not isinstance(row, dict) or row.get("customer_url") not in sources or row["customer_url"] in mapping:
            raise RegistrationError("领星图片转存来源不匹配，请先核查", status="verification_required")
        url = row.get("pic_url")
        try:
            parsed = assert_allowed_public_image_url(url)
            if parsed.scheme != "https" or url in sources:
                raise ValueError()
        except (ImageProxyError, TypeError, ValueError):
            raise RegistrationError("领星图片转存未返回有效HTTPS地址，请先核查", status="verification_required") from None
        mapping[row["customer_url"]] = url
    if len(set(mapping.values())) != len(sources):
        raise RegistrationError("领星图片转存返回重复图片，请先核查", status="verification_required")
    return [{**p, "pic_url": mapping[p["pic_url"]]} for p in pictures]


def ensure_images(gateway, progress, product, save):
    """A saved receipt permits read-only recovery; a missing receipt never replays."""
    from supply_chain.registration_gateway import assert_product_matches

    sku = progress["payload"]["sku"]
    if not progress['payload'].get('picture_list'):
        return product, []
    if not progress.get("lingxing_images"):
        if progress.get("lingxing_images_intent"):
            raise RegistrationError("领星图片上传结果尚未核定，请先核查，不重复上传", status="verification_required")
        current = gateway.product(sku)
        if not current or str(current["id"]) != str(product["id"]):
            raise RegistrationError("领星图片上传前商品身份无法核验", status="verification_required")
        assert_product_matches(current, progress["payload"])
        
        expected = progress["payload"]["picture_list"]
        actual = current.get("picture_list") or []
        actual_pairs = sorted((p["pic_url"], str(p["is_primary"])) for p in actual)
        expected_pairs = sorted((p["pic_url"], str(p["is_primary"])) for p in expected)
        if actual_pairs != expected_pairs:
            raise RegistrationError("领星商品图片已变化，未覆盖，请人工核查", status="conflict")
        progress["lingxing_images_intent"] = True
        save()
        try:
            reply = gateway.upload_product_images(sku, deepcopy(expected))
        except Exception:
            raise RegistrationError("领星图片上传结果尚未核定，请先核查，不重复上传", status="verification_required") from None
        pictures = transfer_pictures(reply, sku, expected)
        progress["lingxing_images"] = {"pictures": pictures, "receipt": reply}
        save()
    actual = gateway.product(sku)
    if not actual or str(actual["id"]) != str(product["id"]):
        raise RegistrationError("领星图片上传后商品身份无法核验", status="verification_required")
    assert_product_matches(actual, verified_payload(progress))
    main = next(p["pic_url"] for p in progress["lingxing_images"]["pictures"] if p["is_primary"] == 1)
    if actual.get("pic_url") != main:
        raise RegistrationError("领星主图地址尚未与转存回执一致，请核查", status="conflict")
    return actual, [p["pic_url"] for p in progress["lingxing_images"]["pictures"]]
