<script setup lang="ts">
import { ElMessage } from "element-plus";
import { Delete } from "@element-plus/icons-vue";
import { pasteTargets, sumTargets } from "./logic.mjs";

/** 一列 = 一天。`rest` / `tag` 来自公司日历,由页面算好传进来。 */
export interface GridDay {
  date: string;
  weekday: string;
  /** 休息日或假期:这天不上班,列要压暗 */
  rest: boolean;
  /** 只在 HR 录了例外时有值:「假期」「调休补班」 */
  tag: string;
}

export interface GridRow {
  employee_id: number;
  employee_name: string;
  team_name: string;
  targets: (number | null)[];
  notes: string[];
}
const props = defineProps<{
  rows: GridRow[];
  days: GridDay[];
  readonly?: boolean;
}>();
const emit = defineEmits<{ change: [rows: GridRow[]]; remove: [id: number] }>();
function change(row: number, day: number, value: number | undefined) {
  const next = props.rows.map(r => ({ ...r, targets: [...r.targets] }));
  next[row].targets[day] = value ?? null;
  emit("change", next);
}
function paste(event: ClipboardEvent, row: number, day: number) {
  if (props.readonly) return;
  const text = event.clipboardData?.getData("text/plain");
  if (text === undefined) return;
  event.preventDefault();
  try {
    emit("change", pasteTargets(props.rows, row, day, text));
  } catch (e) {
    ElMessage.error(e.message);
  }
}
</script>

<template>
  <div class="opening-grid-wrap">
    <table class="opening-grid">
      <thead>
        <tr>
          <th>员工 / 团队</th>
          <th v-for="day in days" :key="day.date" :class="{ rest: day.rest }">
            {{ day.date.slice(5) }}<small>{{ day.weekday }}</small
            ><em v-if="day.tag" :class="{ makeup: !day.rest }">{{
              day.tag
            }}</em>
          </th>
          <th>合计</th>
          <th v-if="!readonly" aria-label="移除员工" />
        </tr>
      </thead>
      <tbody>
        <tr v-for="(row, r) in rows" :key="row.employee_id">
          <th scope="row">
            <strong>{{ row.employee_name }}</strong
            ><small>{{ row.team_name || "未分组" }}</small>
          </th>
          <td
            v-for="(day, d) in days"
            :key="day.date"
            :class="{ rest: day.rest }"
          >
            <span v-if="readonly">{{ row.targets[d] ?? "—" }}</span>
            <div v-else @paste.capture="paste($event, r, d)">
              <el-input-number
                :model-value="row.targets[d] ?? undefined"
                :min="0"
                :max="10000"
                :precision="0"
                :controls="false"
                :aria-label="`${row.employee_name} ${day.date}${day.tag ? ` ${day.tag}` : ''} 目标`"
                @update:model-value="change(r, d, $event)"
              />
            </div>
          </td>
          <td class="sum">{{ sumTargets(row.targets) }}</td>
          <td v-if="!readonly">
            <el-button
              :icon="Delete"
              text
              circle
              :aria-label="`移除${row.employee_name}`"
              title="移除员工"
              @click="emit('remove', row.employee_id)"
            />
          </td>
        </tr>
      </tbody>
      <tfoot v-if="rows.length">
        <tr>
          <th>每日合计</th>
          <td
            v-for="(day, d) in days"
            :key="day.date"
            :class="{ rest: day.rest }"
          >
            {{ rows.reduce((sum, row) => sum + (row.targets[d] ?? 0), 0) }}
          </td>
          <td class="sum">
            {{ rows.reduce((sum, row) => sum + sumTargets(row.targets), 0) }}
          </td>
          <td v-if="!readonly" />
        </tr>
      </tfoot>
    </table>
  </div>
</template>

<style scoped lang="scss">
.opening-grid-wrap {
  overflow-x: auto;
  max-width: 100%;
}
.opening-grid {
  width: 100%;
  min-width: 850px;
  border-collapse: collapse;
  font-size: var(--text-base);
  color: var(--ink-strong);
}
th,
td {
  padding: 10px 8px;
  border-bottom: 1px solid var(--line);
  text-align: right;
}
th:first-child {
  text-align: left;
  min-width: 160px;
  max-width: 240px;
  overflow-wrap: anywhere;
}
thead th {
  font-weight: 500;
  background: var(--surface-base);
}
small {
  display: block;
  font-weight: 400;
  font-size: var(--text-sm);
  color: var(--ink-muted);
  line-height: 1.6;
}
/* 休息日 / 假期:压暗整列,让人一眼看出这一周能排几天。 */
td.rest,
thead th.rest {
  background: var(--surface-sunken);
}
td.rest :deep(.el-input__wrapper) {
  background: transparent;
}
thead th em {
  display: block;
  font-style: normal;
  font-weight: 500;
  font-size: var(--text-sm);
  line-height: 1.6;
  color: var(--ink-faint);
}
/* 调休补班:这天要上班,跟「假期」反着来,别让人扫一眼当成休息。 */
thead th em.makeup {
  color: var(--warning);
}
.sum {
  font-weight: 600;
  font-family: var(--font-mono);
}
td :deep(.el-input-number) {
  width: 70px;
}
td :deep(.el-input__inner) {
  font-size: var(--text-base);
}
tfoot {
  background: var(--surface-base);
}
</style>
