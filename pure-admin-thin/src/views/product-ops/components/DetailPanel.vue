<script setup lang="ts">
/**
 * 产品全量详情(只读)— 对齐 listing app products.html 的 renderDetail(products.html:2784-2957)。
 * 数据来自 GET /api/listing/product-detail(sources.mysql/feishu + 三类图片)。
 * 图片三类通道:公网/图床直链 → 直接 <img>;/api/listing/feishu-image 代理 → blob(带 token)。
 */
import { computed, ref, watch, onBeforeUnmount } from "vue";
import { localProductImage } from "@/utils/imageDisplay";
import {
  loadListingImageBlob,
  listingImageDownloadUrl,
  type ListingProductDetail
} from "@/api/listing";

const props = defineProps<{
  sku: string;
  detail: ListingProductDetail | null;
  loading?: boolean;
}>();

interface Cell {
  label: string;
  value: any;
  full?: boolean;
  textarea?: boolean;
  link?: boolean;
}

const mysql = computed<Record<string, any>>(
  () => props.detail?.sources?.mysql?.data || {}
);
const feishu = computed<Record<string, any>>(
  () => props.detail?.sources?.feishu?.data || {}
);
const parsedCopy = computed<Record<string, any> | null>(
  () => props.detail?.sources?.feishu?.parsedCopy || null
);
const mysqlFound = computed(() => !!props.detail?.sources?.mysql?.found);
const feishuFound = computed(() => !!props.detail?.sources?.feishu?.found);
const feishuConfigured = computed(
  () => props.detail?.sources?.feishu?.configured !== false
);
const hasStructuredCopy = computed(() => !!parsedCopy.value?.isStructured);

function isEmpty(v: any): boolean {
  return (
    v === null || v === undefined || (typeof v === "string" && v.trim() === "")
  );
}

function fmtDate(v?: string | number | null): string {
  if (isEmpty(v)) return "";
  const d =
    typeof v === "number"
      ? new Date(v < 1e12 ? v * 1000 : v)
      : new Date(String(v));
  if (Number.isNaN(d.getTime())) return String(v);
  const p = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}

// ── 图片(三类通道) ──
function needsAuth(url: string): boolean {
  return typeof url === "string" && url.startsWith("/api/listing/");
}
const imgSrc = ref<Record<string, string>>({});
function revokeImgs() {
  for (const u of Object.values(imgSrc.value)) {
    if (u.startsWith("blob:")) URL.revokeObjectURL(u);
  }
  imgSrc.value = {};
}
let imageGeneration = 0;
async function resolveImages(urls: string[]) {
  const generation = ++imageGeneration;
  revokeImgs();
  const next: Record<string, string> = {};
  for (const url of urls) {
    if (!url) continue;
    if (!needsAuth(url)) {
      next[url] = localProductImage(url);
      continue;
    }
    try {
      const blob = await loadListingImageBlob(url);
      if (generation !== imageGeneration) {
        Object.values(next).filter(u => u.startsWith("blob:")).forEach(u => URL.revokeObjectURL(u));
        return;
      }
      next[url] = URL.createObjectURL(blob);
    } catch {
      /* 单张失败不挡其它 */
    }
  }
  if (generation !== imageGeneration) {
    Object.values(next).filter(u => u.startsWith("blob:")).forEach(u => URL.revokeObjectURL(u));
    return;
  }
  imgSrc.value = next;
}

const productImages = computed<string[]>(() => {
  const fromDetail = props.detail?.productImages || [];
  if (fromDetail.length) return fromDetail.slice(0, 1);
  const u = mysql.value.imageUrl;
  return u ? [u] : [];
});
const artworkImages = computed<string[]>(() => {
  const set = new Set(productImages.value);
  return (props.detail?.artworkImages || []).filter(s => s && !set.has(s));
});
const keywordShots = computed<string[]>(
  () => feishu.value.keywordScreenshot || []
);
const keywordShots2 = computed<string[]>(
  () => feishu.value.keywordScreenshot2 || []
);

watch(
  () => props.detail,
  () => {
    resolveImages([
      ...productImages.value,
      ...artworkImages.value,
      ...keywordShots.value,
      ...keywordShots2.value
    ]);
  },
  { immediate: true }
);
onBeforeUnmount(() => { imageGeneration++; revokeImgs(); });

