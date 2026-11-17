<script setup lang="ts">
import { businessNumber } from "../../utils/business-number.mjs";
import { computed } from "vue";
import { ElMessage } from "element-plus";
import { useClipboard } from "@/composables/useClipboard";
import type {
  Candidate,
  NegotiationPreparation,
  QuoteReference
} from "@/api/purchase-collaboration";
import { inquiryBrief } from "./inquiry-brief";
const props = defineProps<{
  product: Candidate;
  reference?: QuoteReference;
  preparation?: Partial<NegotiationPreparation>;
  loading?: boolean;
  error?: string;
  frozen?: boolean;
  started?: boolean;
  linksOnly?: boolean;
}>();
defineEmits<{ refresh: [] }>();
const { copy } = useClipboard();
const supplier = computed(() => props.reference?.supplier);
const links = computed(() => {
  const values = supplier.value?.links || [];
  if (!props.linksOnly) return values;
  const unique = new Map<string, string>();
  for (const link of values) {
    const url = new URL(link);
    const key =
      url.hostname === "detail.1688.com" &&
      /^\/offer\/\d+\.html$/.test(url.pathname)
        ? url.origin + url.pathname
        : link;
    if (!unique.has(key) || !url.search) unique.set(key, link);
  }
  return [...unique.values()];
});
const rows = computed(
  () =>
    supplier.value?.quotes.flatMap(q =>
      q.steps.length
        ? q.steps.map(s => ({ ...q, ...s }))
        : [{ ...q, moq: null, price: null, price_with_tax: null }]
    ) || []
);
const n = (v: number | null | undefined) =>
  v == null ? "待核" : businessNumber(v);
