<script setup lang="ts">
import { ref, onMounted, onUnmounted, computed, nextTick } from "vue";
import { useRouter } from "vue-router";
import { ElMessage, ElMessageBox } from "element-plus";
import Sortable from "sortablejs";
import {
  getMyPortal,
  getOpsHomeSummary,
  saveMyHomepage,
  createMyLink,
  deleteMyLink,
  type PortalBundle,
  type OpsHomeSummary,
  type OpsHomeSummaryActionGroup,
  type LayoutItem,
  type UserLink
} from "@/api/portal";
import { getMyFrequentShortcuts, type FrequentShortcut } from "@/api/analytics";
import { usePermissionStoreHook } from "@/store/modules/permission";
import { listTodos, type Todo } from "@/api/todo";
import { isImageIcon } from "@/components/IconField/iconValue";
import {
  buildMonthCells,
  dateKeyOf,
  DAY_TYPE_LABEL,
  type DayType
} from "@/utils/companyCalendar";
import { useCalendarDays } from "@/components/CompanyCalendar/useCalendarDays";
import SectionCard from "@/components/portal/SectionCard.vue";
import MetricGrid from "@/components/portal/MetricGrid.vue";
import MetricCard from "@/components/portal/MetricCard.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import SegmentedControl from "@/components/portal/SegmentedControl.vue";
import ListRow from "@/components/portal/ListRow.vue";
import MotionList from "@/components/portal/MotionList.vue";
import DailyTasks from "./DailyTasks.vue";
import {
  snapshotCount,
  snapshotGeneratedAt,
  snapshotRiskOptions,
  snapshotRoute,
  summaryActionGroups
} from "@/views/ops-terminal/restock-snapshot-metrics";
import {
  calendarEventsOn,
  EVENT_COUNTRIES
} from "@/components/CompanyCalendar/calendarEvents";
import { useCalendarEvents } from "@/components/CompanyCalendar/useCalendarEvents";

defineOptions({ name: "Welcome" });

const router = useRouter();

const bundle = ref<PortalBundle>({
  tools: [],
  links: [],
  homepage: {
    hero: { type: "metrics", id: null },
    shortcuts: [],
    show_frequent: true
  }
});

const editing = ref(false);
const dailyTasksVisible = ref(true);
const addDrawerVisible = ref(false);
const addTab = ref<"tool" | "menu" | "user_link">("tool");
const addSearch = ref("");

const newLinkForm = ref({ name: "", url: "", icon: "" });

const loading = ref(false);
const opsSummaryLoading = ref(false);
const opsSummaryError = ref(false);
const opsSummary = ref<OpsHomeSummary | null>(null);
const frequentShortcuts = ref<FrequentShortcut[]>([]);
const frequentSwitchLabel = "\u663e\u793a\u5e38\u7528\u5165\u53e3";
const frequentSectionLabel = "\u5e38\u7528\u5165\u53e3 Top 5";
const frequentWindowLabel = "\u8fd1 30 \u5929";
const frequentAddLabel = "\u52a0\u5165\u5de5\u4f5c\u53f0";
const frequentEmptyLabel =
  "\u8bbf\u95ee\u672a\u56fa\u5b9a\u7684\u516c\u53f8\u5de5\u5177\u540e\u4f1a\u81ea\u52a8\u8865\u5145\u5230\u8fd9\u91cc\u3002";

// 工作台网格外面包着 MotionList(增删排序有动画),拖拽排序要拿它渲染出来的那个容器元素
const shortcutsList = ref<InstanceType<typeof MotionList> | null>(null);
let sortableInstance: Sortable | null = null;

function normalizeHomepageLayout() {
  if (bundle.value.homepage.show_frequent == null) {
    bundle.value.homepage.show_frequent = true;
  }
}

async function loadPortal() {
  loading.value = true;
  try {
    const res: any = await getMyPortal();
    bundle.value = res.data ?? res;
    normalizeHomepageLayout();
  } catch (e) {
    ElMessage.error("加载门户数据失败");
  } finally {
    loading.value = false;
  }
}

async function loadFrequentShortcuts() {
  try {
    const res: any = await getMyFrequentShortcuts(30, 12);
    frequentShortcuts.value = (res.data ?? res) as FrequentShortcut[];
  } catch {
    frequentShortcuts.value = [];
  }
}

async function loadOpsSummary() {
  if (opsSummaryLoading.value) return;
  opsSummaryLoading.value = true;
  opsSummaryError.value = false;
  try {
    const res: any = await getOpsHomeSummary();
    opsSummary.value = res.data ?? res;
  } catch (e) {
    opsSummaryError.value = true;
  } finally {
    opsSummaryLoading.value = false;
  }
}

onMounted(() => {
  loadPortal();
  loadOpsSummary();
  loadFrequentShortcuts();
});

const opsScopeLabel = computed(() => {
  const scope = opsSummary.value?.scope;
  if (!scope) return "";
  if (scope.role === "leader") return "小组运营摘要";
  if (scope.role === "admin") return "全部运营摘要";
  return "本人运营摘要";
});

const opsActionGroups = computed(() => summaryActionGroups(opsSummary.value));

const opsActionTotal = computed(() =>
  opsActionGroups.value.reduce(
    (sum, item) => sum + (Number(item.count) || 0),
    0
  )
);

const opsRestockMetrics = computed(() => snapshotRiskOptions.slice(1, 6).map(item => ({
  ...item,
  count: opsSummary.value?.restock?.available
    ? snapshotCount(opsSummary.value.restock.summary?.[item.field])
    : "待核实",
  route: opsSummary.value?.restock?.available
    ? snapshotRoute(opsSummary.value.restock.snapshotDate, item.risk)
    : ""
})));

const opsRestockSnapshotRoute = computed(() =>
  opsSummary.value?.restock?.available
    ? snapshotRoute(opsSummary.value.restock.snapshotDate)
    : ""
);

function opsActionToneLabel(tone?: string) {
  if (tone === "danger") return "高";
  if (tone === "warning") return "中";
  if (tone === "success") return "稳";
  return "看";
}

function goOpsActionGroup(item: OpsHomeSummaryActionGroup) {
  if (!item.route) return;
  router.push(item.route);
}

function niceAxisMax(value: number) {
  const n = Number(value) || 0;
  if (n <= 0) return 1;
  const padded = n * 1.25;
  const pow = Math.pow(10, Math.floor(Math.log10(padded)));
  const unit = padded / pow;
  const niceUnit = unit <= 1 ? 1 : unit <= 2 ? 2 : unit <= 5 ? 5 : 10;
  return niceUnit * pow;
}

const opsTrendRows = computed(() => {
  const rows = opsSummary.value?.trend ?? [];
  const count = Math.max(1, rows.length);
  return rows.map((item, index) => {
    const units = Number(item.units) || 0;
    const prevUnits = index > 0 ? Number(rows[index - 1]?.units) || 0 : 0;
    const unitChange =
      index > 0 && prevUnits > 0
        ? ((units - prevUnits) / prevUnits) * 100
        : null;
    return {
      ...item,
      x: 50 + index * 100,
      labelX:
        count > 1 && index === count - 1
          ? 636
          : index === 0
            ? 64
            : 50 + index * 100,
      labelAnchor:
        count > 1 && index === count - 1
          ? "end"
          : index === 0
            ? "start"
            : "middle",
      unitChange
    };
  });
});

const opsTrendMax = computed(() => {
  const rows = opsTrendRows.value;
  const moneyRaw = Math.max(
    1,
    ...rows.map(item =>
      Math.max(Number(item.sales_usd) || 0, Number(item.profit_cny) || 0)
    )
  );
  const unitsRaw = Math.max(1, ...rows.map(item => Number(item.units) || 0));
  return {
    money: niceAxisMax(moneyRaw),
    units: niceAxisMax(unitsRaw)
  };
});

const opsMoneyAxisTicks = computed(() => {
  const max = opsTrendMax.value.money;
  const tickCount = 6;
  return Array.from({ length: tickCount + 1 }, (_, index) =>
    Math.round(max - (max / tickCount) * index)
  );
});

const opsUnitsAxisTicks = computed(() => {
  const max = opsTrendMax.value.units;
  const tickCount = 5;
  return Array.from({ length: tickCount + 1 }, (_, index) =>
    Math.round(max - (max / tickCount) * index)
  );
});

const opsUnitPoints = computed(() => {
  const max = opsTrendMax.value.units;
  return opsTrendRows.value.map(item => {
    const ratio = Math.max(0, Math.min(1, (Number(item.units) || 0) / max));
    return {
      ...item,
      y: 220 - ratio * 220
    };
  });
});

const opsUnitPolyline = computed(() =>
  opsUnitPoints.value.map(point => `${point.x},${point.y}`).join(" ")
);

function opsBarHeight(value?: number) {
  const ratio = Math.max(
    0,
    Math.min(1, (Number(value) || 0) / opsTrendMax.value.money)
  );
  return `${Math.max(3, ratio * 100)}%`;
}

function compactUsd(value?: number | null) {
  if (value == null) return "暂不可用";
  const n = Number(value) || 0;
  if (Math.abs(n) >= 10000) return `$${(n / 10000).toFixed(2)}W`;
  return `$${Math.round(n).toLocaleString("en-US")}`;
}

function compactCny(value?: number | null) {
  if (value == null) return "暂不可用";
  const n = Number(value) || 0;
  if (Math.abs(n) >= 10000) return `￥${(n / 10000).toFixed(2)}W`;
  return `￥${Math.round(n).toLocaleString("en-US")}`;
}

function compactChartUsd(value?: number) {
  const n = Number(value) || 0;
  if (Math.abs(n) >= 10000) return `$${(n / 10000).toFixed(1)}W`;
  if (Math.abs(n) >= 1000) return `$${(n / 1000).toFixed(1)}K`;
  return `$${Math.round(n)}`;
}

function compactChartCny(value?: number) {
  const n = Number(value) || 0;
  if (Math.abs(n) >= 10000) return `￥${(n / 10000).toFixed(1)}W`;
  if (Math.abs(n) >= 1000) return `￥${(n / 1000).toFixed(1)}K`;
  return `￥${Math.round(n)}`;
}

function compactAxisMoney(value?: number) {
  const n = Number(value) || 0;
  if (Math.abs(n) >= 10000) return `${Math.round(n / 10000)}W`;
  if (Math.abs(n) >= 1000) return `${Math.round(n / 1000)}K`;
  return `${Math.round(n)}`;
}

function formatUnitChange(value: number | null) {
  if (value === null || !Number.isFinite(value)) return "";
  const sign = value > 0 ? "+" : "";
  return `${sign}${value.toFixed(1)}%`;
}

function formatSignedPercent(value?: number | string | null) {
  if (value == null) return "暂不可用";
  const n = Number(value) || 0;
  const sign = n > 0 ? "+" : "";
  return `${sign}${n.toFixed(1)}%`;
}

function formatSignedInt(value?: number) {
  const n = Number(value) || 0;
  return n > 0 ? `+${n}` : `${n}`;
}

// ========== 快捷卡片解析 ==========
interface ResolvedCard {
  key: string;
  type: LayoutItem["type"];
  id: number;
  /** 它在 homepage.shortcuts 原数组里的下标。解析不出来的项会被过滤掉,
   *  卡片位置与原数组会错位,删除/拖拽必须认这个下标而不是渲染下标。*/
  index: number;
  name: string;
  icon?: string;
  url?: string;
  route?: string;
}

const resolvedShortcuts = computed<ResolvedCard[]>(() => {
  return bundle.value.homepage.shortcuts
    .map((item, index) => {
      const card = resolveItem(item);
      return card ? { ...card, index } : null;
    })
    .filter(Boolean) as ResolvedCard[];
});

const visibleFrequentShortcuts = computed(() => {
  const pinned = new Set(
    bundle.value.homepage.shortcuts
      .filter(item => item.type === "tool")
      .map(item => `${item.type}-${item.id}`)
  );
  return frequentShortcuts.value
    .filter(item => !pinned.has(`${item.type}-${item.id}`))
    .slice(0, 5);
});

// 常用入口不单独转圈:数据到了才出现,chip 逐个进场(MotionList appear)
const showFrequentSection = computed(() => {
  return (
    bundle.value.homepage.show_frequent !== false &&
    (editing.value || visibleFrequentShortcuts.value.length > 0)
  );
});

// ========== 可添加的菜单页面(侧栏里的末级页面) ==========
interface MenuOption {
  path: string;
  title: string;
  icon?: string;
  /** 所属菜单组,列表里做副标题用 */
  parent?: string;
}

/** 菜单 icon 混着 `ep:key`(冒号)和 `ri/xxx`(斜杠)两种写法。冒号会被 useRenderIcon 当成
 *  在线图标,内网拉不到会直接空白,所以统一转斜杠交给 EntityIcon —— 没离线注册的回退首字母。*/
function normalizeMenuIcon(icon: unknown): string | undefined {
  return typeof icon === "string" ? icon.replace(":", "/") : undefined;
}

const menuOptions = computed<MenuOption[]>(() => {
  const res: MenuOption[] = [];
  const walk = (nodes: any[], parent?: string) => {
    nodes.forEach(node => {
      if (node?.meta?.showLink === false) return;
      const title = node?.meta?.title;
      const kids = (node?.children ?? []).filter(
        (c: any) => c?.meta?.showLink !== false
      );
      if (kids.length) {
        walk(kids, title || parent);
      } else if (node?.path && node.path !== "/welcome") {
        res.push({
          path: node.path,
          title: title || node.path,
          icon: normalizeMenuIcon(node?.meta?.icon),
          parent
        });
      }
    });
  };
  walk(usePermissionStoreHook().wholeMenus ?? []);
  return res;
});

function resolveItem(item: LayoutItem): Omit<ResolvedCard, "index"> | null {
  if (item.type === "tool") {
    const t = bundle.value.tools.find(x => x.id === item.id);
    if (!t) return null;
    return {
      key: `tool-${t.id}`,
      type: "tool",
      id: t.id,
      name: t.name,
      icon: t.icon,
      url: t.url,
      route: t.route
    };
  }
  if (item.type === "menu") {
    const m = menuOptions.value.find(x => x.path === item.path);
    if (!m) return null;
    return {
      key: `menu-${m.path}`,
      type: "menu",
      id: 0,
      name: m.title,
      icon: m.icon,
      route: m.path
    };
  }
  if (item.type === "user_link") {
    const l = bundle.value.links.find(x => x.id === item.id);
    if (!l) return null;
    return {
      key: `user_link-${l.id}`,
      type: "user_link",
      id: l.id,
      name: l.name,
      icon: l.icon,
      url: l.url
    };
  }
  return null;
}

