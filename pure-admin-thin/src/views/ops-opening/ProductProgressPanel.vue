<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from "vue";
import { Refresh } from "@element-plus/icons-vue";
import {
  openingProductProgress,
  type ArtworkSupplyScope,
  type OpeningProductProgress
} from "@/api/ops-opening";
import SectionCard from "@/components/portal/SectionCard.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import SegmentedControl from "@/components/portal/SegmentedControl.vue";
import { useUserStoreHook } from "@/store/modules/user";
import { monday, requestGate, shiftDate } from "./logic.mjs";

const props = defineProps<{ scope: ArtworkSupplyScope; userId: number }>();
const user = useUserStoreHook();
const options = [
  { label: "本周", value: "week" },
  { label: "上周", value: "previous" },
  { label: "本月", value: "month" },
  { label: "近12周", value: "recent" }
] as const;
type Preset = (typeof options)[number]["value"];
type Dates = [string, string];
const clock = new Intl.DateTimeFormat("en-CA", {
  timeZone: "Asia/Shanghai",
  year: "numeric",
  month: "2-digit",
  day: "2-digit"
});
function presetDates(preset: Preset, today = clock.format(new Date())): Dates {
  if (preset === "previous")
    return [shiftDate(monday(today), -7), shiftDate(monday(today), -1)];
  if (preset === "month") return [today.slice(0, 7) + "-01", today];
  if (preset === "recent") return [shiftDate(today, -83), today];
  return [monday(today), today];
}
const preset = ref<Preset | "">("week");
const dates = ref<Dates>(presetDates("week"));
const validation = computed(() => {
  const [start, end] = dates.value;
  if (!start || !end) return "请选择完整的开品起止日期";
  if (start > end) return "开始日期不能晚于结束日期";
  if (end > clock.format(new Date())) return "结束日期不能晚于今天（北京时间）";
  return end > shiftDate(start, 92)
    ? "开品日期范围最多可选 93 天，请缩短区间"
    : "";
});
const rows = [
  ["opened", "运营已开品"],
  ["purchased", "已有有效采购单"],
  ["submitted", "已提交作图需求"],
  ["in_progress", "美工正在制作"]
] as const;
const busy = ref(false),
  error = ref("");
