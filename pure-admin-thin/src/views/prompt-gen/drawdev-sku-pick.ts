/**
 * 套图直出 · 领星 SKU 预填的纯逻辑。
 *
 * 从 DrawDevTab.vue 里抽出来单独测(同 drawdev-job-state.ts 的做法)——
 * 「覆盖主图但保留参考图」「空采购资料不渲染」这类语义靠在 SFC 里读字符串是守不住的。
 *
 * ★ 只用 `import type`:本文件要能被 `node --test` 直接跑,
 *   值导入会让 Node 真的去解析 `@/` 别名然后炸掉。
 */
import type { LingxingSkuInput } from "@/api/prompt-gen";

export interface ComposerImage {
  base64: string;
  filename: string;
  preview: string;
  size: number;
  hint?: string;
}

/**
 * 一条采购资料 —— 纯展示,供人点开找素材;不进任何出图请求体。
 *
 * `sku` 为空 = 资料属于被查的 SKU 自己;非空 = 来自该组合子件。
 * 组合品常常父件没资料、每个子件各有一套(颜色/规格不同),所以是列表不是单值 ——
 * 只显示第一条会让美工以为这个组合只有一个颜色。
 */
export interface PurchaseItem {
  sku: string;
  option: string;
  url: string;
}

/** 渲染用的行:`showUrl=false` 表示这条的链接与上面某条重复,界面上不再铺一遍。 */
export interface PurchaseRow extends PurchaseItem {
  showUrl: boolean;
}

export interface PickedSku {
  sku: string;
  productName: string;
  /** 已选 chip 上的缩略图(data: URI);领星无主图时为空 */
  picUrl: string;
}

export interface SkuPickResult {
  images: ComposerImage[];
  productName: string;
  purchases: PurchaseItem[];
  picked: PickedSku;
}

export function hasPurchaseInfo(items: PurchaseItem[]): boolean {
  return (items || []).some(item => item.option.trim() || item.url.trim());
}

/** 同一条 1688 链接常被组合的多个子件共用 —— 只在第一次出现时显示。 */
export function buildPurchaseRows(items: PurchaseItem[]): PurchaseRow[] {
  const seen = new Set<string>();
  return (items || []).map(item => {
    const url = (item.url || "").trim();
    const showUrl = !!url && !seen.has(url);
    if (url) seen.add(url);
    return { ...item, showUrl };
  });
}

export function base64Size(base64: string): number {
  const normalized = (base64 || "").replace(/\s/g, "");
  const padding = normalized.endsWith("==")
    ? 2
    : normalized.endsWith("=")
      ? 1
      : 0;
  return Math.max(0, Math.floor((normalized.length * 3) / 4) - padding);
}

/** 链接只显示域名 + 截断的尾段 —— 全 URL 会撑破右侧表单栏。 */
export function purchaseUrlLabel(url: string): string {
  const raw = (url || "").trim();
  if (!raw) return "";
  try {
    const parsed = new URL(raw);
    const tail = `${parsed.pathname}${parsed.search}`;
    return `${parsed.host}${tail.length > 24 ? `${tail.slice(0, 24)}…` : tail}`;
  } catch {
    return raw.length > 48 ? `${raw.slice(0, 48)}…` : raw;
  }
}

/**
 * 把一次 SKU 选中结果套用到 composer 上。
 *
 * - 主图与产品名称**覆盖**(选 SKU 是很明确的意图)
 * - `images[1..]`(用户自己加的参考图)原样保留
 * - 领星没有主图时**一张图都不动**,只填品名与采购资料
 */
export function applySkuInput(
  input: LingxingSkuInput,
  currentImages: ComposerImage[]
): SkuPickResult {
  const main = input.mainImage;
  const preview = main ? `data:${main.contentType};base64,${main.base64}` : "";
  const images = main
    ? [
        {
          base64: main.base64,
          filename: main.filename,
          preview,
          size: base64Size(main.base64)
        },
        ...currentImages.slice(1)
      ]
    : currentImages;

  return {
    images,
    productName: input.productName || input.sku,
    purchases: input.purchases || [],
    picked: {
      sku: input.sku,
      productName: input.productName,
      picUrl: preview
    }
  };
}

/** composer 的图片上限(1 主图 + 5 参考),与 UploadCard 的 max-files 一致。 */
export const MAX_COMPOSER_IMAGES = 6;

export interface AddReferenceResult {
  images: ComposerImage[];
  added: boolean;
  /** 加不进去的原因:位置满了 / 这张已经在里面了 */
  reason?: "full" | "duplicate";
  /** 原来一张图都没有 —— 这张会落在 slot 0,也就是**主图**而不是参考图 */
  becamePrimary: boolean;
}

/**
 * 把一张质检图追加为参考图。
 *
 * 满 6 张时**原样返回**,不挤掉已有的图 —— 用户自己传的图比质检图金贵。
 * 同名(同 file_id)不重复加。
 */
export function addReferenceImage(
  images: ComposerImage[],
  image: ComposerImage,
  maxFiles: number = MAX_COMPOSER_IMAGES
): AddReferenceResult {
  const current = images || [];
  if (current.some(i => i.filename === image.filename)) {
    return {
      images: current,
      added: false,
      reason: "duplicate",
      becamePrimary: false
    };
  }
  if (current.length >= maxFiles) {
    return {
      images: current,
      added: false,
      reason: "full",
      becamePrimary: false
    };
  }
  return {
    images: [...current, image],
    added: true,
    becamePrimary: current.length === 0
  };
}
