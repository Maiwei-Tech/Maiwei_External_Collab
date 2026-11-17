<script setup lang="ts">
import { computed, onBeforeUnmount, ref, shallowRef, watch } from "vue";
import {
  fetchArrivalCompensation,
  type ArrivalCompensation,
  type ArrivalCompensationIdentity
} from "@/api/arrival-compensation";
import EmptyState from "@/components/portal/EmptyState.vue";
import FactList from "@/components/portal/FactList.vue";
import FactItem from "@/components/portal/FactItem.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import { useUserStoreHook } from "@/store/modules/user";
import {
  arrivalExceptionQuantity,
  arrivalExceptionReview,
  arrivalExceptionSources,
  arrivalExceptionTime,
  arrivalExceptionUrl
} from "../arrival-compensation";

const props = defineProps<{
  identity: ArrivalCompensationIdentity;
  disabled?: boolean;
}>();
const user = useUserStoreHook();
const visible = ref(false);
const loading = ref(false);
const error = ref("");
const result = shallowRef<ArrivalCompensation | null>(null);
const sources = computed(() =>
  result.value ? arrivalExceptionSources(result.value) : []
);
const syncLabels = {
  ready: "镜像正常",
  stale: "旧快照",
  never: "尚未首次同步",
  unavailable: "当前无法核对"
};
const noticeTitles = {
  pending_source: "异常来源待接入",
  ready: "异常仅作标注",
  stale: "部分异常来源待核",
  never: "异常镜像尚未首次同步",
  unavailable: "异常记录暂无法核对"
};
const hasIdentity = computed(() =>
  [props.identity.sid, props.identity.asin, props.identity.seller_sku].every(
    value => Boolean(value.trim())
  )
);
let generation = 0;
let controller: AbortController | undefined;

function reset() {
  generation++;
  controller?.abort();
  controller = undefined;
  loading.value = false;
  error.value = "";
  result.value = null;
}

async function load() {
  reset();
  if (!visible.value || props.disabled || !hasIdentity.value) return;
  const current = generation;
  const identity = {
    sid: props.identity.sid.trim(),
    asin: props.identity.asin.trim().toUpperCase(),
    seller_sku: props.identity.seller_sku.trim()
  };
  controller = new AbortController();
  loading.value = true;
  try {
    const data = await fetchArrivalCompensation(identity, controller.signal);
    if (current !== generation) return;
    if (
      data.identity.sid.trim() !== identity.sid ||
      data.identity.asin.trim().toUpperCase() !== identity.asin ||
      data.identity.seller_sku.trim().toLowerCase() !==
        identity.seller_sku.toLowerCase()
    ) {
      throw new Error("签收来货异常商品身份不匹配");
    }
    result.value = data;
  } catch {
    if (current === generation) error.value = "签收来货异常读取失败，请重试。";
  } finally {
    if (current === generation) loading.value = false;
  }
}

watch(visible, value => (value ? load() : reset()));
watch(
  [
    () => JSON.stringify(props.identity),
    () => user.username,
    () => props.disabled
  ],
  () => {
    visible.value = false;
    reset();
  },
  { flush: "sync" }
);
onBeforeUnmount(reset);
</script>

