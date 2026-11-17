<script setup lang="ts">
import { computed, ref } from "vue";
import type { DataValue, DetailDomain, Shop } from "@/api/store-lifecycle";
import SectionCard from "@/components/portal/SectionCard.vue";
import MetricGrid from "@/components/portal/MetricGrid.vue";
import MetricCard from "@/components/portal/MetricCard.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import RecordAttachments from "./RecordAttachments.vue";
import SourceRefresh from "./SourceRefresh.vue";
import {
  dateText,
  isSourceObservation,
  label,
  numberText,
  payloadFacts,
  sourceObservationLabel,
  sourceObservationTime,
  sourceObservationTitle,
  todoLabel,
  tone
} from "./shared";

const props = defineProps<{ shop: Shop }>();
const emit = defineEmits<{
  refresh: [];
  action: [action: string];
  tab: [tab: string];
  details: [domain: DetailDomain];
  nurture: [];
}>();
const showMore = ref(false);
const businessTodos = computed(() =>
  (props.shop.todos || []).filter(todo => todo.type !== "DATA_REVIEW")
);
const dataReview = computed(() =>
  props.shop.todos?.some(todo => todo.type === "DATA_REVIEW")
);
const metrics = computed(() => [
  { key: "listing_count", title: "商品链接数", unit: "条" },
  { key: "fba_available", title: "FBA可售库存", unit: "件" },
  { key: "fba_in_transit", title: "FBA在途", unit: "件" },
  { key: "fba_unsellable", title: "FBA不可售", unit: "件" },
  { key: "local_available", title: "本地专属可用", unit: "件" },
  ...(props.shop.capabilities?.finance
    ? [
        {
          key: "balance",
          title: "账户余额",
          unit:
            props.shop.snapshot?.balance?.unit ||
            props.shop.currency ||
            "币种未提供"
        }
      ]
    : [])
]);
const recentEvents = computed(() =>
  [...(props.shop.events || [])].sort((a, b) =>
    (b.occurred_at || b.occurred_date || "").localeCompare(
      a.occurred_at || a.occurred_date || ""
    )
  )
);
const visibleEvents = computed(() =>
  recentEvents.value.slice(0, showMore.value ? 30 : 6)
);
function caption(value?: DataValue) {
  if (!value) return "尚无来源数据";
  return `${label(value.quality)} · ${value.source_as_of ? `截至 ${dateText(value.source_as_of)}` : "来源时间未提供"}`;
}
function actionLabel(todo: NonNullable<Shop["todos"]>[number]) {
  switch (todo.type) {
    case "IDENTITY_UNVERIFIED":
      return props.shop.capabilities?.manage ? "核对并绑定" : "";
    case "NURTURE":
      return "查看当天任务";
    case "BENEFIT_EXPIRING":
      return "查看优惠期限";
    case "ACCOUNT_RISK":
      return props.shop.capabilities?.manage ? "核验账号状态" : "查看风险记录";
    case "STOP_ITEM":
      return props.shop.capabilities?.manage ||
        props.shop.capabilities?.record ||
        props.shop.capabilities?.finance
        ? "更新处置"
        : "查看处置记录";
    default:
      return "查看过程记录";
  }
}
function handleTodo(todo: NonNullable<Shop["todos"]>[number]) {
  if (todo.type === "IDENTITY_UNVERIFIED") emit("action", "BIND_IDENTITY");
  else if (todo.type === "NURTURE") emit("nurture");
  else if (todo.type === "BENEFIT_EXPIRING") emit("tab", "benefits");
  else if (todo.type === "ACCOUNT_RISK" && props.shop.capabilities?.manage)
    emit("action", "ACCOUNT_STATUS");
  else if (
    todo.type === "STOP_ITEM" &&
    (props.shop.capabilities?.manage ||
      props.shop.capabilities?.record ||
      props.shop.capabilities?.finance)
  )
    emit("action", "STOP_ITEM");
  else emit("tab", "events");
}
</script>

