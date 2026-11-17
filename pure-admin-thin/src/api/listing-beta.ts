import { http } from "@/utils/http";

export interface Shop {
  id: number;
  shopName: string;
  marketplaceId: string;
  hasAuth: boolean;
}
export interface Product {
  sku: string;
  productName?: string;
  developer?: string;
}
export interface Fact {
  id: string;
  label: string;
  value: string;
  source: string;
  status: string;
}
export interface CopyContent {
  title: string;
  highlights: string;
  bullets: string[];
  description: string;
  searchTerms: string;
}
export interface EffectiveCopy {
  version: number;
  marketplaceId: string;
  locale: string;
  content: CopyContent;
  adoptedAt?: string;
}
export interface Source {
  source: { canonicalSku?: string; fingerprint: string; facts: Fact[] };
  markets: { marketplaceId: string; locales: string[] }[];
  canWrite: boolean;
}
export interface CopyDocument {
  document: { draft: { facts?: Fact[]; sourceFingerprint?: string } } | null;
  effective: EffectiveCopy | null;
}
export interface ProductDetail {
  sku: string;
  artworkImages: string[];
  sources: { mysql: { data: Product | null } };
}
export interface Context {
  sku: string;
  shopId: number;
  marketplaceId: string;
  locale: string;
}
export interface DiffRow {
  key: string;
  label: string;
  attr: string;
  before: unknown;
  after: unknown;
}
export interface Review {
  signature: string;
  rows: DiffRow[];
}
export interface LegacyBridge {
  storageIsolated: boolean;
  review(context: Context, copy: EffectiveCopy): Review;
  apply(
    context: Context,
    copy: EffectiveCopy,
    selected: string[],
    signature: string
  ): { fields: string[]; version: number };
}
export interface OnlineListing {
  shopId: number;
  /** Business SID returned by the original catalog; never derive it from shopId. */
  sid?: string | number;
  shopName?: string;
  marketplaceId?: string;
  sellerSku: string;
  localSku?: string;
  asin?: string;
  itemName?: string;
  title?: string;
  status?: string | number;
  price?: string | number;
  currencyCode?: string;
  quantity?: string | number;
  smallImageUrl?: string;
}
export interface BetaAccess {
  allowed: boolean;
  preview?: boolean;
  operations: boolean;
  tracking: boolean;
}
export interface Timeline {
  shopId: number;
  sku: string;
  historyNote?: string;
  events: {
    occurredAt?: string;
    label?: string;
    status?: string;
    submissionId?: string;
    issues?: { message?: string; code?: string }[];
  }[];
}
// B only reads existing APIs. All business writes stay in the original editors.
export const listingRead = <T>(
  path: string,
  params?: object,
  signal?: AbortSignal
) => http.request<T>("get", `/api/listing${path}`, { params, signal });
export const legacyPaths = {
  create: "index.html",
  copy: "copy-workbench.html",
  products: "products.html",
  online: "store-listings.html"
} as const;
export type ToolKind = keyof typeof legacyPaths;
export function toolUrl(
  kind: ToolKind,
  context: Partial<Context>,
  original = false
) {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(context))
    if (value != null && value !== "") params.set(key, String(value));
  if (kind === "online") params.set("search", context.sku || "");
  if (kind === "products" && context.sku) params.set("openDetail", "1");
  return `${original ? `/listing-app/${legacyPaths[kind]}` : `/api/listing/workbench-beta/page/${kind}`}?${params}`;
}
