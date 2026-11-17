<script setup lang="ts">
/**
 * 公司日历月历格子 —— 工具页与 HR 维护页共用。
 *
 * 只负责画格子。翻月按钮、详情面板、批量操作条都由各自页面提供:
 * 两页的**格子视觉必须一致**(HR 编辑时看到的染色要和员工看到的一样)。
 * 点击(cellClick)两页都要,始终触发;selectable 只收敛"拖选"这一层交互 ——
 * 为 true 时才会派发 cellEnter / dragEnd、才带 user-select:none 的拖拽手感,
 * 为 false 的工具页仍能点格子看详情,只是不会进入拖选。
 *
 * 首页那块紧凑 mini-cal **不复用本组件** —— 那是另一种密度(无表头、更矮),
 * 硬套会逼这个组件长出模式开关。
 */
import type { DayCell } from "@/utils/companyCalendar";

const props = withDefaults(
  defineProps<{
    cells: DayCell[];
    /** true = HR 编辑页,格子除点击外还可拖选(mousedown 起选/mouseenter 扩选) */
    selectable?: boolean;
    selectedKeys?: string[];
    /** 工具页里"当前查看的那一天" */
    activeKey?: string;
  }>(),
  { selectable: false, selectedKeys: () => [], activeKey: "" }
);

const emit = defineEmits<{
  cellClick: [dateKey: string, event: MouseEvent];
  cellEnter: [dateKey: string];
  dragEnd: [];
}>();

const WEEK = ["日", "一", "二", "三", "四", "五", "六"];

function onDown(cell: DayCell, e: MouseEvent) {
  emit("cellClick", cell.dateKey, e);
}
function onEnter(cell: DayCell) {
  if (props.selectable) emit("cellEnter", cell.dateKey);
}
function onDragEnd() {
  if (props.selectable) emit("dragEnd");
}
</script>

<template>
  <div
    class="mg"
    :class="{ selectable: props.selectable }"
    @mouseup="onDragEnd"
    @mouseleave="onDragEnd"
  >
    <div class="mg-week">
      <span v-for="(w, i) in WEEK" :key="w" class="mg-week-cell" :data-wd="i">
        {{ w }}
      </span>
    </div>
    <div class="mg-grid">
      <button
        v-for="cell in cells"
        :key="cell.dateKey"
        type="button"
        class="mg-cell"
        :data-type="cell.dayType"
        :class="{
          out: !cell.inCurrentMonth,
          today: cell.isToday,
          picked: selectedKeys.includes(cell.dateKey),
          active: activeKey === cell.dateKey
        }"
        @mousedown="onDown(cell, $event)"
        @mouseenter="onEnter(cell)"
      >
        <span class="mg-solar">{{ cell.day }}</span>
        <span
          v-if="cell.lunar"
          class="mg-lunar"
          :data-hl="cell.lunar.solarTerm || cell.lunar.festival ? 'y' : null"
          >{{ cell.lunar.label }}</span
        >
        <span
          v-if="cell.fromOverride && cell.dayType === 'holiday'"
          class="mg-tag holiday"
          >假</span
        >
        <span
          v-else-if="cell.fromOverride && cell.dayType === 'makeup'"
          class="mg-tag makeup"
          >班</span
        >
        <span
          v-else-if="cell.fromOverride && cell.dayType === 'rest'"
          class="mg-tag rest"
          >休</span
        >

        <!--
          每格扩展点。宿主页可以往格子里塞自己的东西(公司日历工具页塞的是
          todo 圆点);人事维护页不传就什么都不渲染。开插槽而不是往组件里加
          markers 之类的 prop,是为了不让共享组件替宿主页的业务操心。
        -->
        <slot name="cell-extra" :cell="cell" />
      </button>
    </div>
  </div>
</template>

<style scoped>
/*
 * 视觉值全部走 var(--mg-*, <默认>) —— 默认值就是门户 STYLE.md 那套外观,
 * 所以人事维护页不传任何变量时长相一个像素都不变。
 * 公司日历工具页(经用户授权豁免 STYLE.md,走生活日历 App 语言)在外层
 * 覆盖这些变量换皮,组件本身不分支、不长模式开关。
 */
.mg.selectable {
  user-select: none;
}

.mg-week {
  display: grid;
  grid-template-columns: repeat(7, 1fr);
  gap: var(--mg-gap, 4px);
  margin-bottom: var(--mg-week-gap, 6px);
}

.mg-week-cell {
  padding: 4px 0;
  font-size: var(--mg-week-size, 13px);
  font-weight: var(--mg-week-weight, 400);
  color: var(--mg-week-fg, var(--ink-muted));
  text-align: center;
}

