import type {
  NegotiationItem,
  PurchaseBatch
} from "@/api/purchase-negotiation";

export type EvidenceProduct = NegotiationItem & {
  start?: string;
  end?: string;
  price_points?: PurchaseBatch[];
  supplier_context_id?: number | null;
};

/** Keep the candidate's server-selected price context. Older data endpoints do
 * not carry it; derive the same latest supplier/tax context from their raw rows.
 * Do not merge a refreshed response into an already displayed snapshot. */
export function evidenceProduct(
  product: EvidenceProduct,
  start?: string,
  end?: string
): EvidenceProduct {
  const ordered = product.batches
    .filter(b => !!b.order_time)
    .slice()
    .sort(
      (a, b) =>
        a.order_time!.localeCompare(b.order_time!) ||
        String(a.item_id).localeCompare(String(b.item_id))
    );
  const latest = ordered.at(-1);
  const comparable =
    product.price_points ??
    ordered.filter(
      b =>
        latest &&
        b.supplier_id === latest.supplier_id &&
        b.is_tax === latest.is_tax &&
        b.tax_rate === latest.tax_rate &&
        typeof b.price === "number" &&
        Number.isFinite(b.price) &&
        b.price > 0
    );
  return {
    ...product,
    start: product.start || start,
    end: product.end || end,
    price_points: comparable
  };
}
