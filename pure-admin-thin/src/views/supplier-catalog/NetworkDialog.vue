<script setup lang="ts">
import {
  businessNumber,
  businessNumberCell
} from "../../utils/business-number.mjs";
import { computed, ref } from "vue";
import { productNetwork, type ProductNetwork } from "@/api/supplier-catalog";
import SegmentedControl from "@/components/portal/SegmentedControl.vue";
import ProductIdentity from "../purchase-negotiation/ProductIdentity.vue";
import { useWindowSize } from "@vueuse/core";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import { catalogTime, catalogRouteVisible } from "./catalog-state";
const props = defineProps<{ snapshot?: string }>();
const emit = defineEmits<{ supplier: [id: string]; close: [] }>();
const opened = ref(false),
  lookupSku = ref(""),
  currency = ref(""),
  networkView = ref("suppliers");
const networks = ref<ProductNetwork[]>([]),
  networkLoading = ref(false),
  networkError = ref("");
const current = computed(
  () =>
    networks.value.find(n => n.currency === currency.value) || networks.value[0]
);
let lookup = 0;
const { width } = useWindowSize();
const compact = computed(() => width.value < 768);
const views = [
  { label: "供货关系", value: "suppliers" },
  { label: "采购依据", value: "trades" },
  { label: "档案报价", value: "quotes" },
  { label: "价差依据", value: "comparisons" },
  { label: "异常依据", value: "exceptions" }
];
const number = (v: number | null | undefined) =>
  v == null ? "—" : businessNumber(v);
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
function supplier(id: string) {
  return current.value?.nodes.find(n => n.id === id)?.name || id;
}
async function inspect(sku = lookupSku.value, curr = "") {
  if (!sku.trim()) return;
  const token = ++lookup;
  networkLoading.value = true;
  networkError.value = "";
  networks.value = [];
  lookupSku.value = sku;
  try {
    const data = await productNetwork(sku.trim(), curr);
    if (token !== lookup || !catalogRouteVisible(location.hash)) return;
    if (props.snapshot && data.metadata.generated_at !== props.snapshot) {
      networkError.value = "分类快照已更新，请刷新原列表后再查看；原筛选保留";
      return;
    }
    networks.value = data.networks;
    currency.value = curr || data.networks[0]?.currency || "";
    networkView.value = "suppliers";
  } catch (e: any) {
    if (token === lookup)
      networkError.value =
        typeof e?.response?.data?.detail === "string"
          ? e.response.data.detail
          : "供应关系读取失败，请重试；原列表和筛选保留";
  } finally {
    if (token === lookup) networkLoading.value = false;
  }
}
function open(sku = "", curr = "") {
  opened.value = true;
  networks.value = [];
  networkError.value = "";
  lookupSku.value = sku;
  if (sku) void inspect(sku, curr);
}
function close() {
  opened.value = false;
  lookup++;
  networkLoading.value = false;
  emit("close");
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
  <el-dialog
    v-model="opened"
    class="studio-dialog catalog-network"
    title="商品供货关系与依据"
    width="min(1260px,96vw)"
    :before-close="
      done => {
        close();
        done();
      }
    "
  >
    <div class="network-toolbar">
      <el-input
        v-model="lookupSku"
        placeholder="输入精确SKU（保留大小写与前导零）"
        class="lookup"
        @keyup.enter="inspect()"
      /><el-button
        class="studio-primary"
        :loading="networkLoading"
        @click="inspect()"
        >检索产品供应关系</el-button
      ><el-select
        v-if="networks.length > 1"
        v-model="currency"
        aria-label="供应关系币种"
        class="category"
        ><el-option
          v-for="n in networks"
          :key="n.currency"
          :label="n.currency"
          :value="n.currency"
      /></el-select>
    </div>
    <el-alert
      v-if="networkError"
      :title="networkError"
      type="error"
      :closable="false"
      show-icon
    /><el-button v-if="networkError" class="studio-ghost" @click="inspect()"
      >重新读取</el-button
    >
    <p v-if="networkLoading" role="status">
      正在读取该SKU的供应商、采购与报价依据…
    </p>
    <p v-else-if="!current && !networkError" class="hint">
      输入精确采购SKU，查看同一商品的采购供方、档案报价及关联依据。保留大小写和前导零。
    </p>
    <template v-if="current">
      <ProductIdentity :product="current" />
      <p class="facts">
        {{ current.currency }} · 近期采购主档{{
          current.recent_sources
        }}个，历史{{ current.history_sources }}个
      </p>
      <details>
        <summary>比较口径与注意事项</summary>
        <p class="hint">
          参照选择：{{
            current.anchor_basis
          }}。所有候选仍需核对主体独立性、规格、采购单位、报价有效期、供货能力及准入；档案更新不代表报价仍有效。
        </p>
        <p class="hint">快照 {{ catalogTime(props.snapshot) }}</p>
      </details>
      <router-link
        class="catalog-record-link"
        :to="{
          path: '/purchase-negotiation/index',
          query: { view: 'all', keyword: current.sku }
        }"
        target="_blank"
        rel="noopener noreferrer"
        >在采购议价查此SKU ↗</router-link
      >
      <SegmentedControl
        v-model="networkView"
        :options="views"
        aria-label="产品供应关系依据"
      />
      <div v-loading="networkLoading" :inert="networkLoading || !!networkError">
        <div
          v-if="networkView === 'suppliers' && compact"
          class="network-supplier-cards"
        >
          <article v-for="node in current.nodes" :key="node.id">
            <el-button
              class="studio-ghost"
              @click="emit('supplier', node.id)"
              >{{ node.name }}</el-button
            ><StatusBadge
              :tone="node.erp_state === '启用' ? 'success' : 'neutral'"
              >{{ node.erp_state }}</StatusBadge
            >
            <p>{{ node.roles.join("、") }}</p>
            <p>
              本SKU历史 {{ node.historical_orders }} 单 · 档案报价
              {{ node.quote_count }} 条
            </p>
            <details>
              <summary>查看主体与历史经办依据</summary>
              <p>{{ node.independence }}</p>
              <p>
                最近采购 {{ catalogTime(node.last_order) }} ·
                历史经办（全SKU）{{ node.operators.join("、") || "未记录" }}
              </p>
            </details>
          </article>
        </div>
        <el-table
          v-if="networkView === 'suppliers' && !compact"
          :data="current.nodes"
          class="studio-table"
          max-height="420"
          stripe
        >
          <el-table-column label="供应商" min-width="235"
            ><template #default="{ row }"
              ><el-button
                class="studio-ghost"
                @click="emit('supplier', row.id)"
                >{{ row.name }}</el-button
              >
              <div class="hint">
                {{ row.id }} · {{ row.erp_state }}
              </div></template
            ></el-table-column
          >
          <el-table-column label="关联角色" min-width="170"
            ><template #default="{ row }">{{
              row.roles.join("、")
            }}</template></el-table-column
          ><el-table-column
            prop="independence"
            label="主体独立性线索"
            min-width="240"
          /><el-table-column
            prop="historical_orders"
            label="本SKU历史采购单数"
            width="175"
          /><el-table-column
            prop="last_order"
            label="本SKU最近采购"
            min-width="180"
          /><el-table-column
            prop="quote_count"
            label="档案阶梯报价数"
            width="150"
          />
          <el-table-column label="供应商历史经办（全SKU）" min-width="210"
            ><template #default="{ row }">{{
              row.operators.join("、") || "未记录"
            }}</template></el-table-column
          >
        </el-table>
        <el-table
          v-else-if="networkView === 'trades'"
          :data="current.trades"
          class="studio-table"
          max-height="420"
          stripe
          ><el-table-column
            prop="order_sn"
            label="采购单"
            min-width="160" /><el-table-column
            prop="item_id"
            label="明细ID"
            width="110" /><el-table-column
            prop="order_time"
            label="下单时间"
            min-width="180" /><el-table-column
            :formatter="businessNumberCell"
            prop="quantity_real"
            label="采购量"
            width="100" /><el-table-column
            :formatter="businessNumberCell"
            prop="price"
            label="含税单价"
            width="110" /><el-table-column
            :formatter="businessNumberCell"
            prop="amount"
            label="价税合计"
            width="120" /><el-table-column
            :formatter="businessNumberCell"
            prop="quantity_entry"
            label="到货入库量"
            width="120" /><el-table-column
            :formatter="businessNumberCell"
            prop="quantity_receive"
            label="待到货量"
            width="110" /><el-table-column
            prop="opt_realname"
            label="历史采购经办"
            min-width="140"
        /></el-table>
        <el-table
          v-else-if="networkView === 'quotes'"
          :data="current.quotes"
          class="studio-table"
          max-height="420"
          stripe
          ><el-table-column label="报价供应商" min-width="230"
            ><template #default="{ row }">{{
              supplier(row.supplier_id)
            }}</template></el-table-column
          ><el-table-column
            prop="currency"
            label="币种"
            width="90" /><el-table-column
            :formatter="businessNumberCell"
            prop="price"
            label="档案报价"
            width="120" /><el-table-column
            :formatter="businessNumberCell"
            prop="moq"
            label="阶梯MOQ"
            width="120" /><el-table-column
            prop="is_tax"
            label="含税标识"
            width="110" /><el-table-column
            :formatter="businessNumberCell"
            prop="tax_rate"
            label="税率"
            width="110" /><el-table-column
            prop="source_date"
            label="产品档案更新时间"
            min-width="190"
        /></el-table>
        <template v-else-if="networkView === 'exceptions'">
          <p class="facts">
            现场质检 / 异常系统原始记录：状态按原文展示，质检完成不等于合格。
          </p>
          <el-table
            :data="current.warehouse_quality"
            class="studio-table"
            max-height="360"
            stripe
          >
            <el-table-column prop="kind" label="来源类型" width="115" />
            <el-table-column prop="id" label="源记录ID" width="110" />
            <el-table-column prop="order_sn" label="采购单" min-width="160" />
            <el-table-column prop="item_id" label="采购行ID" width="115" />
            <el-table-column prop="status" label="源状态" width="120" />
            <el-table-column
              :formatter="businessNumberCell"
              prop="quantity_actual"
              label="实点数量"
              width="110"
            />
            <el-table-column label="原异常数量" width="125"
              ><template #default="{ row }">{{
                number(row.exception_quantity ?? row.quantity_exception)
              }}</template></el-table-column
            >
            <el-table-column label="质检 / 上报时间" min-width="190"
              ><template #default="{ row }">{{
                row.qc_at || row.reported_at || "尚未记录"
              }}</template></el-table-column
            >
            <el-table-column
              prop="link_method"
              label="关联依据"
              min-width="200"
            />
          </el-table>
          <p class="facts">飞书异常镜像：</p>
          <p class="hint">
            按该SKU、采购单和供应商精确归属。处理结果保留原文，不自动认定未关闭、已整改或质量合格；合并数量不分摊。
          </p>
          <el-table
            :data="current.exceptions"
            class="studio-table"
            max-height="420"
            stripe
          >
            <el-table-column label="供应商" min-width="220"
              ><template #default="{ row }">{{
                supplier(row.supplier_id)
              }}</template></el-table-column
            >
            <el-table-column
              prop="purchase_order"
              label="采购单"
              min-width="160"
            />
            <el-table-column label="来源 / 原行" width="150"
              ><template #default="{ row }"
                >{{ row.source_id === 1 ? "新品异常" : "亚马逊异常" }} /
                {{ row.source_row }}</template
              ></el-table-column
            >
            <el-table-column label="不良数" width="145"
              ><template #default="{ row }">{{
                row.quantity_scope === "merged"
                  ? "合并登记待核"
                  : row.quantity_status === "present"
                    ? number(row.bad_quantity)
                    : "未填或无效"
              }}</template></el-table-column
            >
            <el-table-column prop="detail" label="异常原文" min-width="230" />
            <el-table-column
              prop="handling_result"
              label="处理结果原文"
              min-width="200"
            />
            <el-table-column label="原始依据" width="110"
              ><template #default="{ row }"
                ><a
                  v-if="safeLink(row.source_url)"
                  :href="safeLink(row.source_url)"
                  target="_blank"
                  rel="noopener noreferrer"
                  class="catalog-record-link"
                  >查看原记录 ↗</a
                ></template
              ></el-table-column
            >
          </el-table>
        </template>
        <template v-else-if="networkView === 'comparisons'">
          <p class="hint">
            采购价差仅比较同币种、含税标识、税率的近期最近单价；数量不同时仍需复核阶梯价。下列结果仅为核查依据。
          </p>
          <el-table
            :data="current.price_comparisons"
            class="studio-table"
            max-height="300"
            ><el-table-column label="较低价供应商" min-width="210"
              ><template #default="{ row }">{{
                supplier(row.low_supplier_id)
              }}</template></el-table-column
            ><el-table-column
              :formatter="businessNumberCell"
              prop="low_price"
              label="参照低价"
              width="110" /><el-table-column
              prop="low_order"
              label="对应采购单"
              min-width="160" /><el-table-column
              label="较高价供应商"
              min-width="210"
              ><template #default="{ row }">{{
                supplier(row.high_supplier_id)
              }}</template></el-table-column
            ><el-table-column
              :formatter="businessNumberCell"
              prop="high_price"
              label="参照高价"
              width="110" /><el-table-column
              prop="high_order"
              label="对应采购单"
              min-width="160" /><el-table-column
              :formatter="businessNumberCell"
              prop="gap_percent"
              label="相对低价价差%"
              width="145" /><el-table-column
              :formatter="businessNumberCell"
              prop="tax_rate"
              label="同组税率"
              width="110"
          /></el-table>
          <p class="hint">
            档案报价低于参照采购价且MOQ可覆盖参照批量的线索（不是节省金额）：
          </p>
          <el-table
            :data="current.quote_reviews"
            class="studio-table"
            max-height="300"
            ><el-table-column label="档案供应商" min-width="230"
              ><template #default="{ row }">{{
                supplier(row.supplier_id)
              }}</template></el-table-column
            ><el-table-column
              :formatter="businessNumberCell"
              prop="price"
              label="档案价"
              width="110" /><el-table-column
              :formatter="businessNumberCell"
              prop="moq"
              label="MOQ"
              width="100" /><el-table-column
              :formatter="businessNumberCell"
              prop="reference_price"
              label="采购参照价"
              width="130" /><el-table-column
              prop="reference_order"
              label="参照采购单"
              min-width="160" /><el-table-column
              :formatter="businessNumberCell"
              prop="reference_quantity"
              label="参照批量"
              width="110"
          /></el-table>
        </template>
      </div>
    </template>
    <template #footer
      ><el-button class="studio-ghost" @click="close"
        >关闭，返回原位置</el-button
      ></template
    ></el-dialog
  >
