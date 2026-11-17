<script setup lang="ts">
import { localProductImage } from "@/utils/imageDisplay";
import { prefetchPublicImages } from "@/utils/publicImageCache";
import { useUserStoreHook } from "@/store/modules/user";
import {
  computed,
  defineAsyncComponent,
  onMounted,
  onBeforeUnmount,
  ref,
  watch
} from "vue";
import { onBeforeRouteLeave } from "vue-router";
import { ElMessage, ElMessageBox } from "element-plus";
import {
  ArrowLeft,
  ArrowRight,
  Refresh,
  Plus,
  Download,
  Upload,
  CopyDocument
} from "@element-plus/icons-vue";
import PageHeader from "@/components/portal/PageHeader.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import * as api from "@/api/ops-opening";
import { listCalendarDays } from "@/api/company-calendar";
import {
  type DayOverride,
  dayTypeTag,
  isWorkdayAt
} from "@/utils/companyCalendar";
import PlanGrid, { type GridDay, type GridRow } from "./PlanGrid.vue";
import {
  monday,
  shiftDate,
  weekDays,
  progressDayColumns,
  teamProgressTotals,
  rowsFromItems,
  itemsFromRows,
  sumTargets,
  cycleDays,
  requestGate,
  byShortfall,
  byTeamProgress,
  shortfallText,
  planWeekStart,
  restDayTargets,
  clearRestDays
} from "./logic.mjs";
import { noticeText, publishWithReadback } from "./publication.mjs";

defineOptions({ name: "OpsOpening" });
const user = useUserStoreHook();
const AnalyticsPanel = defineAsyncComponent(
  () => import("./AnalyticsPanel.vue")
);
const ArtworkSupplyPanel = defineAsyncComponent(
  () => import("./ArtworkSupplyPanel.vue")
);
const today = new Intl.DateTimeFormat("en-CA", {
  timeZone: "Asia/Shanghai",
  year: "numeric",
  month: "2-digit",
  day: "2-digit"
}).format(new Date());
const thisWeek = monday(today);
const week = ref(thisWeek);
const ctx = ref<api.OpeningContext>();
/**
 * 公司日历的**覆盖行**(节假日 / 调休补班)。查不到的日期走默认规则(周末休息)。
 * 取不到就是一张空表 —— 页面退回「周一到周五上班」,不报错、不挡人干活。
 */
const calendar = ref(new Map<string, DayOverride>());
const calendarGate = requestGate();
const WEEKDAYS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"];
const isWorkday = (day: string) => isWorkdayAt(day, calendar.value);
function daysOf(start: string): GridDay[] {
  return weekDays(start).map((date, d) => ({
    date,
    weekday: WEEKDAYS[d],
    rest: !isWorkday(date),
    tag: dayTypeTag(date, calendar.value)
  }));
}
function dayLabel(date: string, index: number) {
  const tag = dayTypeTag(date, calendar.value);
  return `${date.slice(5)} ${WEEKDAYS[index].slice(1)}${tag ? ` ${tag}` : ""}`;
}
async function loadCalendar(anchor: string) {
  const ticket = calendarGate.next();
  try {
    // 往后多取两个月:planWeekStart 最远会顺延到八周后(整段长假时)。
    const rows = await listCalendarDays(
      shiftDate(anchor, -7),
      shiftDate(anchor, 70)
    );
    if (calendarGate.current(ticket))
      calendar.value = new Map(rows.map(row => [row.day, row]));
  } catch {
    if (calendarGate.current(ticket)) calendar.value = new Map();
  }
}
const tab = ref("mine");
const usesWeekPicker = computed(() => !["analytics", "forecast"].includes(tab.value));
const loading = ref(false);
const initBusy = ref(false);
const error = ref("");
const progress = ref<api.Progress>();
const history = ref<api.PlanPage>({
  items: [],
  total: 0,
  page: 1,
  page_size: 10
});
const page = ref(1);
const allHistory = ref(false);
const search = ref("");
const gate = requestGate();
// 团队优先排列，同组内保留原缺口排序；未核实和未安排仍分别处理。
const visibleRows = computed(() =>
  (tab.value === "team" ? byTeamProgress : byShortfall)(
    (progress.value?.rows || []).filter(r =>
      `${r.name} ${r.team_name}`.includes(search.value.trim())
    )
  )
);
const progressColumns = computed(() =>
  progressDayColumns(
    progress.value?.days || [],
    progress.value?.rows || [],
    tab.value === "team" ? isWorkday : () => true
  )
);
// 汇总整个授权名单；搜索只筛选下方员工明细。
const teamTotals = computed(() =>
  progress.value ? teamProgressTotals(progress.value) : null
);
const totalMetrics = [
  { key: "target", label: "目标数" },
  { key: "source", label: "源记录数" },
  { key: "gap", label: "差额" }
];
const totalColumns = computed(() =>
  teamTotals.value
    ? [
        { key: "week", label: "整周总计", totals: teamTotals.value.week },
        ...progressColumns.value.map(({ date, index }) => ({
          key: date,
          label: dayLabel(date, index),
          totals: teamTotals.value.days[index]
        }))
      ]
    : []
);
type ProgressTotal =
  | ReturnType<typeof teamProgressTotals>["week"]
  | ReturnType<typeof teamProgressTotals>["days"][number];