<template>
  <div class="sl-overview">
    <div class="sl-overview-main">
      <SectionCard v-if="shop.monitored !== false" title="当前需要处理" flush>
        <div
          v-for="(todo, index) in businessTodos"
          :key="todo.id || index"
          class="sl-list-row sl-todo-row"
        >
          <div>
            <strong>{{ todoLabel(todo) }}</strong>
            <p v-if="todo.reason || todo.due_date" class="sl-muted">
              {{ todo.reason || `截止 ${todo.due_date}` }}
            </p>
            <p
              v-else-if="
                todo.type === 'IDENTITY_UNVERIFIED' &&
                !shop.capabilities?.manage
              "
              class="sl-muted"
            >
              请店铺管理员核对关联信息。
            </p>
          </div>
          <button
            v-if="actionLabel(todo)"
            class="sl-row-action"
            @click="handleTodo(todo)"
          >
            {{ actionLabel(todo) }}
          </button>
        </div>
        <p v-if="!businessTodos.length" class="sl-empty">暂无待办。</p>
      </SectionCard>
      <SectionCard
        title="经营摘要"
        subtitle="展示最近已同步的数据，缺失显示 —。"
      >
        <template #extra>
          <SourceRefresh
            v-if="shop.monitored !== false"
            :shop-id="shop.id"
            source="summary"
            @completed="emit('refresh')"
          />
        </template>
        <p v-if="dataReview" class="sl-muted">
          部分经营数据暂不可用或未更新。可在下方查看商品和库存的同步情况。
        </p>
        <MetricGrid plain class="sl-overview-metrics">
          <MetricCard
            v-for="metric in metrics"
            :key="metric.key"
            :label="metric.title"
            :value="
              numberText(
                shop.snapshot?.[metric.key]?.value,
                metric.key === 'balance' ? 2 : 0
              )
            "
            :unit="metric.unit"
            :caption="caption(shop.snapshot?.[metric.key])"
          />
        </MetricGrid>
        <div class="sl-snapshot-footer">
          <span
            >首次实际发货：<strong>{{
              shop.nurture?.first_shipment_date || "未记录"
            }}</strong></span
          >
          <div class="sl-actions">
            <button
              class="sl-row-action"
              @click="emit('details', 'listing_catalog')"
            >
              查看商品链接
              <template v-if="shop.snapshot?.listing_count?.value != null">
                （{{ numberText(shop.snapshot.listing_count.value) }} 条）
              </template>
            </button>
            <button
              class="sl-row-action"
              @click="emit('details', 'fba_inventory')"
            >
              查看库存明细
            </button>
          </div>
        </div>
      </SectionCard>
      <SectionCard title="店铺资料">
        <div class="sl-profile-summary">
          <span
            >负责人 <strong>{{ shop.owner_name || "未分配" }}</strong></span
          >
          <span
            >站点
            <strong>{{ shop.marketplace_label || "未记录" }}</strong></span
          >
          <span
            >养店
            <strong>{{
              shop.nurture?.new_shop_confirmed
                ? shop.nurture.start_date
                  ? `自 ${shop.nurture.start_date}`
                  : "已确认新店，开始日期未记录"
                : shop.stage === "REQUESTED" ||
                    shop.stage === "PENDING_HANDOVER"
                  ? "确认新店并交接后开始"
                  : "已有店铺不需要养店"
            }}</strong></span
          >
        </div>
        <details class="sl-profile-details">
          <summary>查看关联身份与交接资料</summary>
          <dl class="sl-facts sl-pad">
            <dt>ERP授权</dt>
            <dd>{{ caption(shop.erp_authorization) }}</dd>
            <dt>正式店铺</dt>
            <dd>
              {{
                shop.identity?.portal_store_id
                  ? "已绑定门户店铺"
                  : "临时申请，尚未绑定"
              }}
            </dd>
            <dt>经营数据编号</dt>
            <dd>{{ shop.sid || "待绑定" }}</dd>
            <dt>卖家账号</dt>
            <dd>{{ shop.identity?.seller_id || "待绑定" }}</dd>
            <dt>站点时区</dt>
            <dd>{{ shop.timezone || "未记录" }}</dd>
          </dl>
          <div class="sl-actions">
            <el-button
              v-if="
                shop.capabilities?.manage &&
                (!shop.sid ||
                  !shop.identity?.seller_id ||
                  !shop.identity?.marketplace_id)
              "
              class="studio-ghost"
              @click="emit('action', 'BIND_IDENTITY')"
              >核对并绑定店铺</el-button
            >
            <el-button
              v-if="shop.capabilities?.manage"
              class="studio-ghost"
              @click="emit('action', 'OWNER_CHANGE')"
              >负责人交接</el-button
            >
            <el-button
              v-if="shop.nurture?.new_shop_confirmed"
              class="studio-ghost"
              @click="emit('nurture')"
              >查看养店历史</el-button
            >
          </div>
        </details>
      </SectionCard>
    </div>
    <SectionCard
      title="店铺时间线"
      subtitle="最近登记的 30 条经营记录和系统观察。"
      flush
      class="sl-overview-timeline"
    >
      <template #extra
        ><button class="sl-row-action" @click="emit('tab', 'events')">
          全部记录与处置
        </button></template
      >
      <ol v-if="visibleEvents.length" class="sl-timeline">
        <li v-for="event in visibleEvents" :key="event.id">
          <details>
            <summary>
              <span class="sl-timeline-date">{{
                isSourceObservation(event)
                  ? sourceObservationTime(event)
                  : event.occurred_date || dateText(event.occurred_at)
              }}</span>
              <span class="sl-timeline-heading"
                ><strong>{{
                  isSourceObservation(event)
                    ? sourceObservationTitle(event)
                    : label(event.type)
                }}</strong
                ><span
                  v-if="
                    event.type === 'INVENTORY_AVAILABLE' &&
                    isSourceObservation(event) &&
                    typeof event.payload?.seller_sku === 'string' &&
                    event.payload.seller_sku.trim()
                  "
                  class="sl-muted sl-timeline-sku"
                  >Seller SKU {{ event.payload.seller_sku }}</span
                ><StatusBadge
                  v-if="!isSourceObservation(event)"
                  :tone="tone(event.evidence_status)"
                  >{{ label(event.evidence_status) }}</StatusBadge
                ></span
              >
              <span v-if="event.quantity != null" class="sl-timeline-quantity"
                >{{ numberText(event.quantity) }}
                {{ event.unit || "单位未提供" }}</span
              >
              <span v-if="!isSourceObservation(event)" class="sl-muted"
                >录入 {{ dateText(event.recorded_at)
                }}<template v-if="event.actor_name">
                  · {{ event.actor_name }}</template
                ></span
              >
            </summary>
            <dl class="sl-facts sl-timeline-facts">
              <dt>来源</dt>
              <dd>
                {{
                  isSourceObservation(event)
                    ? sourceObservationLabel(event)
                    : event.source || "未提供"
                }}
              </dd>
              <template
                v-for="fact in payloadFacts(event.payload)"
                :key="fact.name"
                ><dt>{{ fact.name }}</dt>
                <dd>{{ fact.value }}</dd></template
              >
              <template v-if="event.corrects_id"
                ><dt>更正原记录</dt>
                <dd>{{ event.corrects_id }}</dd></template
              >
            </dl>
            <RecordAttachments
              v-if="event.evidence?.length"
              :model-value="event.evidence"
              object-type="event"
              :object-id="event.id"
              :version="1"
              read-only
            />
          </details>
        </li>
      </ol>
      <EmptyState v-else title="暂无数据" size="compact" />
      <template v-if="recentEvents.length > 6" #footer
        ><button class="sl-row-action" @click="showMore = !showMore">
          {{
            showMore
              ? "收起较早记录"
              : `展开其余 ${recentEvents.length - 6} 条近期记录`
          }}
        </button></template
      >
    </SectionCard>
  </div>
