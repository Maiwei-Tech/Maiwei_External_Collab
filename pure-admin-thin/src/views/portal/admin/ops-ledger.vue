<script setup lang="ts">
import { onMounted, ref } from "vue";
import { ElMessage } from "element-plus";
import { useRenderIcon } from "@/components/ReIcon/src/hooks";
import PageHeader from "@/components/portal/PageHeader.vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import MetricGrid from "@/components/portal/MetricGrid.vue";
import MetricCard from "@/components/portal/MetricCard.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import {
  getLedgerSummary,
  getLedgerTickets,
  runLedgerCollect,
  type LedgerSummary,
  type LedgerTicket
} from "@/api/ops-ledger";

defineOptions({ name: "AdminOpsLedger" });

const IconCollect = useRenderIcon("ph/download-simple");
const IconRefresh = useRenderIcon("ph/arrow-clockwise");

const summary = ref<LedgerSummary | null>(null);
const tickets = ref<LedgerTicket[]>([]);
const loading = ref(false),
  collecting = ref(false),
  error = ref("");
const statusLabels: Record<string, string> = {
  pending: "未响应",
  acknowledged: "已表态",
  acted: "已行动"
};
const statusTypes: Record<string, "danger" | "warning" | "success"> = {
  pending: "danger",
  acknowledged: "warning",
  acted: "success"
};
function pctOf(part: number, total: number): string {
  return total ? `${Math.round((part / total) * 100)}%` : "—";
}
async function load(weekStart?: string) {
  loading.value = true;
  error.value = "";
  try {
    summary.value = await getLedgerSummary(weekStart);
    tickets.value = (
      await getLedgerTickets(summary.value.week_start ?? undefined)
    ).items;
  } catch (e: any) {
    error.value =
      e?.response?.data?.detail || e?.message || "加载失败，请稍后重试";
  } finally {
    loading.value = false;
  }
}
async function collectNow() {
  collecting.value = true;
  try {
    const result = await runLedgerCollect();
    ElMessage.success(
      `采集完成：铺货预警 ${result.puhuo_watch} 条 · 备货 ${result.restock} 条`
    );
    await load(result.week_start);
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || "采集失败，查看后端日志");
  } finally {
    collecting.value = false;
  }
}
onMounted(() => load());
</script>

<template>
  <div class="ops-ledger">
    <PageHeader
      title="响应账本"
      :subtitle="`洞察 → 行动追踪 · 周（${summary?.week_start || '—'}） · 铺货预警 + 备货两源`"
      icon="ri/list-check-2"
    >
      <el-button
        class="studio-ghost"
        :icon="IconCollect"
        :loading="collecting"
        @click="collectNow"
      >
        立即采集
      </el-button>
      <el-button
        class="studio-ghost"
        :icon="IconRefresh"
        :loading="loading"
        @click="load()"
      >
        刷新
      </el-button>
    </PageHeader>
    <NoticeBar v-if="error" class="ol-notice" tone="danger" :title="error" />

    <!-- 首次加载出同形状占位;之后刷新时旧内容置灰 + inert,不盖遮罩 -->
    <div v-if="loading && !summary" class="ol-skeleton" aria-hidden="true">
      <div class="ol-sk-metrics">
        <div v-for="i in 5" :key="i" class="ol-sk-card">
          <span class="motion-skeleton" style="width: 50%; height: 13px" />
          <span class="motion-skeleton" style="width: 34%; height: 24px" />
        </div>
      </div>
      <div class="ol-sk-rows">
        <span
          v-for="i in 5"
          :key="i"
          class="motion-skeleton"
          :style="{ width: `${60 + ((i * 13) % 35)}%`, height: '13px' }"
        />
      </div>
    </div>
    <div
      v-else
      :class="['ol-body', { 'is-refreshing': loading }]"
      :inert="loading || !!error"
    >
      <template v-if="summary">
        <EmptyState
          v-if="!summary.week_start"
          icon="ri/list-check-2"
          title="还没有任何工单"
          description="点右上角「立即采集」生成本周第一份账本；生产环境由每日 08:40 定时任务自动采集。"
        />
        <template v-else>
          <MetricGrid>
            <MetricCard
              label="发出工单"
              :value="summary.kpi.issued"
              unit="条"
            />
            <MetricCard
              label="已行动（数据/留痕侦测）"
              :value="summary.kpi.acted"
              :caption="pctOf(summary.kpi.acted, summary.kpi.issued)"
              :tone="summary.kpi.acted ? 'success' : 'default'"
            />
            <MetricCard
              label="仅表态"
              :value="summary.kpi.acknowledged"
              :tone="summary.kpi.acknowledged ? 'warning' : 'default'"
            />
            <MetricCard
              label="未响应"
              :value="summary.kpi.pending"
              :tone="summary.kpi.pending ? 'warning' : 'default'"
            />
            <MetricCard
              label="逾期"
              :value="summary.kpi.overdue"
              :tone="summary.kpi.overdue ? 'danger' : 'default'"
            />
          </MetricGrid>

          <SectionCard
            v-if="summary.sources.length"
            title="来源"
            flush
            class="ol-card"
          >
            <div
              v-for="s in summary.sources"
              :key="s.source"
              class="source-row"
            >
              <span class="source-name">{{ s.label }}</span>
              <span class="source-count">{{ s.issued }} 条</span>
              <span class="source-bar" aria-hidden="true">
                <span
                  class="seg acted"
                  :style="{ width: pctOf(s.acted, s.issued) }"
                />
                <span
                  class="seg ack"
                  :style="{ width: pctOf(s.acknowledged, s.issued) }"
                />
                <span
                  class="seg pending"
                  :style="{ width: pctOf(s.pending, s.issued) }"
                />
              </span>
              <span class="source-detail">
                <span class="sd-item"
                  ><i class="dot acted" />行动 {{ s.acted }}</span
                >
                <span class="sd-item"
                  ><i class="dot ack" />表态 {{ s.acknowledged }}</span
                >
                <span class="sd-item"
                  ><i class="dot pending" />未响应 {{ s.pending }}</span
                >
                <span class="sd-item">逾期 {{ s.overdue }}</span>
              </span>
            </div>
          </SectionCard>

          <NoticeBar
            v-if="summary.overdue.length"
            class="ol-overdue"
            tone="danger"
            title="逾期集中"
          >
            {{
              summary.overdue
                .slice(0, 5)
                .map(
                  o =>
                    `${o.object}（${o.source}·超 ${o.days_over} 天，责任 ${o.owner}）`
                )
                .join("；")
            }}{{ summary.overdue.length > 5 ? " 等" : "" }}
          </NoticeBar>

          <SectionCard
            title="工单明细"
            :subtitle="`${tickets.length} 条`"
            flush
            class="ol-card"
          >
            <el-table
              :data="tickets"
              row-key="id"
              class="studio-table"
              aria-label="响应工单明细"
            >
              <el-table-column prop="source_label" label="来源" width="100" />
              <el-table-column prop="object" label="对象" width="110" />
              <el-table-column prop="owner" label="责任人" width="110" />
              <el-table-column label="状态" width="100"
                ><template #default="{ row }"
                  ><StatusBadge :tone="statusTypes[row.status]">{{
                    statusLabels[row.status]
                  }}</StatusBadge></template
                ></el-table-column
              >
              <el-table-column label="发出 / 截止" min-width="200"
                ><template #default="{ row }"
                  ><span class="num"
                    >{{ row.issued_at.slice(0, 16).replace("T", " ") }} →
                    {{ row.deadline_at.slice(0, 10) }}</span
                  ></template
                ></el-table-column
              >
              <el-table-column
                prop="response_note"
                label="响应侦测"
                min-width="240"
              />
              <el-table-column label="依据" min-width="220"
                ><template #default="{ row }"
                  ><span class="evidence">{{
                    row.evidence
                      ? Object.entries(row.evidence)
                          .filter(([k]) => k !== "talking_point")
                          .map(([k, v]) => `${k}:${v}`)
                          .join(" ")
                      : "—"
                  }}</span></template
                ></el-table-column
              >
            </el-table>
            <template #footer>
              <p class="note">
                口径：已行动 =
                系统在业务数据里侦测到真实动作（备货三字段/在途/备货中）或主管谈话留痕；仅表态
                = 只提了计划；逾期 = 截止时仍未响应。本页只读不推送 ——
                逾期升级与周一飞书账本属 P2。
              </p>
            </template>
          </SectionCard>
        </template>
      </template>
    </div>
  </div>
