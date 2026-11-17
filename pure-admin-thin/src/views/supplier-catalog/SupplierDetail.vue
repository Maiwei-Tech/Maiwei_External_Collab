<script setup lang="ts">
import { businessNumber } from "../../utils/business-number.mjs";
import { computed, ref, nextTick } from "vue";
import { catalogDetail, type CatalogDetail } from "@/api/supplier-catalog";
import SegmentedControl from "@/components/portal/SegmentedControl.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import ProductIdentity from "../purchase-negotiation/ProductIdentity.vue";
import { catalogRouteVisible } from "./catalog-state";
const props = defineProps<{ snapshot?: string }>();
const emit = defineEmits<{ network: [sku: string]; close: [] }>();
const opened = ref(false),
  loading = ref(false),
  error = ref("");
const identity = ref(""),
  view = ref("products"),
  keyword = ref("");
const data = ref<CatalogDetail>();
const appliedKeyword = ref("");
const evidenceRegion = ref<HTMLElement>();
let serial = 0;
const labels = {
  products: "供货商品",
  purchases: "采购单据",
  quotes: "档案报价",
  exceptions: "异常依据"
};
const tabs = computed(() =>
  Object.entries(labels).map(([value, label]) => ({
    value,
    label: `${label} ${data.value?.counts?.[value] ?? "—"}`
  }))
);
const rows = computed(
  () =>
    data.value?.[
      view.value as keyof Pick<
        CatalogDetail,
        "products" | "purchases" | "quotes" | "exceptions"
      >
    ] || []
);
const n = (v: number | null | undefined) =>
  v == null ? "—" : businessNumber(v);