</template>

<style scoped lang="scss">
.sl-overview {
  display: grid;
  grid-template-columns: minmax(0, 1.45fr) minmax(320px, 1fr);
  align-items: start;
  gap: 16px;
  min-width: 0;
}
.sl-overview-main {
  display: grid;
  gap: 16px;
  min-width: 0;
}
.sl-overview-metrics {
  grid-template-columns: repeat(3, minmax(0, 1fr));
  row-gap: 20px;
}
.sl-todo-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
}
.sl-todo-row p {
  margin: 4px 0 0;
}
.sl-todo-row > button {
  flex-shrink: 0;
}
.sl-snapshot-footer {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  border-top: 1px solid var(--line);
  padding-top: 12px;
  margin-top: 16px;
  font-size: var(--text-reading);
}
.sl-profile-summary {
  display: flex;
  flex-wrap: wrap;
  gap: 12px 24px;
  font-size: var(--text-reading);
  color: var(--ink-muted);
}
.sl-profile-summary strong {
  color: var(--ink-body);
  font-weight: 500;
}
.sl-profile-details {
  margin-top: 16px;
  border-top: 1px solid var(--line);
  padding-top: 12px;
}
.sl-profile-details summary {
  cursor: pointer;
  color: var(--ink-muted);
  font-size: var(--text-reading);
}
.sl-timeline {
  list-style: none;
  margin: 0;
  padding: 8px 20px;
}
.sl-timeline li {
  position: relative;
  border-left: 1px solid var(--line);
  padding: 0 0 0 18px;
}
.sl-timeline li::before {
  content: "";
  position: absolute;
  top: 19px;
  left: -4px;
  width: 7px;
  height: 7px;
  border-radius: var(--radius-pill);
  background: var(--ink-muted);
}
.sl-timeline details {
  padding: 12px 0;
  border-bottom: 1px solid var(--line);
}
.sl-timeline li:last-child details {
  border-bottom: 0;
}
.sl-timeline summary {
  display: grid;
  gap: 6px;
  cursor: pointer;
  font-size: var(--text-reading);
  list-style: none;
}
.sl-timeline summary::-webkit-details-marker {
  display: none;
}
.sl-timeline summary:focus-visible,
.sl-row-action:focus-visible {
  outline: 2px solid var(--brand-600);
  outline-offset: 2px;
}
.sl-timeline summary:hover .sl-timeline-heading {
  color: var(--ink-strong);
}
.sl-timeline-date {
  color: var(--ink-muted);
  font-variant-numeric: tabular-nums;
}
.sl-timeline-heading {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}
.sl-timeline-sku {
  min-width: 0;
  overflow-wrap: anywhere;
}
.sl-timeline-quantity {
  color: var(--ink-strong);
  font-variant-numeric: tabular-nums;
}
.sl-timeline-facts {
  padding-top: 12px;
  font-size: var(--text-reading);
}
@media (max-width: 1050px) {
  .sl-overview {
    grid-template-columns: minmax(0, 1fr);
  }
}
@media (max-width: 600px) {
  .sl-overview-metrics {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .sl-todo-row {
    align-items: start;
    flex-wrap: wrap;
  }
}
</style>
