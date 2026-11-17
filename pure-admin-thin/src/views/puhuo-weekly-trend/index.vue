<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from "vue";
import { useRoute } from "vue-router";
import PageHeader from "@/components/portal/PageHeader.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import PersonalPanel from "./PersonalPanel.vue";
import GuideDrawer from "./GuideDrawer.vue";
import { assessmentTargetText, cohortSummary } from "./target-display";
import {
  getWeeklyTrend,
  getAssessmentCard,
  getWatchlistSelf,
  getConversationActions,
  createConversationAction,
  type ConversationAction,
  type TrendOperator,
  type TrendWeek,
  type WatchRow,
  type WatchTrendPoint,
  type WeeklyTrendReport
} from "@/api/puhuo-weekly-trend";

defineOptions({ name: "AmzWeeklyTrend" });

const route = useRoute();
const embedded = computed(() => route.path === "/embedded/weekly-assessment");
const selectedOperator = computed(() => String(route.query.operator || ""));
const selectedPeriod = computed(() =>
  embedded.value
    ? {
        start_date: String(route.query.start_date || "") || undefined,
        end_date: String(route.query.end_date || "") || undefined
      }
    : undefined
);
const review = computed(() => !!data.value?.period?.review);
const periodMessage = computed(() => {
  const p = data.value?.period;
  if (!p) return "";
  return (
    `${p.month} 月度考核 · 月累计 ${p.start} 至 ${p.end} · 运营名下考核店铺范围` +
    (p.review
      ? "；历史库存、同批及治理快照不可回溯，当前风险请切回本月查看。"
      : "；风险分析为当前状态。")
  );
});
const root = ref<HTMLElement>();
let resizeObserver: ResizeObserver | undefined;
function reportHeight() {
  if (!embedded.value || window.parent === window) return;
  window.parent.postMessage(
    {
      type: "weekly-assessment-height",
      operator: selectedOperator.value,
      height: Math.max(
        root.value?.getBoundingClientRect().height || 260,
        guideOpen.value ? 720 : 260
      )
    },
    window.location.origin
  );
}
const data = ref<WeeklyTrendReport | null>(null);
const watchByName = ref<Record<string, WatchRow>>({});
const actionsByName = ref<Record<string, ConversationAction[]>>({});
const writableOperators = ref<Set<string>>(new Set());
const drafts = ref<Record<string, string>>({});
const savingFor = ref("");
const expanded = ref<Set<string>>(new Set());
const guideOpen = ref(false);
const guideFor = ref<{ name: string; month: number | null }>({
  name: "",
  month: null
});
function openGuide(row?: TrendOperator) {
  const target = row ?? (single.value ? data.value?.operators[0] : undefined);
  guideFor.value = target
    ? { name: target.operator_name, month: target.assess_month }
    : { name: "", month: null };
  guideOpen.value = true;
}
const loading = ref(false),
  error = ref("");
const detailsLoading = ref(false);
const detailsError = ref("");
const weeksLoading = ref("");
const analysisPending = computed(
  () => embedded.value && (detailsLoading.value || !!detailsError.value)
);

// —— 口径与文案全部照抄 person.html 的 render(r):本页卡片是负责人看板那一行的复刻 ——
// tone 对应 .pw-badge.is-* 的门户语义色(暗色模式随 token 走)
const LEVEL_META: Record<string, { text: string; tone: string }> = {
  rescue: { text: "抢救窗口", tone: "danger" },
  next_wall: { text: "达标风险", tone: "warning" },
  declining: { text: "正在变差", tone: "warning" },
  hopeless: { text: "已无望", tone: "neutral" },
  top: { text: "头部", tone: "success" },
  improving: { text: "向好", tone: "brand" },
  good: { text: "稳健", tone: "success" },
  normal: { text: "正常", tone: "neutral" }
};

const single = computed(() => (data.value?.operators.length ?? 0) === 1);
function gov(row: TrendOperator) {
  return watchByName.value[row.operator_name]?.governance ?? row.governance;
}
const summary = computed(() => {
  const counts: Record<string, number> = {};
  for (const o of data.value?.operators ?? []) {
    const label = gov(o).label;
    counts[label] = (counts[label] || 0) + 1;
  }
  return [
    "淘汰候选",
    "整改第2周",
    "整改第1周",
    "重点预警",
    "正常",
    "前4周观察",
    "放宽权限"
  ]
    .filter(label => counts[label])
    .map(label => ({ label, count: counts[label] }));
});
const summaryTone: Record<string, string> = {
  淘汰候选: "danger",
  整改第2周: "danger",
  整改第1周: "danger",
  重点预警: "warning",
  放宽权限: "success"
};
const groups = computed(() => {
  const byTeam = new Map<string, TrendOperator[]>();
  for (const row of data.value?.operators ?? []) {
    const key = row.team || "(未分组)";
    if (!byTeam.has(key)) byTeam.set(key, []);
    byTeam.get(key)!.push(row);
  }
  return [...byTeam.entries()]
    .sort((a, b) => b[1].length - a[1].length)
    .map(([team, rows]) => ({ team, rows }));
});

