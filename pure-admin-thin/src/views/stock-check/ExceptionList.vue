<script setup lang="ts">
import { computed } from "vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import type { StockException } from "@/api/stock-check";
import {
  exceptionRecordKey,
  exceptionSourceName,
  safeExceptionUrl
} from "./exceptions";

defineOptions({ name: "StockExceptionList" });
const props = defineProps<{
  records: StockException[];
  sku: string;
  combo: boolean;
}>();
const multipleSources = computed(
  () => new Set(props.records.map(record => record.source_id ?? 1)).size > 1
);
const groups = computed(() =>
  [
    {
      kind: "matched",
      title: "本次 PO 已关联",
      tone: "warning" as const,
      records: props.records.filter(record => record.kind === "matched")
    },
    {
      kind: "needs_review",
      title: "待核对参考",
      tone: "neutral" as const,
      records: props.records.filter(record => record.kind === "needs_review")
    }
  ].filter(group => group.records.length)
);

function unit(record: StockException) {
  return record.sku === props.sku && props.combo ? "套" : "件";
}

function quantity(record: StockException) {
  if (record.quantity_scope === "merged")
    return `合并登记不良 ${record.merged_bad_quantity ?? "未填写"}，未拆分到 SKU`;
  if (record.bad_quantity === null)
    return record.quantity_status === "invalid"
      ? "不良数需核对"
      : "不良数未填写";
  return `不良 ${record.bad_quantity} ${unit(record)}`;
}
</script>

<template>
  <section class="sel" :aria-label="`${sku} 异常记录`">
    <div class="sel-heading">
      <strong>异常记录</strong>
      <span>仅作标注，库存与计划数量未扣减</span>
      <span v-if="multipleSources">不同来源可能重复登记，不跨表合计</span>
    </div>
    <div
      v-for="group in groups"
      :key="group.kind"
      class="sel-group"
      :class="{ 'is-reference': group.kind === 'needs_review' }"
    >
      <div class="sel-group-heading">
        <StatusBadge :tone="group.tone" :dot="false">{{
          group.title
        }}</StatusBadge>
        <span>{{ group.records.length }} 条</span>
        <span v-if="group.kind === 'needs_review'"
          >未与本次已签收采购单匹配，不计入已关联不良数。</span
        >
      </div>
      <div
        v-for="record in group.records"
        :key="exceptionRecordKey(record)"
        class="sel-record"
      >
        <div class="sel-head">
          <span class="sel-sku">{{ record.sku }}</span>
          <span class="sel-quantity">{{ quantity(record) }}</span>
          <span class="sel-muted">{{ exceptionSourceName(record) }}</span>
          <span v-if="record.quantity_scope === 'merged'" class="sel-muted">
            {{ record.quantity_range }}
          </span>
          <a
            v-if="
              safeExceptionUrl(
                record.source_url,
                record.source_row,
                record.source_id
              )
            "
            :href="
              safeExceptionUrl(
                record.source_url,
                record.source_row,
                record.source_id
              )
            "
            target="_blank"
            rel="noopener noreferrer"
            :aria-label="`打开 ${record.sku} 的${exceptionSourceName(record)}第 ${record.source_row} 行`"
            class="sel-source"
          >
            飞书原记录 ↗
          </a>
          <span v-else class="sel-muted">来源链接不可用</span>
        </div>
        <div class="sel-facts">
          <span
            >采购单
            <span class="sel-po">{{
              record.purchase_order || "未填写"
            }}</span></span
          >
          <span>处理结果：{{ record.handling_result || "未登记" }}</span>
          <span v-if="record.handling_date"
            >处理日期：{{ record.handling_date }}</span
          >
          <span>补货情况：{{ record.replenishment || "未登记" }}</span>
        </div>
        <p v-if="record.detail" class="sel-detail">{{ record.detail }}</p>
      </div>
    </div>
  </section>
</template>

<style scoped lang="scss">
.sel {
  padding: 12px 16px 8px 36px;
  font-size: var(--text-reading);
  color: var(--ink-body);
}

.sel-heading,
.sel-group-heading,
.sel-head,
.sel-facts {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 16px;
  align-items: baseline;
}

.sel-group-heading {
  padding: 8px 0;
  color: var(--ink-muted);
}

.sel-group + .sel-group {
  margin-top: 8px;
}

.sel-heading {
  padding-bottom: 8px;
  color: var(--ink-muted);

  strong {
    color: var(--ink-strong);
  }
}

.sel-record {
  padding: 12px 0;
  border-top: 1px solid var(--line);
}

.sel-sku,
.sel-po {
  font-family: var(--font-mono);
  color: var(--ink-strong);
}

.sel-quantity {
  font-weight: 600;
  color: var(--warning-ink);
}

.is-reference .sel-quantity {
  font-weight: 400;
  color: var(--ink-body);
}

.sel-muted,
.sel-facts {
  color: var(--ink-muted);
}

.sel-facts {
  margin-top: 8px;
}

.sel-source {
  margin-left: auto;
  color: var(--ink-strong);
  text-decoration: underline;
  text-underline-offset: 3px;

  &:focus-visible {
    outline: 2px solid var(--ink-strong);
    outline-offset: 3px;
  }
}

.sel-detail {
  margin: 8px 0 0;
  overflow-wrap: anywhere;
  white-space: pre-wrap;
}
</style>
