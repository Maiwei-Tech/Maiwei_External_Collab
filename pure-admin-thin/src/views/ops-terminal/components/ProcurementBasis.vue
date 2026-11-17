<script setup lang="ts">
import { computed } from "vue";
import type { ProcurementCalculationEvidence } from "@/api/restock-execution";

const props = defineProps<{
  evidence?: ProcurementCalculationEvidence | null;
  channelsVerified?: boolean;
  missingNote?: string;
  showExplanations?: boolean;
}>();
const verifiedChannels = computed(
  () =>
    props.channelsVerified === true && props.evidence?.checks.channels === true
);
const unit = computed(() =>
  props.evidence?.quantityUnit === "parent_sets" ? "套（主品）" : "件"
);
const validNumber = (value: unknown): value is number =>
  typeof value === "number" && Number.isFinite(value) && value >= 0;
const number = (value: unknown) =>
  validNumber(value)
    ? value.toLocaleString("zh-CN", { maximumFractionDigits: 2 })
    : "待核";
const snapshotTime = computed(
  () =>
    props.evidence?.source.generatedAt?.replace("T", " ").slice(11, 16) || ""
);
const purchasing = computed(() =>
  props.evidence?.deductions.find(item => item.key === "purchasing")
);
const deductionRows = computed(() => {
  const rows = props.evidence?.deductions || [];
  return Array.from({ length: Math.ceil(rows.length / 2) }, (_, index) =>
    rows.slice(index * 2, index * 2 + 2)
  );
});
</script>