function w(row: TrendOperator): WatchRow | undefined {
  return watchByName.value[row.operator_name];
}
function money0(value: number | null | undefined): string {
  return (
    "¥" +
    Number(value || 0).toLocaleString("zh-CN", { maximumFractionDigits: 0 })
  );
}
function absMain(row: TrendOperator): string {
  const a = w(row)?.absolute;
  if (a?.mtd == null) return "—";
  return `${data.value?.period?.month || "本月"}利润${data.value?.period?.historical ? "（BI回算）" : ""} ${money0(a.mtd)}`;
}
function absSub(row: TrendOperator): string {
  const a = w(row)?.absolute;
  if (!a?.site_assessments?.length && a?.current_target != null)
    return `考核月 M${row.assess_month ?? "-"}${Number(a.current_target) === 0 ? "（不亏即过）" : ""}`;
  return assessmentTargetText(a, row.assess_month);
}
function levelMeta(row: TrendOperator) {
  if (review.value)
    return { text: w(row)?.absolute?.verdict || "待核", tone: "neutral" };
  if (analysisPending.value)
    return {
      text: detailsError.value ? "分析暂未加载" : "分析中",
      tone: "neutral"
    };
  return LEVEL_META[w(row)?.watch?.level || "normal"] || LEVEL_META.normal;
}
function fcLine1(row: TrendOperator): string {
  if (review.value) return "";
  if (analysisPending.value) return "";
  const a = w(row)?.absolute;
  if (!a) return "";
  if (a.site_assessments?.length)
    return `下月：${assessmentTargetText(a, row.assess_month, "next")}`;
  if (a.next_target)
    return `下月 M${a.next_assess_month}=${money0(a.next_target)}${a.next_projected_profit != null ? ` · 预测${money0(a.next_projected_profit)}` : ""}`;
  return liftTxt(row);
}
function liftTxt(row: TrendOperator): string {
  const a = w(row)?.absolute;
  if (!a) return "";
  if (a.next_outlook_status === "pace_watch") return "当前跑速可达，需保持";
  if (a.next_outlook_status === "watch") return "基准预测接近";
  if (a.next_at_risk && a.next_pace_lift != null)
    return a.next_pace_lift > 10
      ? "需提速 >1000%"
      : `需提速 ${(a.next_pace_lift * 100).toFixed(0)}%`;
  if (a.next_at_risk) return "近7天无产出";
  return a.next_projection_method === "four_week_trend"
    ? "基准预测可达"
    : "下月可达";
}
function fcLine2(row: TrendOperator): string {
  if (review.value) return "";
  if (analysisPending.value) return "";
  const a = w(row)?.absolute;
  if (!a || !a.next_target) return "";
  const parts = [liftTxt(row)];
  if (a.next_at_risk && a.next_pace_lift != null)
    parts.push(
      a.current_week_growth == null
        ? "周增暂无可比"
        : `周增 ${a.current_week_growth >= 0 ? "+" : ""}${(a.current_week_growth * 100).toFixed(0)}%`
    );
  if (a.next_at_risk && a.next_growth_gap != null)
    parts.push(
      a.next_growth_gap > 0
        ? `尚差 ${(a.next_growth_gap * 100).toFixed(0)}%`
        : "已覆盖"
    );
  return parts.filter(Boolean).join(" · ");
}
function whyList(row: TrendOperator): string[] {
  if (review.value) return [];
  if (analysisPending.value) return [];
  return (w(row)?.watch?.reasons || []).filter(Boolean);
}
function whyTip(row: TrendOperator): string {
  const why = whyList(row);
  return why.length ? `预警依据\n· ${why.join("\n· ")}` : "";
}
function inlineWhy(row: TrendOperator): string {
  const a = w(row)?.absolute;
  const list = whyList(row).filter(
    reason => !(a?.next_target && /下月.*提速/.test(reason))
  );
  if (!list.length) return "";
  return `${list[0]}${list.length > 1 ? ` +${list.length - 1}` : ""}`;
}
function rankOf(row: TrendOperator, key: string): number {
  return Number(w(row)?.cohort?.metrics?.[key]?.rank || 0);
}
function rankText(row: TrendOperator, key: string, label: string): string {
  const rank = rankOf(row, key);
  const peers = Number(w(row)?.cohort?.peers || 0);
  return rank ? `${label} ${rank}/${peers}` : "";
}
function cohMain(row: TrendOperator): string {
  if (analysisPending.value) return "—";
  return cohortSummary(w(row)).main;
}
function cohSub(row: TrendOperator): string {
  if (analysisPending.value)
    return detailsError.value ? "同批加载失败" : "同批计算中…";
  return cohortSummary(w(row)).sub;
}
function cohTip(row: TrendOperator): string {
  if (analysisPending.value) return "";
  if (cohortSummary(w(row)).main === "—") return "";
  const coh = w(row)?.cohort;
  const ops = w(row)?.operations || {};
  if (!coh || !Array.isArray(coh.members)) return "";
  return (
    `同批 M${Number(coh.assess_month)} 共 ${Number(coh.peers)} 人\n` +
    `利润 ${rankText(row, "profit", "")}｜销量 ${rankText(row, "sales", "")}｜密度 ${rankText(row, "density", "")}｜成熟在售 ${rankText(row, "listings", "")}` +
    (ops.ad_data_available
      ? `｜广告覆盖 ${rankText(row, "ad_coverage", "")}`
      : "") +
    `\n利润中位数 ${money0(coh.median_mtd)}\n` +
    coh.members
      .map(
        m =>
          `${m.rank}. ${m.name}  ${money0(m.mtd)}${m.name === row.operator_name ? "  ←" : ""}`
      )
      .join("\n")
  );
}
function businessText(row: TrendOperator): string {
  if (analysisPending.value) return detailsError.value || "经营指标加载中…";
  const ops = w(row)?.operations || {};
  return `近30天日均 ${Number(ops.sales_30d_daily || 0).toFixed(1)} 单；成熟在售 ${Number(ops.mature_active_listing_count || 0)} 条；近7天销量 ${Number(ops.mature_sales_7d || 0)}；销售密度 ${Number(ops.mature_sales_density || 0).toFixed(1)}%`;
}
function adText(row: TrendOperator): string {
  if (analysisPending.value) return "";
  const ops = w(row)?.operations || {};
  if (!ops.ad_data_available) return "";
  return (
    `近7天活跃链接 ${Number(ops.ad_active_listing_count || 0)} 条，覆盖 ${Number(ops.ad_coverage || 0).toFixed(1)}%` +
    (ops.ad_acos != null
      ? `，整体 ACOS ${Number(ops.ad_acos).toFixed(1)}%`
      : "，暂无广告销售")
  );
}
function cohortText(row: TrendOperator): string {
  if (analysisPending.value)
    return detailsError.value ? "请点击刷新重试" : "正在读取同批比较";
  const summary = cohortSummary(w(row));
  if (summary.main === "—") return `${summary.sub}，暂不横向下结论`;
  const coh = w(row)?.cohort;
  const ops = w(row)?.operations || {};
  return `同批 M${Number(coh.assess_month)}：${[
    rankText(row, "profit", "利润"),
    rankText(row, "sales", "销量"),
    rankText(row, "density", "密度"),
    rankText(row, "listings", "成熟在售"),
    ops.ad_data_available ? rankText(row, "ad_coverage", "广告覆盖") : ""
  ]
    .filter(Boolean)
    .join("，")}`;
}
function actionText(row: TrendOperator): string {
  if (analysisPending.value)
    return detailsError.value
      ? "核心数据已加载，完整分析可刷新重试"
      : "分析完成后显示";
  const talking = String(w(row)?.talking_point || "");
  if (talking.includes("建议：")) return talking.split("建议：").pop() || "";
  return w(row)?.absolute?.next_at_risk
    ? "按下月目标倒推每周销量、密度和广告动作"
    : "保持节奏并复制高效链接动作";
}

