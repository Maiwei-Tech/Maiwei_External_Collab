<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from "vue";
import { ArrowRight, View } from "@element-plus/icons-vue";
import { getPerformance, type Performance } from "@/api/supply-chain";
import EmptyState from "@/components/portal/EmptyState.vue";
import AssignmentProgress from "./AssignmentProgress.vue";
import {
  approvalTrendDays,
  localToday,
  errorMessage,
  filterPerformanceDetails,
  RequestGate
} from "./logic";
import {
  resolveOutputPeriod,
  summarizeOutput,
  type OutputPeriod
} from "./output-period";
const props = defineProps<{
  revision: number;
  selectedStaff?: number;
  selectedMonth?: string;
  previewStaffIds?: number[];
  initialPeriod?: OutputPeriod;
  initialScrollTop?: number;
  initialWeek?: string;
  initialMode?: "assignments" | "approvals";
}>();
const emit = defineEmits<{
  select: [id: number | undefined];
  open: [id: number];
  loaded: [data: Performance | null];
  monthChange: [month: string];
  preview: [id: number];
}>();
const panel = ref<HTMLElement | null>(null);
const mode = ref(props.initialMode || "assignments");
const weekly = ref<InstanceType<typeof AssignmentProgress>>();
const weeklyWeek = ref(props.initialWeek);
watch(
  () => weekly.value?.week,
  value => {
    if (value) weeklyWeek.value = value;
  }
);
let restoreScroll = true;
const month = ref(props.selectedMonth || localToday().slice(0, 7));
const loadedMonth = ref("");
const data = ref<Performance | null>(null);
const loading = ref(false);
const error = ref("");
const gate = new RequestGate();
const detailUser = ref<number | null>(null);
const open = ref(false);
const page = ref(1);
const includeRevoked = ref(true);
const approvalDay = ref("");
const period = ref<OutputPeriod>(
  props.initialPeriod ||
    (month.value === localToday().slice(0, 7) ? "today" : "month")
);
const todayAnchor = ref(localToday());
const outputRange = computed(() =>
  resolveOutputPeriod(period.value, month.value, todayAnchor.value)
);
const periodLabel = computed(
  () =>
    ({
      today: "今日",
      yesterday: "昨天",
      thisMonth: "本月",
      lastMonth: "上月",
      month: "月度"
    })[period.value]
);
const output = computed(() =>
  summarizeOutput(data.value, loadedMonth.value, outputRange.value)
);
const trendDays = computed(() =>
  approvalTrendDays(month.value, outputRange.value.day || todayAnchor.value)
);
const dailyCounts = computed(() => output.value.dailyCounts);
const details = computed(() =>
  filterPerformanceDetails(
    data.value?.details || [],
    detailUser.value,
    approvalDay.value,
    includeRevoked.value
  )
);
async function load() {
  const request = gate.begin();
  todayAnchor.value = localToday();
  const targetMonth = outputRange.value.month;
  const requestedMonth = month.value;
  data.value = null;
  loadedMonth.value = "";
  emit("loaded", null);
  error.value = "";
  open.value = false;
  approvalDay.value = "";
  if (targetMonth !== requestedMonth) {
    month.value = targetMonth;
    loading.value = true;
    return;
  }
  if (!/^\d{4}-(0[1-9]|1[0-2])$/.test(requestedMonth || "")) {
    loading.value = false;
    return;
  }
  loading.value = true;
  try {
    const result = await getPerformance(requestedMonth, request.signal);
    if (request.current()) {
      data.value = result;
      loadedMonth.value = requestedMonth;
      emit("loaded", result);
      await nextTick();
      if (request.current() && restoreScroll && panel.value) {
        panel.value.scrollTop = props.initialScrollTop || 0;
        restoreScroll = false;
      }
    }
  } catch (e) {
    if (request.current()) error.value = errorMessage(e);
  } finally {
    if (request.current()) loading.value = false;
  }
}
function selectPeriod() {
  const today = localToday();
  const dayChanged = todayAnchor.value !== today;
  todayAnchor.value = today;
  const targetMonth = resolveOutputPeriod(
    period.value,
    month.value,
    today
  ).month;
  if (targetMonth !== month.value) month.value = targetMonth;
  else if (dayChanged) void load();
}
function showDetails(
  userId: number | null = null,
  day = outputRange.value.day
) {
  detailUser.value = userId;
  approvalDay.value = day;
  page.value = 1;
  open.value = true;
}
function openTask(id: number) {
  open.value = false;
  emit("open", id);
}
watch(
  () => props.selectedMonth,
  value => {
    if (!value || value === month.value) return;
    month.value = value;
    period.value = "month";
  }
);
watch(month, value => {
  if (value !== props.selectedMonth) emit("monthChange", value);
});
watch(() => [month.value, props.revision], load, { immediate: true });
watch(period, () => {
  open.value = false;
  approvalDay.value = "";
});
watch(open, value => {
  if (value) mode.value = "approvals";
});
watch(
  () => [includeRevoked.value, approvalDay.value],
  () => {
    page.value = 1;
  }
);
onBeforeUnmount(() => gate.cancel());
defineExpose({ showDetails, period, panel, mode, weeklyWeek });
</script>