<template>
  <section class="procurement-basis" aria-label="新增采购计算依据">
    <header class="basis-head">
      <strong>新增采购计算依据</strong>
      <span v-if="evidence">
        建议快照 {{ evidence.source.snapshotDate || "日期待核" }}
        <span v-if="snapshotTime"> {{ snapshotTime }}</span> · 非实时 ·
        {{
          evidence.status === "available"
            ? "同快照数据核对"
            : evidence.status === "unavailable"
              ? "依据未取得"
              : "部分依据待核"
        }}
      </span>
    </header>
    <p v-if="!evidence || evidence.status === 'unavailable'" class="basis-note">
      {{
        evidence?.note ||
        missingNote ||
        "该快照未提供采购计算依据，不从当前库存或销量补算。"
      }}
    </p>
    <template v-else>
      <p class="basis-conclusion">
        <strong v-if="verifiedChannels"
          >本次正式新增采购 {{ number(evidence.formalChannels.total) }}
          {{ unit }}</strong
        >
        <strong v-else>采购渠道依据待核，以原正式建议为准</strong>
        <span
          v-if="
            evidence.checks.quantityChain === true &&
            validNumber(purchasing?.quantity)
          "
        >
          已有采购 {{ number(purchasing.quantity) }} {{ unit }} 已扣除
        </span>
      </p>
      <p v-if="evidence.checks.quantityChain === true" class="basis-path">
        目标 {{ number(evidence.grossDemandQty) }} − 已扣
        {{ number(evidence.totalDeductionQty) }} = 净缺口
        <strong>{{ number(evidence.rawPurchaseQty) }}</strong>
        <template v-if="evidence.checks.rounding === true">
          → 取整 <strong>{{ number(evidence.rounding?.roundedTotal) }}</strong>
        </template>
        {{ unit }}
      </p>
      <p v-else class="basis-note">数量链待核；下表保留该快照已提供的依据。</p>
      <p class="basis-note">
        目标覆盖 {{ number(evidence.targetDays) }} 天 · 快照销速
        {{ number(evidence.dailySales) }} {{ unit }}/天
        <span v-if="evidence.rateWindow"> · {{ evidence.rateWindow }}</span>
        <span
          v-if="
            validNumber(evidence.rateBasis?.windowDays) &&
            validNumber(evidence.rateBasis?.windowUnits)
          "
        >
          · {{ number(evidence.rateBasis.windowDays) }} 日销量
          {{ number(evidence.rateBasis.windowUnits) }} {{ unit }}
        </span>
      </p>
      <p v-if="verifiedChannels" class="basis-channels">
        新增采购分配：空派
        <strong>{{ number(evidence.formalChannels.air) }}</strong> · 卡航
        <strong>{{ number(evidence.formalChannels.kahang) }}</strong> · 海派
        <strong>{{ number(evidence.formalChannels.sea) }}</strong> {{ unit }}
      </p>
      <div class="basis-table-wrap">
        <table aria-label="同快照库存与采购扣减">
          <thead>
            <tr>
              <th>扣减项</th>
              <th class="basis-number">数量</th>
              <th>扣减项</th>
              <th class="basis-number">数量</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="(items, index) in deductionRows" :key="index">
              <template v-for="item in items" :key="item.key">
                <th scope="row" :title="item.note">{{ item.label }}</th>
                <td class="basis-number">
                  {{ number(item.quantity) }} {{ unit }}
                </td>
              </template>
              <td v-if="items.length === 1" colspan="2" />
            </tr>
          </tbody>
        </table>
      </div>
      <template v-if="showExplanations !== false">
      <p class="basis-note">
        扣减用于总量需求核对，采购中不等于FBA即时可售；本次渠道分量仅指新增采购。
      </p>
      <p v-if="evidence.rounding" class="basis-note">
        取整前 {{ number(evidence.rounding.rawTotal) }} → 取整后
        {{ number(evidence.rounding.roundedTotal) }} {{ unit }}
        <span v-if="validNumber(evidence.rounding.extraQty)">
          · 凑整增加 {{ number(evidence.rounding.extraQty) }} {{ unit }}</span
        >
        <span v-if="validNumber(evidence.rounding.step)">
          · 步长 {{ number(evidence.rounding.step) }}</span
        >
        <span v-if="validNumber(evidence.rounding.minimum)">
          · 最低建议量 {{ number(evidence.rounding.minimum) }}</span
        >
        <span v-if="evidence.checks.rounding !== true"> · 取整依据待核</span>
      </p>
      <p v-if="verifiedChannels && evidence.rawChannels" class="basis-note">
        取整前新增分配：空派 {{ number(evidence.rawChannels.air) }} · 卡航
        {{ number(evidence.rawChannels.kahang) }} · 海派
        {{ number(evidence.rawChannels.sea) }} {{ unit }}
      </p>
      <p
        v-if="verifiedChannels && evidence.channelExplanation"
        class="basis-note"
      >
        {{ evidence.channelExplanation }}
      </p>
      <p v-if="evidence.rateBasis?.note" class="basis-note">
        {{ evidence.rateBasis.note }}
      </p>
      <p v-if="evidence.note" class="basis-note">{{ evidence.note }}</p>
      <details
        v-if="evidence.issues.length || evidence.source.generatedAt"
        class="basis-source"
      >
        <summary>
          来源与待核说明<span v-if="evidence.issues.length"
            >（{{ evidence.issues.length }} 项）</span
          >
        </summary>
        <p v-if="evidence.source.generatedAt">
          快照生成
          {{
            evidence.source.generatedAt.replace("T", " ")
          }}；与上方刷新后的当前库存分开。
        </p>
        <p v-for="issue in evidence.issues" :key="issue">{{ issue }}</p>
      </details>
      </template>
    </template>
  </section>
</template>

<style scoped>
.procurement-basis {
  margin: 12px 0;
  color: var(--ink-strong);
  font-size: var(--text-reading);
  line-height: 1.55;
}
.basis-head,
.basis-conclusion {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 4px 16px;
}
.basis-head {
  justify-content: space-between;
}
.basis-head span,
.basis-note,
.basis-source {
  color: var(--ink-body);
}
.basis-conclusion {
  margin: 8px 0 4px;
}
.basis-conclusion strong {
  font-size: var(--text-md);
}
.basis-path,
.basis-note,
.basis-channels {
  margin: 6px 0;
}
.basis-table-wrap {
  overflow-x: auto;
}
table {
  width: 100%;
  border-collapse: collapse;
}
th,
td {
  padding: 6px 10px;
  border-bottom: 1px solid var(--line);
  text-align: left;
  font-weight: normal;
}
thead {
  background: var(--surface-sunken);
}
thead th {
  font-weight: 600;
}
.basis-number {
  text-align: right;
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
}
.basis-source {
  margin-top: 6px;
}
.basis-source summary {
  cursor: pointer;
}
.basis-source p {
  margin: 4px 0;
}
</style>
