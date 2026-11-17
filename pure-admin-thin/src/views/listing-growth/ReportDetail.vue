<script setup lang="ts">
import type { GrowthReport } from "@/api/listing-growth";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import DeltaBadge from "@/components/portal/DeltaBadge.vue";
import { formatTime, statusNames, tone } from "./format";
defineProps<{ report: GrowthReport }>();
</script>
<template>
  <div class="report-detail">
    <div class="periods">
      <span
        ><strong>前期：</strong>{{ report.previous_start }} 至
        {{ report.previous_end }}</span
      >
      <span
        ><strong>最近一周：</strong>{{ report.current_start }} 至
        {{ report.current_end }}</span
      >
    </div>
    <p class="detail-caption">
      共核查 {{ report.checked_count ?? "—" }} 个 ASIN，命中
      {{ report.alert_count ?? "—" }} 个； 大小类排名齐全
      {{ report.rank_complete_count }} 个，未齐
      {{ report.rank_missing_count }} 个。 按新增件数排序，销量单位为件。
    </p>
    <NoticeBar v-if="report.problem" tone="warning" :title="report.problem" />
    <NoticeBar
      v-if="report.rank_missing_count"
      tone="warning"
      title="部分产品排名尚未获取完整"
      description="销量增长结果仍有效，缺少的排名与原因逐条列在下方，不影响销量提醒。"
    />
    <el-table
      v-if="report.alerts?.length"
      :data="report.alerts"
      class="studio-table"
      aria-label="销量增长产品明细"
    >
      <el-table-column label="ASIN" width="140">
        <template #default="{ row }">
          <router-link
            class="product-link"
            :to="{
              path: '/amz/restock-workbench',
              query: {
                state: 'all',
                workspace: 'business',
                shop: report.shop,
                search: row.asin
              }
            }"
            >{{ row.asin }}</router-link
          >
        </template>
      </el-table-column>
      <el-table-column label="前期 → 最近一周" min-width="145" align="right">
        <template #default="{ row }"
          >{{ row.previous_units.toLocaleString("zh-CN") }} →
          <strong>{{ row.units.toLocaleString("zh-CN") }}</strong></template
        >
      </el-table-column>
      <el-table-column label="达到前期 / 新增" min-width="150" align="right">
        <template #default="{ row }"
          ><div class="growth-metrics">
            <span>{{ row.multiple.toFixed(2) }} 倍</span
            ><DeltaBadge :value="row.increase" unit="件" :digits="0" /></div
        ></template>
      </el-table-column>
      <el-table-column
        v-for="kind in ['大类', '子类']"
        :key="kind"
        :label="`${kind}排名（${report.market || '本站'}）`"
        min-width="220"
      >
        <template #default="{ row }">
          <div
            v-for="(rank, index) in row.ranking.ranks.filter(
              r => r.kind === kind
            )"
            :key="index"
            class="rank-line"
          >
            {{ rank.category }}
            <strong>#{{ rank.value.toLocaleString("zh-CN") }}</strong>
          </div>
          <span
            v-if="!row.ranking.ranks.some(r => r.kind === kind)"
            class="muted"
            >暂未获取</span
          >
        </template>
      </el-table-column>
      <el-table-column label="排名获取情况" min-width="230">
        <template #default="{ row }">
          <StatusBadge :tone="row.ranking.complete ? 'success' : 'warning'">{{
            row.ranking.complete ? "大小类齐全" : "排名未齐"
          }}</StatusBadge>
          <div v-if="row.ranking.reason" class="rank-line">
            {{ row.ranking.reason }}
          </div>
          <div class="muted">{{ formatTime(row.ranking.as_of) }}</div>
        </template>
      </el-table-column>
    </el-table>
    <p v-else class="detail-caption">
      {{
        report.status === "no_alerts"
          ? "本次没有满足前期至少5件、最近一周达到2倍条件的产品。"
          : "当前没有可展示的增长产品明细，请查看扫描及发送状态。"
      }}
    </p>
    <p class="detail-caption">
      排名为获取时点的本站快照，不代表两周排名变化；所有时间均为北京时间。
    </p>
    <details
      v-if="
        report.verified_zero_days?.length ||
        report.missing_days?.length ||
        report.invalid_asins?.length
      "
      class="coverage"
    >
      <summary>销量核查说明</summary>
      <p v-if="report.verified_zero_days?.length">
        已核实为零销量、正常计入的日期：{{
          report.verified_zero_days.join("、")
        }}
      </p>
      <p v-if="report.missing_days?.length">
        仍需核实的日期：{{
          report.missing_days.join("、")
        }}。原因见本店扫描提示。
      </p>
      <p v-if="report.invalid_asins?.length">
        销量值异常、未参与比较的 ASIN：{{ report.invalid_asins.join("、") }}
      </p>
    </details>
    <h3 class="detail-title">雅典娜发送记录</h3>
    <el-table
      v-if="report.deliveries?.length"
      :data="report.deliveries"
      class="studio-table"
      aria-label="增长提醒发送记录"
    >
      <el-table-column prop="person" label="收件运营" min-width="110" />
      <el-table-column label="状态" min-width="140"
        ><template #default="{ row }"
          ><StatusBadge :tone="tone(row.status)">{{
            statusNames[row.status] || row.status
          }}</StatusBadge></template
        ></el-table-column
      >
      <el-table-column label="消息编号" min-width="220"
        ><template #default="{ row }"
          ><span class="receipt">{{
            row.message_id || "尚未取得"
          }}</span></template
        ></el-table-column
      >
      <el-table-column label="说明" min-width="230"
        ><template #default="{ row }">{{
          row.problem || (row.status === "sent" ? "已发送并回读核验成功" : "—")
        }}</template></el-table-column
      >
      <el-table-column label="更新时间（北京时间）" min-width="190"
        ><template #default="{ row }">{{
          formatTime(row.updated_at)
        }}</template></el-table-column
      >
    </el-table>
    <p v-else class="detail-caption">
      {{
        report.status === "no_alerts"
          ? "没有翻倍产品，无需发送。"
          : "尚无发送记录。"
      }}
    </p>
  </div>
</template>
<style scoped lang="scss">
.report-detail {
  display: grid;
  gap: 12px;
  min-width: 0;
  padding: 20px;
  color: var(--ink-body);
  background: var(--surface-sunken);
  font-size: var(--text-reading);
}
.periods {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 24px;
}
.detail-caption {
  margin: 0;
  color: var(--ink-muted);
  line-height: 1.7;
}
.muted {
  color: var(--ink-muted);
  font-size: var(--text-reading);
}
.rank-line {
  overflow-wrap: anywhere;
  line-height: 1.6;
}
.growth-metrics {
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 8px;
  align-items: center;
}
.product-link {
  color: var(--ink-body);
  text-decoration: underline;
  text-underline-offset: 3px;
}
.product-link:hover {
  color: var(--ink-strong);
}
.detail-title {
  margin: 8px 0 0;
  font-size: var(--text-base);
  font-weight: 600;
}
.coverage {
  line-height: 1.7;
  overflow-wrap: anywhere;
}
.coverage summary {
  cursor: pointer;
}
.receipt {
  font-family: var(--font-mono);
  overflow-wrap: anywhere;
}
</style>
