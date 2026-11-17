<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { getRoi, type RoiReport } from "@/api/digital-work";
import EmptyState from "@/components/portal/EmptyState.vue";
import MetricGrid from "@/components/portal/MetricGrid.vue";
import MetricCard from "@/components/portal/MetricCard.vue";
import { errorText, formatTime } from "./constants";
const props = defineProps<{ refreshKey: number }>();
const includeTrials = ref(false);
const data = ref<RoiReport | null>(null);
const loading = ref(false),
  error = ref("");
const cycles: Record<string, string> = {
  once: "一次性",
  daily: "每日",
  weekly: "每周",
  monthly: "每月"
};
const losing = computed(
  () => data.value?.items.filter(r => (r.net_hours ?? 0) < 0) ?? []
);
let generation = 0;
async function load() {
  const request = ++generation;
  loading.value = true;
  error.value = "";
  try {
    const result = await getRoi(includeTrials.value);
    if (request === generation) data.value = result;
  } catch (e) {
    if (request === generation) {
      error.value = errorText(e);
      data.value = null;
    }
  } finally {
    if (request === generation) loading.value = false;
  }
}
watch(() => props.refreshKey, load, { immediate: true });
</script>

<template>
  <section class="roi-report" aria-label="投入产出统计">
    <div class="filters">
      <el-checkbox v-model="includeTrials" @change="load"
        >包含试运行</el-checkbox
      >
      <el-button @click="load">刷新</el-button>
      <span v-if="data" class="note as-of"
        >截至 {{ formatTime(data.as_of) }}</span
      >
    </div>
    <el-alert
      v-if="error"
      :title="error"
      type="error"
      :closable="false"
      show-icon
    />
    <div v-loading="loading" :inert="loading || !!error">
      <template v-if="data">
        <MetricGrid>
          <MetricCard
            label="累计节省"
            :value="data.kpi.saved_hours_total"
            unit="小时"
            tone="success"
            caption="已验收且可估算的需求，按自报耗时×频次折算"
          />
          <MetricCard
            label="节省对应投入"
            :value="data.kpi.invested_hours_measured"
            unit="小时"
            caption="可估算需求的已登记实际工时"
          />
          <MetricCard
            label="累计净收益"
            :value="data.kpi.net_hours_total"
            unit="小时"
            :tone="data.kpi.net_hours_total >= 0 ? 'brand' : 'danger'"
            caption="节省 − 投入"
          />
          <MetricCard
            label="已验收需求"
            :value="data.kpi.done_count"
            unit="条"
            :caption="`其中 ${data.kpi.unmeasured_count} 条缺原耗时无法估算`"
          />
          <MetricCard
            label="已取消沉没投入"
            :value="data.kpi.invested_hours_cancelled"
            unit="小时"
            :tone="
              data.kpi.invested_hours_cancelled > 0 ? 'warning' : 'default'
            "
            :caption="`${data.kpi.cancelled_count} 条取消需求`"
          />
        </MetricGrid>
        <p class="note">
          节省按需求人自报的「原流程单次耗时 ×
          每周期频次」从验收完成日折算至今；一次性需求只计一次。投入只认已登记工时，未登记按
          0 计并单独标注，不拿预计工时冒充。亏损与未见效照列 ——
          这份账宁可少报，不虚报。
        </p>
        <h3 class="section-title">效益榜（{{ data.items.length }} 条）</h3>
        <el-table :data="data.items" row-key="id" aria-label="投入产出效益榜">
          <el-table-column label="需求" min-width="240"
            ><template #default="{ row }"
              >DW-{{ row.id }} · {{ row.title }}</template
            ></el-table-column
          >
          <el-table-column prop="requester_name" label="需求人" width="100" />
          <el-table-column label="周期×频次" width="120"
            ><template #default="{ row }"
              >{{ cycles[row.cycle] || row.cycle }} ×
              {{ row.frequency }}</template
            ></el-table-column
          >
          <el-table-column label="原单次耗时(h)" align="right" width="130"
            ><template #default="{ row }">{{
              row.baseline_hours
            }}</template></el-table-column
          >
          <el-table-column label="验收时间" width="155"
            ><template #default="{ row }">{{
              formatTime(row.completed_at)
            }}</template></el-table-column
          >
          <el-table-column label="累计节省(h)" align="right" width="120"
            ><template #default="{ row }">{{
              row.saved_hours
            }}</template></el-table-column
          >
          <el-table-column label="实际投入(h)" align="right" width="120"
            ><template #default="{ row }"
              >{{ row.invested_hours
              }}<el-tag
                v-if="row.unlogged"
                size="small"
                type="warning"
                effect="plain"
                class="unlogged-tag"
                >未登记</el-tag
              ></template
            ></el-table-column
          >
          <el-table-column label="净收益(h)" align="right" width="110"
            ><template #default="{ row }"
              ><span :class="{ negative: row.net_hours < 0 }">{{
                row.net_hours
              }}</span></template
            ></el-table-column
          >
          <template #empty
            ><EmptyState
              title="暂无可估算的已验收需求"
              description="需求验收且填写了原流程单次耗时后，会自动进入效益核算。"
          /></template>
        </el-table>
        <template v-if="losing.length">
          <h3 class="section-title">
            尚未回本（{{ losing.length }} 条，已含在效益榜中）
          </h3>
          <p class="note">
            投入大于当前累计节省。周期性需求会随运行时间逐步回本；一次性需求若长期为负，说明这笔投入没有换回等量人时。
          </p>
        </template>
        <template v-if="data.unmeasured.length">
          <h3 class="section-title">
            无法估算（{{ data.unmeasured.length }} 条）
          </h3>
          <p class="note">
            已验收但提交时没填「原流程单次耗时」，节省无法核算，不计入合计。历史归档需求已锁定不再补填
            —— 账从必填规则启用（2026-09-22）起算，此清单如实保留。
          </p>
          <el-table
            :data="data.unmeasured"
            row-key="id"
            aria-label="无法估算需求"
          >
            <el-table-column label="需求" min-width="240"
              ><template #default="{ row }"
                >DW-{{ row.id }} · {{ row.title }}</template
              ></el-table-column
            >
            <el-table-column prop="requester_name" label="需求人" width="100" />
            <el-table-column label="验收时间" width="155"
              ><template #default="{ row }">{{
                formatTime(row.completed_at)
              }}</template></el-table-column
            >
            <el-table-column label="实际投入(h)" align="right" width="120"
              ><template #default="{ row }">{{
                row.invested_hours
              }}</template></el-table-column
            >
          </el-table>
        </template>
        <template v-if="data.cancelled.length">
          <h3 class="section-title">
            已取消（{{ data.cancelled.length }} 条 · 沉没投入
            {{ data.kpi.invested_hours_cancelled }}h）
          </h3>
          <el-table
            :data="data.cancelled"
            row-key="id"
            aria-label="已取消需求投入"
          >
            <el-table-column label="需求" min-width="240"
              ><template #default="{ row }"
                >DW-{{ row.id }} · {{ row.title }}</template
              ></el-table-column
            >
            <el-table-column prop="requester_name" label="需求人" width="100" />
            <el-table-column label="实际投入(h)" align="right" width="120"
              ><template #default="{ row }">{{
                row.invested_hours
              }}</template></el-table-column
            >
          </el-table>
        </template>
      </template>
    </div>
  </section>
</template>

<style scoped lang="scss">
.roi-report {
  min-width: 0;
  font-size: var(--text-base);
  color: var(--ink-body);
}
.filters {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12px;
  margin: 16px 0;
}
.note {
  color: var(--ink-muted);
  line-height: 1.7;
  margin: 12px 0;
}
.as-of {
  margin: 0;
}
.section-title {
  font-size: 15px;
  font-weight: 600;
  color: var(--ink-strong);
  margin: 20px 0 8px;
}
.negative {
  color: var(--danger);
  font-weight: 600;
}
.unlogged-tag {
  margin-left: 6px;
}
:deep(.el-table),
:deep(.el-button) {
  font-size: var(--text-base);
}
</style>