function clickShortcut(card: ResolvedCard) {
  if (editing.value) return;
  if (card.type === "menu" && card.route) {
    router.push(card.route);
  } else if (card.type === "tool" && card.route) {
    router.push(card.route);
  } else if (card.url) {
    window.open(card.url, "_blank");
  }
}

function clickFrequent(item: FrequentShortcut) {
  if (editing.value) return;
  router.push(item.route);
}

function addFrequentToWorkbench(item: FrequentShortcut) {
  addShortcut(item.type, item.id);
}

// ========== 编辑态 ==========
function enterEdit() {
  editing.value = true;
  nextTick(enableSort);
}

function openBookmarkDrawer() {
  if (!editing.value) {
    enterEdit();
  }
  addDrawerVisible.value = true;
}

async function saveEdit() {
  try {
    await saveMyHomepage(bundle.value.homepage);
    ElMessage.success("已保存");
    editing.value = false;
    addDrawerVisible.value = false;
    destroySort();
  } catch (e) {
    ElMessage.error("保存失败");
  }
}

function cancelEdit() {
  editing.value = false;
  addDrawerVisible.value = false;
  destroySort();
  loadPortal();
}

function enableSort() {
  const grid = shortcutsList.value?.$el as HTMLElement | undefined;
  if (!grid) return;
  sortableInstance = Sortable.create(grid, {
    animation: 200,
    draggable: ".app-tile:not(.app-add):not(.sample-tile)", // 只拖真实快捷,不拖添加按钮 / 示例
    filter: ".app-add, .sample-tile, .app-remove", // 这些不参与拖拽,且点击不触发
    preventOnFilter: false, // 让 × 删除按钮的点击照常生效
    ghostClass: "sortable-ghost",
    chosenClass: "sortable-chosen",
    forceFallback: true,
    fallbackClass: "sortable-fallback",
    onEnd: evt => {
      if (evt.oldIndex == null || evt.newIndex == null) return;
      // Sortable 给的 index 是相对 container 中所有 children 的位置;
      // 我们的 shortcuts 数组只对应"真实卡",索引一致(因为 add-tile 永远在末尾,sample-tile 仅在为空时出现)
      if (evt.oldIndex === evt.newIndex) return;
      const cards = resolvedShortcuts.value;
      if (evt.oldIndex >= cards.length || evt.newIndex >= cards.length) return;
      const arr = [...bundle.value.homepage.shortcuts];
      const [moved] = arr.splice(cards[evt.oldIndex].index, 1);
      arr.splice(cards[evt.newIndex].index, 0, moved);
      bundle.value.homepage.shortcuts = arr;
    }
  });
}

function destroySort() {
  sortableInstance?.destroy();
  sortableInstance = null;
}

function removeShortcut(index: number) {
  bundle.value.homepage.shortcuts.splice(index, 1);
}

function addShortcut(type: LayoutItem["type"], id: number, path?: string) {
  const exists = itemAdded(type, id, path);
  if (exists) {
    ElMessage.info("已在工作台中");
    return;
  }
  // 不再弹「已加入」提示:面板那一行先显示「已添加」再离场,磁贴在工作台里进场,看得见
  bundle.value.homepage.shortcuts.push(
    path ? { type, id, path } : { type, id }
  );
}

// ========== 自定义链接创建 ==========
async function submitNewLink() {
  if (!newLinkForm.value.name || !newLinkForm.value.url) {
    ElMessage.warning("请填写名称和 URL");
    return;
  }
  try {
    const res: any = await createMyLink({ ...newLinkForm.value, sort: 0 });
    const link = res.data ?? res;
    bundle.value.links.push(link);
    newLinkForm.value = { name: "", url: "", icon: "" };
    ElMessage.success("已创建");
  } catch (e) {
    ElMessage.error("创建失败");
  }
}

async function removeLink(link: UserLink) {
  await ElMessageBox.confirm(`删除链接 "${link.name}"?`, "确认", {
    type: "warning"
  });
  try {
    await deleteMyLink(link.id);
    bundle.value.links = bundle.value.links.filter(l => l.id !== link.id);
    bundle.value.homepage.shortcuts = bundle.value.homepage.shortcuts.filter(
      s => !(s.type === "user_link" && s.id === link.id)
    );
    ElMessage.success("已删除");
  } catch (e) {
    ElMessage.error("删除失败");
  }
}

// ========== 可添加项 (抽屉过滤:排除已添加 + 搜索) ==========
function itemAdded(type: LayoutItem["type"], id: number, path?: string) {
  return bundle.value.homepage.shortcuts.some(
    s => s.type === type && (type === "menu" ? s.path === path : s.id === id)
  );
}

function hitAddSearch(...parts: Array<string | undefined | null>) {
  const q = addSearch.value.trim().toLowerCase();
  if (!q) return true;
  return parts.some(part => (part ?? "").toLowerCase().includes(q));
}

const availableTools = computed(() =>
  bundle.value.tools.filter(
    t =>
      !itemAdded("tool", t.id) &&
      hitAddSearch(t.name, t.description, t.url, t.route)
  )
);
const availableMenus = computed(() =>
  menuOptions.value.filter(
    m =>
      !itemAdded("menu", 0, m.path) && hitAddSearch(m.title, m.parent, m.path)
  )
);
const availableLinks = computed(() =>
  bundle.value.links.filter(
    l => !itemAdded("user_link", l.id) && hitAddSearch(l.name, l.url)
  )
);

const totalAvailableCount = computed(() => {
  return (
    bundle.value.tools.filter(t => !itemAdded("tool", t.id)).length +
    bundle.value.links.filter(l => !itemAdded("user_link", l.id)).length +
    menuOptions.value.filter(m => !itemAdded("menu", 0, m.path)).length
  );
});

const addTabOptions = computed(() => [
  {
    label: "公司工具",
    value: "tool" as const,
    count: availableTools.value.length
  },
  {
    label: "菜单页面",
    value: "menu" as const,
    count: availableMenus.value.length
  },
  {
    label: "我的链接",
    value: "user_link" as const,
    count: availableLinks.value.length
  }
]);

/** 添加面板里的一行:三类入口字段不一样,统一成一种形状再交给 ListRow */
interface PanelItem {
  key: string;
  type: LayoutItem["type"];
  id: number;
  path?: string;
  name: string;
  icon?: string;
  desc: string;
  link?: UserLink;
}

const panelItems = computed<PanelItem[]>(() => {
  if (addTab.value === "tool") {
    return availableTools.value.map(t => ({
      key: `tool-${t.id}`,
      type: "tool",
      id: t.id,
      name: t.name,
      icon: t.icon,
      desc: t.description || t.route || t.url || "公司工具"
    }));
  }
  if (addTab.value === "menu") {
    return availableMenus.value.map(m => ({
      key: `menu-${m.path}`,
      type: "menu",
      id: 0,
      path: m.path,
      name: m.title,
      icon: m.icon,
      desc: m.parent ? `${m.parent} · ${m.path}` : m.path
    }));
  }
  return availableLinks.value.map(l => ({
    key: `user_link-${l.id}`,
    type: "user_link",
    id: l.id,
    name: l.name,
    icon: l.icon,
    desc: l.url,
    link: l
  }));
});

const panelEmpty = computed(() => {
  const searching = !!addSearch.value.trim();
  if (addTab.value === "tool") {
    return searching
      ? { title: "没有匹配的工具", description: "换个关键词试试。" }
      : {
          title: "工具都已添加",
          description: "可见公司工具已经全部在工作台里。"
        };
  }
  if (addTab.value === "menu") {
    return searching
      ? { title: "没有匹配的菜单", description: "换个关键词试试。" }
      : {
          title: "菜单都已添加",
          description: "有权限的菜单页面已经全部在工作台里。"
        };
  }
  if (searching) {
    return { title: "没有匹配的链接", description: "换个关键词试试。" };
  }
  return bundle.value.links.length === 0
    ? { title: "尚未创建自定义链接", description: "先在上方创建一个常用链接。" }
    : {
        title: "链接都已添加",
        description: "可见个人链接已经全部在工作台里。"
      };
});

// 点「添加」:按钮先变「已添加」,片刻后真正加进工作台 —— 这一行随之离场,磁贴在工作台里进场
const justAdded = ref<string | null>(null);
function pickFromPanel(item: PanelItem) {
  if (justAdded.value) return;
  justAdded.value = item.key;
  setTimeout(() => {
    addShortcut(item.type, item.id, item.path);
    justAdded.value = null;
  }, 420);
}

function iconText(name?: string) {
  return (name ?? "").charAt(0).toUpperCase();
}

// 扩展入口卡用到的简单统计
const stats = computed(() => ({
  tools: bundle.value.tools.length,
  links: bundle.value.links.length
}));

// ========== 全球办公时钟 ==========
interface CityClock {
  code: string;
  label: string;
  tz: string;
}
const CITIES: CityClock[] = [
  { code: "BJS", label: "北京", tz: "Asia/Shanghai" },
  { code: "LON", label: "伦敦", tz: "Europe/London" },
  { code: "PAR", label: "巴黎", tz: "Europe/Paris" },
  { code: "BER", label: "柏林", tz: "Europe/Berlin" },
  { code: "NYC", label: "美东", tz: "America/New_York" },
  { code: "LAX", label: "太平洋时间", tz: "America/Los_Angeles" },
  { code: "SYD", label: "悉尼", tz: "Australia/Sydney" }
];

const tick = ref(Date.now());
let _clockTimer: any = null;

function formatTime(tz: string): {
  hm: string;
  hour: number;
  offset: string;
  date: string;
} {
  const d = new Date(tick.value);
  const fmt = new Intl.DateTimeFormat("en-GB", {
    timeZone: tz,
    hour: "2-digit",
    minute: "2-digit",
    hour12: false
  });
  const parts = fmt.formatToParts(d);
  const hh = parts.find(p => p.type === "hour")?.value ?? "--";
  const mm = parts.find(p => p.type === "minute")?.value ?? "--";

  // 算 UTC 偏移
  const tzNameFmt = new Intl.DateTimeFormat("en-US", {
    timeZone: tz,
    timeZoneName: "shortOffset"
  });
  const offsetPart =
    tzNameFmt.formatToParts(d).find(p => p.type === "timeZoneName")?.value ??
    "";
  const offset = offsetPart.replace("GMT", "UTC");

  const dateFmt = new Intl.DateTimeFormat("zh-CN", {
    timeZone: tz,
    month: "2-digit",
    day: "2-digit",
    weekday: "short"
  });
  const dateParts = dateFmt.formatToParts(d);
  const month = dateParts.find(p => p.type === "month")?.value ?? "--";
  const day = dateParts.find(p => p.type === "day")?.value ?? "--";
  const weekday = dateParts.find(p => p.type === "weekday")?.value ?? "--";

  return {
    hm: `${hh}:${mm}`,
    hour: parseInt(hh, 10),
    offset,
    date: `${month} 月 ${day} 日 · ${weekday}`
  };
}

const cityClocks = computed(() =>
  CITIES.map(city => ({
    ...city,
    ...formatTime(city.tz)
  }))
);

function isWorkHour(hour: number) {
  return hour >= 9 && hour < 18;
}

// ========== 今日 / 周几(月历表头用) ==========
const todayMD = computed(() => {
  const d = new Date();
  return `${d.getMonth() + 1}月${d.getDate()}日`;
});
const todayWeek = computed(() => {
  const d = new Date();
  return ["周日", "周一", "周二", "周三", "周四", "周五", "周六"][d.getDay()];
});

// ========== 紧凑月历 ==========
function dKey(y: number, m1: number, d: number) {
  // m1 = 1-12,与 dateKeyOf() 输出的补零格式对齐,否则 todo 圆点对不上格子
  return `${y}-${String(m1).padStart(2, "0")}-${String(d).padStart(2, "0")}`;
}

const calendarToday = computed(() => dateKeyOf(new Date(tick.value)));
const homeCalendarRange = computed(() => {
  const today = new Date(`${calendarToday.value}T00:00:00`);
  const cells = buildMonthCells(
    today.getFullYear(),
    today.getMonth(),
    new Map()
  );
  return { start: cells[0].dateKey, end: cells[cells.length - 1].dateKey };
});
const {
  overrides: calOverrides,
  loading: calendarLoading,
  loadError: calendarLoadError,
  reload: reloadCalendar
} = useCalendarDays(homeCalendarRange);

const cal = computed(() => {
  const today = new Date(`${calendarToday.value}T00:00:00`);
  const year = today.getFullYear();
  const month = today.getMonth();
  return {
    monthName: `${year} 年 ${month + 1} 月`,
    cells: buildMonthCells(year, month, calOverrides.value, today),
    todayKey: dateKeyOf(today)
  };
});
const {
  events: homeEvents,
  countries: homeEventCountries,
  loading: homeEventsLoading,
  error: homeEventsError,
  reload: reloadHomeEvents
} = useCalendarEvents(homeCalendarRange, "mine");
function homeEventTitle(day: string) {
  return calendarEventsOn(homeEvents.value, day)
    .map(event => `${EVENT_COUNTRIES[event.country]} · ${event.title}`)
    .join("\n");
}
/**
 * 首页月历图例 —— **只列当月真正出现过的类型**,人事没录过的月份完全不渲染,
 * 首页零额外高度。刻意不照搬工具页那条四项固定图例:首页格子只有 46px,
 * 常年挂一条四项图例纯属占地方,而且"工作日"这一项本来就不需要解释。
 *
 * 只认 fromOverride 的格子:默认规则算出来的周末不进图例(否则每个月都有一条
 * "休息日",等于没说)。
 */
const calLegend = computed(() => {
  const seen = new Map<DayType, number>();
  for (const c of cal.value.cells) {
    if (!c.inCurrentMonth || !c.fromOverride) continue;
    seen.set(c.dayType, (seen.get(c.dayType) ?? 0) + 1);
  }
  // 🔴 只列 holiday / makeup 这两种 —— 图例存在的唯一理由是解释格子上那两块颜色。
  //    另外两种在格子上**没有独特外观**:rest 跟默认周末长得一模一样,workday 压根
  //    没底色,给它们配色块等于凭空造出一个格子上不存在的东西。
  //    (顺带:这也保证"当月只录了一天休息日"时不会冒出一条孤零零的图例。)
  const order: DayType[] = ["holiday", "makeup"];
  return order
    .filter(t => seen.has(t))
    .map(t => ({
      type: t,
      label: DAY_TYPE_LABEL[t],
      days: seen.get(t) as number
    }));
});

const weekHeader = ["日", "一", "二", "三", "四", "五", "六"];

