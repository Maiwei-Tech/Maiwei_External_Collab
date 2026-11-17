<script setup lang="ts">
import type { WeeklyReport } from "@/api/listing-weekly";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import { comparison, formatTime, statusNames, tone } from "./format";
defineProps<{ report: WeeklyReport }>();
</script>
<template>
  <div class="report-detail">
    <div class="periods">
      <span
        ><strong>监测周：</strong>{{ report.week_start }} 至
        {{ report.week_end }}</span
      >
      <span
        ><strong>对比周：</strong>{{ report.baseline_start }} 至
        {{ report.baseline_end }}</span
      >
    </div>
    <p class="detail-caption">
      指标按「对比周 → 监测周」展示；共核查
      {{ report.checked_count ?? "尚未完成" }} 条，
      {{ report.comparable_count ?? "尚未完成" }} 条访客数据完整，
      {{ report.gap_count }} 条缺失。
      {{
        report.sales_scope === "pan_eu"
          ? "销量及访客按泛欧关联站点汇总（不含英国）。"
          : ""
      }}
    </p>
    <NoticeBar
      v-if="!report.reports_complete || report.missing_days?.length"
      tone="warning"
      title="部分数据尚未齐备，以下分析仅供核查"
      :description="
        report.missing_days?.length
          ? `销量缺失日期：${report.missing_days.join('、')}`
          : '具体缺失站点、周日期和原因见下方报表进度。'
      "
    />
    <el-table
      v-if="report.alerts?.length"
      :data="report.alerts"
      class="studio-table"
      aria-label="Listing异常明细"
    >
      <el-table-column prop="asin" label="ASIN" width="125" />
      <el-table-column label="异常" min-width="140"
        ><template #default="{ row }">{{
          row.flags.join(" / ")
        }}</template></el-table-column
      >
      <el-table-column label="销量（件）" min-width="135" align="right"
        ><template #default="{ row }">{{
          comparison(row.previous_units, row.units)
        }}</template></el-table-column
      >
      <el-table-column label="访客" min-width="135" align="right"
        ><template #default="{ row }">{{
          comparison(row.previous_sessions, row.sessions)
        }}</template></el-table-column
      >
      <el-table-column label="件数 / 访客" min-width="145" align="right"
        ><template #default="{ row }">{{
          comparison(row.previous_unit_session_pct, row.unit_session_pct, "%")
        }}</template></el-table-column
      >
      <el-table-column label="核查建议" min-width="320"
        ><template #default="{ row }">
          <div class="reading-text">{{ row.advice }}</div>
          <details v-if="row.sorftime?.available" class="market-evidence">
            <summary>
              市场词参考 · {{ row.sorftime.market }} ·
              {{ row.sorftime.fetchedAt }}
            </summary>
            <div v-for="term in row.sorftime.keywords" :key="term.keyword">
              {{ term.keyword }}：月搜索量
              {{ term.monthlySearchVolume ?? "未知"
              }}<span v-if="term.organicPosition"
                >，自然位次 {{ term.organicPosition }}</span
              >
            </div>
            <p>采集时点的市场参考；单次排名不代表两周变化。</p>
          </details>
        </template></el-table-column
      >
    </el-table>
    <p v-else class="detail-caption">
      {{
        report.status === "no_alerts"
          ? "未发现触发提醒阈值的异常。"
          : "暂无异常明细；请结合当前数据进度判断。"
      }}
    </p>
    <details v-if="report.traffic_gaps?.length" class="evidence-block">
      <summary>ASIN 数据缺口 · {{ report.traffic_gaps.length }} 条</summary>
      <p class="detail-caption">
        缺数不按零计算；以下 ASIN 不判断访客和转化变化，其他有效明细继续分析。
      </p>
      <el-table :data="report.traffic_gaps" class="studio-table">
        <el-table-column prop="asin" label="ASIN" width="130" />
        <el-table-column label="缺失日期及原因"
          ><template #default="{ row }"
            ><div
              v-for="(gap, index) in row.periods"
              :key="index"
              class="reading-text"
            >
              {{ gap.shop }} · {{ gap.week_start }} 起的一周：{{ gap.reason }}
            </div></template
          ></el-table-column
        >
      </el-table>
    </details>
    <details class="evidence-block" :open="!report.reports_complete">
      <summary>
        访客报表进度 ·
        {{ report.traffic?.filter(t => t.status === "complete").length ?? 0 }} /
        {{ report.traffic?.length ?? 0 }} 份齐备
      </summary>
      <el-table :data="report.traffic" class="studio-table">
        <el-table-column prop="shop" label="站点" width="110" />
        <el-table-column label="报表日期" min-width="220"
          ><template #default="{ row }"
            >{{ row.week_start }} 至 {{ row.week_end }}</template
          ></el-table-column
        >
        <el-table-column label="状态" min-width="120"
          ><template #default="{ row }"
            ><StatusBadge :tone="tone(row.status)">{{
              statusNames[row.status] || row.status
            }}</StatusBadge></template
          ></el-table-column
        >
        <el-table-column label="原因 / 后续安排" min-width="280"
          ><template #default="{ row }"
            >{{
              row.problem ||
              (row.status === "complete"
                ? "完整7天报表已取得"
                : "等待获取完整报表")
            }}
            <div v-if="row.next_attempt_at" class="detail-caption">
              下次尝试不早于 {{ formatTime(row.next_attempt_at) }}
            </div></template
          ></el-table-column
        >
      </el-table>
    </details>
    <details class="evidence-block" :open="Boolean(report.deliveries?.length)">
      <summary>飞书发送记录 · {{ report.deliveries?.length ?? 0 }} 条</summary>
      <p v-if="!report.deliveries?.length" class="detail-caption">
        尚无发送记录。数据未齐或没有可发送异常时，不发送消息。
      </p>
      <el-table v-else :data="report.deliveries" class="studio-table">
        <el-table-column prop="person" label="收件运营" width="120" />
        <el-table-column label="状态" min-width="135"
          ><template #default="{ row }"
            ><StatusBadge :tone="tone(row.status)">{{
              statusNames[row.status] || row.status
            }}</StatusBadge></template
          ></el-table-column
        >
        <el-table-column prop="message_id" label="消息编号" min-width="280" />
        <el-table-column label="更新时间（北京时间）" min-width="195"
          ><template #default="{ row }">{{
            formatTime(row.updated_at)
          }}</template></el-table-column
        >
        <el-table-column prop="problem" label="说明" min-width="200" />
      </el-table>
    </details>
  </div>
</template>
<style scoped lang="scss">
.report-detail {
  padding: 20px;
  background: var(--surface-sunken);
  font-size: var(--text-base);
  color: var(--ink-body);
}
.periods {
  display: flex;
  flex-wrap: wrap;
  gap: 12px 28px;
}
.detail-caption {
  margin: 12px 0;
  color: var(--ink-muted);
  font-size: var(--text-reading);
  line-height: 1.7;
}
.reading-text {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  line-height: 1.7;
}
.evidence-block {
  margin-top: 20px;
  padding-top: 16px;
  border-top: 1px solid var(--line);
}
summary {
  padding-bottom: 12px;
  color: var(--ink-strong);
  cursor: pointer;
  font-size: var(--text-base);
}
.market-evidence {
  margin-top: 12px;
  font-size: var(--text-reading);
}
</style>
