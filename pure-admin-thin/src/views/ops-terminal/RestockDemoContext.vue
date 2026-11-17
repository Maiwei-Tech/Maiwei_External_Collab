<script setup lang="ts">
import type { DemoTask } from "./restock-demo-data";
defineProps<{ row: DemoTask }>();
</script>

<template>
  <div class="decision-context">
    <div class="context-sections">
      <section>
        <h4>历史采购周期</h4>
        <template v-if="row.purchaseContext">
          <p>近 3 笔完成采购：下单至本地仓入库，平均 15 天，范围 12–18 天。</p>
          <div
            v-for="item in row.purchaseContext.history"
            :key="item.order"
            class="history-row"
          >
            <span>{{ item.order }}</span>
            <span>{{ item.ordered }} 下单 → {{ item.arrived }} 入库</span>
            <strong>{{ item.days }} 天</strong>
          </div>
          <p>
            不含本地仓至 FBA
            的运输与上架；历史周期仅供参考，不作为本单承诺交期。
          </p>
        </template>
        <p v-else>暂无历史采购记录示例，周期待核实。</p>
      </section>
      <section>
        <h4>当前采购与物流</h4>
        <template v-if="row.purchaseContext">
          <p>
            {{ row.receipt }} · {{ row.purchaseContext.ordered }} 下单 ·
            {{ row.purchaseContext.quantity }} 件
          </p>
          <p>
            <strong>{{ row.purchaseContext.status }}</strong> · 采购对接：{{
              row.owner
            }}
          </p>
          <p>
            {{
              row.arrivalDate
                ? "已记录预计到本地仓日期；供应商发货节点与运单仍待确认，未安排发往 FBA。"
                : row.purchaseContext.logistics
            }}
          </p>
          <p>
            预计本地仓到仓：<strong>{{ row.arrivalDate || "待确认" }}</strong> ·
            FBA 恢复可售：待运输及上架时间确认
          </p>
        </template>
        <template v-else>
          <p>{{ row.source }}</p>
          <p>采购单及物流节点待核实。</p>
        </template>
      </section>
      <section>
        <h4>销售与库存 · 演示截至 10 月 28 日</h4>
        <p v-if="row.purchaseContext">
          近 7 天销售 {{ row.purchaseContext.sales7 }} 件 · 近 30 天销售
          {{ row.purchaseContext.sales30 }} 件
        </p>
        <p v-else>近 7 / 30 天销售：待核实</p>
        <p>
          采用日均：{{ row.daily == null ? "待核实" : `${row.daily} 件/天` }} ·
          FBA 可售：{{ row.fba == null ? "待核实" : `${row.fba} 件` }} ·
          覆盖：{{ row.days == null ? "待核实" : `${row.days} 天` }}
        </p>
        <p v-if="row.fba === 0">
          已断货，近期实销量可能受缺货影响；不将断货期低销量视为需求下降。
        </p>
        <p>
          已发往 FBA 在途：{{
            row.transit == null ? "待核实" : `${row.transit} 件`
          }}
        </p>
      </section>
    </div>
    <p>以上均为固定演示数据，用于检查决策与办理流程。</p>
  </div>
</template>

<style scoped lang="scss">
.decision-context {
  container-type: inline-size;
  font-size: var(--text-base);
  line-height: 1.7;
  color: var(--ink-strong);
}

.context-sections {
  display: grid;
  min-width: 0;
}

section {
  min-width: 0;
  padding: 14px 0;
  border-bottom: 1px solid var(--line-strong);
}

@container (min-width: 960px) {
  .context-sections {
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

h4 {
  margin: 0 0 8px;
  font-size: var(--text-base);
}

p {
  margin: 6px 0;
  color: var(--ink-muted);
}

strong {
  color: var(--ink-strong);
}

.history-row {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 20px;
  padding: 6px 0;
}
</style>