function totalValue(total: ProgressTotal, key: string) {
  if (key === "source") return total.source_total ?? "待核实";
  if (key === "target")
    return (
      total.target_total ??
      ("expired_extra" in total && total.expired_extra == null
        ? "待核实"
        : "未安排")
    );
  if (total.source_total == null) return "待核实";
  if (total.unassigned_count > 0) return "目标未齐";
  return total.gap == null ? "待核实" : shortfallText(total);
}
const stateText = {
  draft: "草稿",
  published: "已发布",
  superseded: "已被修订"
};
const eventText = {
  created: "创建草稿",
  draft_saved: "保存草稿",
  published: "发布计划",
  superseded: "版本替换",
  revision_created: "创建修订"
};
function message(e: any) {
  const detail = e?.response?.data?.detail;
  return typeof detail === "string"
    ? detail
    : detail?.message ||
        (Array.isArray(detail)
          ? detail.map(d => d.msg).join("；")
          : e?.message) ||
        "请求失败，请重试";
}
async function load() {
  if (!ctx.value) return;
  if (!usesWeekPicker.value) {
    gate.cancel();
    loading.value = false;
    error.value = "";
    return;
  }
  const ticket = gate.next();
  loading.value = true;
  error.value = "";
  try {
    if (tab.value === "plans") {
      const result = await api.openingPlans(
        allHistory.value ? undefined : week.value,
        page.value
      );
      if (gate.current(ticket)) history.value = result;
    } else {
      const result = await api.openingProgress(
        week.value,
        tab.value === "team" ? "team" : "mine"
      );
      if (gate.current(ticket)) progress.value = result;
    }
  } catch (e) {
    if (gate.current(ticket)) error.value = message(e);
  } finally {
    if (gate.current(ticket)) loading.value = false;
  }
}
async function init() {
  initBusy.value = true;
  error.value = "";
  try {
    ctx.value = await api.openingContext();
    void loadCalendar(week.value);
    await load();
  } catch (e) {
    error.value = message(e);
  } finally {
    initBusy.value = false;
  }
}
watch([week, tab, allHistory], () => {
  page.value = 1;
  progress.value = undefined;
  load();
});
watch(week, value => void loadCalendar(value));
function chooseWeek(value: string | null) {
  if (value) week.value = monday(value);
}

const editorOpen = ref(false);
const editorBusy = ref(false);
const editorError = ref("");
const publishUnconfirmed = ref(false);
const publicationGate = requestGate();
const noticeBusy = ref(false);
const noticeError = ref("");
const noticeGate = requestGate();
let noticeTimer: ReturnType<typeof setTimeout> | undefined;
const plan = ref<api.Plan>();
const title = ref("");
const editorWeek = ref(week.value);
/**
 * 新建 / 复制出来的草稿默认排哪一周。
 *
 * 在本周页面上按「新建」→ 交给 planWeekStart 按公司日历挑(本周今天之后没工作日就顺延);
 * 主管自己把周次翻到了别处 → 听她的,她显然是要改那一周。
 */
const defaultPlanWeek = computed(() =>
  week.value === thisWeek ? planWeekStart(today, isWorkday) : week.value
);
const editorDays = computed(() => daysOf(editorWeek.value));
/** 新建的草稿被顺延到了下一周 —— 说一句为什么,不然看着像默认值错了。 */
const rolledWeek = computed(
  () => !plan.value && week.value === thisWeek && editorWeek.value !== thisWeek
);
const rows = ref<GridRow[]>([]);
/** 目标排在了不上班的日子上。不拦,但要说出来。 */
const restWarning = computed(() => {
  const flagged = restDayTargets(rows.value, editorWeek.value, isWorkday);
  if (!flagged.length) return "";
  const where = flagged
    .map(
      day =>
        `${day.date.slice(5)}（${dayTypeTag(day.date, calendar.value) || "休息"}，${day.total} 个）`
    )
    .join("、");
  return `按公司日历，${where} 不上班，却排了目标，请确认是否要调整。`;
});
const selectedEmployee = ref<number>();
const baseline = ref("");
const editable = computed(() =>
  Boolean(
    ctx.value?.can_manage &&
      !publishUnconfirmed.value &&
      (!plan.value || (plan.value.can_edit && plan.value.state === "draft"))
  )
);
const fingerprint = () =>
  JSON.stringify({
    title: title.value,
    week: editorWeek.value,
    rows: rows.value
  });
const dirty = computed(
  () => editorOpen.value && editable.value && fingerprint() !== baseline.value
);
const availableEmployees = computed(() =>
  (ctx.value?.employees || []).filter(
    p => !rows.value.some(r => r.employee_id === p.id)
  )
);
function setEditor(data?: api.Plan) {
  publicationGate.cancel();
  stopNoticePolling();
  plan.value = data;
  publishUnconfirmed.value = false;
  noticeError.value = "";
  editorWeek.value = data?.week_start || defaultPlanWeek.value;
  title.value = data?.title || `${editorWeek.value} 开品周计划`;
  rows.value = rowsFromItems(
    data?.items || [],
    ctx.value?.employees || [],
    editorWeek.value
  );
  selectedEmployee.value = undefined;
  editorError.value = "";
  baseline.value = fingerprint();
  editorOpen.value = true;
  if (data?.state === "published" && data.notice?.pending) pollNotices();
}

