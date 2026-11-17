<script setup lang="ts">
import { businessNumber } from "@/utils/business-number.mjs";
import { ref } from "vue";
import { ElMessage } from "element-plus";
import ProductIdentity from "./ProductIdentity.vue";
import PurchaseTrendPair from "./PurchaseTrendPair.vue";
import { evidenceProduct, type EvidenceProduct } from "./evidence-data";
import type { TrendGrain } from "./collaboration-trends";
import {
  negotiationProduct,
  type LinkedProduct
} from "@/api/purchase-negotiation";
const props = defineProps<{
  params: Record<string, string | number>;
  group: string;
}>();
type OpenOptions = { grain?: TrendGrain; frozen?: boolean; group?: string };
type ProductKey = { sku: string; currency: string } & Partial<EvidenceProduct>;
const drawer = ref(false),
  detailLoading = ref(false),
  detailError = ref("");
const selected = ref<EvidenceProduct>();
const associationOpen = ref(false);
const associations = ref<LinkedProduct["associations"]>();
const requested = ref<{ row: ProductKey; options: OpenOptions }>();
const grain = ref<TrendGrain>("order"),
  frozen = ref(false),
  cached = ref(false);
let detailId = 0;
const number = (value: number | null | undefined) =>
  value == null ? "—" : businessNumber(value);
function message(e: any) {
  return typeof e?.response?.data?.detail === "string"
    ? e.response.data.detail
    : "采购档案与异常依据读取失败，请稍后重试";
}
async function open(row: ProductKey, options: OpenOptions = {}) {
  if (!row.sku) {
    ElMessage.warning("该明细缺少SKU，请按采购单据核对");
    return;
  }
  const id = ++detailId;
  const sourceView =
    new URLSearchParams(location.hash.split("?")[1] || "").get("view") ||
    "advice";
  drawer.value = true;
  requested.value = { row, options };
  grain.value = options.grain || "order";
  frozen.value = !!options.frozen;
  cached.value = Array.isArray(row.batches);
  associations.value = undefined;
  associationOpen.value = false;
  detailError.value = "";
  const start = row.start || String(props.params.start || "");
  const end = row.end || String(props.params.end || "");
  selected.value = cached.value
    ? evidenceProduct(row as EvidenceProduct, start, end)
    : undefined;
  detailLoading.value = true;
  try {
    const data = await negotiationProduct({
      ...props.params,
      group: options.group || props.group,
      scope: "all",
      ...(start ? { start } : {}),
      ...(end ? { end } : {}),
      sku: row.sku,
      currency: row.currency
    });
    if (id !== detailId || !drawer.value) return;
    if (!selected.value) selected.value = evidenceProduct(data, start, end);
    associations.value = data.associations;
  } catch (e) {
    if (id === detailId && drawer.value) detailError.value = message(e);
  } finally {
    if (id === detailId) detailLoading.value = false;
  }
}
function close() {
  drawer.value = false;
  detailId++;
  detailLoading.value = false;
}
function safeLink(value: string) {
  try {
    const u = new URL(value);
    return u.protocol === "https:" && u.hostname === "ocn8fa9lymm6.feishu.cn"
      ? value
      : undefined;
  } catch {
    return undefined;
  }
}
function sourceStatus(value: string) {
  return (
    (
      {
        ready: "同步正常",
        stale: "数据已过期或最近同步失败",
        never: "尚未成功同步",
        unavailable: "暂不可用"
      } as Record<string, string>
    )[value] || "状态未知"
  );
}
defineExpose({ open });
</script>
<template>
  <el-drawer
    v-model="drawer"
    class="studio-drawer purchase-evidence-drawer"
    append-to-body
    destroy-on-close
    size="calc(100vw - 24px)"
    :title="(requested?.row.sku || '') + ' · 量价详情'"
    @close="close"
  >
    <div class="purchase-evidence-content">
      <template v-if="selected">
        <div class="evidence-identity">
          <ProductIdentity :product="selected" :compact="false" />
          <p class="evidence-summary">
            采购量 <strong>{{ number(selected.quantity) }}</strong> 采购单位 ·
            {{ selected.order_count }}单 · 金额 {{ number(selected.amount) }}
            {{ selected.currency }}
          </p>
        </div>
        <p v-if="frozen" class="hint">
          以下量价沿用本轮选品保存的依据；当前档案与异常可在底部展开核对。
        </p>
        <p v-for="warning in selected.warnings" :key="warning" class="warning">
          {{ warning }}
        </p>
        <PurchaseTrendPair
          :key="detailId"
          :product="selected"
          :default-grain="grain"
          :frozen="frozen"
          detailed
        />
      </template>
      <p v-else-if="detailLoading" class="hint" role="status">
        正在读取采购量价依据…
      </p>
      <el-alert
        v-if="detailError"
        type="error"
        :closable="false"
        :title="detailError"
      >
        {{
          selected
            ? "已保留打开时的量价依据；本次关联资料读取失败，不能判断是否有档案或异常。"
            : "本次读取失败，不能判断是否有采购记录。"
        }}
        <el-button
          class="studio-ghost negotiation-action"
          @click="requested && open(requested.row, requested.options)"
          >重新读取依据</el-button
        >
      </el-alert>
      <details
        v-if="selected"
        class="association-details"
        :open="associationOpen"
        @toggle="associationOpen = ($event.target as HTMLDetailsElement).open"
      >
        <summary>产品档案与异常参考（按需展开）</summary>
        <p v-if="detailLoading" class="hint" role="status">
          正在读取当前档案与异常…
        </p>
        <template v-if="associations">
          <h3>当前产品档案</h3>
          <p v-if="associations.product" class="hint">
            分类：{{ associations.product.category_name || "未填写" }} ·
            开发人：{{ associations.product.product_developer || "未填写" }} ·
            档案参考价：{{ number(associations.product.cg_price) }}
            {{ selected.currency }}（当前档案值，不等于历史成交价）
          </p>
          <p v-else class="hint">
            {{
              associations.product_status === "not_found"
                ? "未匹配到精确SKU档案"
                : "产品档案暂不可用"
            }}
          </p>
          <h3>按采购单号＋精确SKU关联的异常</h3>
          <p
            v-for="source in associations.sources"
            :key="source.source_id"
            class="hint"
          >
            {{ source.source_id === 1 ? "新品异常" : "亚马逊异常" }}：{{
              sourceStatus(source.status)
            }}
            · 最近成功 {{ source.synced_at || "无" }}
          </p>
          <p class="hint">
            以下为当前关联资料，不覆盖上方保存的量价。无异常记录不表示质量合格；缺PO为待核对，合并数量不分摊，不良数不跨来源相加。
          </p>
          <p v-if="!associations.exceptions.length" class="hint">
            已接入异常镜像内未找到该采购单＋精确SKU的关联记录；请同时核对上方来源同步状态。
          </p>
          <article
            v-for="row in associations.exceptions"
            :key="row.source_id + ':' + row.source_row"
            class="exception-row"
          >
            <div class="exception-heading">
              <strong>{{ row.purchase_order || "采购单号待核对" }}</strong
              ><span
                >{{ row.kind === "matched" ? "已关联" : "待核对" }} ·
                {{ row.source_id === 1 ? "新品异常" : "亚马逊异常" }} /
                {{ row.source_row }}</span
              >
            </div>
            <dl>
              <div>
                <dt>不良数</dt>
                <dd>
                  {{
                    row.quantity_scope === "merged"
                      ? "合并登记待拆分"
                      : row.quantity_status === "present"
                        ? number(row.bad_quantity)
                        : "未填或无效"
                  }}
                </dd>
              </div>
              <div>
                <dt>异常原文</dt>
                <dd>{{ row.detail || "未填写" }}</dd>
              </div>
              <div>
                <dt>处理结果</dt>
                <dd>{{ row.handling_result || "未填写" }}</dd>
              </div>
              <div>
                <dt>补货状态</dt>
                <dd>{{ row.replenishment || "未填写" }}</dd>
              </div>
            </dl>
            <a
              v-if="safeLink(row.source_url)"
              class="negotiation-record-link"
              :href="safeLink(row.source_url)"
              target="_blank"
              rel="noopener noreferrer"
              >查看原记录</a
            >
          </article>
        </template>
      </details>
    </div>
    <template #footer
      ><el-button class="studio-ghost negotiation-action" @click="close">{{
        frozen ? "关闭，返回议价跟进" : "关闭，返回原列表"
      }}</el-button></template
    >
  </el-drawer>
