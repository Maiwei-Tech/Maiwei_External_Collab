"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import re
from typing import Any, Callable, Dict, List, Optional

from listing.db import get_db_engine
from listing.services import copy_gen_job as J
from listing.services.copy_language import copy_language_meta, requires_french_copy


class CopyGenManualError(Exception):
    """手动生成失败(带人话原因,直接给运营看)。"""

    def __init__(self, message: str, *, phase: str = ""):
        super().__init__(message)
        self.phase = phase


def _noop(_phase: str, _detail: str = "") -> None:
    pass


def fetch_copy_source_record(sku: str) -> Optional[Dict[str, Any]]:
    """按 SKU 读取旧资料，缺行时取统一商品主表，不受自动批次入队条件限制。

    字段口径照抄 `copy_gen_job.read_pending_copy_records_from_db()`(那边是批量捞队列,
    这里是点名取一条),两边字段名必须一样 —— 下游 generate_listing_copy /
    sync_ai_listing_copy_to_db 都按这套 key 取值。
    """
    sku_norm = (sku or "").strip()
    if not sku_norm:
        return None
    sql = (
        "SELECT record_id, sku, product_name, developer, "
        "       amazon_ref1, amazon_ref2, image_link, search_terms "
        "FROM fs_data WHERE sku = %s LIMIT 1"
    )
    conn = get_db_engine().raw_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(sql, (sku_norm,))
            row = cur.fetchone()
            if not row:
                
                
                cur.execute(
                    "SELECT sku, product_name, developer, main_image_url, search_terms, competitor_asin "
                    "FROM listing_product_master WHERE sku = %s LIMIT 1", (sku_norm,))
                row = cur.fetchone()
                if not row:
                    return None
                r = dict(zip([d[0] for d in cur.description], row))
                return {
                    "record_id": "master:" + sku_norm, "sku": sku_norm,
                    "product_name": r.get("product_name") or "",
                    "developer": r.get("developer") or "",
                    "amazon_link_1": r.get("competitor_asin") or "N/A",
                    "competitor_links": r.get("competitor_asin") or "",
                    "image_link": r.get("main_image_url") or "N/A",
                    "search_terms_input": r.get("search_terms") or "",
                    "_queue_source": "master",
                }
            cols = [d[0] for d in cur.description]
            r = dict(zip(cols, row))
            if not str(r.get("developer") or "").strip():
                cur.execute("SELECT developer FROM listing_product_master WHERE sku = %s LIMIT 1", (sku_norm,))
                developer = cur.fetchone()
                if developer and requires_french_copy(developer[0]):
                    r["developer"] = developer[0]
    finally:
        conn.close()
    ref1 = (r.get("amazon_ref1") or "").strip()
    ref2 = (r.get("amazon_ref2") or "").strip()
    return {
        "record_id": r.get("record_id") or sku_norm,
        "sku": sku_norm,
        "product_name": (r.get("product_name") or "N/A"),
        "developer": (r.get("developer") or "N/A"),
        "amazon_link_1": ref1 or "N/A",
        "image_link": (r.get("image_link") or "N/A"),
        "search_terms_input": (r.get("search_terms") or ""),
        
        "competitor_links": " ".join(x for x in (ref1, ref2) if x),
        "_queue_source": "fs_data",
    }


def _has_real_content(v: Any) -> bool:
    """See the collaboration README for environment and data scope."""
    if isinstance(v, (list, tuple)):
        return any(_has_real_content(x) for x in v)
    return len(re.sub(r"[^0-9A-Za-z一-鿿]", "", str(v or ""))) >= 3