// 迷你图:优先负责人看板同款近6周滚动窗口,拿不到回退自然周。
function sparkPoints(row: TrendOperator): WatchTrendPoint[] {
  const trend = w(row)?.trend;
  if (trend?.length) return trend;
  return row.weeks.map(week => ({
    profit: week.profit,
    sales: week.sales,
    has_data: week.has_data
  }));
}
function sparkBars(row: TrendOperator) {
  const points = sparkPoints(row);
  const max = Math.max(1, ...points.map(p => Math.abs(p.profit)));
  const width = 150 / Math.max(points.length, 1);
  return points.map((p, i) => {
    const h = Math.max(2, (Math.abs(p.profit) / max) * 34);
    const prev = i > 0 ? points[i - 1].profit : null;
    const declined = p.profit < 0 || (prev != null && p.profit < prev);
    return {
      x: i * width + 1.5,
      width: width - 3,
      y: p.profit >= 0 ? 38 - h : 38,
      height: h,
      class: declined ? "is-down" : "is-up"
    };
  });
}
function sparkLine(row: TrendOperator): string {
  const points = sparkPoints(row);
  const max = Math.max(1, ...points.map(p => p.sales));
  const width = 150 / Math.max(points.length, 1);
  return points
    .map(
      (p, i) =>
        `${(i * width + width / 2).toFixed(1)},${(42 - (p.sales / max) * 32).toFixed(1)}`
    )
    .join(" ");
}