</template>
<style scoped>
.purchase-evidence-content {
  min-width: 0;
  max-width: 1600px;
  margin: 0 auto;
  font-size: var(--text-reading);
}
.evidence-identity {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}
.evidence-identity :deep(.purchase-product-identity) {
  flex: 1 1 420px;
  min-width: 0;
}
.evidence-summary {
  color: var(--ink-muted);
  margin: 0;
  font-variant-numeric: tabular-nums;
}
.evidence-summary strong {
  color: var(--ink-strong);
}
.hint {
  color: var(--ink-muted);
  line-height: 1.6;
  margin: 8px 0;
}
.warning {
  color: var(--warning-ink);
}
.association-details {
  margin-top: 20px;
  border-top: 1px solid var(--line-strong);
}
summary {
  padding: 14px 0;
  cursor: pointer;
  font-weight: 600;
  color: var(--ink-strong);
}
summary:focus-visible {
  outline: 2px solid var(--brand-600);
  outline-offset: 2px;
}
h3 {
  font-size: var(--text-md);
  margin: 16px 0 8px;
}
.exception-row {
  padding: 12px 0;
  border-bottom: 1px solid var(--line);
  overflow-wrap: anywhere;
}
.exception-heading {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.exception-heading span,
dt {
  color: var(--ink-muted);
}
dl {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}
dd {
  margin: 4px 0 0;
}
@media (max-width: 640px) {
  dl {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
<style>
.purchase-evidence-drawer .el-drawer__body {
  min-width: 0;
  overflow-x: hidden;
  overscroll-behavior: contain;
}
.purchase-evidence-drawer .el-drawer__footer {
  padding-right: 24px;
  padding-bottom: max(16px, env(safe-area-inset-bottom));
}
</style>
