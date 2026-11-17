<script setup lang="ts">
/**
 * 「人事管理 → 公司日历」维护页。端点 /api/company-calendar/days
 * (PUT / DELETE 挂 require_menu("hr"),菜单只控入口,接口门禁自己成立)。
 *
 * 左侧月历支持单击 / 拖动 / Shift+点击 三种方式选出一段连续日期,底部操作条
 * 把选区设成某个作息类型或恢复默认;右侧是当年全部例外行,可单条删除。
 *
 * 月历数据沿用 task 5(company-calendar/index.vue)同一套纪律:
 * - 拉取范围是 42 格网格的首尾,不是当月 1 号到月末(否则前后补格会跟相邻月对不上)。
 * - loadMonth 用单调请求令牌(reqToken)防止过期请求覆盖新状态。
 * 不同的是:这页的写操作(设类型 / 恢复默认 / 删单天)成功后**直接拿后端返回的
 * 权威数据 patch 本地缓存**,不重新发 GET —— 既不用等一次额外往返,也彻底不会有
 * "mutation 之后的 refetch 与另一次月份切换赛跑"这类竞态,因为压根没有那次 refetch。
 * 右侧年度列表仍然是纯 GET 驱动,同样套请求令牌纪律。
 */
import { ref, computed, onMounted, onUnmounted } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import PageHeader from "@/components/portal/PageHeader.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import MonthGrid from "@/components/CompanyCalendar/MonthGrid.vue";
import CalendarEventsPanel from "@/components/CompanyCalendar/CalendarEventsPanel.vue";
import { CALENDAR_DAYS_CHANGED } from "@/components/CompanyCalendar/useCalendarDays";
import SegmentedControl from "@/components/portal/SegmentedControl.vue";
import {
  buildMonthCells,
  dateKeyOf,
  DAY_TYPE_LABEL,
  type DayCell,
  type DayOverride,
  type DayType
} from "@/utils/companyCalendar";
import {
  listCalendarDays,
  setCalendarDays,
  clearCalendarDays
} from "@/api/company-calendar";

defineOptions({ name: "PortalAdminCompanyCalendar" });

const WEEKDAY_LABEL = ["日", "一", "二", "三", "四", "五", "六"];
// HR 可以录的类型。**刻意不含 rest** —— 周末本来就由默认规则算成休息日,
// 再给一个休息日按钮只会让人以为周末需要手工录。rest 这个类型本身必须保留
// (默认规则每个周末都产出它),只是不给人事当选项。
const DAY_TYPES: DayType[] = ["workday", "holiday", "makeup"];

function parseDateKey(v: string): Date | null {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(v);
  if (!m) return null;
  const y = Number(m[1]);
  const mo = Number(m[2]) - 1;
  const d = Number(m[3]);
  const dt = new Date(y, mo, d);
  if (dt.getFullYear() !== y || dt.getMonth() !== mo || dt.getDate() !== d)
    return null;
  return dt;
}

function monthKey(y: number, m0: number): string {
  return `${y}-${String(m0 + 1).padStart(2, "0")}`;
}

/**
 * 把两个 dateKey 之间(含两端)逐日展开成数组,不要求 a 在 b 之前 ——
 * 拖选时锚点可能在目标格之后(往回拖)。
 */
function expandRange(aKey: string, bKey: string): string[] {
  const a = parseDateKey(aKey);
  const b = parseDateKey(bKey);
  if (!a || !b) return [aKey];
  const start = a.getTime() <= b.getTime() ? a : b;
  const end = a.getTime() <= b.getTime() ? b : a;
  const keys: string[] = [];
  const cur = new Date(start);
  while (cur.getTime() <= end.getTime()) {
    keys.push(dateKeyOf(cur));
    cur.setDate(cur.getDate() + 1);
  }
  return keys;
}

function fmtDate(s: string | null | undefined): string {
  if (!s) return "—";
  return new Date(s).toLocaleString("zh-CN", { hour12: false });
}