function stopNoticePolling() {
  noticeGate.cancel();
  clearTimeout(noticeTimer);
  noticeTimer = undefined;
}
/** 仅在当前抽屉短暂查询发送进度；离开后不继续读，更不自动补发。 */
function pollNotices() {
  stopNoticePolling();
  const id = plan.value?.id;
  if (!id) return;
  const ticket = noticeGate.next();
  let remaining = 8;
  const current = () =>
    noticeGate.current(ticket) && editorOpen.value && plan.value?.id === id;
  const refresh = async () => {
    if (!current()) return;
    try {
      const latest = await api.openingPlan(id);
      if (!current()) return;
      plan.value = latest;
      noticeError.value = "";
      if (
        latest.state !== "published" ||
        !latest.notice ||
        latest.notice.sent === latest.notice.total
      )
        return;
    } catch {
      if (!current()) return;
      noticeError.value = "通知进度暂未更新，计划已发布；请稍后刷新状态。";
    }
    if (--remaining > 0 && current()) noticeTimer = setTimeout(refresh, 3000);
  };
  noticeTimer = setTimeout(refresh, 3000);
}
watch(editorOpen, open => {
  if (!open) {
    publicationGate.cancel();
    stopNoticePolling();
  }
});
async function refreshPlanStatus() {
  if (!plan.value || noticeBusy.value) return;
  const id = plan.value.id;
  stopNoticePolling();
  const ticket = noticeGate.next();
  noticeBusy.value = true;
  try {
    const latest = await api.openingPlan(id);
    if (
      !noticeGate.current(ticket) ||
      !editorOpen.value ||
      plan.value?.id !== id
    )
      return;
    const wasUnconfirmed = publishUnconfirmed.value;
    setEditor(latest);
    if (wasUnconfirmed && latest.state === "draft")
      editorError.value = "已核实当前仍为草稿，请核对后重新预览发布。";
    await load();
  } catch {
    if (noticeGate.current(ticket) && plan.value?.id === id)
      noticeError.value = publishUnconfirmed.value
        ? "仍无法确认发布结果，请稍后刷新状态，不要重复发布。"
        : "通知进度暂未更新，计划已发布；请稍后刷新状态。";
  } finally {
    noticeBusy.value = false;
  }
}
async function retryNotices() {
  if (
    !plan.value?.can_edit ||
    plan.value.state !== "published" ||
    noticeBusy.value
  )
    return;
  const id = plan.value.id;
  stopNoticePolling();
  const ticket = noticeGate.next();
  noticeBusy.value = true;
  noticeError.value = "";
  try {
    const result = await api.notifyOpeningPlan(id);
    if (
      !noticeGate.current(ticket) ||
      !editorOpen.value ||
      plan.value?.id !== id
    )
      return;
    plan.value = { ...plan.value, notice: result.notice };
    ElMessage.info("已请求补发未送达的任务书，稍后自动刷新发送状态。");
  } catch (e) {
    if (noticeGate.current(ticket) && plan.value?.id === id)
      noticeError.value = `计划已发布；本次补发结果待核实：${message(e)}`;
  } finally {
    noticeBusy.value = false;
    if (noticeGate.current(ticket) && editorOpen.value && plan.value?.id === id)
      pollNotices();
  }
}
async function openPlan(id: number) {
  editorBusy.value = true;
  editorError.value = "";
  try {
    setEditor(await api.openingPlan(id));
  } catch (e) {
    ElMessage.error(message(e));
  } finally {
    editorBusy.value = false;
  }
}
function addEmployee() {
  const employee = ctx.value?.employees.find(
    p => p.id === selectedEmployee.value
  );
  if (!employee || rows.value.some(r => r.employee_id === employee.id)) return;
  rows.value.push({
    employee_id: employee.id,
    employee_name: employee.name,
    team_name: employee.team_name,
    targets: Array(7).fill(null),
    notes: Array(7).fill("")
  });
  selectedEmployee.value = undefined;
}
async function allowLeave() {
  if (editorBusy.value) return false;
  if (!dirty.value) return true;
  try {
    await ElMessageBox.confirm("尚有未保存的计划修改，确定放弃？", "离开编辑", {
      confirmButtonText: "放弃修改",
      cancelButtonText: "继续编辑",
      type: "warning"
    });
    return true;
  } catch {
    return false;
  }
}
async function closeEditor(done: () => void) {
  if (await allowLeave()) done();
}
onBeforeRouteLeave(allowLeave);
const beforeUnload = (e: BeforeUnloadEvent) => {
  if (dirty.value) {
    e.preventDefault();
    e.returnValue = "";
  }
};
onMounted(() => {
  window.addEventListener("beforeunload", beforeUnload);
  init();
});
onBeforeUnmount(() => {
  publicationGate.cancel();
  stopNoticePolling();
  gate.cancel();
  productGate.cancel();
  window.removeEventListener("beforeunload", beforeUnload);
});
async function saveDraft() {
  if (!rows.value.length || !title.value.trim())
    throw new Error("请填写计划名称并添加员工");
  const data: api.PlanInput = {
    week_start: editorWeek.value,
    title: title.value.trim(),
    items: itemsFromRows(rows.value, editorWeek.value)
  };
  const saved = plan.value
    ? await api.saveOpeningPlan(plan.value.id, {
        ...data,
        expected_version: plan.value.version
      })
    : await api.createOpeningPlan(data);
  setEditor(saved);
  return saved;
}
async function save() {
  editorBusy.value = true;
  editorError.value = "";
  try {
    await saveDraft();
    ElMessage.success("草稿已保存，尚未下发");
    await load();
  } catch (e) {
    editorError.value = message(e);
  } finally {
    editorBusy.value = false;
  }
}
const preview = ref<api.Preview>();
const previewOpen = ref(false);
async function review() {
  editorBusy.value = true;
  editorError.value = "";
  try {
    const saved = dirty.value || !plan.value ? await saveDraft() : plan.value;
    preview.value = await api.previewOpeningPlan(saved.id, saved.version);
    previewOpen.value = true;
  } catch (e) {
    editorError.value = message(e);
  } finally {
    editorBusy.value = false;
  }
}
async function publish() {
  if (!preview.value || editorBusy.value || publishUnconfirmed.value) return;
  const proposed = preview.value;
  const ticket = publicationGate.next();
  editorBusy.value = true;
  editorError.value = "";
  try {
    const result = await publishWithReadback(
      () =>
        api.publishOpeningPlan(proposed.id, {
          expected_version: proposed.version,
          preview_token: proposed.preview_token
        }),
      () => api.openingPlan(proposed.id)
    );
    if (
      !publicationGate.current(ticket) ||
      !editorOpen.value ||
      plan.value?.id !== proposed.id
    )
      return;
    previewOpen.value = false;
    preview.value = undefined;
    if (result.status === "rejected") {
      editorError.value = message(result.error);
      return;
    }
    if (result.status === "unconfirmed") {
      publishUnconfirmed.value = true;
      return;
    }
    setEditor(result.plan);
    await load();
    if (result.plan.state === "superseded")
      ElMessage.info("已核实：该计划已被修订，请查看最新有效版本。");
    else ElMessage.success(noticeText(result.plan.notice));
  } catch (e) {
    editorError.value = message(e);
    previewOpen.value = false;
  } finally {
    editorBusy.value = false;
  }
}
async function revise() {
  if (!plan.value) return;
  try {
    const answer = await ElMessageBox.prompt(
      "请填写目标调整原因，原已发布版本将保留。",
      "修订周计划",
      {
        inputType: "textarea",
        inputValidator: value =>
          Boolean(value?.trim().length >= 2) || "请填写至少两个字的原因",
        confirmButtonText: "创建修订",
        cancelButtonText: "取消"
      }
    );
    editorBusy.value = true;
    setEditor(
      await api.reviseOpeningPlan(
        plan.value.id,
        plan.value.version,
        answer.value.trim()
      )
    );
    await load();
  } catch (e) {
    if (e !== "cancel" && e !== "close") editorError.value = message(e);
  } finally {
    editorBusy.value = false;
  }
}
const copyOpen = ref(false);
const copyPlans = ref<api.Plan[]>([]);
const copyId = ref<number>();
async function selectCopy() {
  editorBusy.value = true;
  try {
    const previousWeek = shiftDate(week.value, -7);
    const result = await api.openingPlans(previousWeek, 1, 50);
    const candidates = [...result.items];
    for (let n = 2; n <= Math.ceil(result.total / 50); n++) {
      candidates.push(...(await api.openingPlans(previousWeek, n, 50)).items);
    }
    copyPlans.value = candidates.filter(
      p => p.state === "published" && p.can_edit
    );
    if (!copyPlans.value.length) {
      ElMessage.info("上周没有可复制的已发布计划");
      return;
    }
    copyId.value = copyPlans.value[0].id;
    copyOpen.value = true;
  } catch (e) {
    ElMessage.error(message(e));
  } finally {
    editorBusy.value = false;
  }
}
function copySelected() {
  const original = copyPlans.value.find(p => p.id === copyId.value);
  if (!original) return;
  setEditor();
  // ★ 按星期几对位搬数字,上周的周五是工作日、这周的周五可能是中秋。
  //   不清就会把目标排到假期上,而且全程没有一句提示。
  const {
    rows: copied,
    cleared,
    dates
  } = clearRestDays(
    rowsFromItems(
      original.items,
      ctx.value?.employees || [],
      original.week_start
    ),
    editorWeek.value,
    isWorkday
  );
  rows.value = copied;
  copyOpen.value = false;
  if (cleared)
    ElMessage.warning(
      `已按公司日历清空 ${dates.map(d => d.slice(5)).join("、")} 的 ${cleared} 处目标，请重新分配`
    );
}
const uploadInput = ref<HTMLInputElement>();
async function downloadTemplate() {
  editorBusy.value = true;
  try {
    const blob = await api.openingTemplate(editorWeek.value);
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `开品周计划-${editorWeek.value}.xlsx`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  } catch (e) {
    editorError.value = message(e);
  } finally {
    editorBusy.value = false;
  }
}
async function importFile(event: Event) {
  const input = event.target as HTMLInputElement;
  const file = input.files?.[0];
  input.value = "";
  if (!file) return;
  if (
    !file.name.toLowerCase().endsWith(".xlsx") ||
    file.size > 5 * 1024 * 1024
  ) {
    editorError.value = "请选择不超过 5MB 的 xlsx 文件";
    return;
  }
  if (rows.value.length) {
    try {
      await ElMessageBox.confirm(
        "导入会替换当前编辑网格，尚未保存的数字将被替换。",
        "导入工作簿",
        { confirmButtonText: "继续导入", cancelButtonText: "取消" }
      );
    } catch {
      return;
    }
  }
  editorBusy.value = true;
  editorError.value = "";
  try {
    const result = await api.importOpeningPlan(editorWeek.value, file);
    if (result.errors.length) {
      editorError.value = result.errors.join("；");
      return;
    }
    rows.value = rowsFromItems(
      result.items,
      ctx.value?.employees || [],
      editorWeek.value
    );
    ElMessage.success("已载入编辑网格，尚未保存或发布");
  } catch (e) {
    editorError.value = message(e);
  } finally {
    editorBusy.value = false;
  }
}