.mg-week-cell[data-wd="0"],
.mg-week-cell[data-wd="6"] {
  color: var(--mg-week-end-fg, var(--danger));
}

.mg-grid {
  display: grid;
  grid-template-columns: repeat(7, 1fr);
  gap: var(--mg-gap, 4px);
}

.mg-cell {
  position: relative;
  display: flex;
  flex-direction: column;
  gap: var(--mg-cell-gap, 2px);
  align-items: center;
  justify-content: center;
  aspect-ratio: var(--mg-cell-aspect, auto);
  min-height: var(--mg-cell-min-h, 96px);
  padding: var(--mg-cell-pad, 6px 2px);
  background: var(--mg-cell-bg, transparent);
  border: var(--mg-cell-border, 1px solid var(--line));
  border-radius: var(--mg-cell-radius, 10px);
  box-shadow: var(--mg-cell-shadow, none);
  cursor: pointer;
  transition:
    background 0.14s ease-out,
    border-color 0.14s ease-out,
    box-shadow 0.14s ease-out,
    transform 0.14s ease-out;
}

.mg-cell:hover {
  border-color: var(--mg-cell-hover-border, var(--line-strong));
  box-shadow: var(--mg-cell-hover-shadow, none);
  transform: var(--mg-cell-hover-transform, none);
}

/* 作息染色 */
.mg-cell[data-type="holiday"] {
  background: var(
    --mg-holiday-bg,
    color-mix(in srgb, var(--danger) 12%, transparent)
  );
}

.mg-cell[data-type="rest"] {
  background: var(--mg-rest-bg, var(--surface-panel));
}

.mg-cell[data-type="makeup"] {
  background: var(
    --mg-makeup-bg,
    color-mix(in srgb, var(--warning) 14%, transparent)
  );
}

.mg-solar {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: var(--mg-solar-box, auto);
  height: var(--mg-solar-box, auto);
  font-size: var(--mg-solar-size, 16px);
  font-weight: var(--mg-solar-weight, 500);
  color: var(--mg-solar-fg, var(--ink-strong));
  border-radius: var(--mg-solar-radius, 0);
  font-feature-settings: "tnum" 1;
}

.mg-cell[data-type="holiday"] .mg-solar {
  color: var(--mg-holiday-fg, var(--ink-strong));
}

/* 农历是副信息,允许小于正文底线,但中文不进 mono */
.mg-lunar {
  max-width: 100%;
  overflow: hidden;
  font-family: var(--font-sans);
  font-size: var(--mg-lunar-size, 11px);
  line-height: 1.2;
  color: var(--mg-lunar-fg, var(--ink-muted));
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* 有节气或传统节日的那天,宿主页可以把这行点亮 */
.mg-lunar[data-hl] {
  color: var(--mg-lunar-hl-fg, var(--mg-lunar-fg, var(--ink-muted)));
  font-weight: var(--mg-lunar-hl-weight, 400);
}

.mg-cell.out .mg-solar,
.mg-cell.out .mg-lunar {
  color: var(--ink-ghost);
  opacity: var(--mg-out-opacity, 1);
}

.mg-cell.today {
  border-color: var(--mg-today-border, var(--brand-600));
}

.mg-cell.today .mg-solar {
  font-weight: 600;
  color: var(--mg-today-fg, var(--brand-600));
  background: var(--mg-today-bg, transparent);
}

.mg-cell.active,
.mg-cell.picked {
  box-shadow: inset 0 0 0 2px var(--mg-accent, var(--brand-600));
}

.mg-tag {
  position: absolute;
  top: var(--mg-tag-top, 3px);
  right: var(--mg-tag-right, 4px);
  padding: 2px 4px;
  font-family: var(--font-sans);
  font-size: var(--mg-tag-size, 10px);
  line-height: 1;
  border-radius: var(--mg-tag-radius, 4px);
}

.mg-tag.holiday {
  color: var(--mg-tag-holiday-fg, var(--danger));
  background: var(
    --mg-tag-holiday-bg,
    color-mix(in srgb, var(--danger) 16%, transparent)
  );
}

.mg-tag.makeup {
  color: var(--mg-tag-makeup-fg, var(--warning));
  background: var(
    --mg-tag-makeup-bg,
    color-mix(in srgb, var(--warning) 18%, transparent)
  );
}

.mg-tag.rest {
  color: var(--mg-tag-rest-fg, var(--ink-muted));
  background: var(--mg-tag-rest-bg, var(--surface-panel));
}

@media (max-width: 640px) {
  .mg-cell {
    min-height: var(--mg-cell-min-h-sm, 74px);
    border-radius: var(--mg-cell-radius-sm, 8px);
  }

  .mg-solar {
    font-size: var(--mg-solar-size-sm, 15px);
  }
}
</style>