function money(value: number | null | undefined): string {
  if (value === null || value === undefined) return "—";
  return `¥${Math.round(value).toLocaleString()}`;
}
function pct(change: number | null): string {
  if (change === null) return "—";
  return `${change > 0 ? "+" : ""}${(change * 100).toFixed(1)}%`;
}
function changeClass(week: TrendWeek, field: "profit" | "sales"): string {
  const change = week[`${field}_change`];
  if (change === null) return "muted";
  if (week[`${field}_effective_decline`]) return "decline";
  if (change < 0) return "minor";
  return "muted";
}
function displayWeeks(row: TrendOperator): TrendWeek[] {
  return [...row.weeks].reverse();
}
// —— 紧迫感三件套:结算倒计时缺口条 / 淘汰阶梯 / 后果直书 ——
function urgency(row: TrendOperator) {
  if (review.value) return null;
  const a = w(row)?.absolute;
  const asOf = data.value?.as_of;
  if (!a || a.current_target == null || a.mtd == null || !asOf) return null;
  const gap = Number(a.current_target) - Number(a.mtd);
  if (gap <= 0) return null; // 已达标不施压
  const asOfDate = new Date(asOf + "T00:00:00");
  const lastDay = new Date(
    asOfDate.getFullYear(),
    asOfDate.getMonth() + 1,
    0
  ).getDate();
  return {
    month: asOfDate.getMonth() + 1,
    daysLeft: lastDay - asOfDate.getDate(),
    gap,
    required: a.required_daily,
    recent: a.recent_daily
  };
}
const LADDER = [
  "normal",
  "warning",
  "remediation_1",
  "remediation_2",
  "elimination"
];
const LADDER_LABELS = ["正常", "预警", "整改1", "整改2", "淘汰"];
function ladderIndex(row: TrendOperator): number {
  if (review.value) return -1;
  return LADDER.indexOf(gov(row).code);
}
const CONSEQUENCES: Record<string, string> = {
  warning: "再有一周利润有效下降 → 暂停上新，进入整改第1周",
  remediation_1: "本周利润仍降 → 整改第2周；两周整改无效 → 列入淘汰名单",
  remediation_2: "本周利润仍降 → 列入淘汰名单，由管理层执行",
  elimination: "已列入淘汰候选，等待管理层执行"
};
function consequence(row: TrendOperator): string {
  if (review.value) return "";
  return CONSEQUENCES[gov(row).code] || "";
}
async function toggle(name: string) {
  const target = data.value?.operators.find(o => o.operator_name === name);
  if (
    embedded.value &&
    target &&
    !target.weeks.length &&
    !expanded.value.has(name)
  ) {
    if (weeksLoading.value) return;
    const seq = loadSequence;
    weeksLoading.value = name;
    try {
      const report = await getWeeklyTrend(
        name,
        loadController?.signal,
        selectedPeriod.value
      );
      if (seq !== loadSequence) return;
      const detail = report.operators.find(o => o.operator_name === name);
      if (!detail) throw new Error("当前范围没有该运营的周明细");
      target.weeks = detail.weeks;
    } catch (e: any) {
      if (seq === loadSequence)
        error.value = e?.message || "周明细加载失败，请重试";
      return;
    } finally {
      if (seq === loadSequence) weeksLoading.value = "";
    }
  }
  const next = new Set(expanded.value);
  if (next.has(name)) next.delete(name);
  else next.add(name);
  expanded.value = next;
}
async function saveInline(name: string) {
  const text = (drafts.value[name] || "").trim();
  if (!text) return;
  savingFor.value = name;
  try {
    const created = await createConversationAction({
      operator_name: name,
      action_text: text
    });
    actionsByName.value[name] = [
      created,
      ...(actionsByName.value[name] || [])
    ].slice(0, 5);
    drafts.value[name] = "";
  } catch (e: any) {
    error.value =
      e?.response?.data?.detail || e?.message || "保存负责人记录失败";
  } finally {
    savingFor.value = "";
  }
}
let loadSequence = 0;
let loadedContext = "";
let loadController: AbortController | undefined;
const actionsLoading = ref(false);
const actionsError = ref("");
async function load() {
  const seq = ++loadSequence;
  const operator = selectedOperator.value;
  loadController?.abort();
  loadController = new AbortController();
  const signal = loadController.signal;
  const context = JSON.stringify([operator, selectedPeriod.value]);
  const retained = data.value && loadedContext === context;
  loading.value = true;
  error.value = "";
  if (!retained) {
    data.value = null;
    watchByName.value = {};
  }
  detailsLoading.value = embedded.value;
  detailsError.value = "";
  weeksLoading.value = "";
  if (embedded.value) expanded.value = new Set();
  actionsByName.value = {};
  writableOperators.value = new Set();
  actionsLoading.value = false;
  actionsError.value = "";
  try {
    if (embedded.value && !operator) return;
    let report: WeeklyTrendReport;
    let watchPromise: ReturnType<typeof getWatchlistSelf> | undefined;
    if (embedded.value) {
      const core = await getAssessmentCard(
        operator,
        signal,
        selectedPeriod.value
      );
      if (seq !== loadSequence) return;
      report = { ...core, operators: core.operator ? [core.operator] : [] };
      watchByName.value = core.watch ? { [operator]: core.watch } : {};
      data.value = report;
      loadedContext = context;
      loading.value = false;
      void nextTick(reportHeight);
      if (core.operator && !core.period?.review) {
        void getWatchlistSelf({
          operator,
          signal,
          period: selectedPeriod.value
        })
          .then(result => {
            if (seq !== loadSequence) return;
            const full = result.operators.find(
              o => o.operator_name === operator
            );
            if (!full) throw new Error("当前范围未返回完整分析");
            watchByName.value = { [operator]: full };
          })
          .catch(() => {
            if (seq === loadSequence)
              detailsError.value = "经营与同批分析加载失败，请刷新重试";
          })
          .finally(() => {
            if (seq === loadSequence) {
              detailsLoading.value = false;
              void nextTick(reportHeight);
            }
          });
      } else detailsLoading.value = false;
    } else {
      watchPromise = getWatchlistSelf({ signal });
      // 立即挂接拒绝处理，避免周趋势较慢时出现未处理的 Promise rejection。
      void watchPromise.catch(() => null);
      report = await getWeeklyTrend(undefined, signal);
    }
    if (seq !== loadSequence) return;
    const operators = embedded.value
      ? report.operators.filter(o => o.operator_name === operator)
      : report.operators;
    actionsLoading.value = !review.value;
    if (!review.value)
      void getConversationActions(operators.map(o => o.operator_name))
        .then(result => {
          if (seq !== loadSequence) return;
          actionsByName.value = result.actions;
          writableOperators.value = new Set(result.writable_operators);
        })
        .catch(() => {
          if (seq === loadSequence)
            actionsError.value = "负责人记录加载失败，请刷新重试";
        })
        .finally(() => {
          if (seq === loadSequence) actionsLoading.value = false;
        });
    if (watchPromise) {
      const watch = await watchPromise.catch(() => null);
      if (seq !== loadSequence) return;
      watchByName.value = Object.fromEntries(
        (watch?.operators || []).map(o => [o.operator_name, o])
      );
    }
    data.value = embedded.value
      ? { ...report, company_summary: null, operators }
      : report;
    if (single.value && !embedded.value)
      expanded.value = new Set([data.value.operators[0].operator_name]);
    const target = String(route.query.operator || "");
    if (
      !embedded.value &&
      target &&
      data.value.operators.some(o => o.operator_name === target)
    ) {
      expanded.value = new Set([...expanded.value, target]);
      void nextTick(() =>
        document
          .querySelector(`[data-op-card="${CSS.escape(target)}"]`)
          ?.scrollIntoView({ behavior: "smooth", block: "start" })
      );
    }
  } catch (e: any) {
    if (seq !== loadSequence) return;
    detailsLoading.value = false;
    error.value =
      e?.response?.data?.detail || e?.message || "加载失败，请稍后重试";
  } finally {
    if (seq === loadSequence) {
      loading.value = false;
      void nextTick(reportHeight);
    }
  }
}
onMounted(() => {
  void load();
  resizeObserver = new ResizeObserver(reportHeight);
  if (root.value) resizeObserver.observe(root.value);
});
watch(guideOpen, () => nextTick(reportHeight));
watch([selectedOperator, selectedPeriod], () => {
  if (embedded.value) void load();
});
onUnmounted(() => {
  loadSequence++;
  loadController?.abort();
  resizeObserver?.disconnect();
});
</script>