async function load(page = 1) {
  const token = ++serial;
  const previous = data.value;
  loading.value = true;
  error.value = "";
  const searchKeyword =
    view.value === "products"
      ? page > 1
        ? appliedKeyword.value
        : keyword.value
      : "";
  try {
    const result = await catalogDetail(identity.value, page, {
      view: view.value,
      keyword: searchKeyword
    });
    if (token !== serial || !catalogRouteVisible(location.hash)) return;
    if (props.snapshot && result.metadata.generated_at !== props.snapshot) {
      error.value = "分类快照已更新，请刷新原列表后再查看；原筛选保留";
      return;
    }
    data.value = result;
    if (view.value === "products") appliedKeyword.value = searchKeyword;
    if (previous && (previous.page !== page || previous.view !== result.view)) {
      await nextTick();
      if (token === serial && opened.value)
        evidenceRegion.value?.scrollIntoView({ block: "start" });
    }
  } catch (e: any) {
    if (token === serial)
      error.value =
        typeof e?.response?.data?.detail === "string"
          ? e.response.data.detail
          : "供应商依据读取失败，请重试；原列表位置保留";
  } finally {
    if (token === serial) loading.value = false;
  }
}
function open(id: string) {
  identity.value = id;
  opened.value = true;
  data.value = undefined;
  view.value = "products";
  keyword.value = "";
  void load();
}
function close() {
  opened.value = false;
  serial++;
  loading.value = false;
  emit("close");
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
defineExpose({
  open,
  hide: () => {
    opened.value = false;
  },
  resume: () => {
    opened.value = true;
  }
});
</script>
<template>
  <el-drawer
    v-model="opened"
    class="studio-drawer catalog-detail"
    size="min(1200px,96vw)"
    title="供应商供货与分类依据"
    :before-close="
      done => {
        close();
        done();
      }
    "
  >
    <p v-if="loading && !data" role="status">
      正在读取供应商 {{ identity }} 的供货商品…
    </p>
    <el-alert
      v-if="error"
      :title="error"
      type="error"
      :closable="false"
      show-icon
    />
    <el-button v-if="error" class="studio-ghost" @click="load(data?.page || 1)"
      >重新读取</el-button
    >
    <template v-if="data">
      <div class="supplier-context">
        <strong>{{ data.profile.name }}</strong>
        <span>{{ data.profile.master?.supplier_code || data.profile.id }}</span>
        <StatusBadge
          :tone="data.profile.erp_state === '启用' ? 'success' : 'neutral'"
          >{{ data.profile.erp_state }}</StatusBadge
        >
        <StatusBadge tone="brand">{{
          data.profile.purchase_state
        }}</StatusBadge>
      </div>
      <p>
        {{ data.profile.main_category }} · {{ data.profile.activity }} ·
        {{ data.profile.ordered_count }} 单采购
      </p>
      <details class="context-details">
        <summary>主体资料、分类口径与管理提醒</summary>
        <p>
          置信度 {{ data.profile.confidence }}（分类证据，不是质量评级） ·
          主品类占关联SKU {{ n(data.profile.main_share * 100) }}%
        </p>
        <p>
          历史名称：{{ data.profile.aliases.join("、") || "未提供" }} · 仓库：{{
            data.profile.warehouses.join("、") || "无采购仓库"
          }}
        </p>
        <p>
          开发人：{{ data.profile.developers.join("、") || "未登记" }} ·
          地址：{{ data.profile.master?.address_full || "主档未提供" }}
        </p>
        <p>
          原等级 {{ data.profile.master?.level_text || "未提供" }} · 结算
          {{ data.profile.master?.settlement_method_text || "未提供" }} · 账期
          {{ data.profile.master?.period_config_text || "未提供" }}
        </p>
        <p v-for="flag in data.profile.flags" :key="flag">{{ flag }}</p>
        <p>
          分类快照
          {{
            data.metadata.generated_at
          }}；采购与报价独立记录，主档报价不等于当前成交承诺。
        </p>
      </details>
      <div class="detail-controls">
        <SegmentedControl
          v-model="view"
          :options="tabs"
          aria-label="供应商依据类型"
          @update:model-value="load()"
        />
        <div v-if="view === 'products'" class="product-search">
          <el-input
            v-model="keyword"
            clearable
            placeholder="在该供应商全部商品中查SKU或品名"
            aria-label="供应商供货商品搜索"
            @keyup.enter="load()"
          /><el-button class="studio-primary" :loading="loading" @click="load()"
            >查找商品</el-button
          >
        </div>
      </div>
      <div
        ref="evidenceRegion"
        v-loading="loading"
        class="evidence-region"
        :inert="loading || !!error"
      >
        <el-table
          :data="rows"
          class="studio-table"
          border
          :empty-text="
            loading
              ? '正在读取…'
              : view === 'products' && keyword
                ? '该供应商的商品关联未匹配关键词，可清空关键词重新查询'
                : '当前快照未记录此类依据；不代表从未发生业务，可在数据与更新中核对同步范围'
          "
        >
          <el-table-column label="商品 / SKU" min-width="265"
            ><template #default="{ row }"
              ><ProductIdentity
                :product="{
                  ...row,
                  product_name: row.product_name || row.name
                }"
              /><el-button
                class="studio-ghost relation-button"
                :disabled="!row.sku"
                @click="emit('network', row.sku)"
                >查看供货关系</el-button
              ></template
            ></el-table-column
          >
          <template v-if="view === 'products'">
            <el-table-column label="关系 / 品类" min-width="180"
              ><template #default="{ row }"
                ><StatusBadge
                  :tone="row.kind === '采购' ? 'brand' : 'neutral'"
                  >{{ row.kind }}</StatusBadge
                >
                <p>{{ row.category }}</p>
                <div class="muted">
                  原类目 {{ row.erp_category || "未提供" }}
                </div></template
              ></el-table-column
            >
            <el-table-column label="分类依据" min-width="290"
              ><template #default="{ row }"
                ><StatusBadge
                  :tone="row.confidence === '低' ? 'warning' : 'neutral'"
                  >{{ row.confidence }}置信度</StatusBadge
                >
                <p>{{ row.method }}：{{ row.evidence }}</p>
                <div v-if="row.candidates.length" class="muted">
                  其他候选 {{ row.candidates.join("、") }}
                </div>
                <div class="muted">
                  开发人 {{ row.developer || "未登记" }}
                </div></template
              ></el-table-column
            >
          </template>
          <template v-else-if="view === 'purchases'">
            <el-table-column label="采购单 / 状态" min-width="190"
              ><template #default="{ row }"
                ><strong>{{ row.order_sn }}</strong>
                <div>明细 {{ row.item_id }}</div>
                <StatusBadge tone="neutral">{{
                  row.status_text || "状态未提供"
                }}</StatusBadge>
                <div>{{ row.order_time || "尚未下单" }}</div></template
              ></el-table-column
            >
            <el-table-column
              label="数量 / 单价 / 金额"
              min-width="175"
              align="right"
              ><template #default="{ row }"
                ><strong>{{ n(row.quantity_real) }} 采购单位</strong>
                <div>单价 {{ n(row.price) }} {{ row.purchase_currency }}</div>
                <div>
                  金额 {{ n(row.amount) }} {{ row.purchase_currency }}
                </div></template
              ></el-table-column
            >
            <el-table-column label="当前入库 / 待到货" min-width="175"
              ><template #default="{ row }"
                ><div>入库 {{ n(row.quantity_entry) }}</div>
                <div>待到货 {{ n(row.quantity_receive) }}</div>
                <div class="muted">
                  退货 {{ n(row.quantity_return) }} · 换货
                  {{ n(row.quantity_exchange) }}
                </div>
                <div class="muted">
                  经办 {{ row.opt_realname || "未记录" }}
                </div></template
              ></el-table-column
            >
          </template>
          <template v-else-if="view === 'quotes'">
            <el-table-column
              label="档案报价 / 起量"
              min-width="175"
              align="right"
              ><template #default="{ row }"
                ><strong>{{ n(row.price) }} {{ row.currency }}</strong>
                <div>起量 ≥ {{ n(row.moq) }}</div></template
              ></el-table-column
            >
            <el-table-column label="税费 / 交期 / 更新时间" min-width="220"
              ><template #default="{ row }"
                ><div>
                  {{
                    row.is_tax === 1
                      ? "含税"
                      : row.is_tax === 0
                        ? "不含税"
                        : "含税未知"
                  }}
                  · 税率 {{ n(row.tax_rate) }}
                </div>
                <div>档案交期 {{ n(row.lead_days) }} 天</div>
                <div>{{ row.source_date || "档案未提供更新时间" }}</div>
                <span class="muted">档案报价，非实际采购价</span></template
              ></el-table-column
            >
          </template>
          <template v-else>
            <el-table-column label="单据 / 来源" min-width="190"
              ><template #default="{ row }"
                ><div>{{ row.purchase_order }}</div>
                <div>
                  {{ row.source_id === 1 ? "新品异常" : "亚马逊异常" }} / 原行
                  {{ row.source_row }}
                </div>
                <a
                  v-if="safeLink(row.source_url)"
                  class="record-link"
                  :href="safeLink(row.source_url)"
                  target="_blank"
                  rel="noopener noreferrer"
                  >查看原记录 ↗</a
                ></template
              ></el-table-column
            >
            <el-table-column label="原始情况 / 处理原文" min-width="340"
              ><template #default="{ row }"
                ><p>{{ row.detail || "未填异常说明" }}</p>
                <p>{{ row.handling_result || "未填处理说明" }}</p>
                <StatusBadge tone="warning">{{
                  row.quantity_scope === "merged"
                    ? "合并登记，不分摊"
                    : row.quantity_status === "present"
                      ? `原不良数 ${n(row.bad_quantity)}`
                      : "数量未填或无效"
                }}</StatusBadge></template
              ></el-table-column
            >
          </template>
        </el-table>
      </div>
      <div class="detail-pagination">
        <span>{{
          loading || error
            ? "正在核对条数"
            : `共 ${n(data.total)} 条${view === "products" ? "商品关系（采购与报价分别保留）" : ""}`
        }}</span
        ><el-pagination
          :current-page="data.page"
          :page-size="20"
          :total="data.total"
          :disabled="loading || !!error"
          :pager-count="5"
          layout="prev,pager,next"
          @current-change="p => load(p)"
        />
      </div>
    </template>
    <template #footer
      ><el-button class="studio-ghost" @click="close"
        >关闭，返回原位置</el-button
      ></template
    >
  </el-drawer>
