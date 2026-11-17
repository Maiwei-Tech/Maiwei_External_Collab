import type { OpsProductRow } from "@/api/ops-terminal";
import {
  fetchCatalogPurchaseQueue,
  type CatalogPurchaseRow
} from "@/api/catalog-purchase";
import type { PlanSkuInputItem } from "./plan-sku-input";
import { resolvePlanSkuRows } from "./plan-sku-lookup";

const skuKey = (value: string) => value.trim().toLowerCase();
const hasText = (value: unknown): value is string =>
  typeof value === "string" && Boolean(value.trim());
const validOffer = (row: OpsProductRow) =>
  [row.sid, row.asin, row.sku, row.localSku, row.operator].every(hasText);
const validCatalog = (row: CatalogPurchaseRow) =>
  row.source_kind === "catalog" && Number.isSafeInteger(row.product_id) &&
  row.product_id > 0 && hasText(row.local_sku) && hasText(row.operator) &&
  row.can_purchase === true;

/** Resolve authoritative identities only; callers apply quantities and commit the cart together. */
export async function resolvePurchaseCartSkus(
  parsed: PlanSkuInputItem[],
  operator: string,
  existingOfferRows: OpsProductRow[],
  existingCatalogRows: CatalogPurchaseRow[],
  signal?: AbortSignal
): Promise<{ offers: OpsProductRow[]; catalog: CatalogPurchaseRow[]; issues: string[] }> {
  const checkActive = () => {
    if (signal?.aborted) throw new DOMException("Aborted", "AbortError");
  };
  checkActive();
  if (!parsed.length) return { offers: [], catalog: [], issues: [] };
  const owner = operator.trim();
  if (!owner || owner === "all")
    return { offers: [], catalog: [], issues: ["请先选择一位运营，再导入SKU。"] };
  if (parsed.length > 100 || parsed.some(item =>
    !hasText(item.sku) || item.sku.trim().length > 120))
    return { offers: [], catalog: [], issues: ["采购清单每次最多输入100个SKU，每个SKU不超过120个字符。"] };

  const requested = [...new Map(parsed.map(item => [skuKey(item.sku), item.sku.trim()])).values()];
  const offers = new Map<string, OpsProductRow>();
  const catalog = new Map<string, CatalogPurchaseRow>();
  const issues: string[] = [];
  const missing: string[] = [];
  for (const sku of requested) {
    const key = skuKey(sku);
    const existingOffers = existingOfferRows.filter(row =>
      row.operator?.trim() === owner && skuKey(row.localSku || "") === key);
    const existingCatalog = existingCatalogRows.filter(row =>
      row.operator?.trim() === owner && skuKey(row.local_sku || "") === key);
    if (existingOffers.length + existingCatalog.length > 1) {
      issues.push(`${sku}：采购清单已有多个店铺或商品来源，请保留指定商品后导入。`);
    } else if (existingOffers.length) {
      if (validOffer(existingOffers[0])) offers.set(key, existingOffers[0]);
      else issues.push(`${sku}：已有商品身份不完整，请刷新后核对。`);
    } else if (existingCatalog.length) {
      if (validCatalog(existingCatalog[0])) catalog.set(key, existingCatalog[0]);
      else issues.push(`${sku}：已有商品身份或采购权限尚未核实，请刷新后核对。`);
    } else missing.push(sku);
  }

  if (missing.length) {
    const result = await resolvePlanSkuRows(missing, owner, signal);
    checkActive();
    const wanted = new Set(missing.map(skuKey));
    const unmatched = (result.unmatchedSkus || []).filter(sku => wanted.has(skuKey(sku)));
    issues.push(...result.issues.filter(issue =>
      !unmatched.some(sku => issue.startsWith(`${sku}：`))));
    for (const row of result.items) {
      const key = skuKey(row.localSku || "");
      if (!wanted.has(key)) continue;
      if (row.operator?.trim() === owner && validOffer(row)) offers.set(key, row);
      else issues.push(`${row.localSku}：商品身份或运营不完整，请刷新后核对。`);
    }

    // Failed or ambiguous Offer reads never become catalogue purchases.
    if (unmatched.length) {
      const candidates: CatalogPurchaseRow[] = [];
      let total: number | undefined;
      for (let page = 1; ; page++) {
        checkActive();
        const data = await fetchCatalogPurchaseQueue({
          operator: owner,
          search: unmatched.join(" "),
          page,
          page_size: 100
        }, signal);
        checkActive();
        if (!Number.isSafeInteger(data.total) || data.total < 0 || data.total > 1000 ||
          (total !== undefined && data.total !== total))
          throw new Error("新品SKU查询范围过大或资料已变化，请缩小范围后重试；没有导入商品。");
        total = data.total;
        candidates.push(...data.items);
        if (candidates.length > total)
          throw new Error("新品SKU分页数量不一致，请重试；没有导入商品。");
        if (candidates.length === total) break;
        if (!data.items.length || page >= 10)
          throw new Error("新品SKU查询未完整返回，请重试；没有导入商品。");
      }
      for (const sku of unmatched) {
        const key = skuKey(sku);
        const matches = candidates.filter(row => skuKey(row.local_sku || "") === key);
        if (matches.length !== 1) {
          issues.push(`${sku}：${matches.length ? "商品身份不唯一，请核对登记资料。" : "当前运营范围未找到可采购的商品。"}`);
          continue;
        }
        const row = matches[0];
        if (row.operator?.trim() !== owner || !validCatalog(row)) {
          issues.push(`${sku}：商品身份、运营或采购权限尚未核实，请刷新新品列表。`);
        } else if (row.has_offer !== false) {
          issues.push(`${sku}：商品已有店铺链接，请从经营商品选择指定店铺后采购。`);
        } else catalog.set(key, row);
      }
    }
  }
  checkActive();
  return {
    offers: requested.flatMap(sku => offers.has(skuKey(sku)) ? [offers.get(skuKey(sku))!] : []),
    catalog: requested.flatMap(sku => catalog.has(skuKey(sku)) ? [catalog.get(skuKey(sku))!] : []),
    issues
  };
}