// 灯箱
const viewerOpen = ref(false);
const viewerUrls = ref<string[]>([]);
const viewerIndex = ref(0);
function openViewer(group: string[], url: string) {
  const list = group.map(u => imgSrc.value[u]).filter(Boolean);
  if (!list.length) return;
  viewerUrls.value = list;
  viewerIndex.value = Math.max(0, list.indexOf(imgSrc.value[url]));
  viewerOpen.value = true;
}
function downloadAll(urls: string[]) {
  for (const u of urls) window.open(listingImageDownloadUrl(u), "_blank");
}

// ── 字段分区 ──
const basicCells = computed<Cell[]>(() => {
  const m = mysql.value;
  const dim = m.dimensions || {};
  const dimStr =
    dim.lengthCm || dim.widthCm || dim.heightCm
      ? `${dim.lengthCm ?? "-"} × ${dim.widthCm ?? "-"} × ${dim.heightCm ?? "-"} cm`
      : "";
  return [
    { label: "SKU", value: m.sku || props.sku },
    { label: "SPU", value: m.spu },
    { label: "SKU识别码", value: m.skuIdentifier },
    {
      label: "品名",
      value: feishu.value.productName || m.productName,
      full: true
    },
    { label: "品牌", value: m.brandName },
    { label: "类别", value: m.categoryName },
    {
      label: "采购成本(CNY)",
      value: isEmpty(m.purchaseCost) ? "" : `¥${m.purchaseCost}`
    },
    { label: "状态", value: m.statusText },
    { label: "启用状态", value: m.openStatusText },
    { label: "开发人", value: m.developer },
    { label: "采购员", value: m.purchaser },
    { label: "交期(天)", value: m.purchaseDelivery },
    {
      label: "运输成本",
      value: isEmpty(m.transportCost) ? "" : `¥${m.transportCost}`
    },
    { label: "是否组合", value: m.isCombo ? "是" : "否" },
    { label: "尺寸", value: dimStr },
    { label: "毛重", value: dim.grossWeightG ? `${dim.grossWeightG} g` : "" },
    { label: "入库时间", value: fmtDate(m.createdAt) },
    { label: "更新时间", value: fmtDate(m.updatedAt) },
    { label: "采购备注", value: m.purchaseRemark, full: true, textarea: true }
  ];
});

const supplier = computed<Record<string, any>>(
  () => mysql.value.primarySupplier || {}
);
const supplierCells = computed<Cell[]>(() => {
  const s = supplier.value;
  const cur = s.currencyIcon || "";
  const cells: Cell[] = [
    { label: "供应商", value: s.supplierName },
    { label: "供应商编码", value: s.supplierCode },
    {
      label: "报价(含税)",
      value: isEmpty(s.priceWithTax) ? "" : `${cur}${s.priceWithTax}`
    },
    { label: "报价", value: isEmpty(s.price) ? "" : `${cur}${s.price}` },
    { label: "MOQ", value: s.moq },
    { label: "交期(天)", value: s.deliveryDays }
  ];
  (s.productUrls || []).forEach((u: string, i: number) =>
    cells.push({
      label: `供应商链接${i + 1}`,
      value: u,
      full: true,
      link: true
    })
  );
  return cells;
});

const copyStatusCells = computed<Cell[]>(() => {
  const f = feishu.value;
  return [
    { label: "文案状态", value: f.copyStatus },
    { label: "图片状态", value: f.imageStatus },
    { label: "上传店小秘", value: f.uploadStoreStatus },
    { label: "上传店铺", value: f.uploadShop },
    { label: "美工", value: f.designer },
    { label: "ASIN", value: f.asin },
    { label: "竞品分类", value: f.competitorCategory },
    { label: "公式标签", value: f.formula },
    { label: "图片上传时间", value: fmtDate(f.imageUploadedAt) }
  ];
});

const finalContentCells = computed<Cell[]>(() => {
  const f = feishu.value;
  return [
    { label: "最终标题", value: f.finalTitle, full: true },
    { label: "AI 辅助标题", value: f.aiTitle, full: true },
    { label: "最终五点", value: f.finalBullets, full: true, textarea: true },
    {
      label: "最终产品描述",
      value: f.finalDescription,
      full: true,
      textarea: true
    },
    {
      label: "最终搜索关键词",
      value: f.finalKeywords,
      full: true,
      textarea: true
    },
    { label: "Search Terms", value: f.searchTerms, full: true, textarea: true },
    { label: "搜索关键词", value: f.searchKeywords, full: true, textarea: true }
  ];
});

