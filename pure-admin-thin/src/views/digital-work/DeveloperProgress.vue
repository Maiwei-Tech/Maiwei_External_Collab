<script setup lang="ts">
import { computed, ref, watch } from "vue";
import {
  getDeveloperProgress,
  type TeamDemand,
  type CycleTimes
} from "@/api/digital-work";
import { duration } from "./cycleTimes";
import { errorText, formatTime, statuses } from "./constants";
import EmptyState from "@/components/portal/EmptyState.vue";
const props = defineProps<{ refreshKey: number }>();
const emit = defineEmits<{ handle: [id: number] }>();
type Row = TeamDemand & { cycle_times: CycleTimes };
const rows = ref<Row[]>([]),
  loading = ref(false),
  error = ref("");
const order = ref("submitted"),
  person = ref<number | undefined>(),
  keyword = ref("");
const filters = ref<Record<number, string>>({});
const limits = ref<Record<number, number>>({});
const lanes = {
  planned: "待开工",
  developing: "开发中",
  acceptance: "待验收",
  done: "已完成",
  overdue: "已逾期",
  returned: "退回 / 返工",
  cancelled: "已取消"
};
type DateNode = {
  key: "created_at" | "assigned_at" | "started_at" | "completed_at";
  endKey?: "delivered_at";
  label: string;
  phases: string[];
};
const nodes: DateNode[] = [
  { key: "created_at", label: "需求提交", phases: ["intake"] },
  { key: "assigned_at", label: "负责人分配", phases: ["preparation"] },
  {
    key: "started_at",
    endKey: "delivered_at",
    label: "需求对接 / 开发",
    phases: ["preparation", "development"]
  },
  { key: "completed_at", label: "反馈 / 归档", phases: ["feedback"] }
];
let generation = 0;
async function load() {
  const current = ++generation;
  loading.value = true;
  error.value = "";
  try {
    const result = await getDeveloperProgress();
    if (current === generation) rows.value = result.items;
  } catch (e) {
    if (current === generation) error.value = errorText(e);
  } finally {
    if (current === generation) loading.value = false;
  }
}
watch(() => props.refreshKey, load, { immediate: true });
function match(row: Row, filter: string) {
  return (
    !filter || (filter === "overdue" ? row.overdue : row.status === filter)
  );
}
function compare(a: Row, b: Row) {
  if (order.value === "waiting")
    return (
      (b.cycle_times.current_seconds ?? -1) -
        (a.cycle_times.current_seconds ?? -1) || b.id - a.id
    );
  const key =
    order.value === "started"
      ? "started_at"
      : order.value === "delivered"
        ? "delivered_at"
        : "created_at";
  const av = a[key],
    bv = b[key];
  if (!av || !bv) return av ? -1 : bv ? 1 : b.id - a.id;
  const delta = av.localeCompare(bv);
  return (order.value === "started" ? delta : -delta) || b.id - a.id;
}
const groups = computed(() => {
  const grouped = new Map<number, { id: number; name: string; rows: Row[] }>();
  for (const row of rows.value) {
    const members = row.developers?.length
      ? row.developers
      : [{ user_id: row.owner_id!, name: row.owner_name }];
    for (const member of members) {
      if (!grouped.has(member.user_id))
        grouped.set(member.user_id, {
          id: member.user_id,
          name: member.name,
          rows: []
        });
      grouped.get(member.user_id)!.rows.push(row);
    }
  }
  return [...grouped.values()]
    .sort((a, b) => a.name.localeCompare(b.name, "zh-CN"))
    .map(group => {
      const filtered = group.rows
        .filter(
          r =>
            match(r, filters.value[group.id]) &&
            (!keyword.value.trim() ||
              `${r.title} DW-${r.id}`.includes(keyword.value.trim()))
        )
        .sort(compare);
      return {
        ...group,
        filtered,
        shown: filtered.slice(0, limits.value[group.id] || 10)
      };
    });
});
function member(row: Row, uid: number) {
  return row.developers?.find(m => m.user_id === uid);
}
</script>
<template>
  <section class="developer-progress">
    <div class="toolbar">
      <el-select
        v-model="person"
        clearable
        placeholder="全部开发人"
        class="filter"
        ><el-option
          v-for="group in groups"
          :key="group.id"
          :label="group.name"
          :value="group.id"
      /></el-select>
      <el-select v-model="order" class="filter"
        ><el-option label="提交时间 · 新到旧" value="submitted" /><el-option
          label="最早开工"
          value="started" /><el-option
          label="最近交付"
          value="delivered" /><el-option label="停留最久" value="waiting"
      /></el-select>
      <el-input
        v-model="keyword"
        clearable
        placeholder="搜索需求名称 / 编号"
        class="filter"
      />
      <el-button @click="load">刷新</el-button>
    </div>
    <p class="hint">
      节点日期来自实际记录；交付与验收分开。停留时长指当前阶段经过时间，不代表期间没有处理。多人需求按参与人展示，整体进度与个人分工分别标注。
    </p>
    <el-alert v-if="error" type="error" :title="error" :closable="false" />
    <div v-else v-loading="loading">
      <EmptyState
        v-if="!loading && !groups.length"
        icon="ri/time-line"
        title="暂无已分配需求"
      />
      <section
        v-for="group in groups.filter(g => !person || g.id === person)"
        :key="group.id"
        class="person-group"
      >
        <header>
          <strong>{{ group.name }}</strong
          ><span>参与 {{ group.rows.length }} 条需求</span>
        </header>
        <div class="counts">
          <el-check-tag
            :checked="!filters[group.id]"
            @change="filters[group.id] = ''"
            >全部 {{ group.rows.length }}</el-check-tag
          >
          <el-check-tag
            v-for="(label, key) in lanes"
            :key="key"
            :checked="filters[group.id] === key"
            @change="filters[group.id] = filters[group.id] === key ? '' : key"
            >{{ label }}
            {{ group.rows.filter(r => match(r, key)).length }}</el-check-tag
          >
        </div>
        <article v-for="row in group.shown" :key="row.id" class="demand-row">
          <div class="row-head">
            <el-button link type="primary" @click="emit('handle', row.id)"
              >DW-{{ row.id }} · {{ row.title }}</el-button
            ><el-tag :type="row.status === 'done' ? 'success' : 'info'">{{
              statuses[row.status]
            }}</el-tag
            ><span :class="{ overdue: row.overdue }"
              >计划完成 {{ row.due_date || "未排期"
              }}{{ row.overdue ? " · 已逾期" : "" }}</span
            >
          </div>
          <p class="hint">
            {{ row.owner_id === group.id ? "主负责人" : "协作者" }} ·
            {{ member(row, group.id)?.responsibility || "未填写分工说明"
            }}<template v-if="row.owner_id !== group.id">
              · 个人分工{{
                member(row, group.id)?.completed_at
                  ? "已提交完成：" +
                    formatTime(member(row, group.id)?.completed_at)
                  : "未提交完成"
              }}</template
            >
          </p>
          <ol class="date-line">
            <li
              v-for="node in nodes"
              :key="node.key"
              :class="{
                current: node.phases.includes(
                  row.cycle_times.current_phase || ''
                ),
                recorded:
                  (!!row[node.key] || !!(node.endKey && row[node.endKey])) &&
                  !(node.key === 'completed_at' && row.status === 'cancelled')
              }"
            >
              <strong>{{ node.label }}</strong
              ><span v-if="node.endKey && row[node.endKey]">
                开始
                {{ row[node.key] ? formatTime(row[node.key]) : "未记录" }}<br />
                交付 {{ formatTime(row[node.endKey]) }}
              </span>
              <span v-else>{{
                node.key === "completed_at" && row.status === "cancelled"
                  ? "已取消"
                  : row[node.key]
                    ? formatTime(row[node.key])
                    : "未记录时间"
              }}</span>
            </li>
          </ol>
          <div class="row-foot">
            <span>整体开发进度 {{ row.progress }}%</span
            ><span>{{
              ["done", "cancelled"].includes(row.status)
                ? "流程已结束"
                : `当前：${row.task_stage} · ${row.current_handler_name}`
            }}</span
            ><span
              >本阶段停留 {{ duration(row.cycle_times.current_seconds) }}</span
            ><span>最近更新 {{ formatTime(row.updated_at) }}</span>
          </div>
        </article>
        <p v-if="!group.filtered.length" class="hint">当前筛选没有需求。</p>
        <el-button
          v-if="group.filtered.length > group.shown.length"
          text
          @click="limits[group.id] = (limits[group.id] || 10) + 10"
          >展开更多（还有
          {{ group.filtered.length - group.shown.length }} 条）</el-button
        >
      </section>
    </div>
  </section>