</template>
<style scoped>
.supplier-context {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: center;
}
.supplier-context > strong {
  font-size: var(--text-lg);
  color: var(--ink-strong);
}
p {
  margin: 8px 0;
  line-height: 1.6;
}
.muted {
  color: var(--ink-muted);
}
.context-details {
  margin: 12px 0;
  padding: 10px 12px;
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
}
summary {
  cursor: pointer;
  color: var(--brand-600);
  min-height: 28px;
}
.product-search {
  display: flex;
  gap: 10px;
  margin: 12px 0;
}
.detail-controls {
  position: sticky;
  top: 0;
  z-index: 4;
  padding: 6px 0;
  background: var(--surface-panel);
}
.evidence-region {
  scroll-margin-top: 120px;
}
@media (max-width: 640px) {
  .evidence-region {
    scroll-margin-top: 180px;
  }
}
.detail-pagination {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  align-items: center;
  justify-content: space-between;
  padding: 16px 0 48px;
}
.relation-button {
  margin-top: 8px;
}
.record-link {
  display: inline-block;
  padding: 5px 10px;
  border: 1px solid var(--brand-600);
  border-radius: var(--radius-md);
  color: var(--brand-600);
}
:deep(.el-table) {
  font-size: var(--text-reading);
}
:deep(.portal-segmented) {
  flex-wrap: wrap;
  max-width: 100%;
}
</style>