const competitorCells = computed<Cell[]>(() => {
  const f = feishu.value;
  const cells: Cell[] = [
    { label: "竞品标题", value: f.competitorTitle, full: true },
    {
      label: "竞品五点",
      value: f.competitorBullets,
      full: true,
      textarea: true
    },
    {
      label: "竞品产品描述",
      value: f.competitorDescription,
      full: true,
      textarea: true
    },
    f.amazonRef1
      ? { label: "竞品链接", value: f.amazonRef1, full: true, link: true }
      : { label: "竞品 ASIN", value: f.competitorAsin, full: true }
  ];
  if (!hasStructuredCopy.value) {
    cells.push({
      label: "谷歌生成文案",
      value: f.googleCopy,
      full: true,
      textarea: true
    });
    cells.push({
      label: "文案 (修正安全版)",
      value: f.safeCopy,
      full: true,
      textarea: true
    });
  }
  return cells;
});

const referenceCells = computed<Cell[]>(() => {
  const f = feishu.value;
  const rows: Cell[] = [];
  const push = (label: string, value: any, link = true) => {
    if (!isEmpty(value)) rows.push({ label, value, full: true, link });
  };
  push("采购链接", f.purchaseUrl);
  push("供应商链接 1", f.supplierUrl1);
  push("Amazon 参考 1", f.amazonRef1);
  push("Amazon 参考 2", f.amazonRef2);
  push("Amazon 参考 3", f.amazonRef3);
  if (!isEmpty(f.purchaseRemark))
    rows.push({
      label: "采购备注",
      value: f.purchaseRemark,
      full: true,
      textarea: true
    });
  if (!isEmpty(f.purchaseNotes))
    rows.push({
      label: "采购注意事项",
      value: f.purchaseNotes,
      full: true,
      textarea: true
    });
  return rows;
});

// 结构化文案(parsedCopy.isStructured):P1 通用键值展示,保证数据可见
const parsedCopyCells = computed<Cell[]>(() => {
  const pc = parsedCopy.value;
  if (!pc || !pc.isStructured) return [];
  const out: Cell[] = [];
  for (const [k, v] of Object.entries(pc)) {
    if (k === "isStructured" || isEmpty(v as any)) continue;
    const val = typeof v === "object" ? JSON.stringify(v) : v;
    out.push({
      label: k,
      value: val,
      full: true,
      textarea: typeof val === "string" && val.length > 40
    });
  }
  return out;
});

const dv = (v: any) => (isEmpty(v) ? "—" : v);
</script>