</template>
<style scoped>
.developer-progress {
  padding-top: 16px;
  font-size: var(--text-md);
}
.toolbar,
.counts,
.row-head,
.row-foot,
header {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px;
}
.filter {
  width: 220px;
  max-width: 100%;
}
.hint,
.row-foot,
header span {
  color: var(--ink-muted);
  font-size: var(--text-base);
  line-height: 1.7;
}
.person-group {
  margin-top: 20px;
  padding: 20px;
  border: 1px solid var(--line);
  border-radius: var(--radius-lg);
  background: var(--surface-panel);
}
header {
  margin-bottom: 16px;
  color: var(--ink-strong);
}
.demand-row {
  border-top: 1px solid var(--line);
  padding: 20px 0;
  margin-top: 16px;
}
.row-head :deep(.el-button) {
  white-space: normal;
  height: auto;
  text-align: left;
  font-size: var(--text-md);
}
.overdue {
  color: var(--danger);
}
.date-line {
  list-style: none;
  padding: 0;
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  margin: 20px 0;
}
.date-line li {
  position: relative;
  padding: 22px 12px 0 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
  font-size: var(--text-base);
}
.date-line li::before {
  content: "";
  position: absolute;
  top: 0;
  left: 0;
  width: 12px;
  height: 12px;
  border-radius: 50%;
  background: var(--line-strong);
}
.date-line li:not(:last-child)::after {
  content: "";
  position: absolute;
  top: 5px;
  left: 16px;
  right: 4px;
  height: 2px;
  background: var(--line);
}
.date-line .recorded::before {
  background: var(--brand-600);
}
.date-line .current strong {
  color: var(--brand-600);
}
.date-line .current::before {
  box-shadow: 0 0 0 4px color-mix(in srgb, var(--brand-600) 15%, transparent);
}
.date-line span {
  color: var(--ink-muted);
}
@media (max-width: 700px) {
  .date-line {
    grid-template-columns: 1fr;
    gap: 16px;
  }
  .date-line li {
    padding: 0 0 0 24px;
  }
  .date-line li:not(:last-child)::after {
    top: 16px;
    bottom: -12px;
    left: 5px;
    width: 2px;
    height: auto;
  }
}
</style>
