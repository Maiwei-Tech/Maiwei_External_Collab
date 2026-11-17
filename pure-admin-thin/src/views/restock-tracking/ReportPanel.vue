<script setup lang="ts">
import { onBeforeUnmount, onMounted, reactive, ref } from "vue";
import { useRouter } from "vue-router";
import SectionCard from "@/components/portal/SectionCard.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import MetricGrid from "@/components/portal/MetricGrid.vue";
import MetricCard from "@/components/portal/MetricCard.vue";
import SegmentedControl from "@/components/portal/SegmentedControl.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import ReminderPanel from "./ReminderPanel.vue";
import { todayInShanghai } from "./decision";
import { trackingReadError } from "./copy";
import {
  fetchRestockReport,
  exportRestockReport,
  type RestockReport
} from "@/api/restock-reports";

const props = defineProps<{
  stores: string[];
  owners: string[];
  initialStore?: string;
  initialOwner?: string;
}>();
const emit = defineEmits<{ close: [] }>();
const router = useRouter();
const tab = ref("report");
const query = reactive({
  store: props.initialStore || "",
  owner: props.initialOwner || "",
  block: "",
  page: 1
});
const range = ref<string[]>([]);
const result = ref<RestockReport | null>(null);
const busy = ref(false);
const exporting = ref(false);
const error = ref("");
let generation = 0;
let alive = true;
const formatTime = (v: string | null) =>
  v?.replace("T", " ").slice(0, 16) || "未记录";
const params = () => ({
  ...query,
  start: range.value?.[0],
  end: range.value?.[1]
});

async function load(reset = true) {
  if (reset) query.page = 1;
  const version = ++generation;
  busy.value = true;
  error.value = "";
  result.value = null;
  try {
    const data = await fetchRestockReport(params());
    if (alive && version === generation) result.value = data;
  } catch (e: any) {
    if (alive && version === generation)
      error.value = trackingReadError(e, "报表");
  } finally {
    if (alive && version === generation) busy.value = false;
  }
}
async function download() {
  exporting.value = true;
  error.value = "";
  try {
    const blob = await exportRestockReport({
      store: query.store,
      owner: query.owner,
      block: query.block
    });
    if (!alive) return;
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `备货卡点-${todayInShanghai()}.csv`;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  } catch {
    if (alive) error.value = "导出失败，请重新查询后再试";
  } finally {
    exporting.value = false;
  }
}
function openTask(id: number) {
  emit("close");
  void router.push({
    path: "/restock-tracking/index",
    query: {
      taskId: id,
      store: query.store || undefined,
      owner: query.owner || undefined
    }
  });
}
function chooseBlock(key: string) {
  query.block = query.block === key ? "" : key;
  void load();
}
onMounted(() => load());
onBeforeUnmount(() => {
  alive = false;
  generation++;
});
</script>