function openCalendar(dateKey?: string) {
  router.push({
    path: "/company-calendar/index",
    query: {
      ...(dateKey ? { date: dateKey } : {}),
      ...(homeEventCountries.value.length
        ? { countries: homeEventCountries.value.join(",") }
        : {})
    }
  });
}

// ========== Todo 标记(从 /api/todos 拉,按 due_at 聚合) ==========
interface MarkerEntry {
  total: number;
  pending: number;
  overdue: number;
}
const todoByDate = ref<Map<string, MarkerEntry>>(new Map());
const todos = ref<Todo[]>([]);
// 待办卡先出占位(动效件 ⑥),数据到了再换成真内容
const todosLoading = ref(true);

async function loadTodoMarkers() {
  try {
    const res: any = await listTodos();
    const list = (res.data ?? res) as Todo[];
    todos.value = list;
    const now = new Date();
    const map = new Map<string, MarkerEntry>();
    for (const t of list) {
      if (!t.due_at) continue;
      const d = new Date(t.due_at);
      const key = dKey(d.getFullYear(), d.getMonth() + 1, d.getDate());
      const e = map.get(key) || { total: 0, pending: 0, overdue: 0 };
      e.total++;
      if (t.status === "pending") {
        e.pending++;
        if (d < now) e.overdue++;
      }
      map.set(key, e);
    }
    todoByDate.value = map;
  } catch {
    /* 静默,首页不被打扰 */
  } finally {
    todosLoading.value = false;
  }
}
onMounted(loadTodoMarkers);

function markerClass(dateKey: string): string {
  const e = todoByDate.value.get(dateKey);
  if (!e) return "";
  if (e.overdue > 0) return "cal-marker cal-marker-overdue";
  if (e.pending > 0) return "cal-marker cal-marker-pending";
  return "cal-marker cal-marker-done";
}

const todayMarker = computed(() => todoByDate.value.get(cal.value.todayKey));
const todayPendingCount = computed(() => todayMarker.value?.pending ?? 0);
const todayOverdueCount = computed(() => todayMarker.value?.overdue ?? 0);

const pendingTodos = computed(() =>
  todos.value.filter(t => t.status === "pending")
);
const todoSummary = computed(() => {
  const now = new Date(tick.value);
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  const tomorrow = new Date(today.getTime() + 24 * 3600 * 1000);
  let overdue = 0;
  let todayCount = 0;
  let noDue = 0;
  for (const todo of pendingTodos.value) {
    if (!todo.due_at) {
      noDue++;
      continue;
    }
    const due = new Date(todo.due_at);
    if (due < now) overdue++;
    else if (due >= today && due < tomorrow) todayCount++;
  }
  return {
    pending: pendingTodos.value.length,
    overdue,
    today: todayCount,
    noDue
  };
});

const todoPreview = computed(() => {
  const now = new Date(tick.value);
  return [...pendingTodos.value]
    .sort((a, b) => {
      const aDue = a.due_at
        ? new Date(a.due_at).getTime()
        : Number.MAX_SAFE_INTEGER;
      const bDue = b.due_at
        ? new Date(b.due_at).getTime()
        : Number.MAX_SAFE_INTEGER;
      const aOver = aDue < now.getTime() ? 0 : 1;
      const bOver = bDue < now.getTime() ? 0 : 1;
      if (aOver !== bOver) return aOver - bOver;
      return aDue - bDue;
    })
    .slice(0, 5);
});

function todoTone(todo: Todo) {
  if (!todo.due_at) return "muted";
  const now = new Date(tick.value);
  const due = new Date(todo.due_at);
  if (due < now) return "danger";
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  const tomorrow = new Date(today.getTime() + 24 * 3600 * 1000);
  if (due >= today && due < tomorrow) return "brand";
  return "ink";
}

/** 行首圆点:沿用 todoTone 的四档 —— 逾期红 / 今天蓝 / 以后绿 / 未设截止空心 */
const TODO_ROW_TONE = {
  danger: "danger",
  brand: "brand",
  ink: "success",
  muted: "muted"
} as const;

/** 截止日相对今天:今天 / 昨天 / 明天,再远写「月/日」 */
function dueDayLabel(due: Date, now: Date) {
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  const dueDay = new Date(due.getFullYear(), due.getMonth(), due.getDate());
  const days = Math.round(
    (dueDay.getTime() - today.getTime()) / (24 * 3600 * 1000)
  );
  if (days === 0) return "今天";
  if (days === -1) return "昨天";
  if (days === 1) return "明天";
  return `${due.getMonth() + 1}/${due.getDate()}`;
}

function formatTodoDue(todo: Todo) {
  if (!todo.due_at) return "未设截止";
  const due = new Date(todo.due_at);
  const now = new Date(tick.value);
  const hm = `${String(due.getHours()).padStart(2, "0")}:${String(due.getMinutes()).padStart(2, "0")}`;
  // 逾期也写明是哪天:只写「逾期 · 18:00」分不清是今天还是上周
  if (due < now) return `逾期 · ${dueDayLabel(due, now)} ${hm}`;
  return `${dueDayLabel(due, now)} · ${hm}`;
}

// ========== 工作台空状态示例 ==========
const EMPTY_SAMPLES = [
  { label: "ERP 系统" },
  { label: "广告平台" },
  { label: "飞书" },
  { label: "Notion" },
  { label: "仓库 BI" },
  { label: "+ 自定义" }
];

onMounted(() => {
  _clockTimer = setInterval(() => (tick.value = Date.now()), 1000);
});
onUnmounted(() => {
  if (_clockTimer) clearInterval(_clockTimer);
});
</script>