</template>

<style scoped lang="scss">
@use "@/style/studio-mixins" as studio;

.ops-ledger {
  box-sizing: border-box;
  width: 100%;
  min-width: 0;
  padding: 0 20px 56px;
  font-size: var(--text-base);
  color: var(--ink-body);
}

.ol-notice {
  margin-bottom: 16px;
}

.ol-body {
  transition: opacity var(--motion-fast) var(--ease-out);

  &.is-refreshing {
    opacity: 0.55;
  }
}

.ol-card,
.ol-overdue {
  margin-top: 16px;
}

.num {
  font-family: var(--font-mono);
  font-variant-numeric: tabular-nums;
}

.note {
  margin: 0;
  font-size: var(--text-reading);
  line-height: 1.7;
  color: var(--ink-muted);
}

/* ---------- 来源:一行一个来源,细线分隔 ---------- */
.source-row {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 12px;
  align-items: center;
  padding: 12px 16px;

  & + & {
    border-top: 1px solid color-mix(in srgb, var(--line) 72%, transparent);
  }
}

.source-name {
  width: 90px;
  font-weight: 500;
  color: var(--ink-strong);
}

.source-count {
  width: 60px;
  font-family: var(--font-mono);
  font-size: var(--text-sm);
  color: var(--ink-muted);
}

/* 条形是实心填充,用点色;说明文字里的圆点对应同一种颜色 */
.source-bar {
  display: inline-flex;
  width: 200px;
  max-width: 100%;
  height: 8px;
  overflow: hidden;
  background: var(--surface-sunken);
  border-radius: var(--radius-pill);

  .seg {
    display: inline-block;
    height: 100%;
  }
}

.acted {
  background: var(--success);
}

.ack {
  background: var(--warning);
}

.pending {
  background: var(--danger);
}

.source-detail {
  display: inline-flex;
  flex-wrap: wrap;
  gap: 2px 12px;
  font-size: var(--text-reading);
  color: var(--ink-muted);
}

.sd-item {
  display: inline-flex;
  gap: 6px;
  align-items: center;
}

.dot {
  flex: none;
  width: 8px;
  height: 8px;
  border-radius: 50%;
}

.evidence {
  font-family: var(--font-mono);
  font-size: var(--text-sm);
  color: var(--ink-muted);
}

/* ---------- 首次加载占位 ---------- */
.ol-sk-metrics {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(160px, 1fr));
  gap: 12px;
}

.ol-sk-card {
  @include studio.card;

  display: grid;
  gap: 10px;
  padding: 14px 16px;
}

.ol-sk-rows {
  @include studio.card;

  display: grid;
  gap: 14px;
  padding: 16px;
  margin-top: 16px;
}

.ol-skeleton .motion-skeleton {
  border-radius: var(--radius-md);
}
</style>