<template>
  <el-drawer
    :model-value="true"
    class="studio-drawer"
    title="备货卡点报表与自动提醒"
    size="90%"
    append-to-body
    @close="emit('close')"
  >
    <div class="report-content">
      <SegmentedControl
        v-model="tab"
        :options="[
          { label: '卡点报表', value: 'report' },
          { label: '自动提醒', value: 'reminders' }
        ]"
        aria-label="报表与提醒"
      />
      <ReminderPanel v-if="tab === 'reminders'" />
      <template v-else>
        <p class="explanation">
          先看哪些环节需要跟进，再看店铺和负责人；在商品清单点“查看任务”即可处理。下方日期只影响历史趋势，当前卡点始终显示最新任务。
        </p>
        <el-form
          class="report-filters"
          inline
          label-position="top"
          @submit.prevent="load()"
        >
          <el-form-item label="店铺"
            ><el-select
              v-model="query.store"
              clearable
              filterable
              placeholder="全部授权店铺"
              :disabled="busy"
              @change="load()"
              ><el-option
                v-for="s in stores"
                :key="s"
                :label="s"
                :value="s" /></el-select
          ></el-form-item>
          <el-form-item label="负责人"
            ><el-select
              v-model="query.owner"
              clearable
              filterable
              placeholder="全部可见负责人"
              :disabled="busy"
              @change="load()"
              ><el-option
                v-for="o in owners"
                :key="o"
                :label="o"
                :value="o" /></el-select
          ></el-form-item>
          <el-form-item label="历史趋势日期（默认近14天）"
            ><el-date-picker
              v-model="range"
              type="daterange"
              value-format="YYYY-MM-DD"
              :disabled="busy"
              start-placeholder="开始日期"
              end-placeholder="结束日期"
              @change="load()"
          /></el-form-item>
          <el-form-item label="查询"
            ><el-button :loading="busy" @click="load()"
              >刷新报表</el-button
            ></el-form-item
          >
        </el-form>
        <NoticeBar v-if="error" tone="danger" :title="error" />
        <p v-if="busy" role="status">正在读取报表…</p>
        <template v-if="result">
          <NoticeBar
            v-if="!result.fresh"
            title="任务数据尚未更新到今天"
            :description="`当前展示 ${result.snapshotDate || '未取得'} 的业务证据；当天数据更新成功前不会发送自动提醒。`"
          />
          <p class="explanation">
            建议数据日期 {{ result.snapshotDate || "未记录" }} · 任务更新于
            {{ formatTime(result.updatedAt) }} · 处理期限核对时间
            {{ formatTime(result.asOf) }}
          </p>
          <MetricGrid :cols="3"
            ><MetricCard
              label="未关闭任务"
              :value="result.totalOpen" /><MetricCard
              label="需要跟进的任务"
              :value="result.totalBlocked"
              tone="warning"
              caption="任务去重计数；同一任务可有多个卡点" /><MetricCard
              label="其中处理逾期"
              :value="result.overdue"
              tone="danger"
              caption="运营、采购下单或发货审批超过期限"
          /></MetricGrid>
          <SectionCard
            title="卡在哪个环节"
            subtitle="同一任务可计入多个卡点；点击筛选明细；到货待核实不代表已确认延误"
          >
            <div class="block-buttons">
              <el-button
                v-for="b in result.blocks"
                :key="b.key"
                :type="query.block === b.key ? 'primary' : 'default'"
                @click="chooseBlock(b.key)"
                >{{ b.label }} {{ b.count }}</el-button
              ><el-button v-if="query.block" @click="chooseBlock(query.block)"
                >显示全部卡点</el-button
              >
            </div>
          </SectionCard>
          <SectionCard
            title="按店铺和负责人汇总"
            subtitle="统计上方店铺和负责人范围，不随卡点按钮缩小"
            flush
          >
            <el-table
              :data="result.groups"
              class="studio-table"
              max-height="320"
              ><el-table-column
                prop="store"
                label="店铺"
                min-width="120"
              /><el-table-column
                prop="owner"
                label="负责人"
                min-width="100"
              /><el-table-column
                prop="open"
                label="未关闭"
                width="100"
              /><el-table-column
                prop="blocked"
                label="需跟进"
                width="100"
              /><el-table-column label="各项卡点" min-width="300"
                ><template #default="{ row }">{{
                  result.blocks
                    .filter(b => row.byBlock[b.key])
                    .map(b => `${b.label} ${row.byBlock[b.key]}条`)
                    .join("；") || "暂无上述卡点"
                }}</template></el-table-column
              ></el-table
            >
          </SectionCard>
          <SectionCard
            title="需要跟进的商品"
            :subtitle="`当前筛选 ${result.total} 条`"
            flush
          >
            <template #extra
              ><el-button
                :loading="exporting"
                :disabled="!result.total"
                @click="download"
                >导出当前卡点清单</el-button
              ></template
            >
            <el-table :data="result.items" class="studio-table"
              ><el-table-column label="商品" min-width="240"
                ><template #default="{ row }"
                  ><span>{{ row.productName }}</span>
                  <p class="explanation">
                    {{ row.asin }} · {{ row.sellerSku }}
                  </p></template
                ></el-table-column
              ><el-table-column
                prop="store"
                label="店铺"
                min-width="115"
              /><el-table-column
                prop="owner"
                label="负责人"
                min-width="100"
              /><el-table-column label="当前卡点" min-width="170"
                ><template #default="{ row }"
                  ><div v-if="row.blockers?.length" class="report-blockers">
                    <StatusBadge
                      v-for="b in row.blockers"
                      :key="b.key"
                      :tone="b.overdue ? 'danger' : 'warning'"
                      >{{ b.label }}</StatusBadge
                    >
                  </div>
                  <StatusBadge
                    v-else
                    :tone="row.overdue ? 'danger' : 'warning'"
                    >{{ row.blockLabel }}</StatusBadge
                  ></template
                ></el-table-column
              ><el-table-column
                :label="query.block ? '本卡点处理期限' : '优先事项处理期限'"
                min-width="160"
                ><template #default="{ row }">{{
                  row.dueAt ? formatTime(row.dueAt) : "未设固定期限"
                }}</template></el-table-column
              ><el-table-column label="操作" width="120"
                ><template #default="{ row }"
                  ><el-button link type="primary" @click="openTask(row.taskId)"
                    >查看任务</el-button
                  ></template
                ></el-table-column
              ><template #empty>当前条件下没有上述卡点</template></el-table
            >
            <template #footer
              ><el-pagination
                v-model:current-page="query.page"
                :page-size="30"
                :total="result.total"
                layout="prev, pager, next, total"
                @current-change="load(false)"
            /></template>
          </SectionCard>
          <SectionCard
            title="每日任务趋势"
            subtitle="保留每天任务更新完成时的统计；未取得数据的日期留空，不当成0。历史值不会随今天的处理而改变。"
            flush
          >
            <el-table :data="result.trend" class="studio-table" max-height="320"
              ><el-table-column prop="date" label="日期" /><el-table-column
                label="未关闭任务"
                ><template #default="{ row }">{{
                  row.open ?? "未取得数据"
                }}</template></el-table-column
              ><el-table-column label="其中处理逾期"
                ><template #default="{ row }">{{
                  row.overdue ?? "未取得数据"
                }}</template></el-table-column
              ></el-table
            >
          </SectionCard>
        </template>
      </template>
    </div>
  </el-drawer>
</template>

<style scoped lang="scss">
.report-blockers {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.report-content {
  display: flex;
  flex-direction: column;
  gap: 16px;
  font-size: var(--text-reading);
  color: var(--ink-body);
}

.explanation {
  margin: 4px 0;
  line-height: 1.7;
  color: var(--ink-muted);
  overflow-wrap: anywhere;
}

.block-buttons {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.block-buttons .el-button {
  margin: 0;
}

:deep(.el-form-item__label),
:deep(.el-table) {
  font-size: var(--text-reading);
}

.report-filters :deep(.el-select) {
  width: 180px;
}

@media (width <= 600px) {
  .report-filters :deep(.el-form-item) {
    display: block;
    margin-right: 0;
  }

  .report-filters :deep(.el-date-editor),
  .report-filters :deep(.el-select) {
    width: 100%;
  }
}
</style>