const today = new Date();
const calendarMode = ref<"workday" | "events">("workday");
const eventYear = ref(today.getFullYear());
const calendarModes = [
  { label: "公司作息", value: "workday" as const },
  { label: "运营事件", value: "events" as const }
];

// ---------- 左侧月历:视图状态 + 累积缓存(同 task 5 纪律) ----------
const viewYear = ref(today.getFullYear());
const viewMonth0 = ref(today.getMonth());

const overridesCache = ref(new Map<string, DayOverride>());
const loadedMonths = new Set<string>();
const loading = ref(false);
const loadError = ref(false);
let reqToken = 0;

const cells = computed<DayCell[]>(() =>
  buildMonthCells(
    viewYear.value,
    viewMonth0.value,
    overridesCache.value,
    new Date()
  )
);

const monthLabel = computed(
  () => `${viewYear.value}年${viewMonth0.value + 1}月`
);

function patchOverrides(rows: DayOverride[]) {
  const next = new Map(overridesCache.value);
  for (const row of rows) next.set(row.day, row);
  overridesCache.value = next;
}

function removeOverrideRange(start: string, end: string) {
  const next = new Map(overridesCache.value);
  for (const key of expandRange(start, end)) next.delete(key);
  overridesCache.value = next;
}

async function loadMonth(y: number, m0: number) {
  const key = monthKey(y, m0);
  const token = ++reqToken;
  if (loadedMonths.has(key)) {
    loadError.value = false;
    loading.value = false;
    return;
  }
  loading.value = true;
  try {
    const rangeCells = buildMonthCells(y, m0, overridesCache.value, new Date());
    const start = rangeCells[0].dateKey;
    const end = rangeCells[rangeCells.length - 1].dateKey;
    const rows = await listCalendarDays(start, end);
    if (token !== reqToken) return;
    patchOverrides(rows);
    loadedMonths.add(key);
    loadError.value = false;
  } catch {
    if (token !== reqToken) return;
    loadError.value = true;
  } finally {
    if (token === reqToken) loading.value = false;
  }
}

function retryMonth() {
  loadMonth(viewYear.value, viewMonth0.value);
}

function shiftMonth(delta: number) {
  // 翻月清空整个选区(不只是 dragging):选中的日期是翻页前那个月的格子,
  // 翻页后界面上已经看不到它们了,继续持有 selectedKeys/anchorKey 会让
  // 用户在看不到任何选中格的情况下,点"设类型/恢复默认"悄悄写到已经翻走的
  // 那几天(见下方拖选状态机注释的第 3 个洞)。
  resetSelection();
  let y = viewYear.value;
  let m0 = viewMonth0.value + delta;
  if (m0 < 0) {
    m0 = 11;
    y -= 1;
  } else if (m0 > 11) {
    m0 = 0;
    y += 1;
  }
  viewYear.value = y;
  viewMonth0.value = m0;
  loadMonth(y, m0);
}

function goPrevMonth() {
  shiftMonth(-1);
}
function goNextMonth() {
  shiftMonth(1);
}
function goToday() {
  resetSelection();
  viewYear.value = today.getFullYear();
  viewMonth0.value = today.getMonth();
  loadMonth(viewYear.value, viewMonth0.value);
}