const result = ref<OpeningProductProgress>();
const counts = computed(() =>
  result.value &&
  ["available", "partial", "empty"].includes(result.value.source_status)
    ? result.value.counts
    : null
);
const asOf = computed(() => {
  if (!result.value?.as_of) return "";
  const stamp = new Date(result.value.as_of);
  return Number.isNaN(stamp.getTime())
    ? ""
    : new Intl.DateTimeFormat("zh-CN", {
        timeZone: "Asia/Shanghai",
        year: "numeric",
        month: "2-digit",
        day: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
        hourCycle: "h23"
      }).format(stamp);
});
const gate = requestGate();
let active: AbortController | undefined;
function updateDates(value: Dates | null) {
  preset.value = "";
  dates.value = value ?? ["", ""];
}
function selectPreset(key: Preset | "") {
  if (!key) return;
  preset.value = key;
  const next = presetDates(key);
  if (next[0] !== dates.value[0] || next[1] !== dates.value[1])
    dates.value = next;
}
function disableDate(date: Date) {
  const localDay = [
    date.getFullYear(),
    String(date.getMonth() + 1).padStart(2, "0"),
    String(date.getDate()).padStart(2, "0")
  ].join("-");
  return localDay > clock.format(new Date());
}
async function load() {
  active?.abort();
  const ticket = gate.next();
  result.value = undefined;
  error.value = "";
  busy.value = false;
  if (validation.value) return;
  active = new AbortController();
  busy.value = true;
  try {
    const [start, end] = dates.value;
    const data = await openingProductProgress(
      props.scope,
      start,
      end,
      active.signal
    );
    if (gate.current(ticket)) {
      if (data.start === start && data.end === end) result.value = data;
      else error.value = "返回数据的开品区间不符，请刷新进度重试。";
    }
  } catch (reason) {
    if (!gate.current(ticket)) return;
    const detail = (reason as { response?: { data?: { detail?: unknown } } })
      ?.response?.data?.detail;
    error.value =
      typeof detail === "string"
        ? detail
        : "产品进度暂时无法读取，请刷新进度重试。";
  } finally {
    if (gate.current(ticket)) busy.value = false;
  }
}
function refresh() {
  const previous = dates.value;
  if (preset.value) selectPreset(preset.value);
  if (previous === dates.value) void load();
}
watch(
  [dates, () => props.scope, () => props.userId, () => user.username],
  load,
  { immediate: true, flush: "sync" }
);
onBeforeUnmount(() => {
  gate.cancel();
  active?.abort();
});
</script>
<template>
  <SectionCard
    class="product-progress"
    title="产品进度"
    subtitle="按开品日期查看铺货 SKU"
    aria-label="产品进度"
  >
    <template #extra
      ><el-button
        :icon="Refresh"
        class="studio-ghost"
        :loading="busy"
        @click="refresh"
        >刷新进度</el-button
      ></template
    >
    <div class="progress-filters">
      <SegmentedControl
        :model-value="preset"
        :options="options"
        aria-label="产品进度快捷日期"
        @update:model-value="selectPreset"
      />
      <el-date-picker
        :model-value="dates"
        type="daterange"
        value-format="YYYY-MM-DD"
        format="YYYY-MM-DD"
        start-placeholder="开品开始日期"
        end-placeholder="开品结束日期"
        range-separator="至"
        :clearable="false"
        :disabled-date="disableDate"
        popper-class="opening-progress-dates"
        aria-label="自选开品起止日期"
        @update:model-value="updateDates"
      />
    </div>
    <p class="progress-note">
      只统计起止日期内开出的商品（含首尾两天）。进度截至{{
        asOf ? " " + asOf + "（北京时间）" : "查询时"
      }}。日期仅影响本卡。
    </p>
    <p v-if="validation" class="progress-error" role="alert">
      {{ validation }}
    </p>
    <p v-else-if="busy" role="status">正在读取所选日期的产品进度…</p>
    <NoticeBar v-else-if="error" tone="danger" :title="error" />
    <template v-else-if="result">
      <NoticeBar
        v-if="result.source_status !== 'available' || !counts"
        :tone="result.source_status === 'empty' ? 'info' : 'warning'"
        :title="result.source_message || '当前日期范围暂无可核实的产品进度'"
      />
      <dl v-if="counts" class="progress-metrics">
        <div v-for="[key, label] in rows" :key="key">
          <dt>{{ label }}</dt>
          <dd>
            {{
              counts[key] == null
                ? "待核实"
                : counts[key].toLocaleString("zh-CN")
            }}
          </dd>
        </div>
      </dl>
    </template>
  </SectionCard>
</template>
<style scoped lang="scss">
.progress-filters {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 12px;
}
.progress-filters :deep(.el-date-editor) {
  flex: 0 1 300px;
  max-width: 100%;
  min-width: 0;
}
.progress-note,
.progress-error {
  margin: 8px 0;
  color: var(--ink-muted);
  font-size: var(--text-reading);
}
.progress-error {
  color: var(--danger-ink);
}
.progress-metrics {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px 16px;
  margin: 12px 0 0;
}
.progress-metrics dt {
  color: var(--ink-muted);
  font-size: var(--text-reading);
}
.progress-metrics dd {
  margin: 2px 0 0;
  color: var(--ink-strong);
  font-size: var(--text-xl);
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}
@media (max-width: 760px) {
  .progress-metrics {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  :global(.opening-progress-dates .el-date-range-picker) {
    width: min(355px, 90vw);
  }
  :global(.opening-progress-dates .el-picker-panel__body) {
    min-width: 0;
    max-height: 70vh;
    overflow: auto;
  }
  :global(.opening-progress-dates .el-date-range-picker__content) {
    width: 100%;
    float: none;
  }
}
</style>