const productOpen = ref(false);
const productBusy = ref(false);
const productError = ref("");
const productTitle = ref("");
const productData = ref<{ items: api.Product[]; source: api.Evidence }>();
const productGate = requestGate();
const productSelection = ref<{ row: api.ProgressRow; day: string }>();
async function inspectProducts(row: api.ProgressRow, day: string) {
  productSelection.value = { row, day };
  const ticket = productGate.next();
  const account = user.username;
  productOpen.value = true;
  productBusy.value = true;
  productTitle.value = `${row.name} · ${day}`;
  productError.value = "";
  productData.value = undefined;
  try {
    const data = await api.openingProducts(row.id, day);
    if (!productGate.current(ticket) || account !== user.username) return;
    await prefetchPublicImages(data.items.map(item => item.image_url));
    if (productGate.current(ticket) && account === user.username) productData.value = data;
  } catch (e) {
    if (productGate.current(ticket)) productError.value = message(e);
  } finally {
    if (productGate.current(ticket)) productBusy.value = false;
  }
}
function dateTime(value?: string | null) {
  return value ? value.slice(0, 19).replace("T", " ") : "未记录";
}
</script>

<template>
  <main class="opening-page">
    <PageHeader title="开品任务">
      <div v-if="usesWeekPicker" class="week-picker">
        <el-button
          :icon="ArrowLeft"
          circle
          title="上一周"
          aria-label="上一周"
          @click="week = shiftDate(week, -7)"
        />
        <el-date-picker
          :model-value="week"
          type="date"
          value-format="YYYY-MM-DD"
          format="YYYY-MM-DD"
          :clearable="false"
          aria-label="选择周次"
          @update:model-value="chooseWeek"
        />
        <el-button
          :icon="ArrowRight"
          circle
          title="下一周"
          aria-label="下一周"
          @click="week = shiftDate(week, 7)"
        />
      </div>
      <el-button
        v-if="usesWeekPicker"
        :icon="Refresh"
        circle
        :loading="initBusy || loading"
        title="刷新"
        aria-label="刷新"
        @click="ctx ? load() : init()"
      />
    </PageHeader>
    <div v-if="error" class="error-strip" role="alert">{{ error }}</div>
    <div v-if="!ctx && !initBusy" class="not-ready">
      <EmptyState title="暂未连接开品任务" :description="error || '请稍后重试'"
        ><el-button @click="init">重新连接</el-button></EmptyState
      >
    </div>
    <div v-if="ctx">
      <el-tabs v-model="tab">
        <el-tab-pane label="我的开品" name="mine" />
        <el-tab-pane v-if="ctx.can_view_team" label="团队进度" name="team" />
        <el-tab-pane label="统计分析" name="analytics" />
        <el-tab-pane label="作图供给预测" name="forecast" />
        <el-tab-pane label="周计划与历史" name="plans" />
      </el-tabs>
      <AnalyticsPanel v-if="tab === 'analytics'" :context="ctx" />
      <ArtworkSupplyPanel v-else-if="tab === 'forecast'" :context="ctx" />
      <template v-else-if="tab !== 'plans'">
        <div class="content-toolbar">
          <strong>{{ week }} 至 {{ shiftDate(week, 6) }}</strong
          ><el-input
            v-if="tab === 'team'"
            v-model="search"
            placeholder="员工 / 团队"
            clearable
            aria-label="筛选员工或团队"
          />
        </div>
        <div
          v-if="progress"
          class="source-note"
          :class="{ failed: progress.source.status === 'unavailable' }"
          role="status"
        >
          <span>{{ progress.source.message }}</span>
          <span
            >查询时间 {{ dateTime(progress.source.queried_at) }} ·
            最近产品记录同步
            {{ dateTime(progress.source.latest_record_sync_at) }} ·
            同步完整性待核实</span
          >
        </div>
        <div v-loading="loading" :inert="loading || undefined" class="results">
          <el-alert
            v-if="progress?.penalty_status === 'unavailable'"
            type="error"
            :closable="false"
            title="逾期补开记录读取失败，合计目标暂不可用，请刷新后核对。"
          />
          <section
            v-if="tab === 'team' && teamTotals && !loading && !error"
            class="team-totals"
            aria-label="团队每日和整周总计"
          >
            <strong>团队总计 · {{ teamTotals.people_count }} 人</strong>
            <p class="totals-note">
              汇总本周权限范围内的全员，搜索仅筛选下方明细。整周目标含逾期补开。
            </p>
            <el-table
              v-if="teamTotals.people_count"
              :data="totalMetrics"
              class="studio-table totals-table"
              row-key="key"
              table-layout="fixed"
            >
              <el-table-column label="统计项" prop="label" width="110" fixed />
              <el-table-column
                v-for="column in totalColumns"
                :key="column.key"
                :label="column.label"
                :min-width="column.key === 'week' ? 190 : 130"
                align="right"
              >
                <template #default="{ row }">
                  <strong
                    :data-testid="`total-${column.key}-${row.key}`"
                    :class="{
                      'total-behind': row.key === 'gap' && column.totals.gap < 0
                    }"
                    >{{ totalValue(column.totals, row.key) }}</strong
                  >
                  <small
                    v-if="row.key === 'target' && column.key === 'week'"
                    class="totals-note"
                    >原计划 {{ teamTotals.week.base_target_total ?? "未安排" }}
                    + 逾期补开
                    {{ teamTotals.week.expired_extra ?? "待核实" }}</small
                  >
                  <small
                    v-if="
                      row.key === 'target' && column.totals.unassigned_count
                    "
                    class="totals-note"
                    >{{ column.totals.unassigned_count }} 人未安排</small
                  >
                </template>
              </el-table-column>
            </el-table>
            <p v-else class="totals-note">本周没有可汇总的员工。</p>
            <p v-if="teamTotals.people_count" class="totals-note">
              差额按源记录减目标计算；目标未齐或数据待核实时不计算差额。
            </p>
          </section>
          <el-table
            v-if="progress"
            :data="visibleRows"
            row-key="id"
            empty-text="没有匹配的员工"
            table-layout="fixed"
          >
            <el-table-column label="员工" prop="name" width="120" fixed />
            <el-table-column
              label="团队"
              prop="team_name"
              min-width="130"
              show-overflow-tooltip
            />
            <el-table-column
              v-for="{ date: day, index: d } in progressColumns"
              :key="day"
              :label="dayLabel(day, d)"
              width="112"
              align="right"
            >
              <template #default="{ row }"
                ><button
                  class="day-cell"
                  :aria-label="`${row.name} ${day} 产品明细`"
                  @click="inspectProducts(row, day)"
                >
                  <span
                    >{{ row.days[d].source_count ?? "待核实" }}
                    <span class="divider">/</span>
                    {{ row.days[d].target_count ?? "未安排" }}</span
                  ><small>源记录 / 目标</small>
                </button></template
              >
            </el-table-column>
            <el-table-column label="原计划" width="110" align="right">
              <template #default="{ row }">{{
                row.base_target_total ?? "未安排"
              }}</template>
            </el-table-column>
            <el-table-column label="本周逾期补开" width="135" align="right">
              <template #default="{ row }">{{
                row.expired_extra ?? "待核实"
              }}</template>
            </el-table-column>
            <el-table-column
              label="本周源记录 / 合计目标"
              width="180"
              align="right"
              ><template #default="{ row }"
                ><strong
                  >{{ row.source_total ?? "待核实" }} /
                  {{ row.target_total ?? "未安排" }}</strong
                ><small
                  v-if="shortfallText(row)"
                  class="gap"
                  :class="{ behind: row.source_total < row.target_total }"
                  >{{ shortfallText(row) }}</small
                ></template
              ></el-table-column
            >
          </el-table>
        </div>
      </template>
      <template v-else>
        <div class="content-toolbar">
          <el-checkbox v-model="allHistory">全部周次</el-checkbox>
          <div v-if="ctx.can_manage" class="actions">
            <el-button
              :icon="CopyDocument"
              :disabled="editorBusy"
              @click="selectCopy"
              >复制上周</el-button
            ><el-button
              :icon="Plus"
              type="primary"
              :disabled="editorBusy"
              @click="setEditor()"
              >新建周计划</el-button
            >
          </div>
        </div>
        <div v-loading="loading" :inert="loading || undefined" class="results">
          <el-table
            :data="history.items"
            empty-text="当前范围尚无计划"
            row-key="id"
          >
            <el-table-column prop="week_start" label="周开始" width="135" />
            <el-table-column prop="title" label="计划" min-width="220" />
            <el-table-column label="状态" width="115"
              ><template #default="{ row }">{{
                stateText[row.state]
              }}</template></el-table-column
            >
            <el-table-column
              prop="people_count"
              label="可见人数"
              width="110"
              align="right"
            />
            <el-table-column
              prop="total_target"
              label="可见目标"
              width="110"
              align="right"
            />
            <el-table-column label="发布于" min-width="170"
              ><template #default="{ row }">{{
                dateTime(row.published_at)
              }}</template></el-table-column
            >
            <el-table-column label="操作" width="100" fixed="right"
              ><template #default="{ row }"
                ><el-button
                  link
                  type="primary"
                  :disabled="editorBusy"
                  @click="openPlan(row.id)"
                  >{{
                    row.can_edit && row.state === "draft" ? "编辑" : "查看"
                  }}</el-button
                ></template
              ></el-table-column
            >
          </el-table>
          <el-pagination
            v-model:current-page="page"
            :page-size="10"
            :total="history.total"
            layout="total, prev, pager, next"
            @current-change="load"
          />
        </div>
      </template>
    </div>

    <el-drawer
      v-model="editorOpen"
      :title="
        plan
          ? `${plan.title} · ${publishUnconfirmed ? '发布结果待确认' : stateText[plan.state]}`
          : '新建周计划'
      "
      size="min(1250px, 100vw)"
      :before-close="closeEditor"
      destroy-on-close
      class="opening-drawer"
      :close-on-click-modal="false"
    >
      <div v-loading="editorBusy" :inert="editorBusy || undefined">
        <div v-if="editorError" class="error-strip" role="alert">
          {{ editorError }}
        </div>
        <NoticeBar
          v-if="publishUnconfirmed"
          title="发布结果待确认"
          description="请求未收到明确结果，计划可能已经发布。请先刷新状态，不要重复发布。"
        >
          <template #actions>
            <el-button
              class="studio-ghost"
              :loading="noticeBusy"
              @click="refreshPlanStatus"
            >
              刷新状态
            </el-button>
          </template>
        </NoticeBar>
        <NoticeBar
          v-else-if="plan?.can_edit && plan.state === 'published'"
          :tone="
            plan.notice && plan.notice.sent < plan.notice.total
              ? 'warning'
              : 'info'
          "
          :title="noticeText(plan.notice)"
          description="发布与飞书通知分别处理。待发送或发送失败不会撤销周计划。"
        >
          <template #actions>
            <el-button
              class="studio-ghost"
              :loading="noticeBusy"
              @click="refreshPlanStatus"
            >
              刷新状态
            </el-button>
            <el-button
              v-if="
                plan.can_edit &&
                plan.notice &&
                (plan.notice.pending > 0 ||
                  plan.notice.problems.some(p => p.status === 'failed'))
              "
              class="studio-ghost"
              :loading="noticeBusy"
              @click="retryNotices"
              >重新通知</el-button
            >
          </template>
        </NoticeBar>
        <div v-if="noticeError" class="warn-strip" role="status">
          {{ noticeError }}
        </div>
        <div class="editor-heading">
          <el-input
            v-if="editable"
            v-model="title"
            maxlength="120"
            aria-label="计划名称"
          /><strong v-else>{{ title }}</strong
          ><span>{{ editorWeek }} 至 {{ shiftDate(editorWeek, 6) }}</span>
        </div>
        <p v-if="rolledWeek" class="source-note">
          本周（{{ thisWeek }} 至
          {{
            shiftDate(thisWeek, 6)
          }}）按公司日历今天之后已无工作日，这里排的是下一周。
        </p>
        <p v-if="plan?.reason" class="source-note">
          调整原因：{{ plan.reason }}
        </p>
        <div v-if="editable" class="content-toolbar">
          <div class="actions">
            <el-select
              v-model="selectedEmployee"
              filterable
              placeholder="选择员工"
              aria-label="选择员工"
              ><el-option
                v-for="p in availableEmployees"
                :key="p.id"
                :label="`${p.name} · ${p.team_name}`"
                :value="p.id" /></el-select
            ><el-button
              :icon="Plus"
              :disabled="!selectedEmployee"
              @click="addEmployee"
              >添加员工</el-button
            >
          </div>
          <div class="actions">
            <el-button :icon="Download" @click="downloadTemplate"
              >模板</el-button
            ><el-button :icon="Upload" @click="uploadInput?.click()"
              >导入 Excel</el-button
            ><input
              ref="uploadInput"
              type="file"
              accept=".xlsx"
              hidden
              @change="importFile"
            />
          </div>
        </div>
        <div v-if="editable" class="field-note">
          空白：未安排；0：明确零目标。灰色列是公司日历里的休息日或假期。
        </div>
        <div v-if="editable && restWarning" class="warn-strip" role="status">
          {{ restWarning }}
        </div>
        <PlanGrid
          :rows="rows"
          :days="editorDays"
          :readonly="!editable"
          @change="rows = $event"
          @remove="rows = rows.filter(r => r.employee_id !== $event)"
        />
        <EmptyState v-if="!rows.length" title="尚未选择员工" />
        <div v-if="plan?.events?.length" class="audit">
          <h3>修改记录</h3>
          <div v-for="(entry, n) in plan.events" :key="n">
            <span
              >{{ eventText[entry.action] || entry.action }} ·
              {{ entry.actor_name }}</span
            ><time>{{ dateTime(entry.created_at) }}</time>
            <p v-if="entry.note">{{ entry.note }}</p>
          </div>
        </div>
      </div>
      <template #footer
        ><div class="drawer-footer">
          <span
            >{{ rows.length }} 人 · 合计
            {{ rows.reduce((n, r) => n + sumTargets(r.targets), 0) }} 个</span
          >
          <div class="actions">
            <el-button
              :disabled="editorBusy"
              @click="closeEditor(() => (editorOpen = false))"
              >关闭</el-button
            ><template v-if="editable"
              ><el-button :loading="editorBusy" @click="save"
                >保存草稿</el-button
              ><el-button type="primary" :loading="editorBusy" @click="review"
                >预览发布</el-button
              ></template
            ><el-button
              v-else-if="plan?.can_edit && plan.state === 'published'"
              type="primary"
              :loading="editorBusy"
              @click="revise"
              >修订计划</el-button
            >
          </div>
        </div></template
      >
    </el-drawer>

    <el-dialog
      v-model="previewOpen"
      title="确认发布周计划"
      width="min(780px, 94vw)"
      :close-on-click-modal="false"
      :show-close="!editorBusy"
    >
      <template v-if="preview"
        ><p>
          {{ preview.title }} · {{ preview.people_count }} 人 · 合计
          {{ preview.total_target }} 个
        </p>
        <div class="preview-days">
          <div v-for="(total, day) in preview.day_totals" :key="day">
            <span>{{ day }}</span
            ><strong>{{ total }}</strong>
          </div>
        </div>
        <div
          v-for="problem in preview.errors"
          :key="problem"
          class="error-strip"
        >
          {{ problem }}
        </div>
        <div v-if="restWarning" class="warn-strip" role="status">
          {{ restWarning }}
        </div>
        <p>
          确认后下发到员工任务，并给每位运营发一张本周任务书飞书卡片。不触发
          Amazon 操作。
        </p></template
      >
      <template #footer
        ><el-button :disabled="editorBusy" @click="previewOpen = false"
          >返回核对</el-button
        ><el-button
          type="primary"
          :loading="editorBusy"
          :disabled="!preview || preview.errors.length > 0"
          @click="publish"
          >确认发布</el-button
        ></template
      >
    </el-dialog>
    <el-dialog v-model="copyOpen" title="复制上周计划" width="min(540px, 94vw)"
      ><el-select v-model="copyId" aria-label="选择上周计划"
        ><el-option
          v-for="p in copyPlans"
          :key="p.id"
          :label="`${p.title} · ${p.people_count}人 / ${p.total_target}个`"
          :value="p.id" /></el-select
      ><template #footer
        ><el-button @click="copyOpen = false">取消</el-button
        ><el-button type="primary" :disabled="!copyId" @click="copySelected"
          >载入本周草稿</el-button
        ></template
      ></el-dialog
    >

    <el-drawer
      v-model="productOpen"
      :title="productTitle"
      size="min(800px, 100vw)"
      class="opening-drawer"
      @closed="productGate.cancel()"
    >
      <div v-loading="productBusy">
        <div v-if="productError" class="error-strip">
          {{ productError }}
          <el-button
            v-if="productSelection"
            :icon="Refresh"
            @click="inspectProducts(productSelection.row, productSelection.day)"
            >重试</el-button
          >
        </div>
        <div v-if="productData" class="source-note">
          {{ productData.source.message }}
          <span
            >周期来自本地 SKU
            共用时间轴，可能含推断节点，不代表各店铺已验收或已上架。</span
          >
        </div>
        <div
          v-for="product in productData?.items || []"
          :key="product.source_id"
          class="product-row"
        >
          <el-image
            class="product-image"
            :src="localProductImage(product.image_url, true)"
            fit="contain"
            loading="lazy"
            ><template #error><span>暂无图片</span></template></el-image
          >
          <div>
            <strong>{{ product.product_name }}</strong>
            <p class="sku">{{ product.sku }}</p>
            <dl>
              <dt>开品统计日期</dt>
              <dd>
                {{
                  product.work_date || dateTime(product.created_at).slice(0, 10)
                }}
                ·
                {{
                  product.date_basis === "selection_date"
                    ? "按选品时间"
                    : product.date_basis === "direct_confirmed_at"
                      ? "按运营确认提交日"
                      : "按领星新建时间"
                }}
              </dd>
              <dt>领星新建</dt>
              <dd>{{ dateTime(product.created_at) }}</dd>
              <dt>源开发人</dt>
              <dd>{{ product.source_developer }}</dd>
              <dt>开品至文案</dt>
              <dd>
                {{
                  cycleDays(product.cycle.opened_at, product.cycle.copy_done_at)
                }}
              </dd>
              <dt>开品至出图</dt>
              <dd>
                {{
                  cycleDays(
                    product.cycle.opened_at,
                    product.cycle.artwork_done_at
                  )
                }}
              </dd>
              <dt>周期快照</dt>
              <dd>{{ dateTime(product.cycle.computed_at) }}</dd>
            </dl>
          </div>
        </div>
        <EmptyState
          v-if="
            !productBusy &&
            !productError &&
            productData &&
            !productData.items.length
          "
          :title="
            productData.source.status === 'unavailable'
              ? '产品源暂不可用'
              : '未查询到对应源记录'
          "
        />
      </div>
    </el-drawer>
  </main>