// ---------- 选区状态机 ----------
// anchorKey:上一次"非 Shift 单击"落在的格子,拖动和 Shift+点击都从它展开。
// dragging:鼠标是否处于"按下未抬起"的候选拖选状态。
//
// 三种输入方式:
//   单击(无 Shift)      → onCellClick:重置 anchor,选区收缩成这一天,dragging=true
//   按住拖动            → onCellEnter 在 dragging 期间把 anchor..当前 展开成选区
//   Shift + 点击        → onCellClick 收到 shiftKey 时,从 anchor 展开到这一天(不推进 anchor)
//
// 三个边界洞,都在这页处理(不动 MonthGrid.vue):
//   1) 鼠标在格子外松开:MonthGrid 自己的 @mouseup/@mouseleave 已经会在指针离开
//      整个网格时触发 dragEnd;这里再加一层 window 级 mouseup 兜底(onWindowMouseUp),
//      防止指针以任何浏览器没触发 mouseleave 的方式离开网格后,dragging 卡死为 true。
//   2) 拖动开始后按 Escape:onWindowKeydown 只在 dragging 为真时响应,把选区收回到
//      锚点这一天并结束拖选 —— 不清空已经在填的备注,因为用户想撤销的是"扩大范围"
//      这个动作,不是整个操作。
//   3) 月份切换:shiftMonth / goToday 开头都调 resetSelection() 清空整个选区
//      (不只是 dragging)—— 翻页后旧选中的格子已经不在视野里,留着会让
//      "设类型 / 恢复默认"写到用户看不见的日期上;顺带也避免残留的拖选状态
//      被后续 mouseenter 意外延续到新月份的格子上。
const anchorKey = ref<string | null>(null);
const selectedKeys = ref<string[]>([]);
const dragging = ref(false);
const chosenType = ref<DayType | null>(null);
const noteText = ref("");
const submitting = ref(false);

function onCellClick(dateKey: string, event: MouseEvent) {
  if (event.shiftKey && anchorKey.value) {
    selectedKeys.value = expandRange(anchorKey.value, dateKey);
    chosenType.value = null;
    dragging.value = false;
    return;
  }
  anchorKey.value = dateKey;
  selectedKeys.value = [dateKey];
  chosenType.value = null;
  dragging.value = true;
}

function onCellEnter(dateKey: string) {
  if (!dragging.value || !anchorKey.value) return;
  selectedKeys.value = expandRange(anchorKey.value, dateKey);
}

function onDragEnd() {
  dragging.value = false;
}

function onWindowMouseUp() {
  if (dragging.value) dragging.value = false;
}

function onWindowKeydown(e: KeyboardEvent) {
  if (e.key === "Escape" && dragging.value) {
    dragging.value = false;
    if (anchorKey.value) selectedKeys.value = [anchorKey.value];
  }
}

function resetSelection() {
  selectedKeys.value = [];
  anchorKey.value = null;
  chosenType.value = null;
  noteText.value = "";
  dragging.value = false;
}

/**
 * 提交范围:直接取选区里最小 / 最大的 dateKey(字符串比较对 YYYY-MM-DD 就是
 * 时间顺序比较,不用转 Date)。
 *
 * 这样做是安全的,前提是选区**保证连续**——单击只选一天;拖动和 Shift+点击
 * 都是靠上面的 expandRange() 逐日展开出来的,不可能有洞。如果将来有人加了
 * "不连续多选"(比如 Ctrl+点击叠加勾选),这里会静默地把选区之间的空隙也一起
 * 覆盖掉,必须同步改成对每个不连续子区间分别发请求。
 */
function currentRange(): [string, string] | null {
  if (!selectedKeys.value.length) return null;
  const sorted = [...selectedKeys.value].sort();
  return [sorted[0], sorted[sorted.length - 1]];
}

// 选区从来不是"看不见的抽象数字",操作条和成功提示都要把具体日期亮出来 ——
// 即便翻月已经清空选区,点击当下这一次操作前也该让用户看清自己要改什么。
function formatRangeLabel(start: string, end: string): string {
  const s = start.slice(5);
  const e = end.slice(5);
  return s === e ? s : `${s} ~ ${e}`;
}

const selectedRangeLabel = computed(() => {
  const range = currentRange();
  return range ? formatRangeLabel(range[0], range[1]) : "";
});