<template>
  <div class="portal-home">
    <!-- ========= 全球办公时钟 ========= -->
    <div class="world-clocks">
      <template v-for="(clock, i) in cityClocks" :key="clock.code">
        <div class="clock" :class="{ working: isWorkHour(clock.hour) }">
          <div class="clock-time num">{{ clock.hm }}</div>
          <div class="clock-meta">
            <span class="clock-label">{{ clock.label }}</span>
            <span class="clock-code mono">{{ clock.code }}</span>
          </div>
          <div class="clock-date">{{ clock.date }}</div>
          <div class="clock-offset mono">{{ clock.offset }}</div>
        </div>
        <div v-if="i < cityClocks.length - 1" class="clock-sep" />
      </template>
    </div>

    <!-- ========= 首屏主布局:日历 / 工作台 / Todo ========= -->
    <div class="home-main-row">
      <div class="daily-stack">
        <!-- 紧凑月历 -->
        <SectionCard class="mini-cal">
          <template #title>
            <span class="cal-date-heading">{{ todayMD }}</span>
            <span class="cal-week-heading">{{ todayWeek }}</span>
          </template>
          <template #extra>
            <button type="button" class="home-link" @click="openCalendar()">
              公司日历
              <IconifyIconOffline icon="ep/arrow-right" />
            </button>
          </template>
          <!-- 今日待办:日期下面一行状态字,不再用蓝底条 + 左竖条(STYLE.md §7) -->
          <p v-if="todayPendingCount > 0" class="cal-status">
            <i
              class="cal-status-dot"
              :class="{ overdue: todayOverdueCount > 0 }"
            />
            今日 {{ todayPendingCount }} 件待办
            <span v-if="todayOverdueCount > 0" class="cal-status-overdue">
              · {{ todayOverdueCount }} 件逾期
            </span>
          </p>
          <div class="cal-week">
            <span
              v-for="(w, wi) in weekHeader"
              :key="w"
              class="cal-week-cell"
              :data-wd="wi"
              >{{ w }}</span
            >
          </div>
          <div class="cal-grid">
            <button
              v-for="c in cal.cells"
              :key="c.dateKey"
              type="button"
              class="cal-cell"
              :data-wd="c.weekday"
              :data-type="c.dayType"
              :aria-current="c.isToday ? 'date' : undefined"
              :class="{
                'cal-cell-out': !c.inCurrentMonth,
                'cal-cell-today': c.isToday
              }"
              :title="
                [c.note, c.lunar?.label, homeEventTitle(c.dateKey)]
                  .filter(Boolean)
                  .join('\n') || undefined
              "
              :aria-label="
                [
                  c.dateKey,
                  c.lunar?.label,
                  DAY_TYPE_LABEL[c.dayType],
                  homeEventTitle(c.dateKey)
                ]
                  .filter(Boolean)
                  .join('，')
              "
              @click="openCalendar(c.dateKey)"
            >
              <span class="cal-solar">{{ c.day }}</span>
              <span v-if="c.lunar" class="cal-lunar">{{ c.lunar.label }}</span>
              <span
                v-if="homeEventTitle(c.dateKey)"
                class="cal-market-marker"
              />
              <span
                v-if="markerClass(c.dateKey)"
                :class="markerClass(c.dateKey)"
              />
            </button>
          </div>

          <p v-if="calendarLoadError" class="home-event-error" role="alert">
            公司作息暂时无法核实，放假与补班请以人事通知为准
            <el-button link :loading="calendarLoading" @click="reloadCalendar">
              重试
            </el-button>
          </p>
          <p v-else-if="calendarLoading" class="home-event-note" role="status">
            正在核对公司作息…
          </p>

          <!--
            自适应图例:染了色却没人看得懂等于没做。只列当月真正出现过的类型,
            平month(人事没录过例外)整条不渲染,不占首页高度。
          -->
          <div
            v-if="calLegend.length || homeEventCountries.length"
            class="cal-legend"
            aria-label="日历图例"
          >
            <span
              v-for="item in calLegend"
              :key="item.type"
              class="cal-lg"
              :title="`本月 ${item.days} 天`"
            >
              <i :data-type="item.type" />{{ item.label }}
            </span>
            <span v-if="homeEventCountries.length" class="cal-lg">
              <i class="cal-market-key" />运营节日
            </span>
          </div>
          <p v-if="homeEventsError" class="home-event-error" role="alert">
            {{ homeEventsError }}
            <el-button link @click="reloadHomeEvents">重试</el-button>
          </p>
          <p v-else-if="homeEventsLoading" class="home-event-note">
            正在读取运营节日…
          </p>
          <p
            v-else-if="homeEventCountries.length"
            class="home-event-note"
            aria-label="运营节日适用国家"
          >
            {{
              homeEventCountries.map(code => EVENT_COUNTRIES[code]).join(" · ")
            }}
          </p>
        </SectionCard>

        <!-- 我的待办:数字一排 + 细线行,卡里不再套卡 -->
        <SectionCard class="todo-widget" title="我的待办" flush>
          <template #extra>
            <button
              type="button"
              class="home-link"
              @click="router.push('/todo-inbox/index')"
            >
              查看全部
              <IconifyIconOffline icon="ep/arrow-right" />
            </button>
          </template>
          <div class="todo-figures">
            <MetricGrid v-if="!todosLoading" plain>
              <MetricCard label="待处理" :value="todoSummary.pending" animate />
              <MetricCard
                label="逾期"
                :value="todoSummary.overdue"
                :tone="todoSummary.overdue > 0 ? 'danger' : 'default'"
                animate
              />
              <MetricCard label="今日" :value="todoSummary.today" animate />
            </MetricGrid>
            <div v-else class="todo-figures-skeleton" aria-hidden="true">
              <span v-for="i in 3" :key="i" class="motion-skeleton" />
            </div>
          </div>
          <div v-if="todosLoading" class="todo-list" aria-busy="true">
            <div v-for="i in 3" :key="i" class="todo-skeleton-row">
              <span class="motion-skeleton todo-skeleton-dot" />
              <span class="todo-skeleton-lines">
                <span class="motion-skeleton" />
                <span class="motion-skeleton" />
              </span>
            </div>
          </div>
          <MotionList
            v-else-if="todoPreview.length > 0"
            class="todo-list"
            appear
          >
            <ListRow
              v-for="todo in todoPreview"
              :key="todo.id"
              as="button"
              :tone="TODO_ROW_TONE[todoTone(todo)]"
              :title="todo.title"
              :meta="formatTodoDue(todo)"
              :chevron="false"
              @click="
                router.push({
                  path: '/todo-inbox/index',
                  query: { task: todo.id }
                })
              "
            >
              <template v-if="todo.priority === 'high'" #trailing>
                <StatusBadge tone="danger" :dot="false">高</StatusBadge>
              </template>
            </ListRow>
          </MotionList>
          <EmptyState
            v-else
            size="compact"
            icon="ri/checkbox-circle-line"
            title="没有待处理的待办"
            description="新建待办后，最近 5 条会显示在这里。"
          />
        </SectionCard>
      </div>

      <!-- ========= 工作台(主承载面) ========= -->
      <SectionCard class="workbench" variant="strong">
        <template #title>
          工作台
          <el-tooltip
            content="这里可以按你的需求放置公司工具、菜单页面和自定义网址。"
            placement="bottom-start"
            popper-class="workbench-help-tip"
            :trigger="['hover', 'focus']"
            :teleported="true"
          >
            <span
              class="workbench-help"
              aria-label="这里可以按你的需求放置公司工具、菜单页面和自定义网址。"
              tabindex="0"
            >
              ?
            </span>
          </el-tooltip>
        </template>
        <template #extra>
          <Transition name="motion-swap" mode="out-in">
            <el-button
              v-if="!editing"
              key="view"
              class="studio-ghost"
              size="small"
              @click="enterEdit"
            >
              <IconifyIconOffline
                icon="ph/pencil-simple"
                class="workbench-btn-icon"
              />
              编辑
            </el-button>
            <div v-else key="edit" class="workbench-edit-actions">
              <el-switch
                v-model="bundle.homepage.show_frequent"
                class="frequent-switch"
                :active-text="frequentSwitchLabel"
              />
              <el-button class="studio-ghost" size="small" @click="cancelEdit">
                取消
              </el-button>
              <el-button class="studio-primary" size="small" @click="saveEdit">
                保存
              </el-button>
            </div>
          </Transition>
        </template>

        <DailyTasks @visibility="dailyTasksVisible = $event" />
        <h4 v-if="dailyTasksVisible" class="workbench-shortcut-heading">
          快捷入口
        </h4>

        <Transition name="motion-swap">
          <p v-if="editing" class="workbench-hint">
            拖动图标调整顺序 · 点 × 移除 · 保存后生效
          </p>
        </Transition>

        <!-- 加载占位(动效件 ⑥):数据到了用 MotionList 逐个进场 -->
        <div v-if="loading" class="app-grid" aria-busy="true">
          <div v-for="i in 8" :key="i" class="app-skeleton">
            <span class="motion-skeleton app-skeleton-icon" />
            <span class="motion-skeleton app-skeleton-name" />
          </div>
        </div>
        <MotionList
          v-else
          ref="shortcutsList"
          appear
          :class="['app-grid', { 'is-editing': editing }]"
        >
          <div
            v-for="card in resolvedShortcuts"
            :key="card.key"
            class="app-tile"
            :class="{ editing }"
            role="button"
            :tabindex="editing ? -1 : 0"
            :aria-label="card.name"
            @click="clickShortcut(card)"
            @keydown.enter.prevent="clickShortcut(card)"
            @keydown.space.prevent="clickShortcut(card)"
          >
            <div
              class="app-icon"
              :class="{ 'has-img': isImageIcon(card.icon) }"
              :data-type="card.type"
            >
              <EntityIcon
                :icon="card.icon"
                :alt="card.name"
                img-class="app-icon-img"
                icon-class="app-icon-glyph"
              >
                <span class="app-icon-letter">{{ iconText(card.name) }}</span>
              </EntityIcon>
            </div>
            <div class="app-name">{{ card.name }}</div>

            <button
              v-if="editing"
              class="app-remove"
              type="button"
              title="移除"
              :aria-label="`移除 ${card.name}`"
              @click.stop="removeShortcut(card.index)"
            >
              ×
            </button>
          </div>

          <div
            v-if="editing || resolvedShortcuts.length"
            key="__add"
            class="app-tile app-add"
            role="button"
            tabindex="0"
            @click="openBookmarkDrawer"
            @keydown.enter.prevent="openBookmarkDrawer"
            @keydown.space.prevent="openBookmarkDrawer"
          >
            <div class="app-icon app-add-icon">
              <span class="plus">+</span>
            </div>
            <div class="app-name">添加</div>
          </div>

          <!-- 空状态:虚线占位 tiles,点击进入编辑态 -->
          <template v-if="!editing && resolvedShortcuts.length === 0">
            <div
              v-for="s in EMPTY_SAMPLES"
              :key="s.label"
              class="app-tile sample-tile"
              :title="`点击进入编辑态,添加「${s.label}」`"
              @click="enterEdit"
            >
              <div class="app-icon sample-icon">
                <span class="app-icon-letter">{{ s.label.charAt(0) }}</span>
              </div>
              <div class="app-name">{{ s.label }}</div>
            </div>
          </template>
        </MotionList>

        <div v-if="showFrequentSection" class="frequent-strip">
          <div class="frequent-strip-head">
            <span>{{ frequentSectionLabel }}</span>
            <em class="mono">{{ frequentWindowLabel }}</em>
          </div>
          <MotionList
            v-if="visibleFrequentShortcuts.length"
            class="frequent-list"
            appear
          >
            <button
              v-for="item in visibleFrequentShortcuts"
              :key="`${item.type}-${item.id}`"
              class="frequent-item"
              :class="{ editing }"
              @click="clickFrequent(item)"
            >
              <span class="frequent-icon" :data-type="item.type">
                <EntityIcon
                  :icon="item.icon"
                  :alt="item.name"
                  img-class="frequent-icon-img"
                  icon-class="frequent-icon-glyph"
                >
                  <span>{{ iconText(item.name) }}</span>
                </EntityIcon>
              </span>
              <span class="frequent-main">
                <strong>{{ item.name }}</strong>
              </span>
              <span class="frequent-views mono">{{ item.views }} 次</span>
              <span v-if="editing" class="frequent-action">
                <span @click.stop="addFrequentToWorkbench(item)">
                  {{ frequentAddLabel }}
                </span>
              </span>
            </button>
          </MotionList>
          <div v-else-if="editing" class="frequent-empty">
            {{ frequentEmptyLabel }}
          </div>
        </div>

        <template #footer>
          <div class="workbench-foot">
            <button
              type="button"
              class="home-link"
              @click="router.push('/portal/tools')"
            >
              全部工具
              <b class="home-link-count">{{ stats.tools }}</b>
              <IconifyIconOffline icon="ep/arrow-right" />
            </button>
          </div>
        </template>
      </SectionCard>
    </div>

    <SectionCard
      v-if="(opsSummaryLoading || opsSummaryError) && !opsSummary?.enabled"
    >
      <p v-if="opsSummaryLoading">正在加载运营摘要…</p>
      <template v-else>
        <p>运营摘要暂不可用，其他首页功能可正常使用。</p>
        <el-button @click="loadOpsSummary">重试</el-button>
      </template>
    </SectionCard>

    <section
      v-if="opsSummary?.enabled"
      v-loading="opsSummaryLoading"
      class="ops-home-summary"
    >
      <p v-if="opsSummaryError" role="status">
        刷新失败，当前保留上次加载的数据，请稍后重试。
      </p>
      <div class="ops-summary-head">
        <div>
          <h2>首页运营摘要</h2>
          <p>把运营看板里的关键数据收进首页，按当前账号权限展示。</p>
        </div>
        <div class="ops-summary-actions">
          <span v-if="opsSummary.updated_at" class="ops-updated mono">
            更新 {{ opsSummary.updated_at.slice(11, 16) }}
          </span>
          <button class="ops-refresh-btn" type="button" @click="loadOpsSummary">
            刷新数据
          </button>
        </div>
      </div>

      <div class="ops-summary-panel">
        <div class="ops-summary-title-row">
          <div>
            <h3>{{ opsSummary.scope?.name }} · {{ opsScopeLabel }}</h3>
            <p>
              {{
                opsSummary.scope?.role === "leader"
                  ? `覆盖 ${opsSummary.scope?.members?.length || 0} 名组员`
                  : opsSummary.scope?.role === "admin"
                    ? "管理员可见范围"
                    : "只展示本人店铺、广告、备货与额度"
              }}
            </p>
          </div>
          <span class="ops-date-pill"
            >销售截至 {{ opsSummary.range?.yesterday || "待核实" }}</span
          >
        </div>

        <div class="ops-kpi-grid">
          <div class="ops-kpi-card" data-tone="blue">
            <span class="ops-kpi-icon">销</span>
            <div>
              <span class="ops-kpi-label">昨日销售额</span>
              <strong>{{
                compactUsd(opsSummary.kpis?.yesterday_sales_usd)
              }}</strong>
              <em
                :class="{
                  down: Number(opsSummary.kpis?.yesterday_sales_growth) < 0
                }"
              >
                较前日
                {{
                  formatSignedPercent(opsSummary.kpis?.yesterday_sales_growth)
                }}
              </em>
            </div>
          </div>
          <div class="ops-kpi-card" data-tone="green">
            <span class="ops-kpi-icon">量</span>
            <div>
              <span class="ops-kpi-label">昨日销量</span>
              <strong>{{
                (opsSummary.kpis?.yesterday_units || 0).toLocaleString()
              }}</strong>
              <em
                :class="{
                  down: Number(opsSummary.kpis?.yesterday_units_delta) < 0
                }"
              >
                较前日
                {{ formatSignedInt(opsSummary.kpis?.yesterday_units_delta) }}
              </em>
            </div>
          </div>
          <div class="ops-kpi-card" data-tone="amber">
            <span class="ops-kpi-icon">利</span>
            <div>
              <span class="ops-kpi-label">本月利润</span>
              <strong>{{
                compactCny(opsSummary.kpis?.month_profit_cny)
              }}</strong>
              <em
                :class="{
                  down: Number(opsSummary.kpis?.month_profit_growth) < 0
                }"
              >
                较上月
                {{ formatSignedPercent(opsSummary.kpis?.month_profit_growth) }}
              </em>
            </div>
          </div>
          <div class="ops-kpi-card" data-tone="purple">
            <span class="ops-kpi-icon">销</span>
            <div>
              <span class="ops-kpi-label">全年累计销售额</span>
              <strong>{{ compactUsd(opsSummary.kpis?.year_sales_usd) }}</strong>
              <em
                :class="{ down: Number(opsSummary.kpis?.year_sales_yoy) < 0 }"
              >
                同比去年
                {{ formatSignedPercent(opsSummary.kpis?.year_sales_yoy) }}
              </em>
            </div>
          </div>
          <div class="ops-kpi-card" data-tone="red">
            <span class="ops-kpi-icon">利</span>
            <div>
              <span class="ops-kpi-label">全年累计利润</span>
              <strong>{{
                compactCny(opsSummary.kpis?.year_profit_cny)
              }}</strong>
              <em
                :class="{ down: Number(opsSummary.kpis?.year_profit_yoy) < 0 }"
              >
                同比去年
                {{ formatSignedPercent(opsSummary.kpis?.year_profit_yoy) }}
              </em>
            </div>
          </div>
        </div>

        <div class="ops-summary-body">
          <div class="ops-trend-card">
            <div class="ops-card-head">
              <div>
                <h3>近7天销售额、利润与单量趋势</h3>
                <p>
                  {{ opsSummary.range?.trend_start }} ~
                  {{ opsSummary.range?.trend_end }}
                </p>
              </div>
              <span>按 BI 口径</span>
            </div>
            <div class="ops-legend">
              <span data-type="sales">销售额(USD)</span>
              <span data-type="profit">利润(CNY)</span>
              <span data-type="units">单量</span>
            </div>
            <div class="ops-chart-scroll">
              <div class="ops-chart">
                <h4 class="ops-chart-title">近7天销售趋势(本月)</h4>
                <span class="ops-axis-title left">金额</span>
                <span class="ops-axis-title right">销量</span>
                <div class="ops-axis-scale left">
                  <span
                    v-for="tick in opsMoneyAxisTicks"
                    :key="`money-${tick}`"
                  >
                    {{ compactAxisMoney(tick) }}
                  </span>
                </div>
                <div class="ops-axis-scale right">
                  <span
                    v-for="tick in opsUnitsAxisTicks"
                    :key="`units-${tick}`"
                  >
                    {{ tick.toLocaleString("en-US") }}
                  </span>
                </div>
                <div class="ops-plot-grid" />
                <svg
                  class="ops-unit-line"
                  viewBox="0 0 700 220"
                  preserveAspectRatio="none"
                  aria-hidden="true"
                >
                  <polyline :points="opsUnitPolyline" />
                  <g
                    v-for="(point, index) in opsUnitPoints"
                    :key="`unit-${index}`"
                  >
                    <circle :cx="point.x" :cy="point.y" r="4" />
                    <text
                      :x="point.labelX"
                      :y="Math.max(18, point.y - 22)"
                      :text-anchor="point.labelAnchor"
                      class="ops-unit-label"
                    >
                      <tspan>
                        {{ Number(point.units || 0).toLocaleString("en-US") }}
                      </tspan>
                      <tspan
                        v-if="formatUnitChange(point.unitChange)"
                        :x="point.labelX"
                        dy="14"
                        :class="{ down: Number(point.unitChange) < 0 }"
                      >
                        {{ formatUnitChange(point.unitChange) }}
                      </tspan>
                    </text>
                  </g>
                </svg>
                <div class="ops-axis-spacer" />
                <div
                  v-for="item in opsTrendRows"
                  :key="item.date"
                  class="ops-chart-day"
                >
                  <div class="ops-day-bars">
                    <span class="ops-bar-wrap">
                      <span class="ops-bar-label sales">
                        {{ compactChartUsd(item.sales_usd) }}
                      </span>
                      <span
                        class="ops-bar sales"
                        :style="{ height: opsBarHeight(item.sales_usd) }"
                        :title="`销售额 ${compactUsd(item.sales_usd)}`"
                      />
                    </span>
                    <span class="ops-bar-wrap">
                      <span class="ops-bar-label profit">
                        {{ compactChartCny(item.profit_cny) }}
                      </span>
                      <span
                        class="ops-bar profit"
                        :style="{ height: opsBarHeight(item.profit_cny) }"
                        :title="`利润 ${compactCny(item.profit_cny)}`"
                      />
                    </span>
                  </div>
                  <div class="ops-day-label">{{ item.label }}</div>
                </div>
                <div class="ops-axis-spacer" />
              </div>
            </div>
          </div>

          <div class="ops-action-card">
            <div class="ops-card-head">
              <div>
                <h3>当前待处理摘要</h3>
                <p>各模块按自身数据日期统计</p>
              </div>
              <span
                >{{ opsActionTotal.toLocaleString("zh-CN") }} 项{{
                  opsActionGroups.some(item => item.count == null)
                    ? "（部分数据暂不可用）"
                    : ""
                }}</span
              >
            </div>
            <div class="ops-action-list">
              <div
                v-for="item in opsActionGroups"
                :key="item.key"
                class="ops-action-group"
                :class="{ 'is-restock': item.key === 'restock' }"
              >
              <button
                class="ops-action-item"
                :data-tone="item.tone"
                type="button"
                :disabled="!item.route"
                @click="goOpsActionGroup(item)"
              >
                <span class="ops-action-badge">{{ item.tag.slice(0, 1) }}</span>
                <div class="ops-action-main">
                  <strong>
                    <span>{{ item.tag }}</span>
                    <em>
                      {{
                        item.count == null
                          ? "暂不可用"
                          : Number(item.count).toLocaleString("en-US")
                      }}
                    </em>
                  </strong>
                  <p>{{ item.subtitle }}</p>
                </div>
                <span class="ops-action-side">
                  <span class="ops-action-risk">
                    {{
                      item.count == null
                        ? "未知"
                        : opsActionToneLabel(item.tone)
                    }}
                  </span>
                  <span class="ops-action-go">{{ item.route ? (item.action || "进入") : "待核实" }}</span>
                </span>
              </button>
              <div v-if="item.key === 'restock' && opsSummary.restock?.reason !== 'permission_denied'" class="ops-restock-detail">
                <p>{{ snapshotGeneratedAt(opsSummary.restock) }}</p>
                <div class="ops-restock-filters">
                  <button
                    v-for="metric in opsRestockMetrics"
                    :key="metric.risk"
                    type="button"
                    :disabled="!metric.route"
                    @click="router.push(metric.route)"
                  >{{ metric.label }} {{ metric.count }} 行</button>
                  <button
                    v-if="opsRestockSnapshotRoute"
                    type="button"
                    @click="router.push(opsRestockSnapshotRoute)"
                  >查看快照明细</button>
                </div>
                <p>子项可能交叉，不可相加；天数为空或日均无效归待核，不据此推断断货。</p>
              </div>
              </div>
            </div>
          </div>
        </div>
      </div>
    </section>

    <!-- ========= 添加到工作台(浮动面板,STYLE.md §5.4) ========= -->
    <el-drawer
      v-model="addDrawerVisible"
      class="studio-drawer add-drawer"
      size="460px"
      append-to-body
      :z-index="3000"
    >
      <template #header>
        <div class="add-panel-head">
          <h2>添加到工作台</h2>
          <p>还有 {{ totalAvailableCount }} 个入口可添加</p>
        </div>
      </template>

      <div class="add-panel-tools">
        <el-input
          v-model="addSearch"
          class="add-panel-search"
          clearable
          placeholder="搜索工具、菜单或链接"
        >
          <template #prefix>
            <IconifyIconOffline icon="ri/search-line" />
          </template>
        </el-input>
        <SegmentedControl
          v-model="addTab"
          :options="addTabOptions"
          aria-label="入口类型"
        />
      </div>

      <div class="add-panel-body">
        <!-- 内容切换(动效件 ⑤):换分类时旧列表先走,新列表再来 -->
        <Transition name="motion-swap" mode="out-in">
          <div :key="addTab">
            <form
              v-if="addTab === 'user_link'"
              class="new-link-form"
              @submit.prevent="submitNewLink"
            >
              <span class="new-link-title">新建自定义链接</span>
              <div class="link-fields">
                <el-input v-model="newLinkForm.name" placeholder="名称" />
                <el-input v-model="newLinkForm.url" placeholder="URL" />
              </div>
              <div class="link-icon-row">
                <span class="link-icon-label">图标</span>
                <IconField v-model="newLinkForm.icon" />
              </div>
              <el-button class="studio-primary" native-type="submit">
                新建链接
              </el-button>
            </form>

            <MotionList v-if="panelItems.length">
              <ListRow
                v-for="item in panelItems"
                :key="item.key"
                :title="item.name"
                :meta="item.desc"
              >
                <template #leading>
                  <span class="add-item-icon">
                    <EntityIcon
                      :icon="item.icon"
                      :alt="item.name"
                      icon-class="add-item-glyph"
                    >
                      <span>{{ iconText(item.name) }}</span>
                    </EntityIcon>
                  </span>
                </template>
                <template #trailing>
                  <el-button
                    size="small"
                    :class="[
                      'studio-ghost',
                      { 'is-added': justAdded === item.key }
                    ]"
                    @click="pickFromPanel(item)"
                  >
                    <template v-if="justAdded === item.key">
                      <IconifyIconOffline
                        icon="ri/check-line"
                        class="add-item-check"
                      />
                      已添加
                    </template>
                    <template v-else>添加</template>
                  </el-button>
                  <el-button
                    v-if="item.link"
                    size="small"
                    class="studio-danger"
                    @click="removeLink(item.link)"
                  >
                    删除
                  </el-button>
                </template>
              </ListRow>
            </MotionList>
            <EmptyState
              v-else
              size="compact"
              icon="ri/checkbox-circle-line"
              :title="panelEmpty.title"
              :description="panelEmpty.description"
            />
          </div>
        </Transition>
      </div>

      <template #footer>
        <span class="add-panel-foot">添加后，点工作台的「保存」生效</span>
      </template>
    </el-drawer>
  </div>