</template>

<style lang="scss" scoped>
.opening-page {
  padding: 16px;
  min-width: 0;
  color: var(--ink-strong);
  font-size: var(--text-base);
}
.week-picker,
.actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.week-picker :deep(.el-date-editor) {
  width: 150px;
}
.content-toolbar {
  display: flex;
  gap: 12px;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  margin: 16px 0;
}
.content-toolbar > :deep(.el-input) {
  width: 230px;
  max-width: 100%;
}
.source-note {
  display: flex;
  flex-direction: column;
  gap: 6px;
  font-size: var(--text-base);
  padding: 12px 0;
  color: var(--ink-body);
  line-height: 1.6;
}
.error-strip {
  background: color-mix(in srgb, var(--danger) 9%, var(--surface-panel));
  color: var(--danger);
  padding: 12px 16px;
  margin: 10px 0;
  overflow-wrap: anywhere;
  font-size: var(--text-base);
}
/* 提醒不是报错:目标排在假期上照样能存能发,只是主管该看一眼。 */
.warn-strip {
  background: color-mix(in srgb, var(--warning) 12%, var(--surface-panel));
  color: var(--ink-strong);
  padding: 12px 16px;
  margin: 10px 0;
  overflow-wrap: anywhere;
  font-size: var(--text-base);
  line-height: 1.6;
}
.failed {
  color: var(--ink-strong);
  background: color-mix(in srgb, var(--warning) 10%, var(--surface-panel));
  padding: 12px;
}
.results {
  min-height: 180px;
  min-width: 0;
}
.team-totals {
  margin: 16px 0 24px;
  min-width: 0;
}
.totals-note {
  display: block;
  margin: 6px 0;
  color: var(--ink-muted);
  font-size: var(--text-reading);
  line-height: 1.6;
}
.totals-table {
  font-variant-numeric: tabular-nums;
}
.total-behind {
  color: var(--danger-ink);
}
:deep(.el-table) {
  --el-table-header-bg-color: var(--surface-base);
  --el-table-text-color: var(--ink-strong);
  font-size: var(--text-base);
}
.day-cell {
  border: 0;
  background: transparent;
  color: var(--ink-strong);
  width: 100%;
  text-align: right;
  cursor: pointer;
  min-height: 48px;
  font: inherit;
}
.day-cell:hover {
  color: var(--brand-600);
}
.day-cell small {
  display: block;
  font-size: var(--text-sm);
  color: var(--ink-muted);
  line-height: 1.6;
}
.divider {
  color: var(--ink-muted);
}
:deep(.el-pagination) {
  padding-top: 20px;
  justify-content: flex-end;
  max-width: 100%;
  overflow-x: auto;
}
.editor-heading {
  display: flex;
  gap: 16px;
  align-items: center;
  flex-wrap: wrap;
}
.editor-heading :deep(.el-input) {
  max-width: 440px;
}
.editor-heading span {
  flex-shrink: 0;
}
.content-toolbar .actions :deep(.el-select) {
  width: 260px;
  max-width: 100%;
}
/* 差距文案:排序按它来,不写出来这个顺序看着就像乱的。
   el-table 的插槽内容带的是本组件的 scope id(跟隔壁 .day-cell small 一样),
   所以用普通类选择器就够,不需要 :deep —— 免得把表里别的 small 一起改了。 */