async function applyDayType(dt: DayType) {
  const range = currentRange();
  if (!range || submitting.value) return;
  const [start, end] = range;
  const rangeLabel = formatRangeLabel(start, end);
  chosenType.value = dt;
  submitting.value = true;
  const trimmedNote = noteText.value.trim();
  try {
    const rows = await setCalendarDays({
      start,
      end,
      day_type: dt,
      note: trimmedNote ? trimmedNote : null
    });
    patchOverrides(rows);
    window.dispatchEvent(new Event(CALENDAR_DAYS_CHANGED));
    // 写成功后主动让 reqToken 失效:这一刻可能有一次翻月触发的 loadMonth GET
    // 正在飞行,它读到的是这次写之前的服务端状态,晚于这次写落地的话会把刚
    // patch 好的数据覆盖回旧值。bump 之后要顺手把 loading 收掉 —— loadMonth
    // 的 finally 只在 token 仍等于 reqToken 时才收 loading,外部 bump 会让那次
    // 收尾的判断条件永远为假,遮罩会卡死(姊妹页已经踩过一次这个坑)。
    reqToken += 1;
    loading.value = false;
    ElMessage.success(`已设置为${DAY_TYPE_LABEL[dt]}(${rangeLabel})`);
    resetSelection();
    loadYear(listYear.value);
  } catch (e: any) {
    // 失败:保留选区和已填的备注,方便直接重试,不是把用户的输入抹掉重来。
    // 但高亮的类型按钮必须清掉 —— 否则错误提示消失后,界面会一直显示"已应用"
    // 某个类型,而这次写实际失败了。
    chosenType.value = null;
    ElMessage.error(e?.response?.data?.detail || "设置失败，请重试");
  } finally {
    submitting.value = false;
  }
}

async function restoreDefault() {
  const range = currentRange();
  if (!range || submitting.value) return;
  const [start, end] = range;
  const dayCount = selectedKeys.value.length;
  const rangeLabel = formatRangeLabel(start, end);
  // 选区覆盖 >1 天时才弹确认:这是不可撤销的批量删除,选区可能覆盖到 42 格
  // 网格里用户没有特别留意的边角日期(比如上/下月的补齐格)。
  if (dayCount > 1) {
    try {
      await ElMessageBox.confirm(
        `将删除 ${dayCount} 天的自定义作息(${rangeLabel})，此操作不可撤销，确认继续？`,
        "恢复默认",
        {
          confirmButtonText: "确认恢复",
          cancelButtonText: "取消",
          type: "warning"
        }
      );
    } catch {
      return;
    }
  }
  submitting.value = true;
  try {
    await clearCalendarDays(start, end);
    removeOverrideRange(start, end);
    window.dispatchEvent(new Event(CALENDAR_DAYS_CHANGED));
    // 同 applyDayType:写成功后让 reqToken 失效,避免飞行中的 loadMonth GET
    // 把刚删掉的数据重新 patch 回缓存;顺带手动收 loading,防止 finally 里的
    // token 校验条件因外部 bump 永远为假而卡死遮罩。
    reqToken += 1;
    loading.value = false;
    ElMessage.success(`已恢复默认作息(${rangeLabel})`);
    resetSelection();
    loadYear(listYear.value);
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || "恢复默认失败，请重试");
  } finally {
    submitting.value = false;
  }
}

function cancelSelection() {
  resetSelection();
}

// ---------- 右侧:当年全部例外行 ----------
const listYear = ref(today.getFullYear());
const yearRows = ref<DayOverride[]>([]);
const yearLoading = ref(false);
const yearLoadError = ref(false);
let yearReqToken = 0;

const yearEmptyTitle = computed(() =>
  listYear.value === today.getFullYear()
    ? "今年还没录过任何例外"
    : `${listYear.value}年还没录过任何例外`
);

async function loadYear(y: number) {
  const token = ++yearReqToken;
  yearLoading.value = true;
  try {
    const rows = await listCalendarDays(`${y}-01-01`, `${y}-12-31`);
    if (token !== yearReqToken) return;
    yearRows.value = [...rows].sort((a, b) =>
      a.day < b.day ? -1 : a.day > b.day ? 1 : 0
    );
    yearLoadError.value = false;
  } catch {
    if (token !== yearReqToken) return;
    yearLoadError.value = true;
  } finally {
    if (token === yearReqToken) yearLoading.value = false;
  }
}

function goPrevYear() {
  listYear.value -= 1;
  loadYear(listYear.value);
}
function goNextYear() {
  listYear.value += 1;
  loadYear(listYear.value);
}
function retryYear() {
  loadYear(listYear.value);
}

