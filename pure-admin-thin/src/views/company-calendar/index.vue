<script setup lang="ts">
/**
 * 公司日历 — 只读工具页。
 *
 * 🔴 本页经用户明确授权**豁免 STYLE.md**(同 lunch-roulette,见 STYLE.md §0.5):
 * 内容是农历 / 节气 / 传统节日 / 放假安排,生活节令属性远大于办公属性,
 * 走「现代生活日历 App」语言 —— 暖中性底、大圆角卡片、柔和阴影、今天填充高亮。
 * 配色定义在本页 .cc-page 上的 --cal-* 局部变量里(含 html.dark 覆盖),
 * 并通过 --mg-* 覆盖 MonthGrid 的外观;MonthGrid 自身不分支,人事维护页仍是门户原生外观。
 *
 * 全体员工都能看到这页(菜单 ACL 见 migration 079),所以数据拉取失败
 * 绝不能静默退化成"按周末规则显示"却不说明 —— 那等于替 HR 撒谎。
 * 失败时保留 hairline 提示条 + 重试,格子仍然用默认规则先画出来(不空白)。
 */
import { ref, computed, onMounted, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import MonthGrid from "@/components/CompanyCalendar/MonthGrid.vue";
import {
  buildMonthCells,
  dateKeyOf,
  DAY_TYPE_LABEL,
  isRestType,
  type DayCell
} from "@/utils/companyCalendar";
import { useCalendarDays } from "@/components/CompanyCalendar/useCalendarDays";
import { listTodos, type Todo } from "@/api/todo";
import { lunarOf } from "@/utils/lunar";
import CalendarEventsPanel from "@/components/CompanyCalendar/CalendarEventsPanel.vue";
import {
  calendarEventsOn,
  EVENT_COUNTRIES
} from "@/components/CompanyCalendar/calendarEvents";
import type { CalendarEvent } from "@/api/company-calendar";

defineOptions({ name: "CompanyCalendarIndex" });

const route = useRoute();
const router = useRouter();

const WEEKDAY_LABEL = ["日", "一", "二", "三", "四", "五", "六"];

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

function daysInMonth(y: number, m0: number): number {
  return new Date(y, m0 + 1, 0).getDate();
}

// ---------- 视图状态 ----------
const today = new Date();
const viewYear = ref(today.getFullYear());
const viewMonth0 = ref(today.getMonth());
const activeKey = ref(dateKeyOf(today));
const filteredEvents = ref<CalendarEvent[]>([]);
const eventRange = computed(() => ({
  start: dateKeyOf(new Date(viewYear.value, viewMonth0.value, 1)),
  end: dateKeyOf(new Date(viewYear.value, viewMonth0.value + 1, 0))
}));
const activeEvents = computed(() =>
  calendarEventsOn(filteredEvents.value, activeKey.value)
);
function eventTitle(day: string) {
  return calendarEventsOn(filteredEvents.value, day)
    .map(event => `${EVENT_COUNTRIES[event.country]} · ${event.title}`)
    .join("\n");
}

// 查询包含跨月补格的完整 42 天；翻月、页面激活及人事保存后重新核实。
const calendarRange = computed(() => {
  const grid = buildMonthCells(viewYear.value, viewMonth0.value, new Map());
  return { start: grid[0].dateKey, end: grid[grid.length - 1].dateKey };
});
const {
  overrides: overridesCache,
  loading,
  loadError,
  reload: retry
} = useCalendarDays(calendarRange);

const cells = computed<DayCell[]>(() =>
  buildMonthCells(
    viewYear.value,
    viewMonth0.value,
    overridesCache.value,
    new Date()
  )
);

/* ---------- 我的待办联动 ---------- */
const todos = ref<Todo[]>([]);

/** 按到期日聚合。首页也做同样的事,但那边只要个圆点,这边要连标题一起列。 */
const todosByDate = computed(() => {
  const map = new Map<string, Todo[]>();
  for (const t of todos.value) {
    if (!t.due_at) continue;
    const key = dateKeyOf(new Date(t.due_at));
    const arr = map.get(key);
    if (arr) arr.push(t);
    else map.set(key, [t]);
  }
  return map;
});

function todosOn(key: string): Todo[] {
  return todosByDate.value.get(key) ?? [];
}

/** 逾期 > 未完成 > 全部完成,一格只显示最紧的那一档。 */
function todoTone(list: Todo[]): "overdue" | "pending" | "done" {
  const now = Date.now();
  const pending = list.filter(t => t.status === "pending");
  if (pending.some(t => t.due_at && new Date(t.due_at).getTime() < now))
    return "overdue";
  return pending.length ? "pending" : "done";
}

const activeTodos = computed(() =>
  activeKey.value ? todosOn(activeKey.value) : []
);

/**
 * 🔴 待办拉取失败**不**升级成页面级报错条。
 * 这页的主题是公司作息 —— 作息拉不到必须大声说(见 loadError),
 * 因为默认周末底色会冒充真实数据;待办只是附加信息,挂了就不显示圆点,
 * 不该盖住主内容,更不该让人以为作息也没拿到。
 */
async function loadTodos() {
  try {
    const res: any = await listTodos();
    todos.value = (res.data ?? res) as Todo[];
  } catch {
    todos.value = [];
  }
}

/** 当月作息汇总 —— 右栏光有"选中那天"撑不住,这才是大家真正想一眼看到的。 */
const monthStats = computed(() => {
  const inMonth = cells.value.filter(c => c.inCurrentMonth);
  const holiday = inMonth.filter(c => c.dayType === "holiday").length;
  const rest = inMonth.filter(c => c.dayType === "rest").length;
  const makeup = inMonth.filter(c => c.dayType === "makeup").length;
  return {
    off: holiday + rest,
    work: inMonth.length - holiday - rest,
    holiday,
    makeup
  };
});

/** 头部副行:今天是几月几号星期几、农历哪天 —— 生活日历第一眼想看的就是这个。 */
const todayLine = computed(() => {
  const t = new Date();
  const base = `今天 ${t.getMonth() + 1} 月 ${t.getDate()} 日 · 星期${WEEKDAY_LABEL[t.getDay()]}`;
  // 直接算今天的农历,**不要**去当前月的格子里找 —— 翻到别的月份时今天不在
  // 42 格里,那样农历会静默消失(实测翻到 5 月就复现)。
  const lunar = lunarOf(t);
  if (!lunar) return base;
  const extra = lunar.solarTerm || lunar.festival;
  return `${base} · 农历${lunar.monthName}${lunar.dayName}${extra ? ` · ${extra}` : ""}`;
});

const monthLabel = computed(
  () => `${viewYear.value}年${viewMonth0.value + 1}月`
);

const activeCell = computed<DayCell | null>(
  () => cells.value.find(c => c.dateKey === activeKey.value) ?? null
);

const activeSolarLabel = computed(() => {
  const c = activeCell.value;
  if (!c) return "";
  return `${c.date.getFullYear()}年${c.date.getMonth() + 1}月${c.date.getDate()}日`;
});

const conclusionText = computed(() => {
  const c = activeCell.value;
  if (!c) return "";
  const subject = c.isToday ? "今天" : "当天";
  return isRestType(c.dayType) ? `${subject}休息` : `${subject}上班`;
});

/* ---------- 距今多少天 ---------- */
const MS_PER_DAY = 86_400_000;

/**
 * 按「日历天」算,不是拿两个时间戳直接除 —— 两边都先归零到各自当天 00:00,
 * 否则只要现在过了中午,明天就会算成 0 天。
 */
const daysFromToday = computed<number | null>(() => {
  const c = activeCell.value;
  if (!c) return null;
  const n = new Date();
  const from = new Date(n.getFullYear(), n.getMonth(), n.getDate()).getTime();
  const to = new Date(
    c.date.getFullYear(),
    c.date.getMonth(),
    c.date.getDate()
  ).getTime();
  return Math.round((to - from) / MS_PER_DAY);
});

const distanceText = computed(() => {
  const d = daysFromToday.value;
  if (d === null) return "";
  if (d === 0) return "就是今天";
  return d > 0 ? `${d} 天后` : `${-d} 天前`;
});

/* ---------- 黄历宜忌(仅供参考) ---------- */
/**
 * 数据来自开源库 lunar-typescript(MIT,https://github.com/6tail/lunar-typescript):
 * 6tail 的 lunar 系列是中文圈老黄历算法事实上的通用实现,纯离线推算、零第三方依赖,
 * 不发任何请求 —— 内网能用,也不会把员工看了哪天传出去。
 *
 * 它内置完整的宜忌 / 神煞 / 星宿表,单文件 ~420KB,所以走**动态 import** 单独成 chunk:
 * 只有进这一页才下载,不进主包。
 */
interface Almanac {
  /** 日干支,如「甲午」 */
  ganZhi: string;
  /** 黄道 / 黑道 */
  daoType: string;
  /** 吉 / 凶 */
  luck: string;
  /** 值日天神,如「金匮」 */
  tianShen: string;
  /** 建除十二值星,如「收」 */
  zhiXing: string;
  /** 二十八宿,如「角」 */
  xiu: string;
  xiuLuck: string;
  /** 「冲(戊子)鼠 煞北」 */
  chongSha: string;
  yi: string[];
  ji: string[];
}

type LunarFactory = (y: number, m: number, d: number) => any;
const lunarFactory = ref<LunarFactory | null>(null);
const almanacFailed = ref(false);

async function loadAlmanacLib() {
  try {
    const { Solar } = await import("lunar-typescript");
    lunarFactory.value = (y, m, d) => Solar.fromYmd(y, m, d).getLunar();
  } catch {
    // 宜忌只是附加信息,加载不出来就不画这一块(同 loadTodos 的处理);但要留一行说明,
    // 免得看的人以为"这天本来就没有宜忌"。必须大声报错的是作息,不是这里。
    almanacFailed.value = true;
  }
}

const almanac = computed<Almanac | null>(() => {
  const make = lunarFactory.value;
  const c = activeCell.value;
  if (!make || !c) return null;
  const l = make(c.date.getFullYear(), c.date.getMonth() + 1, c.date.getDate());
  return {
    ganZhi: l.getDayInGanZhi(),
    daoType: l.getDayTianShenType(),
    luck: l.getDayTianShenLuck(),
    tianShen: l.getDayTianShen(),
    zhiXing: l.getZhiXing(),
    xiu: l.getXiu(),
    xiuLuck: l.getXiuLuck(),
    chongSha: `冲${l.getDayChongDesc()} 煞${l.getDaySha()}`,
    yi: l.getDayYi(),
    ji: l.getDayJi()
  };
});

function shiftMonth(delta: number) {
  const activeDate =
    parseDateKey(activeKey.value) ??
    new Date(viewYear.value, viewMonth0.value, 1);
  const dayOfMonth = activeDate.getDate();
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
  // 尽量跟着走同一个"号数"(超出新月天数就落到月末),而不是每次翻月都清空选中。
  activeKey.value = dateKeyOf(
    new Date(y, m0, Math.min(dayOfMonth, daysInMonth(y, m0)))
  );
}

function goPrevMonth() {
  shiftMonth(-1);
}

function goNextMonth() {
  shiftMonth(1);
}

function goToday() {
  const t = new Date();
  viewYear.value = t.getFullYear();
  viewMonth0.value = t.getMonth();
  activeKey.value = dateKeyOf(t);
}

function pick(dateKey: string) {
  activeKey.value = dateKey;
}

watch(
  () => route.query.date,
  q => {
    const initial = typeof q === "string" ? parseDateKey(q) : null;
    if (initial) {
      viewYear.value = initial.getFullYear();
      viewMonth0.value = initial.getMonth();
      activeKey.value = dateKeyOf(initial);
    }
  },
  { immediate: true }
);
onMounted(() => {
  loadTodos();
  loadAlmanacLib();
});
</script>

<template>
  <div class="cc-page">
    <header class="cc-head">
      <div class="cc-head-main">
        <h1 class="cc-title">{{ monthLabel }}</h1>
        <p class="cc-sub">{{ todayLine }}</p>
      </div>
      <div class="cc-nav">
        <button
          type="button"
          class="cc-nav-btn"
          aria-label="上一个月"
          @click="goPrevMonth"
        >
          ‹
        </button>
        <button type="button" class="cc-nav-btn wide" @click="goToday">
          今天
        </button>
        <button
          type="button"
          class="cc-nav-btn"
          aria-label="下一个月"
          @click="goNextMonth"
        >
          ›
        </button>
      </div>
    </header>

    <!-- 不静默:拉取失败仍然要说明白,而不是让默认周末规则冒充真实作息。 -->
    <div v-if="loadError" class="cc-error" role="alert">
      <span>公司作息暂时无法核实，放假与补班请以人事通知为准</span>
      <button type="button" class="cc-retry" @click="retry">重试</button>
    </div>

    <div class="cc-body">
      <div v-loading="loading" class="cc-grid-wrap">
        <MonthGrid :cells="cells" :active-key="activeKey" @cell-click="pick">
          <template #cell-extra="{ cell }">
            <span
              v-if="eventTitle(cell.dateKey)"
              class="cc-event-mark"
              :title="eventTitle(cell.dateKey)"
              >节</span
            >
            <span
              v-if="todosOn(cell.dateKey).length"
              class="cc-todo-dot"
              :data-tone="todoTone(todosOn(cell.dateKey))"
              :title="todosOn(cell.dateKey).length + ' 条待办'"
            />
          </template>
        </MonthGrid>

        <!-- 四种底色不解释就没人看得懂,图例是必需信息不是装饰 -->
        <div class="cc-legend">
          <span class="cc-lg"><i data-type="workday" />工作日</span>
          <span class="cc-lg"><i data-type="rest" />休息日</span>
          <span class="cc-lg"><i data-type="holiday" />假期</span>
          <span class="cc-lg"><i data-type="makeup" />调休补班</span>
          <span class="cc-lg"><b class="cc-event-key">节</b>运营事件</span>
          <span class="cc-lg-note">假、班角标来自人事作息设置</span>
        </div>
      </div>

      <aside class="cc-detail">
        <template v-if="activeCell">
          <div class="ccd-head">
            <span class="ccd-solar">{{ activeSolarLabel }}</span>
            <span class="ccd-weekday"
              >星期{{ WEEKDAY_LABEL[activeCell.weekday] }}</span
            >
          </div>

          <div v-if="activeCell.lunar" class="ccd-lunar">
            农历{{ activeCell.lunar.monthName }}{{ activeCell.lunar.dayName }}
          </div>

          <div class="ccd-tags">
            <span v-if="activeCell.lunar?.solarTerm" class="ccd-tag term">
              {{ activeCell.lunar.solarTerm }}
            </span>
            <span v-if="activeCell.lunar?.festival" class="ccd-tag festival">
              {{ activeCell.lunar.festival }}
            </span>
          </div>

          <div class="ccd-divider" />

          <div class="ccd-row">
            <span class="ccd-label">距今</span>
            <span class="ccd-value" :data-today="daysFromToday === 0">
              {{ distanceText }}
            </span>
          </div>

          <div class="ccd-row">
            <span class="ccd-label">作息</span>
            <span class="ccd-value" :data-type="activeCell.dayType">
              {{ DAY_TYPE_LABEL[activeCell.dayType] }}
            </span>
          </div>

          <div v-if="activeCell.note" class="ccd-row">
            <span class="ccd-label">备注</span>
            <span class="ccd-value">{{ activeCell.note }}</span>
          </div>

          <div class="ccd-conclusion">{{ conclusionText }}</div>
          <template v-if="activeEvents.length">
            <div class="ccd-divider" />
            <div class="ccd-month-title">当天运营事件</div>
            <p
              v-for="event in activeEvents"
              :key="event.id"
              class="cc-selected-event"
            >
              {{ EVENT_COUNTRIES[event.country] }} · {{ event.title }}
            </p>
          </template>

          <!-- 黄历宜忌 —— 传统民俗,和上面的公司作息是两回事,所以单独一段并显式标注仅供参考 -->
          <template v-if="almanac">
            <div class="ccd-divider" />
            <div class="ccd-month-title">黄历宜忌 · 仅供参考</div>
            <div class="ccd-alm">
              <div class="ccd-alm-head">
                <span
                  class="ccd-alm-badge"
                  :data-luck="almanac.luck === '吉' ? 'good' : 'bad'"
                >
                  {{ almanac.daoType }}{{ almanac.luck }}日
                </span>
                <span class="ccd-alm-gz">
                  {{ almanac.ganZhi }}日 · {{ almanac.zhiXing }}日 ·
                  {{ almanac.tianShen }}
                </span>
              </div>

              <div class="ccd-alm-row" data-kind="yi">
                <span class="ccd-alm-key">宜</span>
                <span class="ccd-alm-list">
                  {{ almanac.yi.length ? almanac.yi.join("、") : "—" }}
                </span>
              </div>

              <div class="ccd-alm-row" data-kind="ji">
                <span class="ccd-alm-key">忌</span>
                <span class="ccd-alm-list">
                  {{ almanac.ji.length ? almanac.ji.join("、") : "—" }}
                </span>
              </div>

              <div class="ccd-alm-meta">
                {{ almanac.chongSha }} · {{ almanac.xiu }}宿（{{
                  almanac.xiuLuck
                }}）
              </div>
            </div>
            <p class="ccd-alm-note">
              传统民俗内容，<b>仅供参考</b>，不作任何决策依据。数据由开源库
              <a
                class="ccd-alm-link"
                href="https://github.com/6tail/lunar-typescript"
                target="_blank"
                rel="noopener noreferrer"
                >lunar-typescript</a
              >（MIT）在本机离线推算。
            </p>
          </template>
          <p v-else-if="almanacFailed" class="ccd-alm-note">
            黄历宜忌没能加载出来（不影响上面的作息安排）。
          </p>

          <template v-if="activeTodos.length">
            <div class="ccd-divider" />
            <div class="ccd-month-title">
              这天的待办 · {{ activeTodos.length }} 条
            </div>
            <ul class="ccd-todos">
              <li v-for="t in activeTodos" :key="t.id" class="ccd-todo">
                <span class="cc-todo-dot" :data-tone="todoTone([t])" />
                <span class="ccd-todo-title" :data-done="t.status === 'done'">
                  {{ t.title }}
                </span>
              </li>
            </ul>
            <button
              type="button"
              class="ccd-todo-link"
              @click="router.push('/todo')"
            >
              去我的待办 ›
            </button>
          </template>

          <div class="ccd-divider" />

          <div class="ccd-month-title">本月合计</div>
          <div class="ccd-stats">
            <div class="ccd-stat">
              <b>{{ monthStats.work }}</b
              ><span>天上班</span>
            </div>
            <div class="ccd-stat">
              <b>{{ monthStats.off }}</b
              ><span>天休息</span>
            </div>
            <div v-if="monthStats.holiday" class="ccd-stat" data-tone="holiday">
              <b>{{ monthStats.holiday }}</b
              ><span>天法定假</span>
            </div>
            <div v-if="monthStats.makeup" class="ccd-stat" data-tone="makeup">
              <b>{{ monthStats.makeup }}</b
              ><span>天补班</span>
            </div>
          </div>
        </template>

        <div v-else class="ccd-empty">选择一天查看详情</div>
      </aside>
    </div>
    <CalendarEventsPanel
      :start="eventRange.start"
      :end="eventRange.end"
      :active-date="activeKey"
      :initial-countries="
        typeof route.query.countries === 'string' ? route.query.countries : ''
      "
      @filtered="filteredEvents = $event"
    />
  </div>
</template>

<style scoped lang="scss">
.cc-event-mark {
  position: absolute;
  top: 6px;
  left: 6px;
  color: var(--ink-body);
  font-size: var(--text-reading);
  line-height: 1;
}
.cc-event-key {
  color: var(--ink-body);
  font-size: var(--text-reading);
}
.cc-grid-wrap :deep(.mg-grid),
.cc-grid-wrap :deep(.mg-week) {
  grid-template-columns: repeat(7, minmax(0, 1fr));
}
.cc-grid-wrap :deep(.mg-cell) {
  min-width: 0;
  width: 100%;
}
.cc-selected-event {
  color: var(--ink-body);
  font-size: var(--text-reading);
  line-height: 1.6;
}
/* ============================================================
 * 公司日历 · 现代生活日历 App 皮肤
 * 经用户授权豁免 STYLE.md(同 lunch-roulette,见 STYLE.md §0.5)。
 * 配色只在本页 --cal-* 里定义,并往下覆盖 MonthGrid 的 --mg-*。
 * 亮/暗两套都在这里显式写出 —— 本页不吃门户 token,必须自己管暗色。
 * ========================================================= */
.cc-page {
  /* 中性色全部吃门户 token(不自造暖底) —— 亮/暗自动跟随,只有语义色和阴影是本页自己的 */
  --cal-card: var(--surface-panel);
  --cal-card-2: color-mix(in srgb, var(--ink-strong) 6%, var(--surface-panel));
  --cal-ink: var(--ink-strong);
  --cal-ink2: var(--ink-body);
  --cal-ink3: var(--ink-muted);
  --cal-line: var(--line);
  --cal-accent: var(--brand-600);
  --cal-red: var(--danger);
  --cal-amber: var(--warning);
  --cal-green: var(--success);
  --cal-shadow: 0 1px 2px rgb(0 0 0 / 4%), 0 4px 14px rgb(0 0 0 / 5%);
  --cal-shadow-lift: 0 2px 4px rgb(0 0 0 / 6%), 0 10px 24px rgb(0 0 0 / 9%);

  display: flex;
  flex-direction: column;
  gap: 18px;
}

/* 暗色下门户 token 自己会翻,这里只需要把阴影加重(浅色阴影在深底上等于没有) */
:global(html.dark) .cc-page {
  --cal-shadow: 0 1px 2px rgb(0 0 0 / 40%), 0 6px 18px rgb(0 0 0 / 30%);
  --cal-shadow-lift: 0 2px 6px rgb(0 0 0 / 50%), 0 12px 28px rgb(0 0 0 / 40%);
}

/* ---------- 头部 ---------- */
.cc-head {
  display: flex;
  flex-wrap: wrap;
  gap: 14px;
  align-items: flex-end;
  justify-content: space-between;
}

.cc-title {
  margin: 0;
  font-size: 27px;
  font-weight: 600;
  color: var(--cal-ink);
  letter-spacing: -0.01em;
}

.cc-sub {
  margin: 5px 0 0;
  font-size: 14px;
  color: var(--cal-ink2);
}

.cc-nav {
  display: inline-flex;
  gap: 6px;
  align-items: center;
}

.cc-nav-btn {
  min-width: 38px;
  height: 38px;
  padding: 0 12px;
  font-family: var(--font-sans);
  font-size: 15px;
  color: var(--cal-ink2);
  cursor: pointer;
  background: var(--cal-card);
  border: 1px solid var(--cal-line);
  border-radius: 999px;
  box-shadow: var(--cal-shadow);
  transition:
    color 0.14s ease-out,
    box-shadow 0.14s ease-out;
}

.cc-nav-btn:hover {
  color: var(--cal-ink);
  box-shadow: var(--cal-shadow-lift);
}

.cc-nav-btn.wide {
  font-size: 14px;
}

/* ---------- 失败提示条(不静默) ---------- */
.cc-error {
  display: flex;
  gap: 12px;
  align-items: center;
  justify-content: space-between;
  padding: 12px 16px;
  font-size: 14px;
  color: var(--cal-ink);
  background: color-mix(in srgb, var(--cal-red) 10%, var(--cal-card));
  border-radius: 14px;
}

.cc-retry {
  flex: none;
  padding: 6px 14px;
  font-family: var(--font-sans);
  font-size: 14px;
  color: #fff;
  cursor: pointer;
  background: var(--cal-red);
  border: none;
  border-radius: 999px;
}

/* ---------- 主体 ---------- */
.cc-body {
  display: flex;
  gap: 18px;
  align-items: flex-start;
}

.cc-grid-wrap {
  /* MonthGrid 换皮:组件本身不分支,只读这些变量 */
  --mg-gap: 8px;
  /* 锁宽高比而不是锁页面宽度:日历填满可用宽度,格子多宽都不会被拉扁 */
  --mg-cell-aspect: 16 / 9;
  --mg-cell-min-h: 84px;
  --mg-cell-min-h-sm: 76px;
  --mg-cell-radius: 16px;
  --mg-cell-radius-sm: 12px;
  --mg-cell-gap: 4px;
  --mg-cell-bg: var(--cal-card);
  --mg-cell-border: 1px solid transparent;
  --mg-cell-shadow: var(--cal-shadow);
  --mg-cell-hover-border: transparent;
  --mg-cell-hover-shadow: var(--cal-shadow-lift);
  --mg-cell-hover-transform: translateY(-1px);
  --mg-week-size: 13px;
  --mg-week-weight: 500;
  --mg-week-gap: 10px;
  --mg-week-fg: var(--cal-ink3);
  --mg-week-end-fg: var(--cal-red);
  --mg-solar-size: 17px;
  --mg-solar-size-sm: 15px;
  --mg-solar-box: 30px;
  --mg-solar-radius: 999px;
  --mg-solar-fg: var(--cal-ink);
  --mg-lunar-size: 11.5px;
  --mg-lunar-fg: var(--cal-ink3);
  --mg-lunar-hl-fg: var(--cal-red);
  --mg-lunar-hl-weight: 500;
  --mg-holiday-bg: color-mix(in srgb, var(--cal-red) 12%, var(--cal-card));
  --mg-holiday-fg: var(--cal-red);
  --mg-rest-bg: var(--cal-card-2);
  --mg-makeup-bg: color-mix(in srgb, var(--cal-amber) 15%, var(--cal-card));
  --mg-today-bg: var(--cal-accent);
  --mg-today-fg: #fff;
  --mg-today-border: transparent;
  --mg-accent: var(--cal-accent);
  --mg-out-opacity: 0.45;
  --mg-tag-size: 10.5px;
  --mg-tag-radius: 7px;
  --mg-tag-top: 6px;
  --mg-tag-right: 7px;
  --mg-tag-holiday-fg: #fff;
  --mg-tag-holiday-bg: var(--cal-red);
  --mg-tag-makeup-fg: #fff;
  --mg-tag-makeup-bg: var(--cal-amber);
  --mg-tag-rest-fg: var(--cal-ink3);
  --mg-tag-rest-bg: var(--cal-card-2);

  flex: 1 1 auto;
  min-width: 0;
}

/* ---------- 图例 ---------- */
.cc-legend {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 18px;
  align-items: center;
  margin-top: 16px;
  padding-top: 14px;
  border-top: 1px solid var(--cal-line);
}

.cc-lg {
  display: inline-flex;
  gap: 7px;
  align-items: center;
  font-size: 13.5px;
  color: var(--cal-ink2);
}

.cc-lg i {
  width: 15px;
  height: 15px;
  border: 1px solid var(--cal-line);
  border-radius: 5px;
}

.cc-lg i[data-type="workday"] {
  background: var(--cal-card);
}

.cc-lg i[data-type="rest"] {
  background: var(--cal-card-2);
}

.cc-lg i[data-type="holiday"] {
  background: color-mix(in srgb, var(--cal-red) 12%, var(--cal-card));
}

.cc-lg i[data-type="makeup"] {
  background: color-mix(in srgb, var(--cal-amber) 15%, var(--cal-card));
}

.cc-lg-note {
  font-size: 13px;
  color: var(--cal-ink3);
}

/* ---------- 右侧详情 ---------- */
.cc-detail {
  box-sizing: border-box;
  flex: 0 0 340px;
  min-width: 280px;
  padding: 20px;
  background: var(--cal-card);
  border-radius: 18px;
  box-shadow: var(--cal-shadow);
}

.ccd-head {
  display: flex;
  gap: 9px;
  align-items: baseline;
}

.ccd-solar {
  font-size: 21px;
  font-weight: 600;
  color: var(--cal-ink);
}

.ccd-weekday {
  font-size: 14px;
  color: var(--cal-ink2);
}

.ccd-lunar {
  margin-top: 4px;
  font-size: 14px;
  color: var(--cal-ink2);
}

.ccd-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 7px;
  margin-top: 12px;
}