<template>
  <el-button
    class="studio-ghost"
    :disabled="disabled || !hasIdentity"
    @click="visible = true"
    >签收来货异常</el-button
  >
  <el-drawer
    v-model="visible"
    title="签收来货异常"
    class="studio-drawer"
    append-to-body
    size="min(560px, 96vw)"
  >
    <p v-if="loading" class="arrival-loading" role="status">
      正在读取签收来货异常…
    </p>
    <EmptyState v-else-if="error" :title="error" size="compact">
      <el-button class="studio-ghost" @click="load">重试</el-button>
    </EmptyState>
    <div v-else-if="result" class="arrival-content">
      <NoticeBar
        :tone="
          result.status === 'ready' || result.status === 'pending_source'
            ? 'info'
            : 'warning'
        "
        :title="noticeTitles[result.status]"
        :description="
          result.status === 'pending_source'
            ? '异常数据来源尚未接入，暂未完成关联核对。'
            : '不良数按来源分别展示，不调整库存、采购或发货量。'
        "
      />
      <FactList>
        <FactItem label="SKU">{{
          result.identity.local_sku || "本地 SKU 未取得"
        }}</FactItem>
        <FactItem label="店铺">{{
          result.identity.shop || "店铺名称未取得"
        }}</FactItem>
        <FactItem label="运营">{{
          result.identity.operator || "运营未取得"
        }}</FactItem>
        <template v-if="result.status === 'pending_source'">
          <FactItem label="数据来源">待接入</FactItem>
          <FactItem label="补偿数量">待取得</FactItem>
        </template>
        <template v-else>
          <FactItem label="采购同步截至">{{
            arrivalExceptionTime(result.purchaseEvidence?.syncedAt)
          }}</FactItem>
          <FactItem label="完整签收PO">{{
            result.purchaseEvidence?.signedPurchaseOrders.length
              ? result.purchaseEvidence.signedPurchaseOrders.join("、")
              : "尚未确认完整签收采购单"
          }}</FactItem>
        </template>
        <FactItem
          :label="
            result.status === 'pending_source' ? '可发库存' : '库存／计划数量'
          "
          >{{
            result.status === "pending_source"
              ? "暂未计入当前可发量"
              : "不自动调整"
          }}</FactItem
        >
      </FactList>
      <template v-if="result.status !== 'pending_source'">
        <p class="arrival-note" role="status">
          {{
            result.purchaseEvidence?.note ||
            (result.purchaseEvidence?.status === "complete"
              ? "按既有采购签收证据核对，未重新查询物流。"
              : "本次采购签收范围待核，尚未完成异常关联。")
          }}
        </p>
        <p
          v-if="result.matchStatus === 'none'"
          class="arrival-note"
          role="status"
        >
          未找到本次完整签收采购的关联异常
        </p>
        <section
          v-for="source in sources"
          :key="source.id"
          class="arrival-source"
          :aria-label="source.name"
        >
          <div class="arrival-source-heading">
            <h3>{{ source.name }}</h3>
            <StatusBadge
              :tone="
                source.status === 'stale' || source.status === 'unavailable'
                  ? 'warning'
                  : 'neutral'
              "
              :dot="false"
              >{{ syncLabels[source.status] }}</StatusBadge
            >
          </div>
          <p
            v-if="source.status === 'ready' || source.status === 'stale'"
            class="arrival-sync"
          >
            {{ source.status === "stale" ? "查看上次成功同步：" : "同步："
            }}{{ arrivalExceptionTime(source.syncedAt) }}
          </p>
          <p v-else class="arrival-note">
            {{
              source.status === "never"
                ? "本来源尚未完成首次同步，未核对不良数。"
                : "本来源暂不可读取，未完成异常核对。"
            }}
          </p>
          <div class="arrival-source-summary">
            <strong>{{
              source.knownQuantity === null
                ? "已关联不良数待核"
                : `已关联不良数 ${source.knownQuantity}`
            }}</strong>
            <span v-if="source.reviewCount"
              >待核对 {{ source.reviewCount }} 条</span
            >
          </div>
          <p
            v-if="
              !source.records.length &&
              (source.status === 'ready' || source.status === 'stale')
            "
            class="arrival-note"
          >
            {{
              result.purchaseEvidence?.status === "complete"
                ? "未找到本次完整签收采购的关联异常"
                : "签收范围待核，暂无可核对明细。"
            }}
          </p>
          <details
            v-for="record in source.records"
            :key="`${record.source_id}:${record.source_row}`"
            class="arrival-record"
          >
            <summary>
              <span class="arrival-record-heading"
                >{{
                  record.kind === "matched" && record.scope === "product"
                    ? "本次PO已关联"
                    : "待核对参考"
                }}
                · {{ record.sku || "SKU未填写" }} ·
                {{ arrivalExceptionQuantity(record) }}</span
              >
              <span class="arrival-record-po"
                >采购单：{{ record.purchase_order || "未填写" }}</span
              >
              <span
                v-if="arrivalExceptionReview(record)"
                class="arrival-review"
                >{{ arrivalExceptionReview(record) }}</span
              >
            </summary>
            <div class="arrival-record-detail">
              <FactList>
                <FactItem label="处理结果">{{
                  record.handling_result || "未登记"
                }}</FactItem>
                <FactItem label="处理日期">{{
                  record.handling_date || "未登记"
                }}</FactItem>
                <FactItem label="补货状态">{{
                  record.replenishment || "未登记"
                }}</FactItem>
                <FactItem
                  v-if="record.quantity_scope === 'merged'"
                  label="合并范围"
                  >{{ record.quantity_range || "未取得" }}</FactItem
                >
              </FactList>
              <p v-if="record.detail" class="arrival-detail-text">
                {{ record.detail }}
              </p>
              <a
                v-if="arrivalExceptionUrl(record)"
                :href="arrivalExceptionUrl(record)"
                target="_blank"
                rel="noopener noreferrer"
                class="arrival-record-link"
                :aria-label="`打开${source.name}第${record.source_row}行原记录`"
                >查看飞书原记录 ↗</a
              >
              <span v-else class="arrival-note">来源链接不可用</span>
            </div>
          </details>
        </section>
      </template>
    </div>
    <template #footer>
      <el-button class="studio-ghost" @click="visible = false">关闭</el-button>
    </template>
  </el-drawer>
</template>

<style scoped>
.arrival-content {
  display: grid;
  gap: 16px;
}
.arrival-loading {
  margin: 0;
  color: var(--ink-body);
  font-size: var(--text-reading);
}
.arrival-content {
  color: var(--ink-strong);
  font-size: var(--text-md);
  overflow-wrap: anywhere;
}
.arrival-source {
  padding-top: 16px;
  border-top: 1px solid var(--line);
  min-width: 0;
}
.arrival-source-heading,
.arrival-source-summary {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 12px;
}
.arrival-source-heading h3 {
  margin: 0;
  font-size: var(--text-md);
}
.arrival-source-summary {
  margin: 12px 0;
  font-size: var(--text-base);
}
.arrival-source-summary strong {
  font-weight: 600;
}
.arrival-note,
.arrival-sync {
  margin: 8px 0;
  color: var(--ink-body);
  font-size: var(--text-base);
}
.arrival-record {
  border-top: 1px solid var(--line);
  padding: 12px 0;
  font-size: var(--text-base);
}
.arrival-record summary {
  cursor: pointer;
}
.arrival-record-heading {
  font-weight: 600;
}
.arrival-record-po,
.arrival-review {
  display: block;
  margin-top: 6px;
  color: var(--ink-body);
}
.arrival-record-detail {
  display: grid;
  gap: 12px;
  padding-top: 12px;
}
.arrival-detail-text {
  margin: 0;
  white-space: pre-wrap;
}
.arrival-record-link {
  color: var(--ink-strong);
  text-decoration: underline;
  text-underline-offset: 3px;
}
.arrival-record-link:focus-visible {
  outline: 2px solid var(--ink-strong);
  outline-offset: 3px;
}
</style>