function weekdayOf(day: string): string {
  const d = parseDateKey(day);
  return d ? WEEKDAY_LABEL[d.getDay()] : "";
}

const deletingKeys = ref<Set<string>>(new Set());

// 单条删除不弹确认(有意的不对称):这里删的是年度列表里一行看得见、
// 日期/类型/备注/操作人都标全的记录,不是像 restoreDefault 那样可能覆盖到
// 用户看不见的整段选区 —— 对这种单行操作加确认反而是过度设计。
async function deleteRow(day: string) {
  if (deletingKeys.value.has(day)) return;
  deletingKeys.value = new Set(deletingKeys.value).add(day);
  try {
    await clearCalendarDays(day, day);
    removeOverrideRange(day, day);
    window.dispatchEvent(new Event(CALENDAR_DAYS_CHANGED));
    // 同 applyDayType/restoreDefault:防止飞行中的 loadMonth GET 把这一天
    // 重新 patch 回缓存。
    reqToken += 1;
    loading.value = false;
    // 同理:防止飞行中的 loadYear GET(比如 applyDayType 那次)把这一天重新
    // patch 回年度列表,把刚删掉的行又变回来。bump 后手动收 yearLoading——
    // loadYear 的 finally 只在 token 仍等于 yearReqToken 时才收,外部 bump
    // 会让那次收尾判断永远为假,遮罩卡死。
    yearReqToken += 1;
    yearLoading.value = false;
    yearRows.value = yearRows.value.filter(r => r.day !== day);
    ElMessage.success("已删除");
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || "删除失败，请重试");
  } finally {
    const next = new Set(deletingKeys.value);
    next.delete(day);
    deletingKeys.value = next;
  }
}

onMounted(() => {
  loadMonth(viewYear.value, viewMonth0.value);
  loadYear(listYear.value);
  window.addEventListener("mouseup", onWindowMouseUp);
  window.addEventListener("keydown", onWindowKeydown);
});
onUnmounted(() => {
  window.removeEventListener("mouseup", onWindowMouseUp);
  window.removeEventListener("keydown", onWindowKeydown);
});
</script>

