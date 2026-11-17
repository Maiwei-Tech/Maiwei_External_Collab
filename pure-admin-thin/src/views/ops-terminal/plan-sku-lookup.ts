import { fetchOpsTerminalQueue, type OpsProductRow } from "@/api/ops-terminal";

const skuKey = (value: string) => value.trim().toLowerCase();

/** Resolve only exact local SKUs inside the drawer's existing operator scope. */
export async function resolvePlanSkuRows(
  skus: string[],
  operator: string,
  signal?: AbortSignal
): Promise<{ items: OpsProductRow[]; issues: string[]; unmatchedSkus?: string[] }> {
  const requested = [
    ...new Map(skus.map(sku => [skuKey(sku), sku.trim()])).values()
  ];
  if (!operator.trim())
    return { items: [], issues: ["请先选择同一运营的商品。"] };
  if (requested.length > 500 || requested.some(sku => !sku || sku.length > 120))
    return {
      items: [],
      issues: ["每次最多500个SKU，每个SKU不超过120个字符。"]
    };
  const matches = new Map<string, Map<string, OpsProductRow>>();
  for (let start = 0; start < requested.length; start += 50) {
    const chunk = requested.slice(start, start + 50);
    const wanted = new Set(chunk.map(skuKey));
    let page = 1;
    while (true) {
      if (signal?.aborted) throw new DOMException("Aborted", "AbortError");
      const result = await fetchOpsTerminalQueue(
        {
          operator,
          shop: "all",
          grade: "all",
          state: "all",
          restock_suggestion: "all",
          execution_view: "all",
          diagnosis_action: "all",
          search: chunk.join("\n"),
          page,
          size: 100,
          compact: true,
          include_state_pages: false
        },
        signal
      );
      if (signal?.aborted) throw new DOMException("Aborted", "AbortError");
      if (
        result.resultMeta?.sourceComplete === false ||
        (result.pagination.hasNext && (!result.items.length || page >= 20))
      )
        throw new Error("SKU查询未完整返回，请缩小范围后重试；没有导入商品。");
      for (const row of result.items) {
        const key = skuKey(row.localSku || "");
        if (!wanted.has(key) || row.operator?.trim() !== operator.trim())
          continue;
        const offers = matches.get(key) || new Map<string, OpsProductRow>();
        offers.set(JSON.stringify([row.sid, row.asin, row.sku]), row);
        matches.set(key, offers);
      }
      if (!result.pagination.hasNext) break;
      page++;
    }
  }
  const items: OpsProductRow[] = [];
  const issues: string[] = [];
  const unmatchedSkus: string[] = [];
  for (const sku of requested) {
    const offers = matches.get(skuKey(sku));
    if (!offers?.size) {
      unmatchedSkus.push(sku);
      issues.push(`${sku}：当前运营范围未找到该SKU。`);
    }
    else if (offers.size > 1)
      issues.push(`${sku}：匹配多个店铺或链接，请先从列表选择指定商品。`);
    else items.push([...offers.values()][0]);
  }
  return { items, issues, ...(unmatchedSkus.length ? { unmatchedSkus } : {}) };
}