</template>

<style scoped lang="scss">
@use "@/style/studio-mixins" as studio;

/* ============================================================
 * Modern rounded · Welcome
 * 全球时钟 + 日历 / 待办 + 工作台 + 添加目录
 * ============================================================ */
.portal-home {
  position: relative;
  width: 100%;
  min-width: 0;
  box-sizing: border-box;
  padding: 0 20px 56px;
  background: transparent;
  min-height: 100%;
  z-index: 1;
}

/* ---- 全球办公时钟 ---- */
/* ============================================================
 * Today Hero · 主角块(每页只有一个)
 * 左侧:大日期 + 月年 + 周几
 * 右侧:名言
 * ============================================================ */
.world-clocks {
  display: flex;
  align-items: stretch;
  width: 100%;
  min-width: 0;
  box-sizing: border-box;
  gap: 0;
  margin: 24px 0 0;
  padding: 16px 20px;
  background: linear-gradient(
    135deg,
    color-mix(in srgb, var(--surface-panel) 96%, var(--brand-50)),
    color-mix(in srgb, var(--surface-panel) 88%, var(--surface-base))
  );
  border: 1px solid color-mix(in srgb, var(--line) 86%, transparent);
  border-radius: var(--studio-radius);
  box-shadow:
    var(--shadow-1),
    inset 0 1px 0 var(--studio-topline);
  overflow-x: auto;
}
.clock {
  flex: 1;
  min-width: 92px;
  padding: 4px 14px;
  display: flex;
  flex-direction: column;
  gap: 4px;
  position: relative;

  /* 工作时间小绿点 */
  &::before {
    content: "";
    position: absolute;
    top: 8px;
    right: 12px;
    width: 6px;
    height: 6px;
    border-radius: 50%;
    background: var(--ink-300);
  }
  &.working::before {
    background: var(--success);
    box-shadow: 0 0 0 0 color-mix(in srgb, var(--success) 48%, transparent);
    animation: clock-live 2.4s ease-out infinite;
  }
}
@keyframes clock-live {
  0% {
    box-shadow: 0 0 0 0 color-mix(in srgb, var(--success) 48%, transparent);
  }
  70% {
    box-shadow: 0 0 0 6px color-mix(in srgb, var(--success) 0%, transparent);
  }
  100% {
    box-shadow: 0 0 0 0 color-mix(in srgb, var(--success) 0%, transparent);
  }
}

.clock-time {
  font-size: 28px;
  font-weight: 500;
  letter-spacing: -0.02em;
  color: var(--ink-strong);
  line-height: 1.1;
  font-feature-settings:
    "tnum" 1,
    "lnum" 1;
}
.clock-meta {
  display: flex;
  align-items: baseline;
  gap: 6px;
  margin-top: 4px;
}
.clock-label {
  font-size: 14px;
  font-weight: 500;
  color: var(--ink-body);
}
/* 城市代码 / 时区是 mono 机器角标,下限 11px;日期是要读的字,13.5px(STYLE.md §3.2) */
.clock-code {
  font-size: 11px;
  letter-spacing: 0.16em;
  color: var(--ink-faint);
}
.clock-date {
  color: var(--ink-muted);
  font-size: var(--text-reading);
  line-height: 1.35;
}
.clock-offset {
  font-size: 11px;
  letter-spacing: 0.1em;
  color: var(--ink-faint);
  margin-top: 2px;
}
/* 「当地工作时间」呼吸点:系统开了减少动态效果就停 */
@media (prefers-reduced-motion: reduce) {
  .clock.working::before {
    animation: none;
  }
}
.clock-sep {
  width: 1px;
  background: var(--line);
  margin: 4px 0;
  flex-shrink: 0;
}

/* ---- 首屏主布局:日历 / 工作台 / Todo ---- */
/* 三列最小宽度加起来(280 + 360 + 280 + 间距 32 = 952)不能超过 1280 屏的内容区(约 983px),
 * 否则三列比上下两块宽出一截、左右对不齐。断点是按窗口宽度算的,没算侧栏,所以这里留足余量。 */
.home-main-row {
  display: grid;
  grid-template-columns:
    minmax(280px, 340px)
    minmax(360px, 1fr)
    minmax(280px, 340px);
  gap: 16px;
  min-width: 0;
  align-items: stretch;
  justify-content: center;
  margin-top: 16px;
}
.daily-stack {
  display: contents;
}
.mini-cal {
  grid-column: 1;
  grid-row: 1;
}
.home-event-note,
.home-event-error {
  margin: 8px 0 0;
  font-size: var(--text-reading);
  line-height: 1.5;
  color: var(--ink-muted);
}
.home-event-error {
  color: var(--danger-ink);
}
.cal-market-marker {
  position: absolute;
  right: 6px;
  top: 6px;
  width: 5px;
  height: 5px;
  border-radius: var(--radius-pill);
  background: var(--ink-body);
}
.cal-market-key {
  flex: none;
  width: 5px;
  height: 5px;
  border-radius: var(--radius-pill);
  background: var(--ink-body);
}
.workbench {
  grid-column: 2;
  grid-row: 1;
  align-self: stretch;
}
.workbench-shortcut-heading {
  margin: 0 0 14px;
  font-size: var(--text-md);
  font-weight: 600;
  color: var(--ink-strong);
}
.todo-widget {
  grid-column: 3;
  grid-row: 1;
}
@media (max-width: 1280px) {
  .home-main-row {
    grid-template-columns: 1fr;
  }
  .daily-stack {
    min-width: 0;
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 16px;
    align-content: start;
  }
  .mini-cal,
  .todo-widget,
  .workbench {
    grid-column: auto;
    grid-row: auto;
  }
  .workbench {
    width: min(100%, 760px);
    justify-self: center;
  }
}
@media (max-width: 900px) {
  .daily-stack {
    grid-template-columns: 1fr;
  }
  .workbench {
    width: 100%;
  }
}

/* ---- 卡片角上的文字链接:「公司日历 ›」「查看全部 ›」「全部工具 8 ›」 ---- */
.home-link {
  display: inline-flex;
  gap: 2px;
  align-items: center;
  padding: 2px 0;
  font-family: inherit;
  font-size: var(--text-reading);
  font-weight: 500;
  color: var(--ink-muted);
  white-space: nowrap;
  cursor: pointer;
  background: none;
  border: 0;
  border-radius: var(--radius-md);
  transition: color var(--motion-fast) var(--ease-out);

  svg {
    transition: transform var(--motion-base) var(--ease-out);
  }

  &:hover {
    color: var(--ink-strong);

    svg {
      transform: translateX(2px);
    }
  }

  &:focus-visible {
    outline: 2px solid var(--brand-600);
    outline-offset: 2px;
  }
}
.home-link-count {
  margin-left: 4px;
  font-family: var(--font-mono);
  font-size: var(--text-sm);
  font-weight: 500;
  color: var(--ink-faint);
}

/* ---- 紧凑月历(外壳是 SectionCard) ---- */
.mini-cal {
  width: 100%;
  min-width: 0;
  font-family: var(--font-sans);
  container-type: inline-size;
}
.mini-cal :deep(.psc-head) {
  align-items: baseline;
}
.mini-cal :deep(.psc-title) {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 8px;
}
.cal-date-heading {
  font-size: var(--text-xl);
  font-weight: 650;
  letter-spacing: -0.03em;
}
.cal-week-heading {
  color: var(--ink-muted);
  font-size: var(--text-md);
  font-weight: 500;
}
.mini-cal .home-link {
  font-family: var(--font-sans);
  font-size: var(--text-base);
  border-radius: var(--radius-control);
}
.mini-cal .home-link:hover svg {
  transform: none;
}

/* 星期和日期共享七列与间距，窄栏也不靠缩小字号容纳内容。 */
.cal-week {
  display: grid;
  grid-template-columns: repeat(7, minmax(0, 1fr));
  gap: 4px;
  margin-bottom: 8px;
}
.cal-week-cell {
  text-align: center;
  font-family: var(--font-sans);
  font-size: var(--text-reading);
  font-weight: 500;
  color: var(--ink-muted);
  padding: 4px 0;
}
.cal-grid {
  display: grid;
  grid-template-columns: repeat(7, minmax(0, 1fr));
  gap: 4px;
}
.cal-cell {
  position: relative;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  min-width: 0;
  gap: 3px;
  padding: 6px 0 0;
  background: transparent;
  border: 0;
  border-radius: var(--radius-control);
  cursor: pointer;
  font-family: var(--font-sans);
  transition:
    background var(--motion-fast) var(--ease-out),
    outline-color var(--motion-fast) var(--ease-out);
}
.cal-cell:hover {
  outline: 1px solid var(--line-strong);
  outline-offset: -1px;
}
.cal-cell:focus-visible {
  outline: 2px solid var(--brand-600);
  outline-offset: 1px;
}

.daily-stack .cal-cell {
  min-height: 48px;
  aspect-ratio: auto;
}

.cal-solar {
  font-size: var(--text-md);
  font-weight: 500;
  line-height: 1.2;
  color: var(--ink-strong);
  font-feature-settings: "tnum" 1;
}