<template>
  <div v-loading="loading" class="detail-panel">
    <div v-if="!detail" class="detail-empty">
      <span class="empty-mark" aria-hidden="true" />
      <strong>选择一个 SKU 查看详情</strong>
    </div>
    <template v-else>
      <div class="src-tags">
        <span class="status-chip" :data-tone="mysqlFound ? 'success' : 'muted'"
          >MySQL {{ mysqlFound ? "✓" : "✗" }}</span
        >
        <span v-if="!feishuConfigured" class="status-chip" data-tone="muted"
          >文案库未配置</span
        >
        <span
          v-else
          class="status-chip"
          :data-tone="feishuFound ? 'success' : 'muted'"
          >文案库 {{ feishuFound ? "✓" : "✗" }}</span
        >
      </div>

      <!-- 商品主图 -->
      <section class="dsec">
        <div class="dsec-head"><h4>商品主图</h4></div>
        <div v-if="productImages.length" class="img-strip">
          <button
            v-for="u in productImages"
            :key="u"
            class="img-thumb"
            type="button"
            :disabled="!imgSrc[u]"
            @click="openViewer(productImages, u)"
          >
            <img v-if="imgSrc[u]" :src="imgSrc[u]" />
            <span v-else class="img-ph">加载中</span>
          </button>
        </div>
        <p v-else class="dsec-empty">暂无商品主图</p>
      </section>

      <!-- 美工作图 -->
      <section class="dsec">
        <div class="dsec-head">
          <h4>美工作图</h4>
          <button
            v-if="artworkImages.length"
            class="mini-btn"
            type="button"
            @click="downloadAll(artworkImages)"
          >
            下载全部
          </button>
        </div>
        <div v-if="artworkImages.length" class="img-strip">
          <button
            v-for="u in artworkImages"
            :key="u"
            class="img-thumb"
            type="button"
            :disabled="!imgSrc[u]"
            @click="openViewer(artworkImages, u)"
          >
            <img v-if="imgSrc[u]" :src="imgSrc[u]" />
            <span v-else class="img-ph">加载中</span>
          </button>
        </div>
        <p v-else class="dsec-empty">暂无美工作图</p>
      </section>

      <!-- 基本信息 -->
      <section class="dsec">
        <h4>基本信息 (MySQL)</h4>
        <div class="detail-grid">
          <div
            v-for="c in basicCells"
            :key="c.label"
            class="cell"
            :class="{ full: c.full }"
          >
            <span class="c-label">{{ c.label }}</span>
            <span class="c-val" :class="{ textarea: c.textarea }">{{
              dv(c.value)
            }}</span>
          </div>
        </div>
      </section>

      <!-- 主供应商 -->
      <section v-if="mysql.primarySupplier" class="dsec">
        <h4>主供应商 (MySQL)</h4>
        <div class="detail-grid">
          <div
            v-for="c in supplierCells"
            :key="c.label"
            class="cell"
            :class="{ full: c.full }"
          >
            <span class="c-label">{{ c.label }}</span>
            <a
              v-if="c.link && !isEmpty(c.value)"
              class="c-val link"
              :href="c.value"
              target="_blank"
              rel="noopener"
              >{{ c.value }}</a
            >
            <span v-else class="c-val">{{ dv(c.value) }}</span>
          </div>
        </div>
      </section>

      <!-- 结构化文案 -->
      <section
        v-if="feishuFound && hasStructuredCopy && parsedCopyCells.length"
        class="dsec"
      >
        <h4>Listing 文案(已拆解)</h4>
        <div class="detail-grid">
          <div v-for="c in parsedCopyCells" :key="c.label" class="cell full">
            <span class="c-label">{{ c.label }}</span>
            <span class="c-val" :class="{ textarea: c.textarea }">{{
              dv(c.value)
            }}</span>
          </div>
        </div>
      </section>

      <template v-if="feishuConfigured && feishuFound">
        <!-- 文案与状态 -->
        <section class="dsec">
          <h4>文案库 - 文案与状态</h4>
          <div class="detail-grid">
            <div v-for="c in copyStatusCells" :key="c.label" class="cell">
              <span class="c-label">{{ c.label }}</span>
              <span class="c-val">{{ dv(c.value) }}</span>
            </div>
          </div>
        </section>

        <!-- 最终内容(未拆解时) -->
        <section v-if="!hasStructuredCopy" class="dsec">
          <h4>文案库 - 最终 Listing 内容</h4>
          <div class="detail-grid">
            <div
              v-for="c in finalContentCells"
              :key="c.label"
              class="cell full"
            >
              <span class="c-label">{{ c.label }}</span>
              <span class="c-val" :class="{ textarea: c.textarea }">{{
                dv(c.value)
              }}</span>
            </div>
          </div>
        </section>

        <!-- 竞品参考 -->
        <section class="dsec">
          <h4>文案库 - 竞品参考</h4>
          <div class="detail-grid">
            <div v-for="c in competitorCells" :key="c.label" class="cell full">
              <span class="c-label">{{ c.label }}</span>
              <a
                v-if="c.link && !isEmpty(c.value)"
                class="c-val link"
                :href="c.value"
                target="_blank"
                rel="noopener"
                >{{ c.value }}</a
              >
              <span v-else class="c-val" :class="{ textarea: c.textarea }">{{
                dv(c.value)
              }}</span>
            </div>
          </div>
        </section>

        <!-- 参考链接与采购备注 -->
        <section v-if="referenceCells.length" class="dsec">
          <h4>参考链接与采购备注</h4>
          <div class="detail-grid">
            <div v-for="c in referenceCells" :key="c.label" class="cell full">
              <span class="c-label">{{ c.label }}</span>
              <a
                v-if="c.link && !isEmpty(c.value)"
                class="c-val link"
                :href="c.value"
                target="_blank"
                rel="noopener"
                >{{ c.value }}</a
              >
              <span v-else class="c-val" :class="{ textarea: c.textarea }">{{
                dv(c.value)
              }}</span>
            </div>
          </div>
        </section>

        <!-- 关键词截图 -->
        <section
          v-if="keywordShots.length || keywordShots2.length"
          class="dsec"
        >
          <h4>文案库 - 关键词截图</h4>
          <div v-if="keywordShots.length" class="img-strip">
            <button
              v-for="u in keywordShots"
              :key="u"
              class="img-thumb"
              type="button"
              :disabled="!imgSrc[u]"
              @click="openViewer(keywordShots, u)"
            >
              <img v-if="imgSrc[u]" :src="imgSrc[u]" />
              <span v-else class="img-ph">加载中</span>
            </button>
          </div>
          <p v-if="feishu.keywordSimilarity" class="kw-sim">
            相似度: {{ feishu.keywordSimilarity }}
          </p>
          <div v-if="keywordShots2.length" class="img-strip">
            <button
              v-for="u in keywordShots2"
              :key="u"
              class="img-thumb"
              type="button"
              :disabled="!imgSrc[u]"
              @click="openViewer(keywordShots2, u)"
            >
              <img v-if="imgSrc[u]" :src="imgSrc[u]" />
              <span v-else class="img-ph">加载中</span>
            </button>
          </div>
          <p v-if="feishu.keywordSimilarity2" class="kw-sim">
            相似度2: {{ feishu.keywordSimilarity2 }}
          </p>
        </section>
      </template>
      <section v-else-if="feishuConfigured && !feishuFound" class="dsec">
        <h4>文案库数据</h4>
        <p class="dsec-empty">文案库中未找到该 SKU 的记录</p>
      </section>
    </template>

    <el-image-viewer
      v-if="viewerOpen"
      :url-list="viewerUrls"
      :initial-index="viewerIndex"
      teleported
      hide-on-click-modal
      @close="viewerOpen = false"
    />
  </div>