<template>
  <div class="hc-page">
    <PageHeader
      title="公司日历"
      :subtitle="
        calendarMode === 'events' ? `${eventYear}年运营事件` : monthLabel
      "
    >
      <SegmentedControl
        v-model="calendarMode"
        :options="calendarModes"
        aria-label="日历设置内容"
      />
      <div v-show="calendarMode === 'workday'" class="hc-nav">
        <button
          type="button"
          class="hc-nav-btn"
          :disabled="submitting"
          @click="goPrevMonth"
        >
          ‹ 上月
        </button>
        <button
          type="button"
          class="hc-nav-btn"
          :disabled="submitting"
          @click="goToday"
        >
          今天
        </button>
        <button
          type="button"
          class="hc-nav-btn"
          :disabled="submitting"
          @click="goNextMonth"
        >
          下月 ›
        </button>
      </div>
    </PageHeader>

    <div v-if="loadError && calendarMode === 'workday'" class="hc-error">
      <span>作息数据没拉到，当前只按周末规则显示</span>
      <button type="button" class="hc-retry" @click="retryMonth">重试</button>
    </div>

    <div v-show="calendarMode === 'workday'" class="hc-body">
      <div class="hc-left">
        <div v-loading="loading" class="hc-grid-wrap">
          <MonthGrid
            :cells="cells"
            selectable
            :selected-keys="selectedKeys"
            @cell-click="onCellClick"
            @cell-enter="onCellEnter"
            @drag-end="onDragEnd"
          />
        </div>

        <div v-if="selectedKeys.length" class="hc-actionbar">
          <span class="hc-selected-count"
            >已选 {{ selectedKeys.length }} 天 · {{ selectedRangeLabel }}</span
          >

          <div class="hc-type-btns">
            <el-button
              v-for="dt in DAY_TYPES"
              :key="dt"
              size="default"
              :type="chosenType === dt ? 'primary' : 'default'"
              :disabled="submitting"
              @click="applyDayType(dt)"
            >
              {{ DAY_TYPE_LABEL[dt] }}
            </el-button>
          </div>

          <el-input
            v-model="noteText"
            class="hc-note"
            placeholder="备注(选填)"
            maxlength="64"
            :disabled="submitting"
          />

          <div class="hc-util-btns">
            <el-button
              size="default"
              type="danger"
              plain
              :disabled="submitting"
              @click="restoreDefault"
            >
              恢复默认
            </el-button>
            <el-button
              size="default"
              text
              :disabled="submitting"
              @click="cancelSelection"
            >
              取消选择
            </el-button>
          </div>
        </div>
      </div>

      <aside class="hc-year">
        <div class="hc-year-head">
          <button
            type="button"
            class="hc-nav-btn"
            :disabled="submitting"
            @click="goPrevYear"
          >
            ‹
          </button>
          <span class="hc-year-label">{{ listYear }} 年</span>
          <button
            type="button"
            class="hc-nav-btn"
            :disabled="submitting"
            @click="goNextYear"
          >
            ›
          </button>
        </div>

        <div v-if="yearLoadError" class="hc-error">
          <span>例外列表没拉到</span>
          <button type="button" class="hc-retry" @click="retryYear">
            重试
          </button>
        </div>

        <div v-else v-loading="yearLoading" class="hc-year-body">
          <EmptyState
            v-if="!yearLoading && yearRows.length === 0"
            icon="ri/calendar-line"
            :title="yearEmptyTitle"
            description="日历现在按「周末休息、周一至周五上班」显示。"
          />

          <ul v-else class="hc-row-list">
            <li v-for="row in yearRows" :key="row.day" class="hc-row">
              <span class="hc-row-date mono">{{ row.day }}</span>
              <span class="hc-row-weekday">星期{{ weekdayOf(row.day) }}</span>
              <span class="hc-row-type" :data-type="row.day_type">
                {{ DAY_TYPE_LABEL[row.day_type] }}
              </span>
              <span class="hc-row-note">{{ row.note || "—" }}</span>
              <span class="hc-row-by">{{ row.updated_by_name || "—" }}</span>
              <span class="hc-row-at mono">{{ fmtDate(row.updated_at) }}</span>
              <el-button
                size="small"
                link
                type="danger"
                :disabled="deletingKeys.has(row.day)"
                @click="deleteRow(row.day)"
              >
                删除
              </el-button>
            </li>
          </ul>
        </div>
      </aside>
    </div>
    <template v-if="calendarMode === 'events'">
      <div class="hc-event-year">
        <span>查看年份</span
        ><el-input-number
          v-model="eventYear"
          :min="1"
          :max="9999"
          :precision="0"
          aria-label="事件年份"
        />
      </div>
      <CalendarEventsPanel
        :start="`${eventYear}-01-01`"
        :end="`${eventYear}-12-31`"
        manage
      />
    </template>
  </div>
</template>

