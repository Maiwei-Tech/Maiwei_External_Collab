/** The original catalog is the only SID/ASIN source. URL fields cannot supply them. */
export interface OperationsIdentity {
  sid: string;
  asin: string;
  sellerSku: string;
  localSku: string;
  shop: string;
}

interface CatalogOffer {
  shopId: number;
  sid?: string | number;
  asin?: string;
  sellerSku: string;
}

export function operationsIdentity(
  listing: CatalogOffer | null,
  shop: { id: number; shopName: string } | undefined,
  sellerSku: string,
  localSku: string
): OperationsIdentity | null {
  if (
    !listing ||
    !shop ||
    Number(listing.shopId) !== shop.id ||
    !sellerSku.trim() ||
    listing.sellerSku !== sellerSku
  )
    return null;
  const sid = String(listing.sid ?? "").trim();
  const asin = String(listing.asin || "")
    .trim()
    .toUpperCase();
  if (!sid || !asin) return null;
  return {
    sid,
    asin,
    sellerSku: sellerSku.trim(),
    localSku: localSku.trim(),
    shop: shop.shopName
  };
}

export function sameOperationsOffer(
  item: {
    sid: string | number;
    asin: string;
    sellerSku: string;
    localSku?: string;
  },
  identity: OperationsIdentity
) {
  const text = (value: unknown) =>
    String(value ?? "")
      .trim()
      .toLowerCase();
  return (
    text(item.sid) === text(identity.sid) &&
    text(item.asin) === text(identity.asin) &&
    text(item.sellerSku) === text(identity.sellerSku) &&
    (!identity.localSku || text(item.localSku) === text(identity.localSku))
  );
}

export function singleTaskMatch<
  T extends { sid: string; asin: string; sellerSku: string; taskId: number }
>(items: T[], identity: OperationsIdentity): T | null {
  const matches = items.filter(
    item =>
      item.sid === identity.sid &&
      item.asin === identity.asin &&
      item.sellerSku === identity.sellerSku
  );
  if (matches.length !== items.length)
    throw new Error("原任务映射与当前商品不一致，请重新读取核对。");
  if (matches.length > 1)
    throw new Error("同一商品匹配到多条任务，请到原任务页核对。");
  const match = matches[0];
  if (match && (!Number.isSafeInteger(match.taskId) || match.taskId < 1))
    throw new Error("原任务编号无效，不能继续办理。");
  return match || null;
}
