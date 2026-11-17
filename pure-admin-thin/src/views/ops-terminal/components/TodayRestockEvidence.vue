<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from "vue";
import { fetchChain, type ChainView } from "@/api/restock-chain";
import type { TodayRestockRow } from "@/api/today-restock";
import { todayRestockTask } from "../today-restock-model";

const props = defineProps<{ row: TodayRestockRow; historical: boolean }>();
const task = computed(() => todayRestockTask(props.row, !props.historical));
const chain = ref<ChainView | null>(null);
const loading = ref(false);
const error = ref("");
let controller: AbortController | undefined;
let sequence = 0;
const number = (value: unknown, unit = "件") =>
  typeof value === "number" && Number.isFinite(value)
    ? `${value.toLocaleString("zh-CN")} ${unit}`
    : "待核实";
watch(
  () => [
    props.row.id,
    props.row.sid,
    props.row.asin,
    props.row.sku,
    props.historical
  ],
  async () => {
    const current = ++sequence;
    controller?.abort();
    chain.value = null;
    error.value = "";
    loading.value = false;
    if (props.historical || !props.row.sid || !props.row.asin || !props.row.sku)
      return;
    controller = new AbortController();
    loading.value = true;
    try {
      const result = await fetchChain(
        { sid: props.row.sid, asin: props.row.asin, seller_sku: props.row.sku },
        controller.signal
      );
      if (current === sequence) chain.value = result;
    } catch {
      if (current === sequence)
        error.value = "采购周期读取失败，可到产品分析重新查询。";
    } finally {
      if (current === sequence) loading.value = false;
    }
  },
  { immediate: true }
);
onBeforeUnmount(() => {
  sequence++;
  controller?.abort();
});
</script>

<template>
  <div class="restock-evidence">
    <div class="evidence-columns">
      <section>
        <h4>历史采购周期</h4>
        <p v-if="historical">历史快照，周期未回溯。</p>
        <p v-else-if="loading" role="status">正在读取采购周期…</p>
        <p v-else-if="error" role="alert">{{ error }}</p>
        <template v-else-if="chain?.purchase">
          <template
            v-if="
              chain.purchase.suggestion &&
              chain.purchase.suggestion.level !== 'default'
            "
          >
            <p>
              历史建议 {{ number(chain.purchase.suggestion.days, "天") }} ·
              {{ chain.purchase.suggestion.samples }} 个样本
            </p>
          </template>
          <p v-else>历史样本不足</p>
          <p>
            当前采用 {{ number(chain.purchase.days, "天") }} ·
            {{
              chain.purchase.source === "manual"
                ? "人工设置"
                : chain.purchase.source === "adopted"
                  ? "采纳历史建议"
                  : "默认参数"
            }}
          </p>
        </template>
        <p v-else>暂无历史数据</p>
      </section>
      <section>
        <h4>当前采购与物流</h4>
        <p v-if="row.planSn">
          采购 {{ row.planSn }} · {{ row.planStatus || "状态待核" }}
        </p>
        <p v-else-if="row.shipSerial">
          发货 {{ row.shipSerial }} · {{ row.shipStageLabel || "进度待核" }} ·
          {{ row.shipChannel || "渠道待核" }}
        </p>
        <p v-else>单号待核实</p>
        <p>
          {{
            row.shipEta
              ? `发货预计到达 ${row.shipEta}（未确认签收）`
              : "预计到仓日期待确认"
          }}
        </p>
      </section>
      <section>
        <h4>销售与库存</h4>
        <p>
          近 7 天 {{ number(row.s7) }} · 近 30 天
          {{ number(row.s30) }}
        </p>
        <p>
          日均 {{ number(row.snapshotFacts.dailySales, "件/天") }} · 可售
          {{ number(task.stockDays, "天") }}
        </p>
      </section>
    </div>
    <details>
      <summary>详细依据</summary>
      <p>{{ task.reason }}</p>
      <p>{{ task.dueNote }}</p>
      <p>
        快照 {{ row.snapshotDate }} · {{ row.generatedAt || "生成时间待核" }}
      </p>
      <p v-if="chain?.purchase?.suggestion">
        采购样本：{{
          chain.purchase.suggestion.level === "sku"
            ? "本地 SKU"
            : chain.purchase.suggestion.level === "supplier"
              ? "供应商"
              : "默认参数"
        }}口径 · {{ chain.purchase.suggestion.from_ || "起日待核" }} 至
        {{ chain.purchase.suggestion.to || "止日待核" }}
      </p>
      <p>周期不等于本单承诺交期，运输及 FBA 上架须另行核对。</p>
      <p>
        采购中 {{ number(task.buying, task.buyingUnit) }} · 本地仓
        {{ number(task.warehouse) }} · 已发在途 {{ number(task.transit) }}
      </p>
      <p v-if="row.planTime">采购计划时间 {{ row.planTime }}</p>
      <p v-if="row.planSn && row.shipSerial">
        发货 {{ row.shipSerial }} · {{ row.shipStageLabel || "进度待核" }} ·
        {{ row.shipChannel || "渠道待核" }}
      </p>
      <p>
        {{
          row.purchaseOwnershipNote ||
          row.localOwnershipNote ||
          "已有供应不等于本地可发库存；到仓不等于 FBA 恢复可售。"
        }}
      </p>
      <p>
        FBA 可售 {{ number(row.snapshotFacts.fbaAvailable) }} · 日均窗口
        {{ row.rateWindow || "待核实" }}
      </p>
      <p v-if="row.snapshotFacts.fbaAvailable === 0">
        已断货，近期实销量可能受缺货影响，不据此认定需求下降。
      </p>
      <p>{{ row.salesSource || "销售数据按原快照展示，缺失不按零处理。" }}</p>
      <p>{{ row.operationBlockedReason || row.executionAdviceNote }}</p>
      <p v-for="issue in row.executionAdvice?.issues || []" :key="issue.code">
        {{ issue.message }}
      </p>
    </details>
  </div>
</template>

<style scoped lang="scss">
.restock-evidence {
  container-type: inline-size;
  font-size: var(--text-base);
  line-height: 1.7;
}

.evidence-columns {
  display: grid;
}

section {
  min-width: 0;
  padding: 14px 0;
  border-bottom: 1px solid var(--line-strong);
}

h4 {
  margin: 0 0 8px;
  font-size: var(--text-base);
}

p {
  margin: 6px 0;
  color: var(--ink-muted);
  overflow-wrap: anywhere;
}

strong {
  color: var(--ink-strong);
}

details {
  margin-top: 12px;
}

@container (min-width: 960px) {
  .evidence-columns {
    grid-template-columns: 1.1fr 1fr 1fr;
    gap: 24px;
    padding-bottom: 12px;
    border-bottom: 1px solid var(--line-strong);
  }

  section {
    padding: 0;
    border-bottom: 0;
  }

  section + section {
    padding-left: 24px;
    border-left: 1px solid var(--line-strong);
  }
}
</style>
