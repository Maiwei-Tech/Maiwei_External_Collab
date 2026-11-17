import type { OnlineListing } from "@/api/listing-beta";

export interface CatalogState {
  shopId?: number;
  search: string;
  status: string;
  page: number;
  pageSize: number;
}
const positive = (value: unknown) => {
  const number = Number(value);
  return Number.isSafeInteger(number) && number > 0 ? number : undefined;
};
export function catalogStateFromQuery(
  query: Record<string, unknown>
): CatalogState {
  return {
    shopId: positive(query.catalogShopId) || positive(query.shopId),
    search: typeof query.catalogSearch === "string" ? query.catalogSearch : "",
    status: ["0", "1"].includes(String(query.catalogStatus))
      ? String(query.catalogStatus)
      : "",
    page: positive(query.catalogPage) || 1,
    pageSize: [20, 50, 100].includes(Number(query.catalogSize))
      ? Number(query.catalogSize)
      : 20
  };
}
export function internalSkuFromLookup(result: unknown): string | null {
  const value = result as { ok?: boolean; localSku?: unknown };
  if (
    !value ||
    value.ok !== true ||
    (value.localSku != null && typeof value.localSku !== "string")
  )
    throw new Error("内部商品关联响应不完整，请重试；未猜测或借用其他 SKU。");
  return typeof value.localSku === "string"
    ? value.localSku.trim() || null
    : null;
}
export function exactListingRows(
  items: OnlineListing[],
  shopId: number,
  sellerSku?: string
) {
  return items.filter(
    item =>
      String(item.shopId) === String(shopId) &&
      (!sellerSku || item.sellerSku === sellerSku)
  );
}
export function catalogIdentity(shopId: number | undefined, sellerSku: string) {
  return JSON.stringify([shopId ?? null, sellerSku]);
}