.gap {
  display: block;
  font-size: var(--text-sm);
  color: var(--ink-muted);
  line-height: 1.6;
}
.gap.behind {
  color: var(--danger);
}
.field-note {
  margin: 12px 0;
  color: var(--ink-muted);
  font-size: var(--text-base);
}
.drawer-footer {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}
.audit {
  margin-top: 24px;
}
.audit h3 {
  font-size: var(--text-base);
}
.audit > div {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 20px;
  padding: 12px 0;
  border-bottom: 1px solid var(--line);
}
.audit time {
  color: var(--ink-muted);
}
.audit p {
  flex-basis: 100%;
  margin: 0;
}
.preview-days {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(100px, 1fr));
  gap: 12px;
  padding: 16px 0;
}
.preview-days > div {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.preview-days strong {
  font: 600 var(--text-lg) var(--font-mono);
}
.product-row {
  display: grid;
  grid-template-columns: 80px minmax(0, 1fr);
  gap: 16px;
  padding: 20px 0;
  border-bottom: 1px solid var(--line);
  overflow-wrap: anywhere;
}
.product-image {
  width: 80px;
  height: 80px;
  border: 1px solid var(--line);
}
.sku {
  font-family: var(--font-mono);
  margin: 8px 0;
}
dl {
  display: grid;
  grid-template-columns: 100px minmax(0, 1fr);
  gap: 8px;
  margin: 12px 0 0;
  font-size: var(--text-base);
}
dd {
  margin: 0;
}
dt {
  color: var(--ink-muted);
}
@media (max-width: 600px) {
  .opening-page {
    padding: 8px;
  }
  .opening-page :deep(.pph-actions) {
    width: 100%;
    max-width: 100%;
    flex-wrap: wrap;
    flex-shrink: 1;
  }
  .week-picker {
    display: grid;
    grid-template-columns: 32px minmax(0, 1fr) 32px;
    flex: 1 1 230px;
    max-width: 100%;
  }
  .week-picker :deep(.el-date-editor) {
    width: 100%;
    min-width: 0;
  }
  .content-toolbar .actions {
    width: 100%;
  }
  .drawer-footer .actions {
    justify-content: flex-end;
    width: 100%;
  }
  .editor-heading span {
    flex-shrink: 1;
  }
  .product-row {
    grid-template-columns: 56px minmax(0, 1fr);
    gap: 10px;
  }
  .product-image {
    width: 56px;
    height: 56px;
  }
  dl {
    grid-template-columns: 90px minmax(0, 1fr);
  }
}
</style>