<template>
  <div ref="root" class="weekly-trend" :class="{ 'is-embedded': embedded }">
    <div v-if="embedded" class="assessment-tabs">
      <span role="tab" aria-selected="true"
        >周趋势考核<span v-if="data" class="pw-sub">
          · 数据至 {{ data.as_of }}{{ loading ? " · 更新中…" : "" }}</span
        ></span
      >
      <div>
        <el-button v-if="!review" @click="openGuide()">考核指南</el-button>
        <el-button :loading="loading" @click="load">刷新</el-button>
      </div>
    </div>
    <PageHeader
      v-else
      title="周趋势考核"
      :subtitle="`按自然周合并名下全部店铺 · 数据截至 ${data?.as_of || '加载中'}`"
    >
      <el-button @click="openGuide()">考核指南</el-button>
      <el-button :loading="loading" @click="load">刷新</el-button>
    </PageHeader>
    <GuideDrawer
      v-model="guideOpen"
      :assess-month="guideFor.month"
      :operator-name="guideFor.name"
    />
    <el-alert
      v-if="error"
      :title="error"
      type="error"
      :closable="false"
      show-icon
    />
    <div v-loading="loading && !data">
      <template v-if="data">
        <p v-if="periodMessage" class="note assessment-period">
          {{ periodMessage }}
        </p>
        <!-- 全公司执行统计只给多人视图(主管/admin);运营本人页不看这行 -->
        <p
          v-if="
            !single &&
            data.company_summary &&
            (data.company_summary['整改第1周'] ||
              data.company_summary['整改第2周'] ||
              data.company_summary['重点预警'] ||
              data.company_summary['淘汰候选'])
          "
          class="company-strip"
        >
          制度执行中 · 全公司本周：
          <template
            v-for="label in ['淘汰候选', '整改第2周', '整改第1周', '重点预警']"
            :key="label"
          >
            <strong v-if="data.company_summary[label]"
              >{{ label }} {{ data.company_summary[label] }} 人&ensp;</strong
            >
          </template>
          —— 状态由系统按周自动判定，未达标会真实进入整改与淘汰流程。
        </p>
        <div v-if="!single" class="summary-strip">
          <span
            v-for="item in summary"
            :key="item.label"
            class="summary-item"
            :class="summaryTone[item.label]"
            >{{ item.label }} <strong>{{ item.count }}</strong></span
          >
          <span class="summary-item total"
            >全员 <strong>{{ data.operators.length }}</strong></span
          >
        </div>
        <EmptyState
          v-if="!data.operators.length"
          title="当前账号没有铺货考核范围"
          description="运营看本人，负责人看管理范围内人员；如需权限请联系管理员。"
        />
        <template v-for="grp in groups" :key="grp.team">
          <div v-if="!single" class="pw-group">
            {{ grp.team }}小组 · {{ grp.rows.length }} 人
          </div>
          <article
            v-for="row in grp.rows"
            :key="row.operator_name"
            :data-op-card="row.operator_name"
            class="pw-card"
          >
            <div v-if="urgency(row)" class="pw-urgent">
              距 {{ urgency(row)!.month }} 月结算剩
              <strong>{{ urgency(row)!.daysLeft }} 天</strong> · 本月还差
              <strong>{{ money(urgency(row)!.gap) }}</strong>
              <template v-if="urgency(row)!.required != null">
                · 需日均 {{ money(urgency(row)!.required) }}（近7天日均利润
                {{
                  urgency(row)!.recent == null
                    ? "暂无数据"
                    : money(urgency(row)!.recent)
                }}）</template
              >
              <template
                v-if="w(row)?.policy && w(row)!.policy!.action !== '正常经营'"
              >
                ——【{{ w(row)!.policy!.status }}】{{ w(row)!.policy!.action }}
              </template>
              <template v-else>
                —— 本月未达标将停止新品采购；连续两月未达 100% 予以淘汰
              </template>
            </div>
            <div
              class="pw-row"
              role="button"
              tabindex="0"
              :aria-expanded="expanded.has(row.operator_name)"
              :title="
                expanded.has(row.operator_name)
                  ? '点击收起12周明细'
                  : '点击查看12周明细'
              "
              @click="toggle(row.operator_name)"
              @keydown.enter="toggle(row.operator_name)"
            >
              <div>
                <span class="pw-namebtn">
                  {{ row.operator_name }}
                  <span v-if="weeksLoading === row.operator_name" class="pw-sub"
                    >明细加载中…</span
                  >
                  <span class="pw-caret">{{
                    expanded.has(row.operator_name) ? "▾" : "▸"
                  }}</span>
                </span>
                <div class="pw-sub">{{ row.team }}</div>
                <div v-if="row.sell_start" class="pw-sub">
                  首次可售 {{ row.sell_start }}
                </div>
              </div>
              <div>
                <div class="pw-val v-profit">{{ absMain(row) }}</div>
                <div
                  v-if="
                    data.period?.historical &&
                    w(row)?.absolute?.personal_goal == null &&
                    w(row)?.absolute?.historical_goal
                  "
                  class="pw-sub"
                >
                  原表个人目标：{{
                    money0(w(row)?.absolute?.historical_goal?.target)
                  }}
                  · 原表核实利润：{{
                    money0(w(row)?.absolute?.historical_goal?.reported_actual)
                  }}
                </div>
                <div v-else class="pw-sub">
                  正式个人目标：{{
                    w(row)?.absolute?.personal_goal == null
                      ? data.period?.historical
                        ? "未匹配到同范围历史目标"
                        : "待下发"
                      : money0(w(row)?.absolute?.personal_goal)
                  }}
                </div>
                <div
                  v-if="w(row)?.absolute?.current_target != null"
                  class="pw-sub"
                >
                  考核下限（达标）{{ money0(w(row)?.absolute?.current_target) }}
                </div>
                <div
                  v-if="w(row)?.absolute?.current_target_upper != null"
                  class="pw-sub"
                >
                  上限（头部）{{
                    money0(w(row)?.absolute?.current_target_upper)
                  }}
                  <template
                    v-if="w(row)?.absolute?.current_target_cultivate != null"
                  >
                    · 可培养
                    {{
                      money0(w(row)?.absolute?.current_target_cultivate)
                    }}</template
                  >
                </div>
                <div class="pw-sub">
                  <span
                    v-if="row.assess_month"
                    class="pw-month-link"
                    :title="
                      review ? '历史冻结考核月' : '点击查看本考核月的利润目标'
                    "
                    @click.stop="!review && openGuide(row)"
                    >{{ absSub(row) }}</span
                  >
                  <template v-else>{{ absSub(row) }}</template>
                </div>
              </div>
              <div>
                <svg
                  class="pw-spark"
                  viewBox="0 0 150 44"
                  aria-label="近6周销量线与利润柱"
                >
                  <rect
                    v-for="(b, i) in sparkBars(row)"
                    :key="i"
                    v-bind="b"
                    rx="1"
                  />
                  <polyline
                    class="pw-spark-line"
                    :points="sparkLine(row)"
                    fill="none"
                    stroke-width="1.5"
                  />
                </svg>
                <div class="pw-sub">近6周：销量线 · 利润柱</div>
              </div>
              <div
                v-if="!review"
                :title="cohTip(row)"
                :style="cohTip(row) ? 'cursor:help' : ''"
              >
                <div class="pw-val">{{ cohMain(row) }}</div>
                <div class="pw-sub">{{ cohSub(row) }}</div>
              </div>
              <div>
                <span
                  class="pw-badge"
                  :class="`is-${levelMeta(row).tone}`"
                  :style="{ cursor: whyTip(row) ? 'help' : 'default' }"
                  :title="whyTip(row)"
                  >{{ levelMeta(row).text }}</span
                >
                <div v-if="fcLine1(row)" class="pw-sub">{{ fcLine1(row) }}</div>
                <div v-if="fcLine2(row)" class="pw-sub">{{ fcLine2(row) }}</div>
                <div v-if="inlineWhy(row)" class="pw-why" :title="whyTip(row)">
                  {{ inlineWhy(row) }}
                </div>
                <!-- 阶梯只给已进入风险路径的人看;正常/向好的人不该被淘汰话术打扰 -->
                <div v-if="ladderIndex(row) >= 1" class="pw-ladder">
                  <span
                    v-for="(label, i) in LADDER_LABELS"
                    :key="label"
                    class="pw-step"
                    :class="{
                      on: i <= ladderIndex(row),
                      hot: i === ladderIndex(row)
                    }"
                    :title="label"
                  />
                  <span class="pw-ladder-text">{{
                    ladderIndex(row) >= 4
                      ? "已在淘汰候选"
                      : `距淘汰名单 ${4 - ladderIndex(row)} 步`
                  }}</span>
                </div>
                <div v-if="consequence(row)" class="pw-consequence">
                  {{ consequence(row) }}
                </div>
              </div>
              <div v-if="!review" class="pw-talkcell">
                <div class="pw-talk-line">
                  <span class="pw-talk-label">经营</span>
                  <span class="pw-talk-text">{{ businessText(row) }}</span>
                </div>
                <div v-if="adText(row)" class="pw-talk-line">
                  <span class="pw-talk-label ad">广告</span>
                  <span class="pw-talk-text">{{ adText(row) }}</span>
                </div>
                <div class="pw-talk-line">
                  <span class="pw-talk-label peer">同批</span>
                  <span class="pw-talk-text">{{ cohortText(row) }}</span>
                </div>
                <div class="pw-talk-line">
                  <span class="pw-talk-label act">建议</span>
                  <span class="pw-talk-text">{{ actionText(row) }}</span>
                </div>
              </div>
              <div
                v-if="!review"
                class="pw-actioncell"
                @click.stop
                @keydown.enter.stop
              >
                <p
                  v-if="!(actionsByName[row.operator_name] || []).length"
                  class="pw-sub"
                >
                  {{
                    actionsLoading
                      ? "负责人记录加载中…"
                      : actionsError || "负责人尚未记录"
                  }}
                </p>
                <div
                  v-for="record in (
                    actionsByName[row.operator_name] || []
                  ).slice(0, 2)"
                  :key="record.id"
                  class="pw-record"
                >
                  <div class="pw-record-text">{{ record.action_text }}</div>
                  <small
                    >{{ record.created_by_name }} ·
                    {{
                      record.created_at.slice(0, 16).replace("T", " ")
                    }}</small
                  >
                </div>
                <template v-if="writableOperators.has(row.operator_name)">
                  <div class="pw-record-input">
                    <el-input
                      v-model="drafts[row.operator_name]"
                      type="textarea"
                      :rows="2"
                      maxlength="2000"
                      placeholder="填写明确操作、完成期限或复盘节点"
                    />
                    <el-button
                      type="primary"
                      :loading="savingFor === row.operator_name"
                      @click="saveInline(row.operator_name)"
                      >保存</el-button
                    >
                  </div>
                </template>
              </div>
            </div>
            <div v-if="expanded.has(row.operator_name)" class="detail">
              <PersonalPanel v-if="!review" :row="row" :watch-row="w(row)" />
              <el-table
                :data="displayWeeks(row)"
                row-key="week_start"
                size="small"
                aria-label="逐周明细"
              >
                <el-table-column prop="period" label="自然周" width="130" />
                <el-table-column label="单量" align="right" min-width="80"
                  ><template #default="{ row: week }"
                    ><span :class="{ 'v-units': week.has_data }">{{
                      week.has_data ? Math.round(week.sales) : "—"
                    }}</span></template
                  ></el-table-column
                >
                <el-table-column label="单量环比" align="right" width="100"
                  ><template #default="{ row: week }"
                    ><span :class="changeClass(week, 'sales')">{{
                      pct(week.sales_change)
                    }}</span></template
                  ></el-table-column
                >
                <el-table-column label="销售额($)" align="right" min-width="110"
                  ><template #default="{ row: week }"
                    ><span :class="{ 'v-sales': week.has_data }">{{
                      week.has_data
                        ? "$" + Math.round(week.revenue_usd).toLocaleString()
                        : "—"
                    }}</span></template
                  ></el-table-column
                >
                <el-table-column label="利润(¥)" align="right" min-width="110"
                  ><template #default="{ row: week }"
                    ><span :class="{ 'v-profit': week.has_data }">{{
                      week.has_data ? money(week.profit) : "无数据"
                    }}</span></template
                  ></el-table-column
                >
                <el-table-column label="利润环比" align="right" width="110"
                  ><template #default="{ row: week }"
                    ><span :class="changeClass(week, 'profit')">{{
                      pct(week.profit_change)
                    }}</span></template
                  ></el-table-column
                >
                <el-table-column label="利润率" align="right" width="90"
                  ><template #default="{ row: week }"
                    ><span
                      :class="{
                        decline: week.revenue > 0 && week.profit < 0
                      }"
                      >{{
                        week.revenue > 0
                          ? ((week.profit / week.revenue) * 100).toFixed(1) +
                            "%"
                          : "—"
                      }}</span
                    ></template
                  ></el-table-column
                >
                <el-table-column label="单均利润" align="right" width="95"
                  ><template #default="{ row: week }">{{
                    week.sales > 0
                      ? "¥" + (week.profit / week.sales).toFixed(1)
                      : "—"
                  }}</template></el-table-column
                >
                <el-table-column v-if="!review" align="right" width="130">
                  <template #header>
                    <span
                      title="分母为当前成熟在售链接数(14天+有货)；历史各周的在售总数不可回溯,仅供对照"
                      style="
                        cursor: help;
                        border-bottom: 1px dashed var(--line-strong);
                      "
                      >动销/在售ASIN</span
                    >
                  </template>
                  <template #default="{ row: week }">{{
                    week.has_data
                      ? `${week.active_asins} / ${w(row)?.operations?.mature_active_listing_count ?? "—"}`
                      : "—"
                  }}</template>
                </el-table-column>
                <el-table-column label="出单天数" align="right" width="90"
                  ><template #default="{ row: week }"
                    ><span
                      :class="{ minor: week.has_data && week.active_days < 6 }"
                      >{{ week.has_data ? week.active_days + "/7" : "—" }}</span
                    ></template
                  ></el-table-column
                >
              </el-table>
              <p v-if="!review" class="note">
                下一步判断：{{ gov(row).next_check }}
              </p>
            </div>
          </article>
        </template>
        <p v-if="!review" class="note">
          规则：利润周环比有效下降（≥{{
            data.params.effective_decline_pct
          }}%）计入连降（单量下降只提示），不足只提示不计数也不中断；连 2
          周重点预警，连
          {{ data.params.remediation_trigger }}
          周暂停上新进整改，两周整改无效列入淘汰名单；新业务前
          {{ data.params.observe_weeks }} 周只观察，上月实际或当月预估利润超
          {{ (data.params.relax_profit_cny / 10000).toFixed(0) }}
          万放宽权限。{{ data.restatement_note }}
        </p>
        <p v-else class="note">
          历史利润按数据库及对应月汇率回算，成本结算可能回溯调整；达标结果仅供复盘，不执行当前采购或淘汰操作。
        </p>
      </template>
    </div>
  </div>