const host = (link: string) => new URL(link).hostname;
async function copyText(value: string, message: string) {
  if (window.isSecureContext && navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(value);
      ElMessage.success(message);
      return;
    } catch {
      /* LAN fallback below. */
    }
  }
  copy(value, message, "复制失败，请手动选中复制");
}
</script>
<template>
  <section
    class="supplier-quote-panel"
    :aria-label="`${product.sku}供方报价与联系入口`"
  >
    <div class="quote-heading">
      <strong>{{ linksOnly ? "采购链接" : "供应商报价与采购链接" }}</strong
      ><el-button
        class="studio-ghost"
        :loading="loading"
        @click="$emit('refresh')"
        >{{
          linksOnly ? "刷新链接" : frozen ? "查看当前档案" : "重新读取档案"
        }}</el-button
      >
    </div>
    <p v-if="!linksOnly" class="quote-basis">
      {{ frozen ? "本轮发起时保存的档案参照" : "当前同步档案参照" }} ·
      当前联系供方：{{ product.latest_supplier || "未提供" }}
    </p>
    <p v-if="!linksOnly" class="history-reference">
      最近成交
      <strong>{{ n(product.latest_price) }} {{ product.currency }}</strong> /
      采购单位 · {{ product.order_count }}单 · 选品窗口累计采购
      {{ n(product.quantity) }}采购单位
    </p>
    <p v-if="loading && !reference" class="quote-basis">正在读取供方档案…</p>
    <el-alert
      v-if="error || reference?.status === 'unavailable'"
      type="warning"
      :closable="false"
      title="供方档案暂未读取成功，保留已有参照；可重试或继续记录沟通。"
    />
    <template v-if="supplier">
      <div v-for="(link, index) in links" :key="link" class="quote-link-row">
        <el-button
          tag="a"
          :href="link"
          target="_blank"
          rel="noopener noreferrer"
          class="studio-primary"
          >打开采购链接{{
            links.length > 1 ? " " + (index + 1) : ""
          }}</el-button
        >
        <el-button
          class="studio-ghost"
          @click="copyText(link, '采购链接已复制')"
          >复制链接{{ links.length > 1 ? " " + (index + 1) : "" }}</el-button
        >
        <span class="quote-host">{{ host(link) }}</span>
      </div>
      <el-table
        v-if="!linksOnly"
        :data="rows"
        border
        class="studio-table quote-table"
        max-height="245"
      >
        <el-table-column label="适用数量" min-width="98"
          ><template #default="{ row }">{{
            row.moq > 0 ? "≥ " + n(row.moq) : "未明确"
          }}</template></el-table-column
        >
        <el-table-column label="档案单价 / 币种" min-width="145"
          ><template #default="{ row }"
            >{{ n(row.price) }} {{ row.currency || "币种待核" }}
            <div v-if="row.price_with_tax != null">
              含税价 {{ n(row.price_with_tax) }}
              {{ row.currency || "币种待核" }}
            </div>
            <div
              v-if="row.currency && row.currency !== product.currency"
              class="quote-warning"
            >
              与采购币种不同
            </div></template
          ></el-table-column
        >
        <el-table-column label="含税 / 税率" min-width="115"
          ><template #default="{ row }"
            >{{
              row.is_tax === 1 ? "含税" : row.is_tax === 0 ? "不含税" : "待核"
            }}
            · {{ n(row.tax_rate) }}%</template
          ></el-table-column
        >
      </el-table>
      <p v-if="!linksOnly" class="quote-basis">
        档案交期：{{
          supplier.delivery_days == null
            ? "未提供"
            : n(supplier.delivery_days) + "天（档案值，需询问确认）"
        }}<span v-if="supplier.remark"> · {{ supplier.remark }}</span>
      </p>
      <p v-if="!supplier.links.length" class="quote-basis">
        当前供方未维护商品采购链接，可复制SKU后自行联系。
      </p>
    </template>
    <p
      v-else-if="reference && reference.status !== 'unavailable'"
      class="quote-basis"
    >
      {{
        reference.status === "missing"
          ? "未匹配到产品档案"
          : "档案未维护当前供方的报价"
      }}；不以其他供方资料替代。
    </p>
    <p v-if="reference && !linksOnly" class="quote-basis">
      读取 {{ reference.captured_at }} · 产品档案更新
      {{
        reference.product_updated_at || "未提供"
      }}。档案更新时间不是报价有效期；档案价不是本轮新报价。
    </p>
    <el-collapse v-if="!linksOnly && reference?.other_suppliers?.length"
      ><el-collapse-item
        :title="`其他供方档案（${reference.other_suppliers.length}）`"
        ><p class="quote-basis">
          仅供核查，当前议价与新报价仍归属于上方联系供方。
        </p>
        <div
          v-for="s in reference.other_suppliers"
          :key="s.supplier_id || s.supplier_name"
          class="other-supplier"
        >
          {{ s.supplier_name }} · 编码 {{ s.supplier_id || "待核" }} ·
          {{ s.links.length }}个采购链接
          <div v-for="(q, qi) in s.quotes" :key="qi">
            {{ q.currency || "币种待核" }} ·
            {{
              q.is_tax === 1 ? "含税" : q.is_tax === 0 ? "不含税" : "税费待核"
            }}
            · 税率 {{ n(q.tax_rate) }}%
            <div v-for="(step, si) in q.steps" :key="si">
              {{
                step.moq != null && step.moq > 0
                  ? "数量≥" + n(step.moq)
                  : "起订量未明确"
              }}：档案单价 {{ n(step.price) }} {{ q.currency || "币种待核"
              }}<span v-if="step.price_with_tax != null">
                · 含税价 {{ n(step.price_with_tax) }}</span
              >
            </div>
          </div>
        </div></el-collapse-item
      ></el-collapse
    >
    <slot name="preparation" />
    <div v-if="!linksOnly" class="quote-actions">
      <el-button
        class="studio-ghost"
        @click="
          copyText(
            inquiryBrief(product, preparation),
            '询价资料已复制，可粘贴后核对并发给供应商'
          )
        "
        >复制询价资料</el-button
      ><span class="quote-basis">{{
        started
          ? "沟通后请保存本次进展；打开链接或复制不代表已联系供方。"
          : "打开链接或复制不代表已联系供方；开始沟通前请确认本人发起。"
      }}</span>
    </div>
  </section>
</template>
<style scoped>
.supplier-quote-panel {
  border-top: 1px solid var(--line-strong);
  padding: 14px 0;
  font-size: var(--text-reading);
  line-height: 1.6;
}
.quote-heading,
.quote-link-row,
.quote-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}
.quote-heading {
  justify-content: space-between;
}
.quote-heading .el-button,
.quote-link-row .el-button,
.quote-actions .el-button {
  margin: 0;
}
.quote-basis {
  color: var(--ink-muted);
  margin: 6px 0;
  font-size: var(--text-reading);
  overflow-wrap: anywhere;
}
.history-reference {
  margin: 8px 0;
}
.quote-link-row {
  margin: 8px 0;
}
.quote-host {
  color: var(--ink-muted);
  overflow-wrap: anywhere;
}
.quote-warning {
  color: var(--warning-ink);
}
.quote-actions {
  margin-top: 12px;
}
.quote-table {
  font-size: var(--text-reading);
}
.other-supplier {
  padding: 6px 0;
  border-bottom: 1px solid var(--line);
}
</style>