/* 农历是可阅读的信息，保留阅读字号，不用10px挤进半宽卡片。 */
.cal-lunar {
  font-size: var(--text-base);
  line-height: 1.2;
  color: var(--ink-muted);
  font-family: var(--font-sans);
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* Todo 事件标记圆点 */
.cal-marker {
  position: absolute;
  top: 6px;
  right: 6px;
  width: 4px;
  height: 4px;
  border-radius: var(--radius-pill);
}
.cal-market-marker + .cal-marker {
  right: 14px;
}
.cal-marker-overdue {
  background: var(--danger);
}
.cal-marker-pending {
  background: var(--ink-muted);
}
.cal-marker-done {
  background: var(--ink-300);
}

/* 今日待办:日期下面一行状态字(圆点 + 文字)。原来是蓝底条 + 左竖条,
 * 竖条只留给选中行(STYLE.md §7),而且深色下深蓝字压深底看不见 */
.cal-status {
  display: flex;
  flex-wrap: wrap;
  gap: 2px 8px;
  align-items: center;
  margin: 0 0 16px;
  font-size: var(--text-reading);
  color: var(--ink-body);
}
.cal-status-dot {
  flex: none;
  width: 6px;
  height: 6px;
  background: var(--ink-muted);
  border-radius: var(--radius-pill);

  &.overdue {
    background: var(--danger);
  }
}
.cal-status-overdue {
  color: var(--danger-ink);
}

/* 工作台空状态:虚线 sample tile(进场交给 MotionList) */
.sample-tile {
  cursor: pointer;
}
.sample-icon {
  background: transparent !important;
  border: 1.5px dashed var(--line-strong);
  box-shadow: none !important;

  .app-icon-letter {
    color: var(--ink-faint);
    font-weight: 500;
  }
}
.sample-tile:hover .sample-icon {
  border-color: var(--brand-600);

  .app-icon-letter {
    color: var(--brand-600);
  }
}
.sample-tile:hover .app-name {
  color: var(--brand-600);
}
.sample-tile .app-name {
  color: var(--ink-muted);
}
/* 周末:仅红字,不加底色(挂在 data-wd 上,而非 JS 算出的 class) */
.cal-cell[data-wd="0"] .cal-solar,
.cal-cell[data-wd="6"] .cal-solar {
  color: var(--danger-ink);
  font-weight: 500;
}

/*
 * 按公司作息类型染色 —— 必须放在上面 [data-wd] 规则之后:选择器特异性相同
 * (均为 .cal-cell + 一个属性/类选择器 + .cal-solar = 0,3,0),源码顺序在后的赢,
 * 这样调休补班的周六才能盖掉"周末=红"的默认规则,和 MonthGrid.vue 的染色对齐。
 */
.cal-cell[data-type="makeup"] .cal-solar,
.cal-cell[data-type="workday"] .cal-solar {
  color: var(--ink-strong);
  font-weight: 500;
}

.cal-cell[data-type="holiday"] .cal-solar {
  color: var(--danger-ink);
  font-weight: 500;
}

/* 公司作息染色(整格底色,与 todo 圆点并存) */
.cal-cell[data-type="holiday"] {
  background: color-mix(in srgb, var(--danger) 12%, transparent);
}
.cal-cell[data-type="holiday"] .cal-lunar {
  color: var(--danger-ink);
}

.cal-cell[data-type="rest"] {
  background: transparent;
}

.cal-cell[data-type="makeup"] {
  background: color-mix(in srgb, var(--warning) 14%, transparent);
}
/* 跨月降低层级但保留阅读对比，不再叠透明度把农历洗成白色。 */
.cal-cell.cal-cell-out .cal-solar,
.cal-cell.cal-cell-out .cal-lunar {
  color: var(--ink-muted);
  font-weight: 400;
}

/* ---- 月历图例 ----
   色块必须与上面 holiday / makeup 两条格子底色**逐字相同**,否则图例说的和格子显示的不是一回事。
   改格子底色时这里要一起改。 */
.cal-legend {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 14px;
  align-items: center;
  margin-top: 16px;
  padding-top: 12px;
  border-top: 1px solid var(--line);
}

.cal-lg {
  display: inline-flex;
  gap: 6px;
  align-items: center;
  font-family: var(--font-sans);
  /* 图例同样使用阅读字号，不能靠缩字压进一行。 */
  font-size: var(--text-reading);
  color: var(--ink-muted);
}

.cal-lg i {
  flex: none;
  width: 12px;
  height: 12px;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
}
.cal-lg .cal-market-key {
  width: 5px;
  height: 5px;
  border: 0;
  border-radius: var(--radius-pill);
}

.cal-lg i[data-type="holiday"] {
  background: color-mix(in srgb, var(--danger) 12%, transparent);
}

.cal-lg i[data-type="makeup"] {
  background: color-mix(in srgb, var(--warning) 14%, transparent);
}

/* 今天是唯一实心选中态，待办与运营圆点在右上角各占一位。 */
.cal-cell.cal-cell-today {
  background: var(--brand-600);
}

/*
 * 特异性提到 (0,3,0)(补 .cal-cell),且这段本就在源码最后 —— 与上面
 * 同为 0,3,0 的 [data-wd] / [data-type] 规则打平后按源码顺序赢,
 * 今天在周末也保持品牌蓝,不会被"周末=红"盖掉。
 */
.cal-cell.cal-cell-today .cal-solar {
  color: var(--ink-0);
  font-weight: 600;
}
.cal-cell.cal-cell-today .cal-lunar {
  color: var(--ink-0);
}
.cal-cell-today .cal-market-marker,
.cal-cell-today .cal-marker {
  background: var(--ink-0);
}
html.dark .mini-cal .cal-cell-today {
  background: var(--brand-700);
}

@container (max-width: 280px) {
  .cal-date-heading {
    font-size: var(--text-lg);
  }
  .cal-week-heading {
    font-size: var(--text-base);
  }
  .cal-grid,
  .cal-week {
    column-gap: 2px;
  }
}

/* ---- 我的待办(外壳是 SectionCard flush):数字一排 + 细线行,卡里不再套卡 ---- */
.todo-widget {
  min-width: 0;
}
.todo-figures {
  padding: 12px 0 14px;
}
.todo-figures-skeleton {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 16px;
  padding: 0 16px;

  .motion-skeleton {
    height: 46px;
  }
}
.todo-list {
  border-top: 1px solid color-mix(in srgb, var(--line) 80%, transparent);
}
.todo-skeleton-row {
  display: flex;
  gap: 12px;
  align-items: center;
  padding: 14px 16px;

  & + & {
    border-top: 1px solid color-mix(in srgb, var(--line) 72%, transparent);
  }
}
.todo-skeleton-dot {
  flex: none;
  width: 8px;
  height: 8px;
  border-radius: 50%;
}
.todo-skeleton-lines {
  display: grid;
  flex: 1;
  gap: 6px;

  .motion-skeleton:first-child {
    width: 70%;
    height: 13px;
  }

  .motion-skeleton:last-child {
    width: 40%;
    height: 11px;
  }
}

.workbench-help {
  width: 18px;
  height: 18px;
  margin-left: 6px;
  vertical-align: 2px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border: 1px solid color-mix(in srgb, var(--ink-400) 54%, transparent);
  border-radius: var(--radius-pill);
  color: var(--ink-faint);
  background: color-mix(in srgb, var(--surface-panel) 72%, transparent);
  font-size: var(--text-xs);
  font-weight: 650;
  line-height: 1;
  cursor: help;
  user-select: none;
  transition:
    color var(--motion-fast) var(--ease-out),
    border-color var(--motion-fast) var(--ease-out),
    background var(--motion-fast) var(--ease-out);

  &:hover,
  &:focus,
  &:focus-visible {
    color: var(--ink-muted);
    border-color: var(--ink-400);
    background: var(--surface-sunken);
    outline: none;
  }
}

:global(.el-popper.workbench-help-tip) {
  max-width: min(280px, calc(100vw - 32px));
  border-radius: var(--radius-card);
  box-shadow: var(--shadow-3);
  font-size: var(--text-reading);
  line-height: 1.45;
}

/* ---- 工作台(外壳是 SectionCard strong:一页最主要的那块) ---- */
.workbench {
  min-width: 0;
}
.workbench-btn-icon {
  margin-right: 4px;
}
.workbench-edit-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;

  .el-button + .el-button {
    margin-left: 0;
  }
}
.workbench-hint {
  margin: -4px 0 12px;
  font-size: var(--text-reading);
  color: var(--ink-muted);
}
.workbench-foot {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 22px;
}

.frequent-switch {
  margin-right: 8px;
}

.frequent-strip {
  margin-top: 14px;
  padding-top: 12px;
  border-top: 1px solid var(--line);
}

.frequent-strip-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 10px;

  span {
    color: var(--ink-strong);
    font-size: 13.5px;
    font-weight: 650;
  }

  em {
    color: var(--ink-muted);
    font-size: 11px;
    font-style: normal;
  }
}

.frequent-list {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.frequent-item {
  max-width: 100%;
  min-height: 38px;
  display: inline-grid;
  grid-template-columns: 26px max-content auto;
  align-items: center;
  gap: 8px;
  padding: 0 10px 0 6px;
  border: 1px solid color-mix(in srgb, var(--line) 80%, transparent);
  border-radius: 999px;
  background: color-mix(
    in srgb,
    var(--surface-panel) 76%,
    var(--surface-sunken)
  );
  color: var(--ink-body);
  cursor: pointer;
  text-align: left;
  white-space: nowrap;
  transition:
    border-color 0.15s,
    background 0.15s,
    color 0.15s;

  &:hover:not(.editing) {
    border-color: color-mix(in srgb, var(--brand-600) 28%, var(--line));
    background: color-mix(in srgb, var(--brand-600) 5%, var(--surface-panel));
    color: var(--brand-600);
  }
}

.frequent-icon {
  width: 26px;
  height: 26px;
  display: grid;
  place-items: center;
  overflow: hidden;
  border-radius: var(--radius-md);
  background: color-mix(in srgb, var(--brand-600) 10%, transparent);
  color: var(--brand-600);
  font-size: 13px;
  font-weight: 700;
}

.frequent-main {
  min-width: 0;

  strong {
    display: block;
    color: var(--ink-strong);
    font-size: 13px;
    font-weight: 650;
    line-height: 1.3;
    white-space: nowrap;
  }
}

.frequent-views {
  color: var(--ink-muted);
  font-size: 11.5px;
  white-space: nowrap;
}

.frequent-action {
  color: var(--brand-600);
  font-size: 12.5px;
  white-space: nowrap;

  span {
    cursor: pointer;
  }
}

.frequent-item.editing {
  grid-template-columns: 26px max-content auto auto;
}

.frequent-item.editing .frequent-action {
  color: var(--brand-600);
  font-size: 12.5px;
}

.frequent-empty {
  color: var(--ink-muted);
  font-size: 13.5px;
}

.app-grid {
  flex: 1;
  display: grid;
  grid-template-columns: repeat(auto-fill, 76px);
  grid-auto-rows: auto;
  width: 100%;
  min-width: 0;
  box-sizing: border-box;
  gap: 16px 12px;
  padding: 6px 0 2px;
  align-content: start;
  justify-content: start;
}

/* 加载占位:和磁贴同尺寸,数据到了磁贴逐个进场 */
.app-skeleton {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 10px;
  width: 76px;
  min-height: 99px;
}
.app-skeleton-icon {
  width: 56px;
  height: 56px;
  border-radius: var(--radius-card);
}
.app-skeleton-name {
  width: 48px;
  height: 12px;
  border-radius: 6px;
}

.app-tile {
  position: relative;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 8px;
  border-radius: var(--radius-card);
  cursor: pointer;
  user-select: none;
  -webkit-tap-highlight-color: transparent;

  &:hover .app-name {
    color: var(--ink-strong);
  }

  &:focus-visible {
    outline: 2px solid var(--brand-600);
    outline-offset: 2px;
  }

  &.editing {
    cursor: grab;
  }
  &.editing:active {
    cursor: grabbing;
  }
}

.workbench .app-tile {
  width: 76px;
  min-height: 99px;
  gap: 7px;
}

.workbench .app-icon {
  width: 56px;
  height: 56px;
  border-radius: var(--radius-card);
  font-size: 23px;
}

.workbench .app-name {
  width: 76px;
  max-width: 76px;
  height: calc(13.5px * 1.25 * 2);
  display: block;
  align-content: center;
  font-size: 13.5px;
  line-height: 1.25;
}

/* 拖拽中的视觉反馈 */
.sortable-ghost {
  opacity: 0.25;
  filter: grayscale(0.4);
  animation: none !important;
}
.sortable-chosen .app-icon {
  border-color: var(--brand-600) !important;
  box-shadow: 0 10px 26px color-mix(in srgb, var(--brand-600) 28%, transparent) !important;
}
.sortable-fallback {
  opacity: 0.95 !important;
  transform: rotate(-3deg) scale(1.05) !important;
  animation: none !important;
}

/* 图标面:质感光影的小号承载面 + 光影按压(动效件 ②:悬停抬起、按下下沉、松手回弹) */
.app-icon {
  position: relative;
  width: 56px;
  height: 56px;
  border-radius: var(--radius-card);
  display: flex;
  align-items: center;
  justify-content: center;
  overflow: hidden;
  color: var(--ink-strong);
  background: linear-gradient(
    145deg,
    color-mix(in srgb, var(--surface-panel) 96%, var(--brand-50)),
    color-mix(in srgb, var(--surface-panel) 86%, var(--surface-base))
  );
  background-color: var(--surface-panel);
  border: 1px solid color-mix(in srgb, var(--line) 82%, transparent);
  box-shadow:
    inset 0 1px 0 var(--studio-topline),
    0 1px 2px color-mix(in srgb, var(--ink-900) 5%, transparent),
    0 6px 14px color-mix(in srgb, var(--ink-900) 6%, transparent);

  @include studio.press-surface(".app-tile");
}

/* 编辑态:整体浮起(不再抖动)—— 意思是这些磁贴现在能拿起来拖 */
.app-grid.is-editing .app-tile:not(.app-add) .app-icon {
  @include studio.press-lifted;
}

/* 有图片图标时交给图片本身:不要底色、边框和静止投影 */
.app-icon.has-img {
  background: transparent;
  border-color: transparent;
  box-shadow: none;
}

.app-icon-img {
  width: 100%;
  height: 100%;
  object-fit: contain;
  display: block;
}

/* 图标库 token(line icon)— 居中、跟随 .app-icon 的 ink 色 */
.app-icon-glyph {
  font-size: 30px;
  line-height: 1;
}

.app-icon-letter {
  font-family: var(--font-sans);
  font-size: 24px;
  font-weight: 600;
  letter-spacing: -0.02em;
  line-height: 1;
  color: var(--ink-muted);
}

.app-name {
  font-family: var(--font-sans);
  font-size: 14px;
  font-weight: 500;
  color: var(--ink-strong);
  text-align: center;
  line-height: 1.3;
  letter-spacing: 0.01em;
  max-width: 92px;
  overflow: hidden;
  text-overflow: ellipsis;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  line-clamp: 2;
  -webkit-box-orient: vertical;
  transition: color var(--motion-fast) var(--ease-out);
}

/* 删除角标:进编辑时弹出来 */
.app-remove {
  position: absolute;
  top: -6px;
  left: 30px;
  z-index: 2;
  display: flex;
  align-items: center;
  justify-content: center;
  width: 22px;
  height: 22px;
  padding: 0;
  font-size: 14px;
  line-height: 1;
  color: var(--ink-body);
  cursor: pointer;
  background: var(--surface-panel);
  border: 1px solid var(--line-strong);
  border-radius: 50%;
  box-shadow: 0 2px 6px color-mix(in srgb, var(--ink-900) 16%, transparent);
  animation: motion-pop 320ms var(--ease-spring) both;
  transition:
    color var(--motion-fast) var(--ease-out),
    background-color var(--motion-fast) var(--ease-out),
    border-color var(--motion-fast) var(--ease-out);

  &:hover {
    color: var(--ink-0);
    background: var(--danger);
    border-color: transparent;
  }
}

/* 添加按钮:虚线框,不跟着浮起 */
.app-add .app-icon,
.app-add:hover .app-icon {
  color: var(--ink-faint);
  background: transparent;
  border: 1.5px dashed var(--line-strong);
  box-shadow: none;
  transform: none;
}
.app-add:hover .app-icon {
  color: var(--ink-body);
  border-color: var(--ink-faint);
}
.app-add:active .app-icon {
  box-shadow: none;
  transform: scale(var(--m-press));
}
.app-add-icon .plus {
  font-size: 28px;
  font-weight: 300;
  font-family: var(--font-sans);
  line-height: 1;
}
.app-add .app-name {
  color: var(--ink-muted);
}

/* ---- 首页运营摘要 ---- */
.ops-home-summary {
  width: 100%;
  min-width: 0;
  box-sizing: border-box;
  margin-top: 24px;
}

.ops-summary-head,
.ops-summary-title-row,
.ops-card-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
}

.ops-summary-head {
  margin-bottom: 12px;
  padding: 0 2px;

  h2 {
    margin: 0;
    color: var(--ink-strong);
    font-size: 20px;
    font-weight: 700;
    line-height: 1.25;
  }

  p {
    margin: 4px 0 0;
    color: var(--ink-muted);
    font-size: 13.5px;
  }
}

.ops-summary-actions {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-shrink: 0;
}

.ops-updated {
  color: var(--ink-faint);
  font-size: 11px;
}