.ccd-tags:empty {
  display: none;
}

.ccd-tag {
  padding: 4px 11px;
  font-size: 13.5px;
  border-radius: 999px;
}

.ccd-tag.term {
  color: var(--cal-ink2);
  background: var(--cal-card-2);
}

.ccd-tag.festival {
  color: #fff;
  background: var(--cal-red);
}

.ccd-divider {
  height: 1px;
  margin: 16px 0;
  background: var(--cal-line);
}

.ccd-row {
  display: flex;
  gap: 12px;
  justify-content: space-between;
  padding: 7px 0;
  font-size: 14px;
}

.ccd-label {
  flex: none;
  color: var(--cal-ink2);
}

.ccd-value {
  font-weight: 500;
  color: var(--cal-ink);
  text-align: right;
  word-break: break-word;
}

.ccd-value[data-type="holiday"] {
  color: var(--cal-red);
}

.ccd-value[data-type="makeup"] {
  color: var(--cal-amber);
}

.ccd-value[data-type="rest"] {
  color: var(--cal-ink2);
}

.ccd-value[data-today="true"] {
  color: var(--cal-accent);
}

/* ---------- 黄历宜忌 ---------- */
.ccd-alm {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.ccd-alm-head {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
}

.ccd-alm-badge {
  flex: none;
  padding: 3px 10px;
  font-size: 13px;
  font-weight: 600;
  border-radius: 8px;
}

/* 黄道吉日给实心绿;黑道凶日不涂红 —— 这页是给全员看作息的,
   没必要把某一天渲染成"不祥",灰底足够把两者区分开。 */
.ccd-alm-badge[data-luck="good"] {
  color: #fff;
  background: var(--cal-green);
}

.ccd-alm-badge[data-luck="bad"] {
  color: var(--cal-ink2);
  background: var(--cal-card-2);
}

.ccd-alm-gz {
  font-size: 13px;
  color: var(--cal-ink3);
}

.ccd-alm-row {
  display: flex;
  gap: 10px;
  align-items: flex-start;
}

.ccd-alm-key {
  flex: none;
  width: 24px;
  height: 24px;
  font-size: 13.5px;
  font-weight: 600;
  line-height: 24px;
  color: #fff;
  text-align: center;
  border-radius: 8px;
}

.ccd-alm-row[data-kind="yi"] .ccd-alm-key {
  background: var(--cal-green);
}

.ccd-alm-row[data-kind="ji"] .ccd-alm-key {
  background: var(--cal-red);
}

.ccd-alm-list {
  font-size: 13.5px;
  line-height: 1.7;
  color: var(--cal-ink);
}

.ccd-alm-meta {
  font-size: 13px;
  color: var(--cal-ink3);
}

.ccd-alm-note {
  margin: 12px 0 0;
  font-size: 13px;
  line-height: 1.6;
  color: var(--cal-ink3);
}

.ccd-alm-note b {
  font-weight: 600;
  color: var(--cal-ink2);
}

.ccd-alm-link {
  color: var(--cal-accent);
}

/* ---------- 待办联动 ---------- */

/* 格子右下角的圆点。位置避开右上角的假/班/休角标,两者可以同时出现。 */
.cc-todo-dot {
  position: absolute;
  right: 8px;
  bottom: 8px;
  width: 6px;
  height: 6px;
  background: var(--cal-ink3);
  border-radius: 50%;
}

.cc-todo-dot[data-tone="overdue"] {
  background: var(--cal-red);
}

.cc-todo-dot[data-tone="pending"] {
  background: var(--cal-accent);
}

.ccd-todos {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin: 0;
  padding: 0;
  list-style: none;
}

.ccd-todo {
  display: flex;
  gap: 9px;
  align-items: center;
}

/* 列表里的圆点是静态的,不要吃格子里那套绝对定位 */
.ccd-todo .cc-todo-dot {
  position: static;
  flex: none;
}

.ccd-todo-title {
  overflow: hidden;
  font-size: 14px;
  color: var(--cal-ink);
  text-overflow: ellipsis;
  white-space: nowrap;
}

.ccd-todo-title[data-done="true"] {
  color: var(--cal-ink3);
  text-decoration: line-through;
}

.ccd-todo-link {
  margin-top: 12px;
  padding: 0;
  font-family: var(--font-sans);
  font-size: 13.5px;
  color: var(--cal-accent);
  cursor: pointer;
  background: none;
  border: none;
}

.ccd-conclusion {
  margin-top: 12px;
  padding: 11px 14px;
  font-size: 15px;
  font-weight: 600;
  color: var(--cal-ink);
  text-align: center;
  background: var(--cal-card-2);
  border-radius: 12px;
}

/* ---------- 当月合计 ---------- */
.ccd-month-title {
  margin-bottom: 10px;
  font-size: 13.5px;
  color: var(--cal-ink3);
}

.ccd-stats {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 8px;
}

.ccd-stat {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 10px 12px;
  background: var(--cal-card-2);
  border-radius: 12px;
}

.ccd-stat b {
  font-size: 20px;
  font-weight: 600;
  color: var(--cal-ink);
  font-feature-settings: "tnum" 1;
}

.ccd-stat span {
  font-size: 13px;
  color: var(--cal-ink2);
}

.ccd-stat[data-tone="holiday"] b {
  color: var(--cal-red);
}

.ccd-stat[data-tone="makeup"] b {
  color: var(--cal-amber);
}

.ccd-empty {
  font-size: 14px;
  color: var(--cal-ink2);
}

@media (max-width: 900px) {
  .cc-title {
    font-size: 23px;
  }

  .cc-body {
    flex-direction: column;
  }

  .cc-grid-wrap {
    width: 100%;
  }

  .cc-detail {
    flex: 1 1 auto;
    width: 100%;
    min-width: 0;
  }
}
</style>