def generate_copy_for_sku_manual(
    *,
    sku: str,
    competitor_links: str = "",
    extra_prompt: str = "",
    dry_run: bool = False,
    on_phase: Optional[Callable[[str, str], None]] = None,
) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    phase = on_phase or _noop
    sku_norm = (sku or "").strip()
    if not sku_norm:
        raise CopyGenManualError("sku 不能为空", phase="init")

    phase("loading", "读取产品资料")
    product_data = fetch_copy_source_record(sku_norm)
    if not product_data:
        raise CopyGenManualError(f"没有找到 SKU {sku_norm} 的产品资料", phase="loading")
    product_name = str(product_data.get("product_name") or "").strip()
    if not product_name or product_name.upper() == "N/A":
        raise CopyGenManualError("产品名称为空或无效，请先补齐产品资料", phase="loading")

    
    manual_links = (competitor_links or "").strip()
    if manual_links:
        product_data["competitor_links"] = manual_links

    developer_name = product_data.get("developer")
    persona_map = J.load_persona_map()
    persona_site_map = J.load_persona_site_map()
    raw_system_instruction = persona_map.get(developer_name)
    language_meta = (J._language_meta_for_country(persona_site_map.get(developer_name))
                     or J.detect_listing_language_and_site(raw_system_instruction or ""))
    language_meta = copy_language_meta(language_meta, developer_name)

    blocklist_words = J.load_trademark_blocklist()
    target_keywords = (product_data.get("search_terms_input", "") or "").strip()

    
    phase("keywords", "取竞品流量词")
    try:
        from listing.services import sif_keywords as _sifk
        _refs = [u.strip() for u in re.split(r"[\s,]+", str(product_data.get("competitor_links", "") or ""))
                 if _sifk.is_supported_url(u.strip())][:2]
        if _refs:
            _r = _sifk.fetch_keywords(_refs)
            _hit = [v for v in _r.values() if v.get("keywords")]
            if _hit:
                _sif_clean, _ = J.clean_keyword_pool(" ".join(_hit[0]["keywords"]), blocklist_words)
                if _sif_clean:
                    target_keywords = (target_keywords + " " + _sif_clean).strip()
    except Exception:                                          # noqa: BLE001
        pass                                                   

    
    if target_keywords:
        target_keywords, _ = J.clean_keyword_pool(target_keywords, blocklist_words)

    need_search_terms = not bool(target_keywords.strip()) or requires_french_copy(developer_name)
    system_instruction = (raw_system_instruction
                          or J.get_default_system_instruction(language_meta))
    system_instruction = system_instruction + J.build_common_methodology(need_search_terms)
    
    if (extra_prompt or "").strip():
        system_instruction = (
            f"{system_instruction}\n\n"
            f"=== 运营补充要求(本次手动生成,优先满足)===\n{extra_prompt.strip()}\n"
        )

    
    phase("competitor", "抓取竞品信息")
    api_country = J.map_site_to_api_country(language_meta)
    competitor_asins = J.extract_asins(product_data.get("competitor_links", ""))
    competitor_details: List[Any] = []
    competitor_brands: List[str] = []
    competitor_reference = ""
    if competitor_asins:
        competitor_details = J.fetch_competitor_details(competitor_asins, api_country)
        competitor_brands = J.extract_competitor_brands(competitor_details)
        competitor_reference = J.build_competitor_reference(competitor_details)

    
    phase("generating", "AI 生成文案")
    original_copy = J.generate_listing_copy(
        product_data, system_instruction, language_meta,
        target_keywords, competitor_reference,
        force_rewrite=False, need_search_terms=need_search_terms,
    )
    if not original_copy:
        raise CopyGenManualError("模型未返回文案(可能超时或被限流),请重试", phase="generating")

    
    did_rewrite = False
    if competitor_reference:
        is_similar, _reason, _score = J.detect_copy_similarity(original_copy, competitor_reference)
        if is_similar:
            phase("rewriting", "与竞品雷同,重新生成")
            retry = J.generate_listing_copy(
                product_data, system_instruction, language_meta,
                target_keywords, competitor_reference,
                force_rewrite=True, need_search_terms=need_search_terms,
            )
            if retry:
                original_copy = retry
                did_rewrite = True

    
    if (not did_rewrite and not need_search_terms and target_keywords
            and not J.title_covers_keywords(original_copy, target_keywords)):
        phase("rewriting", "标题未覆盖核心词,重新生成")
        retry = J.generate_listing_copy(
            product_data, system_instruction, language_meta,
            target_keywords, competitor_reference,
            force_rewrite=True, need_search_terms=need_search_terms,
        )
        if retry:
            original_copy = retry

    
    phase("compliance", "合规检查")
    compliance_copy = J.check_amazon_listing_compliance(
        original_copy, product_data.get("record_id"), language_meta,
        need_search_terms=need_search_terms,
    )
    if not compliance_copy:
        raise CopyGenManualError("合规检查未通过(模型未返回安全版文案),请重试", phase="compliance")

    
    phase("cleaning", "字符控制与商标清洗")
    compliance_copy = J.enforce_listing_char_limits(compliance_copy)
    final_copy = J.scrub_competitor_traces(
        compliance_copy, competitor_asins, competitor_brands, blocklist_words=blocklist_words
    )

    
    generated_search_terms = ""
    if need_search_terms:
        final_copy, generated_search_terms = J.extract_and_normalize_search_terms(
            final_copy, blocklist_words=blocklist_words
        )
        if not generated_search_terms:
            generated_search_terms = J.build_search_terms_from_copy(
                final_copy, blocklist_words=blocklist_words, language_meta=language_meta
            )
            if generated_search_terms:
                final_copy = J.upsert_search_terms_block(final_copy, generated_search_terms)
        if generated_search_terms:
            target_keywords = generated_search_terms
    else:
        final_copy = J.SEARCH_TERMS_PATTERN.sub("", final_copy).rstrip()

    
    final_copy, final_item_highlights = J.ensure_item_highlights(final_copy)

    
    risk_hits = J.detect_risk_claims(final_copy)
    if risk_hits:
        product_data["_risk_claim_flags"] = risk_hits

    
    phase("audit", "出厂体检")
    parsed: Dict[str, Any] = {}
    audit_res = None
    try:
        from listing.services import copy_audit as _ca
        parsed = J.parse_ai_listing_copy(
            final_copy, fallback_search_terms=(generated_search_terms or ""))
        audit_res = _ca.audit_copy(
            {"title": parsed.get("title"), "highlights": final_item_highlights,
             "bullets": parsed.get("bullets"), "description": parsed.get("description"),
             "search_terms": parsed.get("search_terms") or generated_search_terms},
            trademark_words=J.load_trademark_blocklist())
        if audit_res["errors"]:
            product_data["_copy_audit"] = {
                "errors": audit_res["errors"], "warns": audit_res["warns"],
                "error_codes": audit_res["error_codes"],
                "details": [f"{f['code']} [{f['field']}] {f['detail']}"
                            for f in audit_res["findings"] if f["severity"] == "error"][:12],
            }
    except Exception:                                          # noqa: BLE001
        audit_res = None                                       

    
    if not parsed:
        try:
            parsed = J.parse_ai_listing_copy(
                final_copy, fallback_search_terms=(generated_search_terms or ""))
        except Exception:                                      # noqa: BLE001
            parsed = {}
    _blank_codes = {"TITLE_MISSING", "BULLET_MISSING", "DESC_MISSING"}
    _audit_blank = bool(audit_res) and _blank_codes.issubset(set(audit_res.get("error_codes") or []))
    _direct_blank = bool(parsed) and not any((
        _has_real_content(parsed.get("title")),
        _has_real_content(parsed.get("bullets")),
        _has_real_content(parsed.get("description")),
    ))
    if not parsed or _audit_blank or _direct_blank:
        raise CopyGenManualError(
            "模型没生成出实际文案(标题/五点/描述全缺,通常是回了拒答或追问)。"
            "已放弃本次结果、未写入数据库,可直接重试或补充竞品链接后再试。",
            phase="blank_gate",
        )

    result: Dict[str, Any] = {
        "sku": sku_norm,
        "title": parsed.get("title") or "",
        
        
        "bullets": parsed.get("bullets") or "",
        "description": parsed.get("description") or "",
        "searchTerms": parsed.get("search_terms") or generated_search_terms or "",
        "highlights": final_item_highlights or "",
        "competitorAsins": competitor_asins,
        "competitorBrands": competitor_brands,
        "usedManualLinks": bool(manual_links),
        "usedExtraPrompt": bool((extra_prompt or "").strip()),
        "auditErrors": (audit_res or {}).get("error_codes") or [],
        "riskClaims": risk_hits or [],
        "dryRun": bool(dry_run),
        "persisted": False,
    }

    if dry_run:
        phase("done", "试运行完成(未写库)")
        return result

    
    
    phase("saving", "写回文案库")
    try:
        saved = J.sync_ai_listing_copy_to_db(
            product_data=product_data,
            final_copy=final_copy,
            language_meta=language_meta,
            competitor_asins=competitor_asins,
            competitor_brands=competitor_brands,
            target_keywords=target_keywords,
            search_terms_generated=bool(need_search_terms and generated_search_terms),
            sync_legacy=product_data.get("_queue_source", "fs_data") == "fs_data",
            source="manual_copy_generation",
        )
        if not saved:
            raise RuntimeError("文案保存未完成")
    except Exception as e:                                     # noqa: BLE001
        raise CopyGenManualError("文案保存失败，请刷新核对后重试", phase="saving") from e

    result["persisted"] = True
    phase("done", "已完成")
    return result