.ops-refresh-btn {
  height: 32px;
  padding: 0 14px;
  border: 1px solid color-mix(in srgb, var(--brand-600) 38%, var(--line));
  border-radius: 8px;
  background: color-mix(in srgb, var(--brand-50) 72%, var(--surface-panel));
  color: var(--brand-700);
  font-size: 13.5px;
  font-weight: 650;
  cursor: pointer;
}

.ops-summary-panel {
  padding: 18px;
  background: color-mix(in srgb, var(--surface-panel) 98%, var(--brand-50));
  border: 1px solid color-mix(in srgb, var(--line) 86%, transparent);
  border-radius: calc(var(--radius-lg) + 10px);
  box-shadow:
    var(--shadow-1),
    inset 0 1px 0 var(--studio-topline);
}

.ops-summary-title-row {
  align-items: center;
  margin-bottom: 16px;

  h3 {
    margin: 0;
    color: var(--ink-strong);
    font-size: 18px;
    font-weight: 700;
  }

  p {
    margin: 4px 0 0;
    color: var(--ink-muted);
    font-size: 13.5px;
  }
}

.ops-date-pill {
  flex-shrink: 0;
  padding: 7px 11px;
  border-radius: 999px;
  color: var(--brand-700);
  background: color-mix(in srgb, var(--brand-50) 80%, var(--surface-panel));
  border: 1px solid color-mix(in srgb, var(--brand-600) 16%, transparent);
  font-size: 13px;
  font-weight: 650;
}

.ops-kpi-grid {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 12px;
  margin-bottom: 14px;
}