</template>
<style scoped>
.network-toolbar {
  display: flex;
  flex-direction: row;
  flex-wrap: wrap;
  gap: 10px;
  align-items: center;
  margin-bottom: 12px;
}
.lookup {
  width: 340px;
  max-width: 100%;
}
.category {
  width: 180px;
}
.hint,
.facts,
.warning {
  font-size: var(--text-reading);
  line-height: 1.65;
  margin: 10px 0;
}
.hint {
  color: var(--ink-muted);
}
.warning {
  color: var(--warning-ink);
}
.catalog-record-link {
  display: inline-block;
  padding: 5px 10px;
  border: 1px solid var(--brand-600);
  border-radius: var(--radius-md);
  color: var(--brand-600);
}
summary {
  cursor: pointer;
  color: var(--brand-600);
  padding: 8px 0;
  min-height: 32px;
}
:deep(.portal-segmented) {
  margin: 12px 0;
  flex-wrap: wrap;
  max-width: 100%;
}
.network-supplier-cards :deep(.portal-status) {
  justify-self: start;
}
.network-supplier-cards article {
  display: grid;
  gap: 8px;
  padding: 12px 0;
  border-bottom: 1px solid var(--line);
}
.network-supplier-cards .el-button {
  justify-self: start;
  max-width: 100%;
  height: auto;
  min-height: 36px;
  white-space: normal;
  text-align: left;
}
:deep(.el-table) {
  font-size: var(--text-reading);
}
:deep(.el-button:not(.is-link)) {
  min-height: 34px;
}
</style>
<style>
.catalog-network.el-dialog {
  display: flex;
  flex-direction: column;
  max-height: 92dvh;
  margin: 4dvh auto !important;
}
.catalog-network .el-dialog__body {
  overflow: auto;
  min-height: 0;
}
.catalog-network .el-dialog__footer {
  flex: none;
}
</style>