<style scoped lang="scss">
.hc-event-year {
  display: flex;
  align-items: center;
  gap: 12px;
  color: var(--ink-body);
  font-size: var(--text-reading);
}
.hc-page {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

/* ---------- 翻月 / 翻年控件 ---------- */
.hc-nav {
  display: inline-flex;
  gap: 6px;
}

.hc-nav-btn {
  padding: 6px 12px;
  font-family: var(--font-sans);
  font-size: 13px;
  color: var(--ink-body);
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: 8px;
  cursor: pointer;
  transition:
    border-color 0.12s ease-out,
    color 0.12s ease-out;

  &:hover:not(:disabled) {
    color: var(--ink-strong);
    border-color: var(--line-strong);
  }

  &:disabled {
    color: var(--ink-ghost);
    cursor: not-allowed;
  }
}

/* ---------- 失败提示条(月历 / 年度列表共用) ---------- */
.hc-error {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 14px;
  background: color-mix(in srgb, var(--danger) 8%, transparent);
  border-left: 3px solid var(--danger);
  border-radius: 0 10px 10px 0;
  font-size: 13.5px;
  color: var(--ink-body);
}

.hc-retry {
  flex: none;
  padding: 4px 12px;
  font-family: var(--font-sans);
  font-size: 13.5px;
  color: var(--danger);
  background: transparent;
  border: 1px solid color-mix(in srgb, var(--danger) 40%, transparent);
  border-radius: 8px;
  cursor: pointer;

  &:hover {
    background: color-mix(in srgb, var(--danger) 12%, transparent);
  }
}

/* ---------- 主体:月历 + 年度列表 ---------- */
.hc-body {
  display: flex;
  align-items: flex-start;
  gap: 20px;
}

.hc-left {
  display: flex;
  flex: 1 1 auto;
  flex-direction: column;
  min-width: 0;
  gap: 16px;
}

.hc-grid-wrap {
  min-width: 0;
}

/* ---------- 底部操作条:选中后出现,贴底不遮月历 ---------- */
.hc-actionbar {
  position: sticky;
  bottom: 0;
  z-index: 2;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px 14px;
  padding: 12px 16px;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: 16px;
  box-shadow: 0 -2px 12px color-mix(in srgb, var(--ink-strong) 8%, transparent);
}

.hc-selected-count {
  flex: none;
  font-size: 13.5px;
  font-weight: 600;
  color: var(--ink-strong);
}

.hc-type-btns {
  display: flex;
  flex: none;
  flex-wrap: wrap;
  gap: 8px;
}

.hc-note {
  flex: 1 1 200px;
  min-width: 160px;
}

.hc-util-btns {
  display: flex;
  flex: none;
  gap: 8px;
}

/* ---------- 右侧:年度例外列表 ---------- */
.hc-year {
  display: flex;
  flex: 0 0 340px;
  flex-direction: column;
  min-width: 280px;
  padding: 16px;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: 16px;
  gap: 12px;
}

.hc-year-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.hc-year-label {
  font-family: var(--font-sans);
  font-size: 14px;
  font-weight: 600;
  color: var(--ink-strong);
}

.hc-year-body {
  min-height: 60px;
}

.hc-row-list {
  display: flex;
  flex-direction: column;
  max-height: 520px;
  margin: 0;
  padding: 0;
  overflow-y: auto;
  list-style: none;
}

.hc-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
  padding: 8px 0;
  font-size: 13.5px;
  border-bottom: 1px solid var(--line);

  &:last-child {
    border-bottom: none;
  }
}

.hc-row-date {
  flex: none;
  color: var(--ink-strong);
}

.hc-row-weekday {
  flex: none;
  color: var(--ink-muted);
}

.hc-row-type {
  flex: none;
  font-weight: 600;
  color: var(--ink-strong);

  &[data-type="holiday"] {
    color: var(--danger);
  }

  &[data-type="makeup"] {
    color: var(--warning);
  }

  &[data-type="rest"] {
    color: var(--ink-muted);
  }
}

.hc-row-note {
  flex: 1 1 auto;
  min-width: 0;
  overflow: hidden;
  color: var(--ink-body);
  text-overflow: ellipsis;
  white-space: nowrap;
}

.hc-row-by {
  flex: none;
  color: var(--ink-muted);
}

.hc-row-at {
  flex: none;
  color: var(--ink-muted);
}

/* el-button--small 默认编译成 12px,中文可点击文案在这个项目里不许低于
   13px(见 STYLE.md 字号下限);这里只有删除这一个 small 按钮,收窄作用域
   到 .hc-row 下不会波及别处。 */
.hc-row :deep(.el-button--small) {
  font-size: 13.5px;
}

.mono {
  font-family: var(--font-mono);
}

@media (max-width: 900px) {
  .hc-body {
    flex-direction: column;
  }

  .hc-left {
    width: 100%;
  }

  .hc-year {
    flex: 1 1 auto;
    width: 100%;
    min-width: 0;
  }
}

@media (max-width: 640px) {
  .hc-note {
    width: 100%;
    flex-basis: 100%;
  }

  .hc-row {
    flex-direction: column;
    align-items: flex-start;
    gap: 4px;
  }
}
</style>