.ops-kpi-card {
  display: flex;
  align-items: center;
  gap: 14px;
  min-width: 0;
  min-height: 86px;
  padding: 14px;
  border: 1px solid var(--line);
  border-radius: 10px;
  background: var(--surface-panel);

  &[data-tone="blue"] .ops-kpi-icon {
    background: linear-gradient(145deg, #60a5fa, var(--brand-600));
  }
  &[data-tone="green"] .ops-kpi-icon {
    background: linear-gradient(145deg, #34d399, #059669);
  }
  &[data-tone="amber"] .ops-kpi-icon {
    background: linear-gradient(145deg, #fbbf24, #d97706);
  }
  &[data-tone="purple"] .ops-kpi-icon {
    background: linear-gradient(145deg, #a78bfa, #7c3aed);
  }
  &[data-tone="red"] .ops-kpi-icon {
    background: linear-gradient(145deg, #fb7185, #ef4444);
  }

  > div {
    min-width: 0;
  }

  strong {
    display: block;
    margin-top: 3px;
    color: var(--ink-strong);
    font-size: 24px;
    font-weight: 800;
    line-height: 1.1;
    font-feature-settings: "tnum" 1;
  }

  em {
    display: block;
    margin-top: 6px;
    color: var(--success);
    font-size: 13px;
    font-style: normal;
    font-weight: 650;

    &.down {
      color: var(--danger);
    }
  }
}

.ops-kpi-icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 44px;
  height: 44px;
  flex: 0 0 44px;
  border-radius: 14px;
  color: #fff;
  font-size: 16px;
  font-weight: 800;
  box-shadow: 0 12px 24px color-mix(in srgb, var(--ink-900) 12%, transparent);
}

.ops-kpi-label {
  display: block;
  color: var(--ink-muted);
  font-size: 13px;
  font-weight: 650;
}

.ops-summary-body {
  display: grid;
  grid-template-columns: minmax(0, 1.35fr) minmax(340px, 0.65fr);
  gap: 14px;
}

.ops-trend-card,
.ops-action-card {
  min-width: 0;
  padding: 14px;
  border: 1px solid var(--line);
  border-radius: 10px;
  background: var(--surface-panel);
}

.ops-card-head {
  align-items: center;
  padding-bottom: 12px;
  border-bottom: 1px solid var(--line);

  h3 {
    margin: 0;
    color: var(--ink-strong);
    font-size: 16px;
    font-weight: 700;
  }

  p,
  span {
    margin: 4px 0 0;
    color: var(--ink-muted);
    font-size: 13px;
  }
}

.ops-legend {
  display: flex;
  flex-wrap: wrap;
  gap: 14px;
  margin: 13px 0 8px;

  span {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    color: var(--ink-muted);
    font-size: 13px;
    font-weight: 650;

    &::before {
      content: "";
      width: 14px;
      height: 4px;
      border-radius: 999px;
      background: var(--brand-600);
    }

    &[data-type="profit"]::before {
      background: var(--danger);
    }

    &[data-type="units"]::before {
      background: var(--success);
    }
  }
}

/* 图表滚动容器:窄屏时由它横向滚动,.ops-chart 本身必须保持完整宽度,
   因为 .ops-plot-grid / .ops-unit-line 是相对 .ops-chart 的盒子定位的。 */
.ops-chart-scroll {
  min-width: 0;
}

.ops-chart {
  position: relative;
  display: grid;
  grid-template-columns: 56px repeat(7, minmax(68px, 1fr)) 48px;
  gap: 0;
  min-height: 354px;
  margin-top: 8px;
  padding: 88px 0 54px;
  overflow: visible;
}

.ops-chart-title {
  position: absolute;
  top: 10px;
  left: 50%;
  margin: 0;
  color: var(--ink-strong);
  font-size: 20px;
  font-weight: 800;
  line-height: 1.2;
  transform: translateX(-50%);
}

.ops-axis-title {
  position: absolute;
  top: 62px;
  color: var(--ink-muted);
  font-size: 12px;
  font-weight: 700;

  &.left {
    left: 0;
  }

  &.right {
    right: 0;
  }
}

.ops-axis-scale {
  position: absolute;
  top: 96px;
  bottom: 62px;
  z-index: 1;
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  color: var(--ink-muted);
  font-size: 12.5px;
  font-weight: 650;

  &.left {
    left: 0;
    width: 46px;
    text-align: right;
  }

  &.right {
    right: 0;
    width: 44px;
    text-align: left;
  }
}

.ops-plot-grid {
  position: absolute;
  inset: 100px 48px 62px 56px;
  z-index: 0;
  border-bottom: 1px solid color-mix(in srgb, var(--ink-muted) 58%, transparent);
  background: linear-gradient(
      to bottom,
      color-mix(in srgb, var(--line) 68%, transparent) 1px,
      transparent 1px
    )
    0 0 / 100% 40px;
}

.ops-axis-spacer {
  min-width: 0;
}

.ops-chart-day {
  position: relative;
  z-index: 2;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: flex-end;
  min-width: 0;
}

.ops-day-bars {
  display: grid;
  grid-template-columns: repeat(2, 28px);
  align-items: end;
  gap: 10px;
  height: 220px;
}

.ops-bar-wrap {
  position: relative;
  display: flex;
  align-items: flex-end;
  justify-content: center;
  width: 28px;
  height: 220px;
}

.ops-bar-label {
  position: absolute;
  left: 50%;
  bottom: calc(100% + 6px);
  z-index: 6;
  color: var(--brand-700);
  font-size: 12px;
  font-weight: 800;
  line-height: 1;
  white-space: nowrap;
  transform: translateX(-50%);
  paint-order: stroke;
  stroke: var(--surface-panel);
  stroke-width: 4px;

  &.profit {
    color: var(--danger);
  }
}

.ops-bar {
  display: block;
  width: 28px;
  min-height: 4px;
  border-radius: 4px 4px 0 0;
  background: var(--brand-600);
  box-shadow: inset 0 1px 0 color-mix(in srgb, #fff 40%, transparent);

  &.profit {
    background: var(--danger);
  }
}

.ops-day-label {
  margin-top: 8px;
  color: var(--ink-muted);
  font-size: 13px;
  font-weight: 650;
}

.ops-unit-line {
  position: absolute;
  inset: 100px 48px 62px 56px;
  z-index: 4;
  width: calc(100% - 104px);
  height: calc(100% - 162px);
  overflow: visible;
  pointer-events: none;

  polyline {
    fill: none;
    stroke: var(--success);
    stroke-linecap: round;
    stroke-linejoin: round;
    stroke-width: 3;
    vector-effect: non-scaling-stroke;
  }

  circle {
    fill: var(--surface-panel);
    stroke: var(--success);
    stroke-width: 3;
    vector-effect: non-scaling-stroke;
  }

  text {
    fill: var(--success);
    font-size: 12.5px;
    font-weight: 850;
    paint-order: stroke;
    stroke: var(--surface-panel);
    stroke-width: 5;
    vector-effect: non-scaling-stroke;
  }

  tspan + tspan {
    font-size: 10.5px;
    font-weight: 800;
    fill: var(--danger);
  }

  tspan.down {
    fill: var(--success);
  }
}

.ops-action-list {
  display: flex;
  flex-direction: column;
}

.ops-action-group {
  border-bottom: 1px solid var(--line);

  &:last-child {
    border-bottom: 0;
  }
}

.ops-action-group.is-restock .ops-action-main p {
  overflow: visible;
  font-size: var(--text-reading);
  line-height: 1.5;
  white-space: normal;
}

.ops-restock-detail {
  padding: 0 0 12px;
  color: var(--ink-muted);
  font-size: var(--text-reading);

  p {
    margin: 0 0 8px;
    line-height: 1.5;
    overflow-wrap: anywhere;
  }
}

.ops-restock-filters {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 8px;

  button {
    min-height: 32px;
    padding: 6px 8px;
    font-size: var(--text-reading);
    color: var(--ink-body);
    text-align: left;
    background: transparent;
    border: 1px solid var(--line);
    border-radius: var(--radius-control);
    cursor: pointer;
  }

  button:disabled {
    color: var(--ink-muted);
    cursor: default;
  }

  button:focus-visible {
    outline: 2px solid var(--brand-600);
    outline-offset: 2px;
  }
}

.ops-action-item {
  display: grid;
  grid-template-columns: 40px minmax(0, 1fr) auto;
  align-items: center;
  gap: 12px;
  width: 100%;
  min-height: 70px;
  padding: 12px 0;
  border-bottom: 1px solid var(--line);
  border-left: 0;
  border-top: 0;
  border-right: 0;
  background: transparent;
  color: inherit;
  cursor: pointer;
  text-align: left;
  transition: background 0.15s ease-out;

  &:last-child {
    border-bottom: 0;
  }

  &:hover {
    background: color-mix(in srgb, var(--surface-sunken) 72%, transparent);
  }
}

.ops-action-badge {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 36px;
  height: 36px;
  border-radius: 10px;
  color: var(--brand-700);
  background: color-mix(in srgb, var(--brand-50) 84%, var(--surface-panel));
  font-size: 14px;
  font-weight: 800;
}

.ops-action-main {
  min-width: 0;

  strong {
    display: flex;
    align-items: baseline;
    gap: 8px;
    overflow: hidden;
    color: var(--ink-strong);
    font-size: 14px;
    font-weight: 700;
    text-overflow: ellipsis;
    white-space: nowrap;

    em {
      color: var(--ink-strong);
      font-size: 20px;
      font-style: normal;
      font-weight: 800;
      font-feature-settings: "tnum" 1;
    }
  }

  p {
    margin: 4px 0 0;
    overflow: hidden;
    color: var(--ink-muted);
    font-size: 13px;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
}

.ops-action-side {
  display: inline-flex;
  align-items: center;
  gap: 8px;
}

.ops-action-risk,
.ops-action-go {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  height: 26px;
  white-space: nowrap;
  font-size: 13px;
  font-weight: 700;
}

.ops-action-risk {
  min-width: 28px;
  padding: 0 8px;
  border-radius: 999px;
}

.ops-action-go {
  padding: 0 8px;
  color: var(--ink-muted);
  border: 1px solid var(--line);
  border-radius: 7px;
}

.ops-action-item[data-tone="danger"] .ops-action-badge,
.ops-action-item[data-tone="danger"] .ops-action-risk {
  color: var(--danger);
  background: color-mix(in srgb, var(--danger) 10%, var(--surface-panel));
}

.ops-action-item[data-tone="warning"] .ops-action-badge,
.ops-action-item[data-tone="warning"] .ops-action-risk {
  color: var(--warning);
  background: color-mix(in srgb, var(--warning) 12%, var(--surface-panel));
}

.ops-action-item[data-tone="success"] .ops-action-badge,
.ops-action-item[data-tone="success"] .ops-action-risk {
  color: var(--success);
  background: color-mix(in srgb, var(--success) 12%, var(--surface-panel));
}

@media (max-width: 1280px) {
  .ops-kpi-grid {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }

  .ops-summary-body {
    grid-template-columns: 1fr;
  }
}

@media (max-width: 760px) {
  .ops-summary-head,
  .ops-summary-title-row {
    align-items: stretch;
    flex-direction: column;
  }

  .ops-summary-actions {
    justify-content: space-between;
  }

  .ops-kpi-grid {
    grid-template-columns: 1fr;
  }

  .ops-action-item {
    grid-template-columns: 40px minmax(0, 1fr);
  }

  .ops-action-side {
    grid-column: 2;
    justify-content: flex-start;
  }

  /* 横向滚动交给外层容器:min-width 若加在 .ops-chart 自己身上,
     会把它的盒子撑到 622px 直接顶穿页面(overflow-x 只滚自己的内容,不会缩自己的盒子)。 */
  .ops-chart-scroll {
    overflow-x: auto;
    -webkit-overflow-scrolling: touch;
    overscroll-behavior-x: contain;
  }

  .ops-chart {
    grid-template-columns: 48px repeat(7, 76px) 42px;
    min-width: 622px;
  }
}

/* ---- 添加到工作台(浮动面板:el-drawer.studio-drawer,STYLE.md §5.4) ----
 * 面板里的内容是本组件模板渲染的,teleport 到 body 后仍带 scoped 哈希,这里写得到;
 * .el-drawer 根元素本身拿不到哈希,那两条在文件末尾的非 scoped 块里。 */
.add-panel-head {
  h2 {
    margin: 0;
    font-size: var(--text-md);
    font-weight: 600;
    line-height: 1.4;
    color: var(--ink-strong);
  }

  p {
    margin: 2px 0 0;
    font-size: var(--text-reading);
    font-weight: 400;
    color: var(--ink-muted);
  }
}
.add-panel-tools {
  display: grid;
  gap: 12px;
  padding: 14px 20px 12px;
}
.add-panel-search :deep(.el-input__prefix) {
  color: var(--ink-faint);
}
.add-panel-body {
  flex: 1 1 auto;
  min-height: 0;
  overflow: auto;
  border-top: 1px solid color-mix(in srgb, var(--line) 72%, transparent);

  .portal-row {
    padding-inline: 20px;
  }
}
.add-item-icon {
  display: grid;
  flex: none;
  place-items: center;
  width: 36px;
  height: 36px;
  overflow: hidden;
  font-size: 15px;
  font-weight: 600;
  color: var(--ink-body);
  background: var(--surface-sunken);
  border-radius: var(--radius-control);

  :deep(.add-item-glyph) {
    font-size: 20px;
  }
}
.add-item-check {
  margin-right: 4px;
}
/* 「已添加」:按钮先变成完成态,片刻后这一行离场 */
.el-button.studio-ghost.is-added {
  color: var(--success-ink);
  background: var(--success-bg);
  border-color: color-mix(in srgb, var(--success) 40%, transparent);
}
.new-link-form {
  display: grid;
  gap: 10px;
  padding: 14px 20px 16px;
  border-bottom: 1px solid color-mix(in srgb, var(--line) 72%, transparent);

  .el-button {
    justify-self: start;
  }
}
.new-link-title {
  font-size: var(--text-sm);
  font-weight: 600;
  color: var(--ink-muted);
}
.link-fields {
  display: grid;
  gap: 8px;
}
.link-icon-row {
  display: flex;
  align-items: center;
  gap: 12px;
}
.link-icon-label {
  flex: 0 0 auto;
  color: var(--ink-muted);
  font-size: var(--text-sm);
}
.add-panel-foot {
  font-size: var(--text-reading);
  color: var(--ink-muted);
}

/* ---------- 手机端 ---------- */
@media (max-width: 640px) {
  .portal-home {
    padding: 16px 14px 32px !important;
  }

  /* 主网格全部单列 */
  .top-row,
  .second-row,
  .third-row,
  .home-main-row,
  .daily-stack,
  .grid-2col,
  .ws-row {
    grid-template-columns: 1fr !important;
    gap: 14px !important;
  }
  .mini-cal {
    width: 100% !important;
  }

  /* workbench 应用网格 */
  .app-grid,
  .ws-grid {
    grid-template-columns: repeat(3, 1fr) !important;
    gap: 10px !important;
  }
  .app-tile {
    padding: 10px 6px !important;
  }
  .app-icon {
    width: 40px !important;
    height: 40px !important;
    font-size: 18px !important;
  }
  .app-name {
    font-size: 13.5px !important;
  }

  /* 时钟卡 */
  .clock-list,
  .world-clocks {
    display: grid !important;
    grid-template-columns: 1fr 1fr !important;
    gap: 8px !important;
  }
  .clock {
    min-width: 0 !important;
    padding: 8px 10px !important;
  }
  .clock-sep {
    display: none !important;
  }
  .clock-time,
  .ct-time {
    font-size: 18px !important;
  }
  .clock-city,
  .ct-city {
    font-size: 13.5px !important;
  }

  .add-panel-tools {
    padding-right: 14px;
    padding-left: 14px;
  }
  .add-panel-body .portal-row {
    padding-inline: 14px;
  }
  .new-link-form {
    padding-right: 14px;
    padding-left: 14px;
  }
  .link-icon-row {
    flex-direction: column;
    align-items: flex-start;
  }
}

@media (max-width: 760px) {
  /* ---------- 手机端细化 ----------
   * 断点 760 = layout/index.vue 里 ResizeObserver 判定 toggle("mobile") 的阈值,
   * CSS 必须与该 JS 阈值对齐。
   *
   * ★ 关于 !important(历史原因,勿当范例照抄)★
   * 本块最初写成条条 !important,是为了扛 stylelint order/order 把 @media 重排到普通规则
   * 之前所导致的覆盖失效。该规则已在 stylelint.config.js 移除(见那里的注释),@media 不再
   * 被搬动,靠源码顺序即可正常覆盖。既有的 !important 留着无害(且仍需用来压 640 块里
   * 同属性的 !important),但新写规则不必再默认加。
   * 注:仓库的 husky pre-commit 钩子实际从未安装成功(husky v9 要求从 git root 运行,而
   * package.json 在 pure-admin-thin/ 子目录),真正会跑 --fix 的入口是 pnpm lint:stylelint。
   *
   * ★ 与 640 块的关系 ★
   * 本块在源码里排在 640 块之后 → 同一属性两边都 !important 时,≤640px 取本块的值
   * (与"640 更窄更具体"的直觉相反)。所以 640 块已用 !important 锁死的属性
   * (列数 / gap / 图标尺寸)一律不在这里重复,列数交给 640 块与基础规则。
   * ---------------------------------------------------------------- */

  /* ================= 手机首页:工作台当主角,月历/待办/世界时钟缩成小组件 =================
   * 桌面是「月历 | 工作台 | 待办」三栏;≤1280 变单列,≤900 再把月历/待办拆成上下两块,
   * 于是手机上的实际顺序成了「世界时钟 → 月历 → 待办 → 工作台」—— 最该先看到的工作台
   * 反而垫底。这里用 order 把它提到最前,并把另外三块压成 iOS 小组件式的紧凑卡。
   * 只调顺序与尺寸,不动模板、不删任何一块内容。 */
  .portal-home {
    display: flex;
    flex-direction: column;
    padding: 0 14px;
  }

  /* order 只给要前置的两块;ops 摘要保持默认 0,自然排在它们之后
   *
   * ★ 必须 minmax(0, 1fr) 而不是 1fr ★
   * `1fr` 展开是 `minmax(auto, 1fr)`,auto 下限 = min-content —— 轨道**收不到**比内容
   * 最小宽度更窄。月历(7 列日期格)+ 待办并排后 min-content 有好几百 px,会把这一整条
   * 轨道撑到超出视口;.workbench 是 width:100%、.app-grid 又跟着它,于是 4 条轨道各被
   * 拉到 200+ px,整个网格横向溢出、右侧两列被切在屏幕外(看起来就成了「2 列」)。
   * minmax(0, 1fr) 把下限放开到 0,轨道才会真正跟随容器宽度。 */
  .home-main-row {
    grid-template-columns: minmax(0, 1fr) !important;
    gap: 12px;
    order: -2;
    margin-top: 12px;
  }

  .world-clocks {
    order: -1;
  }

  /* 工作台 = hero:排在最前、占满整宽 */
  .workbench {
    order: -1;
    width: 100% !important;
  }

  /* ---- 入口网格:iOS 主屏式紧凑排布 ----
   * 这里**显式接管列数**,不再依赖 640 块的 repeat(3,1fr):跨块依赖太脆,
   * 且 641~760 这段窄带走的是基础规则 repeat(auto-fill,76px),列数会和 ≤640 不一致。
   * 4 列 + 小间距是关键:12 个入口从「12 行」压到「3 行」,首页才可能一屏看完。 */
  .app-grid {
    grid-template-columns: repeat(4, minmax(0, 1fr)) !important;
    gap: 14px 6px !important;
    padding: 2px 0 0 !important;
  }

  .workbench .app-tile {
    min-height: 0 !important;
    padding: 0 !important;
  }

  .app-icon {
    width: 52px !important;
    height: 52px !important;
  }

  /* 图标下的名称:两行封顶,13px 是 STYLE.md §3.2 可点击文字的下限
   *
   * ★ max-width 必须跟随轨道(100%),绝不能写 none ★
   * 基础规则是 max-width:92px + display:-webkit-box + line-clamp:2。写成 none 会让
   * 标签失去宽度上限、不再折行 —— 「商品图AI工作台」这类 8 字标签直接撑到 100px+,
   * 磁贴 min-content 跟着变大,整个网格横向溢出、右侧列被切到屏幕外。 */
  .workbench .app-name {
    max-width: 100% !important;
    height: auto !important;
    max-height: calc(13px * 1.25 * 2) !important;
    font-size: 13px !important;
    line-height: 1.25 !important;
  }

  /* 加载占位跟着磁贴收窄 */
  .app-skeleton {
    width: auto;
    min-height: 0;
  }

  .app-skeleton-icon {
    width: 52px;
    height: 52px;
  }

  /* 日历至少有280px可读宽度；不足两栏时自然上下排列，不把七列挤进半屏。 */
  .daily-stack {
    display: grid !important;
    grid-template-columns: repeat(
      auto-fit,
      minmax(min(100%, 280px), 1fr)
    ) !important;
    gap: 12px !important;
    order: 0;
    align-items: start;
    min-width: 0;
  }

  /* 网格子项默认 min-width:auto,不显式归零同样会阻止收缩 */
  .workbench,
  .mini-cal,
  .todo-widget {
    min-width: 0 !important;
  }

  /* 其他小组件保留原面板圆角；日历沿用 SectionCard 的卡片圆角。 */
  .todo-widget,
  .world-clocks,
  .workbench {
    border-radius: 16px !important;
  }

  /* 月历 / 待办的外壳是 SectionCard,内边距在卡头和正文两层里,在这两层上收紧 */
  .mini-cal :deep(.psc-head),
  .todo-widget :deep(.psc-head) {
    padding: 12px 12px 0;
  }

  .mini-cal :deep(.psc-body) {
    padding: 10px 12px 12px;
  }

  /* 待办小组件:三个计数压缩;预览列表只留 2 条(完整列表点进 /todo 看) */
  .todo-figures {
    padding: 10px 0 12px;
  }

  .todo-widget :deep(.portal-metric-grid.is-plain) {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }

  .todo-widget :deep(.portal-metric.is-plain) {
    padding: 0 8px;
  }

  .todo-widget :deep(.pm-num) {
    font-size: 20px;
  }

  .todo-list .portal-row {
    min-height: 0;
    padding: 8px 12px;
  }

  .todo-list .portal-row:nth-child(n + 3) {
    display: none !important;
  }

  /* 世界时钟:恢复横向滚动 + 吸附,不再压成 2 列小格
     (STYLE.md §6「大量缩略图可横向滚动,不压成不可读小格」;
      既有 640 块把它改成 1fr 1fr,390px 下每格约 150px,
      "07月20日 · 周一""太平洋时间"都会断词折行) */
  .world-clocks {
    display: flex !important;
    grid-template-columns: none !important;
    gap: 0 !important;
    padding: 12px 8px !important;
    overflow-x: auto;
    scroll-snap-type: x proximity;
    -webkit-overflow-scrolling: touch;
  }

  .clock {
    flex: 0 0 auto !important;
    min-width: 104px !important;
    padding: 4px 12px !important;
    scroll-snap-align: start;
  }

  .clock-sep {
    display: block !important;
  }

  .clock-time {
    font-size: 22px !important;
  }

  /* 日期/城市不折行:宁可横向滚,也不断成两行 */
  .clock-date,
  .clock-label {
    white-space: nowrap;
  }

  /* --- 工作台入口网格:手机端的"可见导航" --- */

  /* 磁贴填满栅格列。原先写死 76px:在 375px 的 ~96px 列里只占左侧一截,
     右边留一道参差的空白,视觉上间距不匀;命中区也只有 76px。
     改成跟随列宽(≤640 由 640 块的 repeat(3, 1fr) 给到 ~96px;641~760 沿用基础规则的
     repeat(auto-fill, 76px) 定轨,width:auto 在 76px 轨里仍铺满,行为不变)。
     .app-name 同样写死 76px(比 64px 的内容盒还宽,会溢出磁贴 6px/侧),
     跟着改成 100% —— 当前列宽有富余、尚未和邻居相撞,但没有理由留着这个溢出。 */
  .workbench .app-tile {
    width: auto !important;
    min-width: 0;
  }

  .workbench .app-name {
    width: 100% !important;
    max-width: 100% !important;
  }

  /* 磁贴变宽后,移除角标改为相对图标中心定位(原来锚在 76px 磁贴的 left:30px)。
     left 与 margin-left 是一个定位整体,必须同生共死:少给 left 一个 !important,
     重排后 left 退回 30px 而 margin-left:-34px 存活 → 角标左边缘落到 -4px 挂在磁贴外。 */
  .app-remove {
    left: 50% !important;
    width: 28px !important;
    height: 28px !important;
    margin-left: -34px !important;
    font-size: 16px !important;

    /* 命中区补到 44×44(§3.1 AAA):用伪元素撑开,不撑大视觉尺寸 —— 视觉仍是 28px,
       角标本身再放大会压住相邻磁贴。实测(375 / 700 两档)命中区都够不到邻居:
       375px 磁贴 95 宽时占 5.5~49.5,完全在本磁贴内;700px 磁贴 76 宽时占 -4~40,
       左溢 4px 落在 12px 的 column-gap 里,离左邻还有 8px。
       纵向两档都上溢 14px,落在 16px 的 row-gap 里,够不到上一行。
       绝对定位不参与父级 flex 布局,× 字形仍居中。 */
    &::before {
      position: absolute;
      top: 50%;
      left: 50%;
      width: 44px;
      height: 44px;
      content: "";
      transform: translate(-50%, -50%);
    }
  }

  /* --- 触控目标补到 44×44(§3.1 AAA 档) --- */
  .home-link {
    min-height: 44px;
  }

  .ops-refresh-btn {
    height: 44px !important;
    padding: 0 16px !important;
  }

  .workbench-edit-actions .el-button,
  .add-panel-body .el-button {
    min-height: 44px;
  }

  /* --- 添加面板的输入框:iOS Safari 在输入框字号 ≤15px 时聚焦会强制缩放整个视口,
     而面板是 append-to-body 的 fixed 层,缩放后极难恢复 → 手机下一律 ≥16px。 --- */
  .add-panel-search :deep(.el-input__inner) {
    height: 44px !important;
    font-size: 16px !important;
  }

  .link-fields {
    :deep(.el-input__wrapper) {
      min-height: 44px !important;
    }

    :deep(.el-input__inner) {
      font-size: 16px !important;
    }
  }

  /* --- 常用入口 chip:补命中区,并让长名字省略而不是顶穿页面 ---
     名称列原本是 max-content + nowrap,工具 / 看板名由管理员自定义,
     够长时会撑破 .frequent-item 的 max-width:100% 造成横向溢出。 */
  .frequent-item {
    min-height: 44px !important;
    grid-template-columns: 26px minmax(0, 1fr) auto !important;
  }

  .frequent-item.editing {
    grid-template-columns: 26px minmax(0, 1fr) auto auto !important;
  }

  .frequent-main strong {
    overflow: hidden;
    text-overflow: ellipsis;
  }
}
</style>

<!-- 非 scoped:添加面板的 .el-drawer 根元素经 append-to-body teleport 到 <body>,拿不到 scoped 哈希,
     只能写全局。.add-drawer 是本面板专属类,不会外泄;浮动外壳(离边、圆角、投影、进出场)全由 .studio-drawer 给。 -->
<style lang="scss">
.el-drawer.studio-drawer.add-drawer .el-drawer__body {
  display: flex;
  flex-direction: column;
  padding: 0;
}

.el-drawer.studio-drawer.add-drawer .el-drawer__footer {
  text-align: left;
}
</style>