</template>

<style scoped lang="scss">
/* 版式沿用负责人看板,颜色 2026-09-24 起统一走门户 token(局部变量承载,
   html.dark 只补深底上的蓝色可读度)。状态文字用「语义色混 ink-strong」的深色版,
   浅底 chip 上可读、暗色模式自动提亮。 */
.weekly-trend {
  --pw-band-bg: var(--brand-100);
  --pw-band-ink: var(--brand-600);
  --pw-card-bg: var(--surface-panel);
  --pw-line: var(--line);
  --pw-ink: var(--ink-strong);
  --pw-sub: var(--ink-muted);
  --pw-label-bg: var(--brand-50);
  --pw-label-ink: var(--brand-600);
  --pw-danger-ink: color-mix(in srgb, var(--danger) 70%, var(--ink-strong));
  --pw-warning-ink: color-mix(in srgb, var(--warning) 60%, var(--ink-strong));
  --pw-success-ink: color-mix(in srgb, var(--success) 70%, var(--ink-strong));

  /* BI 组指标色(销量绿 / 销售额蓝 / 利润红)的文字档:往正文色压一截,浅底可读、暗色自动提亮 */
  --pw-units-ink: color-mix(in srgb, var(--bi-units) 72%, var(--ink-strong));
  --pw-sales-ink: color-mix(in srgb, var(--bi-sales) 72%, var(--ink-strong));
  --pw-profit-ink: color-mix(in srgb, var(--bi-profit) 72%, var(--ink-strong));

  min-width: 0;
  padding: 0 16px 24px;
  font-size: 13.5px;
  color: var(--pw-ink);
}
.weekly-trend.is-embedded {
  padding: 12px;
  background: var(--surface-panel);
}
.assessment-tabs {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding-bottom: 0;
  font-size: var(--text-base);
  font-weight: 600;
}
html.dark .weekly-trend {
  --pw-band-bg: color-mix(in srgb, var(--brand-600) 18%, transparent);
  --pw-band-ink: var(--brand-300, #85b7eb);
  --pw-label-bg: color-mix(in srgb, var(--brand-600) 20%, transparent);
  --pw-label-ink: var(--brand-300, #85b7eb);
}
.note {
  color: var(--pw-sub);
  line-height: 1.7;
  margin: 12px 0;
}
.is-embedded .assessment-period {
  margin-top: 0;
}
.summary-strip {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  margin: 12px 0;
}
.summary-item {
  background: var(--pw-card-bg);
  border: 1px solid var(--pw-line);
  border-radius: 8px;
  padding: 6px 12px;
  strong {
    font-weight: 700;
  }
  &.danger strong {
    color: var(--pw-danger-ink);
  }
  &.warning strong {
    color: var(--pw-warning-ink);
  }
  &.success strong {
    color: var(--pw-success-ink);
  }
  &.total {
    color: var(--pw-sub);
  }
}
.pw-group {
  background: var(--pw-band-bg);
  color: var(--pw-band-ink);
  font-weight: 700;
  font-size: 13.5px;
  padding: 6px 14px;
  border-radius: 6px;
  margin: 14px 0 8px;
}
.pw-card {
  background: var(--pw-card-bg);
  border: 1px solid var(--pw-line);
  border-radius: 10px;
  margin: 0 0 10px;
  overflow: hidden;
}
.pw-row {
  display: grid;
  grid-template-columns: 96px 150px 165px 72px 200px minmax(320px, 1fr) 280px;
  gap: 14px;
  padding: 14px 16px;
  align-items: start;
}
.pw-row {
  cursor: pointer;
}
.pw-row:hover {
  background: color-mix(in srgb, var(--pw-line) 18%, transparent);
}
.pw-row:hover .pw-namebtn {
  color: var(--brand-600);
}
.pw-actioncell {
  cursor: default;
}
.pw-namebtn {
  font-size: 15px;
  font-weight: 700;
  color: var(--pw-ink);
}
.company-strip {
  margin: 10px 0 2px;
  padding: 8px 14px;
  border-radius: 8px;
  background: color-mix(in srgb, var(--warning) 12%, transparent);
  border: 1px solid color-mix(in srgb, var(--warning) 40%, transparent);
  color: var(--pw-warning-ink);
  font-size: 13.5px;
}
.pw-urgent {
  padding: 8px 16px;
  background: color-mix(in srgb, var(--danger) 10%, transparent);
  border-bottom: 1px solid color-mix(in srgb, var(--danger) 30%, transparent);
  color: var(--pw-danger-ink);
  font-size: 13.5px;
  strong {
    font-weight: 700;
  }
}
.pw-ladder {
  display: flex;
  align-items: center;
  gap: 3px;
  margin-top: 6px;
}
.pw-step {
  width: 18px;
  height: 6px;
  border-radius: 3px;
  background: var(--pw-line);
  &.on {
    background: var(--warning);
  }
  &.hot {
    background: var(--danger);
  }
}
.pw-ladder-text {
  margin-left: 4px;
  font-size: 13.5px;
  font-weight: 700;
  color: var(--pw-danger-ink);
}
.pw-consequence {
  margin-top: 4px;
  font-size: 13.5px;
  font-weight: 700;
  color: var(--pw-danger-ink);
  line-height: 1.5;
}
.pw-month-link {
  color: var(--brand-600);
  cursor: pointer;
  border-bottom: 1px dashed
    color-mix(in srgb, var(--brand-600) 45%, transparent);
  &:hover {
    border-bottom-style: solid;
  }
}
.pw-caret {
  color: var(--pw-sub);
  font-size: 12px;
}
.pw-val {
  font-weight: 700;
  font-size: 14.5px;
}

.v-units {
  color: var(--pw-units-ink);
}

.v-sales {
  color: var(--pw-sales-ink);
}

.v-profit {
  color: var(--pw-profit-ink);
}

.pw-sub {
  color: var(--pw-sub);
  font-size: 13.5px;
  margin-top: 2px;
  line-height: 1.5;
}
.pw-spark {
  width: 158px;
  height: 44px;
  /* 指标固定色:利润柱红、销量线绿。下滑周(较上周降或亏损)实色,其余周浅色 */
  .is-up {
    fill: var(--bi-profit);
    opacity: 0.4;
  }
  .is-down {
    fill: var(--bi-profit);
  }
}
.pw-spark-line {
  stroke: var(--bi-units);
}
.pw-badge {
  display: inline-block;
  font-size: 13.5px;
  font-weight: 700;
  padding: 2px 8px;
  border-radius: 999px;
  color: var(--pw-sub);
  background: color-mix(in srgb, var(--ink-muted) 12%, transparent);
  &.is-danger {
    color: var(--pw-danger-ink);
    background: color-mix(in srgb, var(--danger) 12%, transparent);
  }
  &.is-warning {
    color: var(--pw-warning-ink);
    background: color-mix(in srgb, var(--warning) 12%, transparent);
  }
  &.is-success {
    color: var(--pw-success-ink);
    background: color-mix(in srgb, var(--success) 12%, transparent);
  }
  &.is-brand {
    color: var(--pw-label-ink);
    background: color-mix(in srgb, var(--brand-600) 12%, transparent);
  }
}
.pw-why {
  color: var(--pw-warning-ink);
  font-size: 13.5px;
  margin-top: 3px;
  line-height: 1.5;
}
.pw-talkcell {
  border: 1px solid var(--pw-line);
  border-radius: 8px;
  padding: 8px 12px;
  display: grid;
  gap: 4px;
}
.pw-talk-line {
  display: flex;
  gap: 8px;
  align-items: baseline;
}
.pw-talk-label {
  flex: none;
  font-size: 13.5px;
  font-weight: 700;
  color: var(--pw-label-ink);
  background: var(--pw-label-bg);
  border-radius: 4px;
  padding: 1px 6px;
  &.ad {
    color: var(--pw-warning-ink);
    background: color-mix(in srgb, var(--warning) 12%, transparent);
  }
  &.peer {
    color: var(--ink-body);
    background: var(--surface-sunken);
  }
  &.act {
    color: var(--pw-success-ink);
    background: color-mix(in srgb, var(--success) 12%, transparent);
  }
}
.pw-talk-text {
  line-height: 1.6;
}
.pw-actioncell {
  border: 1px solid var(--pw-line);
  border-radius: 8px;
  padding: 8px 12px;
}
.pw-record {
  border-bottom: 1px dashed var(--pw-line);
  padding: 4px 0 6px;
  margin-bottom: 6px;
  small {
    font-size: 13.5px;
    color: var(--pw-sub);
  }
}
.pw-record-text {
  line-height: 1.5;
}
.pw-record-input {
  display: flex;
  gap: 8px;
  align-items: flex-end;
  margin-top: 6px;
}
.detail {
  border-top: 1px solid var(--pw-line);
  padding: 4px 16px 16px;
  background: color-mix(in srgb, var(--pw-line) 22%, transparent);
}
.decline {
  color: var(--danger);
  font-weight: 600;
}
.minor {
  color: var(--pw-warning-ink);
}
.muted {
  color: var(--pw-sub);
}
:deep(.el-table) {
  font-size: 13.5px;
}
@media (max-width: 1280px) {
  .pw-row {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .pw-spark {
    width: 100%;
  }
}
</style>