<template>
  <aside ref="panel" class="sc-performance">
    <el-radio-group
      v-model="mode"
      aria-label="寻源统计口径"
      class="sc-period-tabs"
    >
      <el-radio-button value="assignments">分配周进度</el-radio-button>
      <el-radio-button value="approvals">审核产出</el-radio-button>
    </el-radio-group>
    <AssignmentProgress
      v-if="mode === 'assignments'"
      ref="weekly"
      :revision="revision"
      :initial-week="weeklyWeek"
      @open="emit('open', $event)"
    />
    <template v-else>
      <div class="sc-performance-heading">
        <h3>
          {{ periodLabel }}审核 · {{ outputRange.day || outputRange.month }}
        </h3>
        <span v-if="data" class="sc-muted">{{ data.items.length }} 人</span>
      </div>
      <el-radio-group
        v-model="period"
        class="sc-period-tabs"
        aria-label="人员产出范围"
        @change="selectPeriod"
      >
        <el-radio-button value="today">今日</el-radio-button>
        <el-radio-button value="yesterday">昨天</el-radio-button>
        <el-radio-button value="thisMonth">本月</el-radio-button>
        <el-radio-button value="lastMonth">上月</el-radio-button>
      </el-radio-group>
      <div class="sc-toolbar sc-performance-caption">
        <span class="sc-muted">{{ outputRange.day || outputRange.month }}</span>
        <span class="sc-muted"
          >{{ periodLabel }}合计审核通过
          <strong class="sc-success sc-mono">{{ output.total ?? "--" }}</strong>
          个 SKU</span
        ><el-button
          text
          :disabled="output.total === null"
          @click="showDetails()"
          >明细</el-button
        >
      </div>
      <el-button v-if="selectedStaff" text @click="emit('select', undefined)"
        >清除员工筛选</el-button
      >
      <el-alert v-if="error" :title="error" type="error" :closable="false"
        ><template #default
          ><el-button text @click="load">重试</el-button></template
        ></el-alert
      >
      <div
        v-loading="loading"
        :inert="loading || !!error"
        class="sc-staff-list"
        :aria-busy="loading"
      >
        <article
          v-for="person in output.items"
          :key="person.user_id"
          :data-staff-id="person.user_id"
          :class="[
            'sc-staff',
            {
              selected: selectedStaff === person.user_id,
              zero: person.approved_period === 0
            }
          ]"
        >
          <div class="sc-staff-heading">
            <button
              type="button"
              class="sc-staff-filter"
              :aria-pressed="selectedStaff === person.user_id"
              @click="
                emit(
                  'select',
                  selectedStaff === person.user_id ? undefined : person.user_id
                )
              "
            >
              <span class="sc-staff-avatar" aria-hidden="true">{{
                person.name.slice(0, 1)
              }}</span>
              <span class="sc-staff-info"
                ><strong>{{ person.name }}</strong
                ><span
                  >待寻源 {{ person.workload }} · 待审核
                  {{ person.pending_review }}</span
                ></span
              >
              <span class="sc-staff-output"
                ><strong>{{ person.approved_period }}</strong
                ><span>{{
                  person.approved_period ? "个完成" : "暂无通过"
                }}</span></span
              >
            </button>
            <el-tooltip
              v-if="previewStaffIds?.includes(person.user_id)"
              :content="`查看${person.name}个人工作台`"
            >
              <el-button
                :icon="View"
                text
                :aria-label="`查看${person.name}个人工作台`"
                @click="emit('preview', person.user_id)"
              />
            </el-tooltip>
            <el-tooltip :content="`查看${person.name}审核明细`"
              ><el-button
                class="sc-staff-detail"
                :icon="ArrowRight"
                :aria-label="`查看${person.name}审核明细`"
                text
                @click="showDetails(person.user_id)"
            /></el-tooltip>
          </div>
        </article>
        <EmptyState
          v-if="!loading && !error && !data?.items.length"
          title="暂无人员绩效"
        />
      </div>
      <section
        v-if="data && loadedMonth === month && trendDays.length"
        class="sc-trend"
        :inert="loading || !!error"
      >
        <div class="sc-performance-heading">
          <h3>近 7 天审核记录</h3>
          <span class="sc-muted"
            >{{ trendDays[0].slice(5) }} 至
            {{ trendDays.at(-1)?.slice(5) }}</span
          >
        </div>
        <div class="sc-trend-person sc-trend-dates" aria-hidden="true">
          <span />
          <div class="sc-trend-days" :style="{ '--sc-days': trendDays.length }">
            <span v-for="day in trendDays" :key="day">{{ day.slice(8) }}</span>
          </div>
        </div>
        <div
          v-for="person in output.items"
          :key="person.user_id"
          class="sc-trend-person"
        >
          <el-tooltip :content="person.name">
            <span class="sc-trend-name">{{ person.name }}</span>
          </el-tooltip>
          <div class="sc-trend-days" :style="{ '--sc-days': trendDays.length }">
            <button
              v-for="day in trendDays"
              :key="day"
              type="button"
              :class="[
                'sc-trend-cell',
                {
                  'has-output': dailyCounts.get(`${person.user_id}:${day}`) > 0
                }
              ]"
              :aria-label="`${person.name} ${day} 审核通过 ${dailyCounts.get(`${person.user_id}:${day}`) || 0} 个 SKU`"
              @click="showDetails(person.user_id, day)"
            >
              <strong>{{
                dailyCounts.get(`${person.user_id}:${day}`) || 0
              }}</strong>
            </button>
          </div>
        </div>
      </section>
      <el-dialog
        v-model="open"
        title="SKU 审核绩效明细"
        width="min(960px, 96vw)"
        class="sc-dialog sc-artwork-dialog"
        append-to-body
        destroy-on-close
      >
        <div class="sc-toolbar">
          <span
            >{{ month }} ·
            {{
              detailUser === null
                ? "全体员工"
                : data?.items.find(person => person.user_id === detailUser)
                    ?.name
            }}</span
          >
          <el-date-picker
            v-model="approvalDay"
            type="date"
            value-format="YYYY-MM-DD"
            placeholder="全部审核日期"
            aria-label="审核日期"
            :disabled-date="
              date =>
                `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}` !==
                month
            "
          />
          <el-checkbox v-model="includeRevoked">包含已撤销记录</el-checkbox>
        </div>
        <el-table :data="details.slice((page - 1) * 20, page * 20)">
          <el-table-column label="SKU" min-width="120"
            ><template #default="{ row }"
              ><button class="sc-link sc-mono" @click="openTask(row.task_id)">
                {{ row.sku }}
              </button></template
            ></el-table-column
          >
          <el-table-column label="产品 / 供应商方案" min-width="170"
            ><template #default="{ row }"
              ><button class="sc-link" @click="openTask(row.task_id)">
                {{ row.product_name }}
              </button></template
            ></el-table-column
          >
          <el-table-column prop="name" label="绩效归属" width="110" />
          <el-table-column
            prop="approved_at"
            label="审核通过时间"
            min-width="170"
          />
          <el-table-column label="有效状态" min-width="170"
            ><template #default="{ row }"
              ><span v-if="row.revoked_at">已撤销 · {{ row.revoked_at }}</span
              ><el-tag v-else type="success">有效</el-tag></template
            ></el-table-column
          >
          <template #empty><EmptyState title="暂无审核记录" /></template>
        </el-table>
        <el-pagination
          v-model:current-page="page"
          :page-size="20"
          :total="details.length"
          layout="total, prev, pager, next"
          class="sc-pagination"
        />
      </el-dialog>
    </template>
  </aside>
</template>
