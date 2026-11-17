<script setup lang="ts">
/**
 * Composer 双区选择面板 — 浮现在 inline composer 下方。
 *
 * 双区布局(STYLE.md §3.22):
 *  - 左区 · 截止时间:快捷 chips + mini 日历(双 chevron 跳年 / 单 chevron 跳月)+ time row
 *  - 右区 · 分类:竖向 list 选择(8 color dot + name + 未分类兜底)+ 提示去侧栏管理
 *  - 整 panel max-width 720 居中,跟主区两侧大留白对比形成视觉聚焦
 */
import { computed, ref } from "vue";
import type { TodoList } from "@/api/todo";

const props = defineProps<{
  /** 当前选中的截止时间 ISO 字符串(`YYYY-MM-DDTHH:mm:ss`)或 null */
  due: string | null | undefined;
  /** 当前选中的分类 id 或 null(= 未分类) */
  list: number | null | undefined;
  /** 用户全部分类列表 */
  lists: TodoList[];
}>();

const emit = defineEmits<{
  "update:due": [v: string | null];
  "update:list": [v: number | null];
}>();

const DEFAULT_COLOR = "#024EBA";

// ---------- 时间工具 ----------
function pad(n: number): string {
  return String(n).padStart(2, "0");
}

function toIso(d: Date): string {
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}:00`;
}

function fmtPreview(d: Date): string {
  return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

// ---------- 快捷选项 ----------
interface QuickOption {
  key: string;
  label: string;
  hint: string;
  iso: string | null;
}

const now = new Date();
const dow = now.getDay(); // 0=Sun .. 6=Sat

function makeOffsetDate(daysFromToday: number, h: number, m: number): Date {
  return new Date(
    now.getFullYear(),
    now.getMonth(),
    now.getDate() + daysFromToday,
    h,
    m,
    0,
    0
  );
}

const quickOptions = computed<QuickOption[]>(() => {
  const today18 = makeOffsetDate(0, 18, 0);
  const tomorrow18 = makeOffsetDate(1, 18, 0);
  const dayAfter18 = makeOffsetDate(2, 18, 0);
  const list: QuickOption[] = [
    {
      key: "today",
      label: "今天",
      hint: fmtPreview(today18),
      iso: toIso(today18)
    },
    {
      key: "tomorrow",
      label: "明天",
      hint: fmtPreview(tomorrow18),
      iso: toIso(tomorrow18)
    },
    {
      key: "dayAfter",
      label: "后天",
      hint: fmtPreview(dayAfter18),
      iso: toIso(dayAfter18)
    }
  ];
  // 下周一 — 在周五 / 周六 / 周日时显示("本周已经过完")才有意义
  // 工作日(周一-周四)下"下周一"距今还有 4+ 天,直接点日历更准
  if (dow === 0 || dow >= 5) {
    const offsetToNextMon = (1 + 7 - dow) % 7 || 7;
    const nextMon18 = makeOffsetDate(offsetToNextMon, 18, 0);
    list.push({
      key: "nextMon",
      label: "下周一",
      hint: fmtPreview(nextMon18),
      iso: toIso(nextMon18)
    });
  }
  list.push({ key: "none", label: "无截止", hint: "", iso: null });
  return list;
});

function isQuickActive(opt: QuickOption): boolean {
  if (opt.iso == null) return props.due == null;
  return props.due === opt.iso;
}

function selectQuick(opt: QuickOption) {
  emit("update:due", opt.iso);
}

// ---------- mini 日历 ----------
const viewMonth = ref<{ year: number; month: number }>({
  year: now.getFullYear(),
  month: now.getMonth()
});

function prevMonth() {
  let { year, month } = viewMonth.value;
  month -= 1;
  if (month < 0) {
    month = 11;
    year -= 1;
  }
  viewMonth.value = { year, month };
}

function nextMonth() {
  let { year, month } = viewMonth.value;
  month += 1;
  if (month > 11) {
    month = 0;
    year += 1;
  }
  viewMonth.value = { year, month };
}

function prevYear() {
  viewMonth.value = {
    year: viewMonth.value.year - 1,
    month: viewMonth.value.month
  };
}

function nextYear() {
  viewMonth.value = {
    year: viewMonth.value.year + 1,
    month: viewMonth.value.month
  };
}

// 双语化:中文「月」+ 西文年份
const monthLabel = computed(
  () => `${viewMonth.value.month + 1} 月 · ${viewMonth.value.year}`
);

interface CalCell {
  date: Date;
  day: number;
  inMonth: boolean;
  isToday: boolean;
  isSelected: boolean;
}

const todayStart = new Date(now.getFullYear(), now.getMonth(), now.getDate());

const cells = computed<CalCell[]>(() => {
  const { year, month } = viewMonth.value;
  const first = new Date(year, month, 1);
  const firstDow = first.getDay();
  const leadingDays = (firstDow + 6) % 7; // Monday-first
  const start = new Date(year, month, 1 - leadingDays);
  const sel = props.due ? new Date(props.due) : null;
  const selStart =
    sel && !Number.isNaN(sel.getTime())
      ? new Date(sel.getFullYear(), sel.getMonth(), sel.getDate())
      : null;

  const result: CalCell[] = [];
  for (let i = 0; i < 42; i++) {
    const d = new Date(start);
    d.setDate(start.getDate() + i);
    result.push({
      date: d,
      day: d.getDate(),
      inMonth: d.getMonth() === month,
      isToday: d.getTime() === todayStart.getTime(),
      isSelected: selStart != null && d.getTime() === selStart.getTime()
    });
  }
  return result;
});

function selectCell(c: CalCell) {
  // 默认时间 18:00;若已有 due,沿用其 H:M
  let hh = 18;
  let mm = 0;
  if (props.due) {
    const prev = new Date(props.due);
    if (!Number.isNaN(prev.getTime())) {
      hh = prev.getHours();
      mm = prev.getMinutes();
    }
  }
  const d = new Date(
    c.date.getFullYear(),
    c.date.getMonth(),
    c.date.getDate(),
    hh,
    mm,
    0,
    0
  );
  emit("update:due", toIso(d));
}

const weekdayLabels = ["一", "二", "三", "四", "五", "六", "日"];

// ---------- 时间微调 ----------
const selTime = computed<string>(() => {
  if (!props.due) return "";
  const d = new Date(props.due);
  if (Number.isNaN(d.getTime())) return "";
  return `${pad(d.getHours())}:${pad(d.getMinutes())}`;
});

function onTimeInput(e: Event) {
  if (!props.due) return;
  const v = (e.target as HTMLInputElement).value;
  const m = /^(\d{1,2}):(\d{2})$/.exec(v);
  if (!m) return;
  const hh = Math.min(23, Math.max(0, Number(m[1])));
  const mm = Math.min(59, Math.max(0, Number(m[2])));
  const d = new Date(props.due);
  if (Number.isNaN(d.getTime())) return;
  d.setHours(hh, mm, 0, 0);
  emit("update:due", toIso(d));
}

function jumpToToday() {
  viewMonth.value = { year: now.getFullYear(), month: now.getMonth() };
}

// ---------- 分类选择 ----------
function selectList(id: number | null) {
  emit("update:list", id);
}
</script>

<template>
  <!-- @mousedown.prevent 关键:阻止 panel 抢走 input 焦点 -->
  <div class="due-panel" @mousedown.prevent>
    <div class="due-panel-inner">
      <!-- ============ 左区 · 截止时间 ============ -->
      <section class="dp-col dp-col-due">
        <div class="dp-head">
          <span class="dp-eyebrow">截止时间</span>
        </div>

        <!-- 快捷选项 -->
        <div class="dp-quick">
          <button
            v-for="q in quickOptions"
            :key="q.key"
            type="button"
            class="dp-chip"
            :class="{ active: isQuickActive(q), none: q.iso == null }"
            @click="selectQuick(q)"
          >
            <span class="dp-chip-lab">{{ q.label }}</span>
            <span v-if="q.hint" class="dp-chip-hint mono">{{ q.hint }}</span>
          </button>
        </div>

        <div class="dp-divider" />

        <!-- mini 日历 -->
        <div class="dp-cal">
          <div class="dp-cal-head">
            <div class="dp-nav-group">
              <button
                type="button"
                class="dp-nav"
                title="上一年"
                aria-label="上一年"
                @click="prevYear"
              >
                <svg
                  viewBox="0 0 16 16"
                  width="14"
                  height="14"
                  aria-hidden="true"
                  focusable="false"
                >
                  <path
                    d="M8 3L3 8l5 5"
                    fill="none"
                    stroke="currentColor"
                    stroke-width="1.5"
                    stroke-linecap="round"
                    stroke-linejoin="round"
                  />
                  <path
                    d="M13 3L8 8l5 5"
                    fill="none"
                    stroke="currentColor"
                    stroke-width="1.5"
                    stroke-linecap="round"
                    stroke-linejoin="round"
                  />
                </svg>
              </button>
              <button
                type="button"
                class="dp-nav"
                title="上一月"
                aria-label="上一月"
                @click="prevMonth"
              >
                <svg
                  viewBox="0 0 16 16"
                  width="14"
                  height="14"
                  aria-hidden="true"
                  focusable="false"
                >
                  <path
                    d="M10 3L5 8l5 5"
                    fill="none"
                    stroke="currentColor"
                    stroke-width="1.5"
                    stroke-linecap="round"
                    stroke-linejoin="round"
                  />
                </svg>
              </button>
            </div>
            <button
              type="button"
              class="dp-month"
              :title="`点击跳回当前月 · ${now.getFullYear()}-${pad(now.getMonth() + 1)}`"
              @click="jumpToToday"
            >
              {{ monthLabel }}
            </button>
            <div class="dp-nav-group">
              <button
                type="button"
                class="dp-nav"
                title="下一月"
                aria-label="下一月"
                @click="nextMonth"
              >
                <svg
                  viewBox="0 0 16 16"
                  width="14"
                  height="14"
                  aria-hidden="true"
                  focusable="false"
                >
                  <path
                    d="M6 3l5 5-5 5"
                    fill="none"
                    stroke="currentColor"
                    stroke-width="1.5"
                    stroke-linecap="round"
                    stroke-linejoin="round"
                  />
                </svg>
              </button>
              <button
                type="button"
                class="dp-nav"
                title="下一年"
                aria-label="下一年"
                @click="nextYear"
              >
                <svg
                  viewBox="0 0 16 16"
                  width="14"
                  height="14"
                  aria-hidden="true"
                  focusable="false"
                >
                  <path
                    d="M3 3l5 5-5 5"
                    fill="none"
                    stroke="currentColor"
                    stroke-width="1.5"
                    stroke-linecap="round"
                    stroke-linejoin="round"
                  />
                  <path
                    d="M8 3l5 5-5 5"
                    fill="none"
                    stroke="currentColor"
                    stroke-width="1.5"
                    stroke-linecap="round"
                    stroke-linejoin="round"
                  />
                </svg>
              </button>
            </div>
          </div>

          <div class="dp-cal-grid">
            <div v-for="w in weekdayLabels" :key="w" class="dp-wd">{{ w }}</div>
            <button
              v-for="(c, i) in cells"
              :key="i"
              type="button"
              class="dp-day"
              :class="{
                out: !c.inMonth,
                today: c.isToday,
                sel: c.isSelected
              }"
              @click="selectCell(c)"
            >
              {{ c.day }}
            </button>
          </div>

          <!-- 时间微调(仅 due 非空时显示) -->
          <div v-if="due" class="dp-time-row">
            <span class="dp-time-eb">时间</span>
            <input
              type="time"
              :value="selTime"
              class="dp-time-input mono"
              @input="onTimeInput"
            />
          </div>
        </div>
      </section>

      <!-- 中间垂直 hairline 分隔 -->
      <div class="dp-col-divider" aria-hidden="true" />

      <!-- ============ 右区 · 分类 ============ -->
      <section class="dp-col dp-col-list">
        <div class="dp-head">
          <span class="dp-eyebrow">分类</span>
        </div>
        <div class="dp-list">
          <button
            v-for="lst in lists"
            :key="lst.id"
            type="button"
            class="dp-list-item"
            :class="{ active: lst.id === list }"
            @click="selectList(lst.id)"
          >
            <span
              class="dp-list-dot"
              :style="{ background: lst.color || DEFAULT_COLOR }"
              aria-hidden="true"
            />
            <span class="dp-list-name">{{ lst.name }}</span>
          </button>
          <!-- 未分类 兜底 -->
          <button
            type="button"
            class="dp-list-item dp-list-none"
            :class="{ active: list == null }"
            @click="selectList(null)"
          >
            <span class="dp-list-dot dashed" aria-hidden="true" />
            <span class="dp-list-name">未分类</span>
          </button>
        </div>
        <div class="dp-list-hint">侧栏可以管理 · 改名 / 改色 / 删除</div>
      </section>
    </div>
  </div>
</template>

<style scoped lang="scss">
/* ============================================================
 * DuePickerPanel · 浮现在 composer-row 下方
 * 双区:左区 截止时间 / 右区 分类 · 紧凑左对齐,贴着输入框,不做满宽留白
 * ============================================================ */
.due-panel {
  position: absolute;
  top: calc(100% + 6px);
  left: 0;
  z-index: 30;
  width: 540px;
  max-width: 100%;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-lg);
  box-shadow: var(--shadow-3);
  padding: 16px 0;
}

.due-panel-inner {
  max-width: 100%;
  margin: 0;
  padding: 0 18px;
  display: grid;
  grid-template-columns: 248px 1px minmax(150px, 190px);
  gap: 20px;
  align-items: start;
  justify-content: start;
}

.dp-col {
  min-width: 0;
  display: flex;
  flex-direction: column;
}

.dp-col-divider {
  background: var(--line);
  align-self: stretch;
}

/* ---------- 共用 head ---------- */
.dp-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 10px;
  min-height: 22px;
}

.dp-eyebrow {
  font-family: var(--font-sans);
  font-size: 13px;
  letter-spacing: 0.01em;
  color: var(--ink-muted);
  font-weight: 600;
}

/* ---------- 左区:快捷 chips ---------- */
.dp-quick {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-bottom: 14px;
}
.dp-chip {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 5px 11px;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: var(--surface-base);
  cursor: pointer;
  font-family: var(--font-sans);
  font-size: 12.5px;
  color: var(--ink-strong);
  transition:
    border-color 0.12s,
    background 0.12s,
    color 0.12s;

  &:hover {
    border-color: var(--brand-600);
    color: var(--brand-600);
  }
  &.active {
    border-color: var(--brand-600);
    background: color-mix(in srgb, var(--brand-600) 10%, transparent);
    color: var(--brand-600);
  }

  .dp-chip-lab {
    font-weight: 500;
  }
  .dp-chip-hint {
    font-size: 12px;
    color: var(--ink-muted);
    letter-spacing: 0.02em;
    font-feature-settings:
      "tnum" 1,
      "lnum" 1;
  }
  &.active .dp-chip-hint {
    color: var(--brand-600);
    opacity: 0.7;
  }

  &.none {
    border-style: dashed;
    color: var(--ink-faint);
    .dp-chip-lab {
      font-weight: 400;
    }
    &:hover,
    &.active {
      border-style: solid;
    }
  }
}

.dp-divider {
  height: 1px;
  background: var(--line);
  margin: 4px 0 14px;
}

/* ---------- 左区:mini 日历 ---------- */
.dp-cal {
  width: 248px;
  max-width: 100%;
  margin: 0;
}

.dp-cal-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin: 0 0 10px;
  padding: 0 2px;

  .dp-nav-group {
    display: flex;
    gap: 4px;
  }

  .dp-nav {
    width: 26px;
    height: 26px;
    border: 1px solid var(--line);
    background: transparent;
    color: var(--ink-muted);
    cursor: pointer;
    border-radius: var(--radius-sm);
    display: inline-flex;
    align-items: center;
    justify-content: center;
    padding: 0;
    transition:
      color 0.12s,
      border-color 0.12s;

    &:hover {
      color: var(--brand-600);
      border-color: var(--brand-600);
    }
    svg {
      display: block;
    }
  }
  .dp-month {
    font-size: 13px;
    letter-spacing: 0.01em;
    color: var(--ink-strong);
    font-weight: 600;
    font-feature-settings:
      "tnum" 1,
      "lnum" 1;
    font-family: var(--font-sans);
    background: transparent;
    border: 0;
    padding: 4px 10px;
    border-radius: var(--radius-sm);
    cursor: pointer;
    transition:
      background 0.12s,
      color 0.12s;

    &:hover {
      background: var(--surface-sunken);
      color: var(--brand-600);
    }
  }
}

.dp-cal-grid {
  display: grid;
  grid-template-columns: repeat(7, 1fr);
  gap: 4px;
}

.dp-wd {
  font-family: var(--font-sans);
  font-size: 12px;
  letter-spacing: 0.02em;
  color: var(--ink-muted);
  text-align: center;
  font-weight: 600;
  padding: 6px 0 10px;
}

.dp-day {
  aspect-ratio: 1;
  height: auto;
  border: 1px solid transparent;
  background: transparent;
  border-radius: var(--radius-sm);
  font-family: var(--font-mono);
  font-size: 14px;
  font-weight: 500;
  color: var(--ink-strong);
  cursor: pointer;
  font-feature-settings:
    "tnum" 1,
    "lnum" 1;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 0;
  position: relative;
  transition:
    background 0.12s,
    border-color 0.12s,
    color 0.12s;

  &:hover {
    background: var(--surface-sunken);
  }
  &.out {
    color: var(--ink-faint);
    opacity: 0.45;
  }
  /* 本月已过日子保持 ink-strong,不染浅 */
  &.today {
    color: var(--brand-600);
    font-weight: 600;

    &::after {
      content: "";
      position: absolute;
      left: 50%;
      bottom: 4px;
      width: 4px;
      height: 4px;
      border-radius: 50%;
      background: var(--brand-600);
      transform: translateX(-50%);
    }
  }
  &.sel {
    background: var(--brand-600);
    border-color: var(--brand-600);
    color: #fff;
    font-weight: 600;

    &::after {
      background: #fff;
    }
    &:hover {
      background: var(--brand-700, var(--brand-600));
    }
  }
}

/* ---------- 左区:时间微调 ---------- */
.dp-time-row {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-top: 14px;
  padding-top: 12px;
  border-top: 1px solid var(--line);
  max-width: 100%;

  .dp-time-eb {
    font-family: var(--font-sans);
    font-size: 13px;
    letter-spacing: 0.01em;
    color: var(--ink-muted);
    font-weight: 600;
  }
  .dp-time-input {
    flex: 1;
    border: 1px solid var(--line);
    border-radius: var(--radius-sm);
    padding: 6px 10px;
    font-size: 12.5px;
    color: var(--ink-strong);
    background: var(--surface-base);
    outline: none;
    font-feature-settings:
      "tnum" 1,
      "lnum" 1;
    transition: border-color 0.12s;

    &:focus {
      border-color: var(--brand-600);
    }
  }
}

/* ---------- 右区:分类列表 ---------- */
.dp-col-list {
  gap: 0;
}

.dp-list {
  display: flex;
  flex-direction: column;
  gap: 2px;
  flex: 1;
}

.dp-list-item {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 7px 10px;
  border: 0;
  background: transparent;
  border-radius: var(--radius-sm);
  cursor: pointer;
  text-align: left;
  font-family: var(--font-sans);
  font-size: 13.5px;
  color: var(--ink-strong);
  transition:
    background 0.12s,
    color 0.12s;

  &:hover {
    background: var(--surface-sunken);
  }
  &.active {
    background: color-mix(in srgb, var(--brand-600) 10%, transparent);
    color: var(--brand-600);
    font-weight: 600;
  }

  .dp-list-dot {
    flex-shrink: 0;
    width: 10px;
    height: 10px;
    border-radius: 50%;

    &.dashed {
      background: transparent !important;
      border: 1px dashed var(--ink-faint);
    }
  }

  .dp-list-name {
    flex: 1;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  &.dp-list-none {
    color: var(--ink-muted);
    &.active {
      color: var(--brand-600);
    }
  }
}

.dp-list-hint {
  font-family: var(--font-sans);
  font-size: 12px;
  letter-spacing: 0.01em;
  color: var(--ink-faint);
  padding: 10px 10px 0;
  margin-top: 8px;
  border-top: 1px solid var(--line);
  font-weight: 400;
}

/* ---------- 响应式 ---------- */
@media (max-width: 720px) {
  .due-panel-inner {
    grid-template-columns: 1fr;
    gap: 18px;
  }
  .dp-col-divider {
    height: 1px;
    background: var(--line);
    width: 100%;
  }
}
@media (max-width: 640px) {
  .due-panel {
    padding: 14px 0;
  }
  .due-panel-inner {
    padding: 0 16px;
  }
  .dp-chip-hint {
    display: none;
  }
}
</style>