</template>

<style scoped lang="scss">
.detail-panel {
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-height: 0;
}

.detail-empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 8px;
  padding: 48px 24px;
  color: var(--ink-muted);

  strong {
    color: var(--ink-body);
    font-size: 15px;
    font-weight: 600;
  }
}
.empty-mark {
  display: grid;
  place-items: center;
  width: 40px;
  height: 40px;
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
  background: var(--surface-sunken);
  &::after {
    content: "";
    width: 8px;
    height: 8px;
    border-radius: 50%;
    background: var(--ink-ghost);
  }
}

.src-tags {
  display: flex;
  gap: 8px;
}
.status-chip {
  display: inline-flex;
  align-items: center;
  min-height: 22px;
  padding: 2px 8px;
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
  color: var(--ink-muted);
  background: var(--surface-panel);
  font-size: 13px;

  &[data-tone="success"] {
    color: var(--success);
    border-color: color-mix(in srgb, var(--success) 36%, var(--line));
    background: color-mix(in srgb, var(--success) 7%, transparent);
  }
}

.dsec {
  border: 1px solid var(--line);
  border-radius: var(--radius-lg);
  background: var(--surface-panel);
  padding: 12px 14px;

  h4 {
    margin: 0 0 10px;
    color: var(--ink-strong);
    font-size: 14.5px;
    font-weight: 650;
  }
}
.dsec-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 10px;
  h4 {
    margin: 0;
  }
}
.dsec-empty {
  margin: 0;
  padding: 10px 0;
  color: var(--ink-faint);
  font-size: 13.5px;
}
.mini-btn {
  padding: 3px 10px;
  border: 1px solid color-mix(in srgb, var(--brand-600) 32%, var(--line));
  border-radius: var(--radius-md);
  background: color-mix(in srgb, var(--brand-600) 6%, transparent);
  color: var(--brand-600);
  font-size: 13px;
  cursor: pointer;
  &:hover {
    background: color-mix(in srgb, var(--brand-600) 12%, transparent);
  }
}

.detail-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px 16px;
}
.cell {
  display: grid;
  gap: 2px;
  min-width: 0;
  &.full {
    grid-column: 1 / -1;
  }
}
.c-label {
  color: var(--ink-muted);
  font-size: 12.5px;
}
.c-val {
  color: var(--ink-strong);
  font-size: 14px;
  word-break: break-word;
  &.textarea {
    white-space: pre-wrap;
    line-height: 1.5;
  }
  &.link {
    color: var(--brand-600);
    text-decoration: none;
    &:hover {
      text-decoration: underline;
    }
  }
}

.img-strip {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
}
.img-thumb {
  width: 96px;
  height: 96px;
  padding: 0;
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
  overflow: hidden;
  background: var(--surface-base);
  cursor: zoom-in;
  display: grid;
  place-items: center;

  img {
    width: 100%;
    height: 100%;
    object-fit: cover;
  }
  .img-ph {
    color: var(--ink-faint);
    font-size: 12px;
  }
  &:disabled {
    cursor: default;
  }
}
.kw-sim {
  margin: 6px 0 0;
  color: var(--ink-muted);
  font-size: 12.5px;
}
</style>
