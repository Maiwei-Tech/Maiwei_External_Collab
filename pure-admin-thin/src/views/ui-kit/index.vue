<script setup lang="ts">
/**
 * 组件库 · 质感光影(方案 B,2026-09-24 部门投票定)的活样例 —— STYLE.md 指定的金标页。
 *
 * 新页面照这里拼:页头 PageHeader → 指标 MetricGrid / MetricCard → 区块 SectionCard →
 * 表格 el-table.studio-table / 细线行 ListRow → 浮动面板 el-drawer.studio-drawer → 空态 EmptyState。
 * 动效只用 motion token 和动效件(STYLE.md §3.4 / §5.10),最后一块是它们的活样例。
 * 这一页全部是示意数据,不调任何接口。
 */
import { computed, ref } from "vue";
import PageHeader from "@/components/portal/PageHeader.vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import MetricGrid from "@/components/portal/MetricGrid.vue";
import MetricCard from "@/components/portal/MetricCard.vue";
import DeltaBadge from "@/components/portal/DeltaBadge.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import PoUrgencyBadge from "@/views/purchase-warehouse/PoUrgencyBadge.vue";
import SegmentedControl from "@/components/portal/SegmentedControl.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import ListRow from "@/components/portal/ListRow.vue";
import MotionList from "@/components/portal/MotionList.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import SelectionBar from "@/components/portal/SelectionBar.vue";
import FactList from "@/components/portal/FactList.vue";
import FactItem from "@/components/portal/FactItem.vue";
import PathTrail from "@/components/portal/PathTrail.vue";
import DeptTree from "@/components/portal/DeptTree.vue";
import UserPicker from "@/components/UserPicker/index.vue";
import StepList, { type StepItem } from "@/components/portal/StepList.vue";
import CalendarEventList from "@/components/CompanyCalendar/CalendarEventList.vue";
import type { CalendarEvent } from "@/api/company-calendar";
import AnnouncementDialog from "@/components/ReleaseAnnouncement/AnnouncementDialog.vue";

defineOptions({ name: "UiKit" });

const range = ref("month");
const calendarExampleBase = {
  country: "AU" as const,
  year: 2027,
  kind: "holiday" as const,
  date_status: "confirmed" as const,
  start_date: "2027-05-09",
  end_date: "2027-05-09",
  timing_note: "示例资料",
  description: "商品方向是选品参考。",
  product_tags: "礼物、包装",
  source_url: null,
  reviewed_on: null,
  version: 1,
  updated_by_name: null,
  updated_at: "2026-10-28T12:00:00"
};
const calendarExamples: CalendarEvent[] = [
  { ...calendarExampleBase, id: 1, title: "母亲节" },
  {
    ...calendarExampleBase,
    id: 2,
    title: "Prime Day",
    kind: "promotion",
    date_status: "pending",
    start_date: null,
    end_date: null,
    timing_note: "日期待当地官方公布",
    product_tags: ""
  }
];
const rangeOptions = [
  { label: "本周", value: "week" },
  { label: "本月", value: "month" },
  { label: "本季", value: "quarter" }
];

const status = ref("all");
const statusOptions = [
  { label: "全部", value: "all", count: 128 },
  { label: "启用", value: "on", count: 121 },
  { label: "停用", value: "off", count: 7 }
];

const dept = ref("all");
const drawerOpen = ref(false);
const announcementOpen = ref(false);
const announcementExample = {
  title: "网站更新 · 图文公告示例",
  version: "v1.0",
  content:
    "本次更新让公告更容易阅读。\n\n## 新增功能\n- 支持 **Markdown 图文**、列表和链接。\n- 发布前可预览员工看到的公告。\n\n## 使用说明\n1. 在公告正文里编写内容。\n2. 粘贴截图并预览，确认后发布。"
};
const form = ref({
  name: "林晓彤",
  account: "linxt",
  dept: "运营二部",
  role: "员工",
  enabled: true
});

const surfaceTokens = [
  { token: "--brand-600", use: "主按钮、选中、图标" },
  { token: "--brand-ink", use: "品牌色文字、链接" },
  { token: "--ink-strong", use: "标题、数字" },
  { token: "--ink-body", use: "正文" },
  { token: "--ink-muted", use: "说明、标签" },
  { token: "--surface-base", use: "页面底" },
  { token: "--surface-panel", use: "卡片、面板" },
  { token: "--surface-sunken", use: "表头、轨道" },
  { token: "--line", use: "细线、描边" }
];

const statusTokens = [
  { name: "success", label: "达标 / 已完成" },
  { name: "warning", label: "待处理 / 有风险" },
  { name: "danger", label: "异常 / 亏损" }
];

const radii = [
  { token: "--radius-control", px: "8", use: "按钮、输入框、分段" },
  { token: "--radius-card", px: "12", use: "卡片、指标卡" },
  { token: "--radius-panel", px: "16", use: "页头、面板、浮动面板" },
  { token: "--radius-pill", px: "999", use: "胶囊、开关" }
];

const typeScale = [
  { token: "--text-sm", px: "13", use: "按钮、字段标签、徽章的下限" },
  { token: "--text-reading", px: "13.5", use: "说明、表格正文、列表项的下限" },
  { token: "--text-base", px: "14", use: "正文默认" },
  { token: "--text-md", px: "16", use: "卡片标题" },
  { token: "--text-lg", px: "18", use: "页头标题" },
  { token: "--text-xl", px: "24", use: "指标数字(等宽)" }
];

const deltaExamples = [
  { metric: "销售额", better: "up" as const, value: 8.6, unit: "%" },
  { metric: "本月利润", better: "up" as const, value: -3.1, unit: "%" },
  { metric: "广告 ACOS", better: "down" as const, value: 1.8, unit: "pt" },
  { metric: "退款率", better: "down" as const, value: -0.4, unit: "pt" },
  { metric: "在售链接", better: "up" as const, value: 0, unit: "%" }
];

const rows = [
  {
    rank: 1,
    name: "陈思远",
    team: "演示业务组01",
    qty: 3412,
    sales: 78240,
    profit: 71380,
    margin: 12.8,
    verdict: "达标"
  },
  {
    rank: 2,
    name: "林晓彤",
    team: "演示业务组03",
    qty: 2986,
    sales: 66105,
    profit: 58920,
    margin: 12.5,
    verdict: "达标"
  },
  {
    rank: 3,
    name: "周子墨",
    team: "演示业务组01",
    qty: 2540,
    sales: 59870,
    profit: 49310,
    margin: 11.5,
    verdict: "观察"
  },
  {
    rank: 4,
    name: "王一鸣",
    team: "演示业务组02",
    qty: 2105,
    sales: 47215,
    profit: 36840,
    margin: 10.9,
    verdict: "达标"
  },
  {
    rank: 5,
    name: "吴雨晴",
    team: "演示人员046",
    qty: 968,
    sales: 19875,
    profit: -3260,
    margin: -2.3,
    verdict: "预警"
  }
];
type Row = (typeof rows)[number];

const verdictTone: Record<string, "success" | "warning" | "danger"> = {
  达标: "success",
  观察: "warning",
  预警: "danger"
};

const nf = new Intl.NumberFormat("zh-CN");
const money = (n: number, sign: string) =>
  (n < 0 ? "−" : "") + sign + nf.format(Math.abs(n));

function rowClass({ row }: { row: Row }) {
  return row.profit < 0 ? "is-loss" : "";
}

// ---------- 动效件样例 ----------
const motionTokens = [
  { token: "--motion-fast", value: "140ms", use: "悬停、按下、颜色" },
  { token: "--motion-base", value: "240ms", use: "落定、内容切换、列表" },
  { token: "--motion-slow", value: "360ms", use: "浮动面板" },
  { token: "--motion-number", value: "600ms", use: "数字过渡" },
  { token: "--ease-out", value: "快出慢停", use: "进场" },
  { token: "--ease-in", value: "慢起快走", use: "退场" },
  { token: "--ease-in-out", value: "两头慢", use: "补位、换位" },
  { token: "--ease-spring", value: "弹簧", use: "松手回弹" }
];

// 数字过渡:换一批数据,数字从旧值滚到新值
const kpi = ref({ sales: 18432, sku: 23 });
function refreshKpi() {
  kpi.value =
    kpi.value.sales === 18432
      ? { sales: 19120, sku: 19 }
      : { sales: 18432, sku: 23 };
}
const usd = (n: number) => "$" + Math.round(n).toLocaleString("en-US");

// 列表进出:加一条 / 删一条 / 换顺序
const TASK_POOL = [
  "确认 10 月备货海运舱位",
  "回复供应商报价",
  "整理 Q4 广告预算表",
  "更新 B0CX 系列主图",
  "提交国庆值班表",
  "核对 9 月物流账单"
];
let taskSeq = 3;
const tasks = ref(
  TASK_POOL.slice(0, 3).map((title, i) => ({ id: i + 1, title }))
);
function addTask() {
  taskSeq += 1;
  tasks.value = [
    { id: taskSeq, title: TASK_POOL[taskSeq % TASK_POOL.length] },
    ...tasks.value
  ].slice(0, 5);
}
function removeTask() {
  tasks.value = tasks.value.slice(1);
}
function reverseTasks() {
  tasks.value = [...tasks.value].reverse();
}

// 加载占位 → 落定
const loadingDemo = ref(false);
function reloadDemo() {
  loadingDemo.value = true;
  setTimeout(() => {
    loadingDemo.value = false;
  }, 1600);
}

// 内容切换
const swapWin = ref("day");
const swapOptions = [
  { label: "昨日", value: "day" },
  { label: "近 7 天", value: "week" },
  { label: "本月", value: "month" }
];
const swapData: Record<string, Array<[string, number]>> = {
  day: [
    ["单量", 594],
    ["退款", 7],
    ["差评", 1]
  ],
  week: [
    ["单量", 4213],
    ["退款", 38],
    ["差评", 6]
  ],
  month: [
    ["单量", 17904],
    ["退款", 162],
    ["差评", 21]
  ]
};
const int = (n: number) => n.toLocaleString("en-US");

/* ---------- 管理页组件(员工管理页抽出来的) ---------- */
const ukStatus = ref<"all" | "dpwd" | "off">("all");
function pickUkStatus(v: "all" | "dpwd" | "off") {
  ukStatus.value = ukStatus.value === v ? "all" : v;
}
const ukPeople = [
  { id: 1, name: "陈思远", meta: "运营一部（组长） · @chensy" },
  { id: 2, name: "林晓彤", meta: "运营二部 · @linxt" },
  { id: 3, name: "周子墨", meta: "美工部 · @zhouzm" }
];
const ukPicked = ref<Set<number>>(new Set([2]));
const ukCurrent = ref(1);
function toggleUkPick(id: number) {
  const next = new Set(ukPicked.value);
  if (next.has(id)) next.delete(id);
  else next.add(id);
  ukPicked.value = next;
}
const ukDeptTree = [
  {
    id: 1,
    name: "示意公司",
    children: [
      {
        id: 2,
        name: "运营中心",
        children: [
          { id: 3, name: "运营一部" },
          { id: 4, name: "运营二部" }
        ]
      },
      { id: 5, name: "美工部", children: [{ id: 6, name: "铺货美工" }] },
      { id: 7, name: "人事行政" }
    ]
  }
];
const ukDeptCount: Record<number, number> = {
  1: 18,
  2: 11,
  3: 6,
  4: 5,
  5: 5,
  6: 3,
  7: 2
};
const ukDept = ref<number | null>(null);
const ukPickerUsers = [
  {
    id: 1,
    username: "chensy",
    full_name: "陈思远",
    department: { id: 3, name: "运营一部" }
  },
  {
    id: 2,
    username: "linxt",
    full_name: "林晓彤",
    department: { id: 4, name: "运营二部" }
  },
  {
    id: 3,
    username: "zhouzm",
    full_name: "周子墨",
    department: { id: 5, name: "美工部" }
  },
  { id: 4, username: "hesq", full_name: "何沁苏", department: null }
];
const ukPickerIds = ref<number[]>([1, 3]);
const ukStep = ref<"idle" | "run" | "done" | "fail">("run");
const ukStepOptions = [
  { label: "开始前", value: "idle" as const },
  { label: "进行中", value: "run" as const },
  { label: "完成", value: "done" as const },
  { label: "第 2 步失败", value: "fail" as const }
];
const ukSteps = computed<StepItem[]>(() => {
  const st = ukStep.value;
  return [
    {
      key: "pull",
      title: "拉取通讯录",
      status: st === "idle" ? "wait" : st === "run" ? "run" : "done",
      desc: "开始前写清这一步会改什么。"
    },
    {
      key: "push",
      title: "同步到网站",
      status: st === "done" ? "done" : st === "fail" ? "fail" : "wait",
      desc: st === "fail" ? "失败原因原样写在这里(红字)。" : "等第 1 步跑完。"
    }
  ];
});
</script>

<template>
  <div class="ui-kit">
    <PageHeader
      icon="ph/stack"
      title="组件库"
      subtitle="质感光影 · 2026-09-24 部门投票定 · 本页全部是示意数据"
    >
      <el-button class="studio-ghost" @click="drawerOpen = true">
        打开浮动面板示例
      </el-button>
      <el-button class="studio-primary">主要操作</el-button>
    </PageHeader>

    <div class="uk-body">
      <SectionCard title="颜色" subtitle="只用 token,不写 hex;状态色分三种用法">
        <div class="uk-swatches">
          <div v-for="t in surfaceTokens" :key="t.token" class="uk-swatch">
            <span class="uk-chip" :style="{ background: `var(${t.token})` }" />
            <code class="uk-tok">{{ t.token }}</code>
            <span class="uk-use">{{ t.use }}</span>
          </div>
        </div>
        <div class="uk-status">
          <div v-for="s in statusTokens" :key="s.name" class="uk-status-row">
            <span
              class="uk-dot"
              :style="{ background: `var(--${s.name})` }"
              aria-hidden="true"
            />
            <code class="uk-tok">--{{ s.name }}</code>
            <span
              class="uk-ink-sample"
              :style="{
                color: `var(--${s.name}-ink)`,
                background: `var(--${s.name}-bg)`
              }"
            >
              {{ s.label }}
            </span>
            <code class="uk-tok">--{{ s.name }}-ink · --{{ s.name }}-bg</code>
          </div>
          <p class="uk-note">
            点色(<code>--success</code> 等)只画圆点、图标、描边和实心填充;
            当字用时亮色下 warning 只有 2.1:1,所以写字一律用
            <code>-ink</code>,铺底用 <code>-bg</code>。
          </p>
        </div>
      </SectionCard>

      <div class="uk-grid-2">
        <SectionCard title="圆角" subtitle="四档,新代码不再用 calc 拼">
          <div class="uk-radius">
            <div v-for="r in radii" :key="r.token" class="uk-r-item">
              <span class="uk-r" :style="{ borderRadius: `var(${r.token})` }">{{
                r.px
              }}</span>
              <code class="uk-tok">{{ r.token }}</code>
              <span class="uk-use">{{ r.use }}</span>
            </div>
          </div>
        </SectionCard>

        <SectionCard title="字号" subtitle="要读的字不小于 13.5px">
          <div class="uk-type">
            <div v-for="t in typeScale" :key="t.token" class="uk-type-row">
              <code class="uk-tok">{{ t.token }} · {{ t.px }}</code>
              <span
                :class="[
                  'uk-type-sample',
                  { 'is-num': t.token === '--text-xl' }
                ]"
                :style="{ fontSize: `var(${t.token})` }"
              >
                {{ t.token === "--text-xl" ? "$412,386" : t.use }}
              </span>
            </div>
          </div>
        </SectionCard>
      </div>

      <SectionCard
        title="指标卡"
        subtitle="MetricGrid + MetricCard;普通数用正文色,只有本身就是状态的数才上色"
      >
        <MetricGrid>
          <MetricCard
            label="本月销售额"
            icon="ri/money-cny-circle-line"
            value="$412,386"
            :delta="8.6"
            delta-note="环比"
            caption="≈ ¥2,944,436"
          />
          <MetricCard
            label="本月利润"
            value="¥386,210"
            :delta="-3.1"
            delta-note="环比"
            caption="利润率 13.1%"
          />
          <MetricCard
            label="广告 ACOS"
            value="24.8"
            unit="%"
            :delta="1.8"
            delta-unit="pt"
            better="down"
            delta-note="越低越好"
          />
          <MetricCard
            label="退款率"
            value="2.1"
            unit="%"
            :delta="-0.4"
            delta-unit="pt"
            better="down"
            delta-note="越低越好"
          />
          <MetricCard
            label="紧急补货"
            value="18"
            unit="SKU"
            tone="danger"
            caption="可售不足 7 天"
          />
        </MetricGrid>
      </SectionCard>

      <div class="uk-grid-2">
        <SectionCard
          title="涨跌徽章"
          subtitle="DeltaBadge:颜色表示好坏,箭头表示方向"
        >
          <div class="uk-rules">
            <div v-for="d in deltaExamples" :key="d.metric" class="uk-rule">
              <span class="uk-rule-name">{{ d.metric }}</span>
              <span class="uk-use">{{
                d.better === "up" ? "越高越好" : "越低越好"
              }}</span>
              <DeltaBadge :value="d.value" :unit="d.unit" :better="d.better" />
            </div>
          </div>
        </SectionCard>

        <SectionCard title="状态标签" subtitle="StatusBadge:一个状态一个标签">
          <div class="uk-row">
            <StatusBadge tone="success">已完成</StatusBadge>
            <StatusBadge tone="warning">待处理</StatusBadge>
            <StatusBadge tone="danger">异常</StatusBadge>
            <StatusBadge tone="brand">进行中</StatusBadge>
            <StatusBadge>未开始</StatusBadge>
          </div>
          <div class="uk-row">
            <StatusBadge tone="success" :dot="false">达标</StatusBadge>
            <StatusBadge tone="warning" :dot="false">观察</StatusBadge>
            <StatusBadge tone="danger" :dot="false">预警</StatusBadge>
          </div>
          <PoUrgencyBadge
            package-scope
            :flags="[
              {
                id: 1,
                order_sn: 'PO-DEMO',
                whole_order: false,
                skus: ['SKU-DEMO'],
                reason: '样例：客户要求优先处理',
                marked_by_name: '示例人员'
              }
            ]"
          />
        </SectionCard>
      </div>

      <SectionCard
        title="控件"
        subtitle="分段控件用 SegmentedControl;按钮在 el-button 上加 studio-* 类"
      >
        <div class="uk-controls">
          <div class="uk-row">
            <SegmentedControl
              v-model="range"
              :options="rangeOptions"
              aria-label="时间范围"
            />
            <SegmentedControl
              v-model="status"
              :options="statusOptions"
              aria-label="状态筛选"
            />
          </div>
          <div class="uk-row">
            <el-button class="studio-primary">新增用户</el-button>
            <el-button class="studio-ghost">导入</el-button>
            <el-button class="studio-danger">删除</el-button>
            <el-button class="studio-primary" disabled>保存中</el-button>
          </div>
          <div class="uk-row">
            <el-input
              class="uk-input"
              placeholder="搜索姓名、账号或手机号"
              clearable
            />
            <el-select v-model="dept" class="uk-select">
              <el-option label="全部部门" value="all" />
              <el-option label="运营一部" value="ops1" />
            </el-select>
          </div>
        </div>
      </SectionCard>

      <SectionCard
        title="表格"
        subtitle='el-table 加 class="studio-table";数字右对齐、等宽,亏损整行淡红'
        flush
      >
        <el-table :data="rows" class="studio-table" :row-class-name="rowClass">
          <el-table-column prop="rank" label="排名" width="72" />
          <el-table-column label="运营" min-width="140">
            <template #default="{ row }">
              <div class="uk-person">
                <b>{{ row.name }}</b>
                <span>{{ row.team }}</span>
              </div>
            </template>
          </el-table-column>
          <el-table-column label="销量" align="right" min-width="90">
            <template #default="{ row }">
              <span class="uk-num">{{ nf.format(row.qty) }}</span>
            </template>
          </el-table-column>
          <el-table-column label="销售额" align="right" min-width="110">
            <template #default="{ row }">
              <span class="uk-num">{{ money(row.sales, "$") }}</span>
            </template>
          </el-table-column>
          <el-table-column label="利润" align="right" min-width="110">
            <template #default="{ row }">
              <span :class="['uk-num', { 'uk-neg': row.profit < 0 }]">{{
                money(row.profit, "¥")
              }}</span>
            </template>
          </el-table-column>
          <el-table-column label="利润率" align="right" min-width="90">
            <template #default="{ row }">
              <span :class="['uk-num', { 'uk-neg': row.margin < 0 }]"
                >{{ row.margin }}%</span
              >
            </template>
          </el-table-column>
          <el-table-column label="考核" min-width="96">
            <template #default="{ row }">
              <StatusBadge :tone="verdictTone[row.verdict]">{{
                row.verdict
              }}</StatusBadge>
            </template>
          </el-table-column>
        </el-table>
      </SectionCard>

      <div class="uk-grid-2">
        <SectionCard title="空态" subtitle="说清是哪一种空,给下一步">
          <EmptyState
            icon="ph/tray"
            title="还没有符合条件的记录"
            description="换个筛选条件,或者新建一条。"
          >
            <el-button class="studio-primary">新建记录</el-button>
          </EmptyState>
        </SectionCard>

        <SectionCard
          title="嵌套卡片"
          subtitle='卡里再分块用 variant="plain",不叠投影'
        >
          <div class="uk-nested">
            <SectionCard variant="plain" title="库存">
              <span class="uk-num uk-big">23,915</span>
            </SectionCard>
            <SectionCard variant="plain" title="在途">
              <span class="uk-num uk-big">4,208</span>
            </SectionCard>
          </div>
        </SectionCard>
      </div>

      <div class="uk-grid-2">
        <SectionCard flush>
          <template #title>
            细线行 · ListRow
            <StatusBadge :dot="false" class="uk-title-count">{{
              tasks.length
            }}</StatusBadge>
          </template>
          <template #extra>
            <el-button class="studio-ghost" size="small" @click="addTask">
              加一条
            </el-button>
            <el-button class="studio-ghost" size="small" @click="removeTask">
              删第一条
            </el-button>
            <el-button class="studio-ghost" size="small" @click="reverseTasks">
              倒序
            </el-button>
          </template>
          <MotionList>
            <ListRow
              v-for="t in tasks"
              :key="t.id"
              as="button"
              tone="warning"
              :title="t.title"
              meta="包在 MotionList 里:增删排序自动有动画"
            />
          </MotionList>
          <ListRow
            class="uk-row-sep"
            title="仓库 BI"
            meta="行首放图标用 #leading,行尾放徽章或操作用 #trailing"
          >
            <template #leading>
              <span class="uk-row-icon">仓</span>
            </template>
            <template #trailing>
              <StatusBadge tone="success" :dot="false">达标</StatusBadge>
            </template>
          </ListRow>
        </SectionCard>

        <SectionCard
          title="卡片里的一排数字"
          subtitle="MetricGrid plain:不再每个数字套一个小框"
        >
          <template #extra>
            <el-button class="studio-ghost" size="small" @click="refreshKpi">
              换一批数据
            </el-button>
          </template>
          <MetricGrid plain>
            <MetricCard
              label="昨日销售额"
              :value="kpi.sales"
              :format="usd"
              animate
            />
            <MetricCard
              label="断货风险"
              :value="kpi.sku"
              unit="SKU"
              tone="warning"
              animate
            />
            <MetricCard label="今日到期" :value="3" animate />
          </MetricGrid>
          <EmptyState
            size="compact"
            icon="ph/tray"
            title="卡片里的空态用 compact"
            description="图标小一号,不再自带卡片底和边框。"
          />
        </SectionCard>
      </div>

      <!-- 管理页组件:员工管理页抽出来的,部门管理页接着用 -->
      <div class="uk-grid-2">
        <SectionCard
          title="统计卡当筛选"
          subtitle="MetricCard clickable + active;再点一次回到全部"
        >
          <MetricGrid>
            <MetricCard
              label="在编"
              :value="30"
              caption="全部员工"
              clickable
              :active="ukStatus === 'all'"
              @click="pickUkStatus('all')"
            />
            <MetricCard
              label="默认密码"
              :value="3"
              tone="warning"
              caption="要提醒本人改密"
              clickable
              :active="ukStatus === 'dpwd'"
              @click="pickUkStatus('dpwd')"
            />
            <MetricCard
              label="已禁用"
              :value="2"
              caption="不能登录"
              clickable
              :active="ukStatus === 'off'"
              @click="pickUkStatus('off')"
            />
          </MetricGrid>
        </SectionCard>

        <SectionCard title="常驻提示条" subtitle="NoticeBar:要一直看得见的提示">
          <div class="uk-stack">
            <NoticeBar
              title="飞书通讯录和网站有 6 处不一致"
              description="3 人资料有改动 · 1 人已不在通讯录 · 2 人待新增"
            >
              <template #actions>
                <el-button class="studio-ghost" size="small"
                  >逐条处理</el-button
                >
              </template>
            </NoticeBar>
            <NoticeBar
              tone="info"
              title="业务库和网站都没有改动"
              description="可以直接重试。"
            />
            <NoticeBar
              tone="danger"
              title="写回总闸关着"
              description="结果只保存在门户,没有同步到领星。"
            />
            <NoticeBar
              stacked
              tone="danger"
              title="商品检查未通过"
              description="多项商品原因分行展示，标题与处理建议不挤在同一行。"
            >
              <template #actions>
                <el-button class="studio-ghost">重新查询</el-button>
              </template>
            </NoticeBar>
          </div>
        </SectionCard>
      </div>

      <div class="uk-grid-2">
        <SectionCard flush>
          <template #title>批量操作条 · 选中行</template>
          <div :class="['uk-list-bar', { 'is-selecting': ukPicked.size }]">
            <Transition name="motion-swap" mode="out-in">
              <SelectionBar
                v-if="ukPicked.size"
                key="sel"
                :count="ukPicked.size"
                unit="人"
                @clear="ukPicked = new Set()"
              >
                <el-button class="studio-ghost" size="small">改部门</el-button>
                <el-button class="studio-ghost" size="small"
                  >重置密码</el-button
                >
                <el-button class="studio-danger" size="small">删除</el-button>
              </SelectionBar>
              <span v-else key="tools" class="uk-muted">
                勾一个人,工具条原地换成批量操作条
              </span>
            </Transition>
          </div>
          <ListRow
            v-for="p in ukPeople"
            :key="p.id"
            :title="p.name"
            :meta="p.meta"
            :active="ukCurrent === p.id"
            class="uk-pick-row"
            @click="ukCurrent = p.id"
          >
            <template #leading>
              <el-checkbox
                :model-value="ukPicked.has(p.id)"
                :aria-label="`选中 ${p.name}`"
                @click.stop
                @change="toggleUkPick(p.id)"
              />
            </template>
          </ListRow>
        </SectionCard>

        <SectionCard title="事实列表" subtitle="FactList:只读资料,不用禁用表单">
          <FactList>
            <FactItem label="部门">
              <PathTrail :segs="['示意公司', '运营中心', '运营一部']" leaf />
            </FactItem>
            <FactItem label="角色">员工</FactItem>
            <FactItem label="手机号"
              ><span class="uk-num">13800000000</span></FactItem
            >
            <FactItem label="店铺权限">
              <span class="uk-muted">未分配店铺</span>
            </FactItem>
          </FactList>
        </SectionCard>
      </div>

      <div class="uk-grid-2">
        <SectionCard
          title="部门树"
          subtitle="DeptTree:员工管理、部门管理共用"
          flush
        >
          <DeptTree
            v-model="ukDept"
            :data="ukDeptTree"
            :count="n => ukDeptCount[n.id]"
            all-label="全部"
            :all-count="18"
            class="uk-dept-tree"
          />
        </SectionCard>

        <SectionCard title="步骤进度" subtitle="StepList:几步有先后的长任务">
          <template #extra>
            <SegmentedControl
              v-model="ukStep"
              :options="ukStepOptions"
              aria-label="步骤状态"
            />
          </template>
          <StepList :steps="ukSteps">
            <template v-if="ukStep === 'run'" #pull>
              <span class="uk-muted"
                >已用 <b class="uk-num">0:18</b> · 上次用时 0:26</span
              >
            </template>
          </StepList>
        </SectionCard>
      </div>

      <div class="uk-grid-2">
        <SectionCard
          title="挑人"
          subtitle="UserPicker:可见范围「按个人分配」、菜单权限「单独员工」共用"
        >
          <UserPicker
            v-model="ukPickerIds"
            :users="ukPickerUsers"
            title="按个人分配"
            placeholder="添加员工"
            hint="已选的人只在上面显示一次，下拉里可以连续勾多个。"
          />
        </SectionCard>
      </div>

      <SectionCard
        title="动效"
        subtitle="时长和曲线只用这 8 个 token;系统开了「减少动态效果」时位移和缩放自动归零"
      >
        <div class="uk-motion-tokens">
          <div v-for="m in motionTokens" :key="m.token" class="uk-motion-token">
            <code class="uk-tok">{{ m.token }}</code>
            <b>{{ m.value }}</b>
            <span class="uk-use">{{ m.use }}</span>
          </div>
        </div>
        <div class="uk-motion-demos">
          <SectionCard
            variant="plain"
            title="光影按压"
            subtitle="悬停抬起、按住下沉、松手回弹"
          >
            <div class="uk-press-row">
              <button
                v-for="n in ['毛利', '仓库', '邮件']"
                :key="n"
                type="button"
                class="uk-press-tile"
              >
                {{ n }}
              </button>
            </div>
          </SectionCard>
          <SectionCard
            variant="plain"
            title="加载占位 → 落定"
            subtitle="150ms 内数据就到的话占位不露面"
          >
            <template #extra>
              <el-button class="studio-ghost" size="small" @click="reloadDemo">
                重新加载
              </el-button>
            </template>
            <div v-if="loadingDemo" class="uk-skeleton" aria-busy="true">
              <span class="motion-skeleton" style="width: 70%; height: 14px" />
              <span class="motion-skeleton" style="width: 45%; height: 12px" />
              <span class="motion-skeleton" style="width: 60%; height: 12px" />
            </div>
            <p v-else class="uk-settled motion-settle">
              数据到了,内容淡入上浮 6px 停住。
            </p>
          </SectionCard>
          <SectionCard
            variant="plain"
            title="内容切换"
            subtitle="旧的先走,新的再来"
          >
            <SegmentedControl
              v-model="swapWin"
              :options="swapOptions"
              aria-label="时间窗"
            />
            <Transition name="motion-swap" mode="out-in">
              <MetricGrid :key="swapWin" plain class="uk-swap-grid">
                <MetricCard
                  v-for="d in swapData[swapWin]"
                  :key="d[0]"
                  :label="d[0]"
                  :value="d[1]"
                  :format="int"
                />
              </MetricGrid>
            </Transition>
          </SectionCard>
        </div>
      </SectionCard>
    </div>

    <SectionCard
      title="运营事件列表"
      subtitle="国家、当地日期及确认状态；说明和来源按需展开"
    >
      <CalendarEventList :events="calendarExamples" />
    </SectionCard>

    <el-drawer
      v-model="drawerOpen"
      class="studio-drawer"
      title="编辑用户"
      size="420px"
    >
      <el-form label-position="top" :model="form">
        <el-form-item label="姓名">
          <el-input v-model="form.name" />
        </el-form-item>
        <el-form-item label="账号">
          <el-input v-model="form.account" disabled />
        </el-form-item>
        <el-form-item label="部门">
          <el-select v-model="form.dept">
            <el-option label="运营一部" value="运营一部" />
            <el-option label="运营二部" value="运营二部" />
          </el-select>
        </el-form-item>
        <el-form-item label="角色">
          <el-select v-model="form.role">
            <el-option label="员工" value="员工" />
            <el-option label="组长" value="组长" />
            <el-option label="管理员" value="管理员" />
          </el-select>
        </el-form-item>
        <el-form-item label="启用">
          <el-switch v-model="form.enabled" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button class="studio-ghost" @click="drawerOpen = false">
          取消
        </el-button>
        <el-button class="studio-primary" @click="drawerOpen = false">
          保存
        </el-button>
      </template>
    </el-drawer>

    <SectionCard
      title="图文公告"
      subtitle="公告编辑预览和员工阅读复用同一弹窗；长内容独立滚动，窄屏自适应"
    >
      <el-button class="studio-ghost" @click="announcementOpen = true"
        >预览公告样例</el-button
      >
      <AnnouncementDialog
        v-model="announcementOpen"
        :announcement="announcementExample"
        preview
      />
    </SectionCard>
  </div>
</template>

<style scoped lang="scss">
@use "@/style/studio-mixins" as studio;

.ui-kit {
  padding: 20px;
  font-size: var(--text-base);
  color: var(--ink-strong);
}

.uk-body {
  display: grid;
  gap: 16px;
}

/* ---------- 管理页组件样例 ---------- */
.uk-stack {
  display: grid;
  gap: 10px;
}

.uk-list-bar {
  display: flex;
  align-items: center;
  min-height: 52px;
  padding: 8px 16px;
  border-bottom: 1px solid color-mix(in srgb, var(--line) 80%, transparent);
  transition: background-color var(--motion-base) var(--ease-out);

  &.is-selecting {
    background: color-mix(in srgb, var(--brand-600) 5%, var(--surface-panel));
  }
}

.uk-muted {
  font-size: var(--text-reading);
  color: var(--ink-muted);
}

.uk-pick-row {
  cursor: pointer;
}

.uk-dept-tree {
  padding-bottom: 8px;
}

.uk-grid-2 {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 16px;
}

.uk-tok {
  font-family: var(--font-mono);
  font-size: var(--text-sm);
  color: var(--ink-body);
}

.uk-use {
  font-size: var(--text-reading);
  color: var(--ink-muted);
}

.uk-note {
  margin: 4px 0 0;
  font-size: var(--text-reading);
  color: var(--ink-muted);

  code {
    font-size: var(--text-sm);
    color: var(--ink-body);
  }
}

.uk-swatches {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(150px, 1fr));
  gap: 14px 12px;
}

.uk-swatch {
  display: grid;
  gap: 4px;
}

.uk-chip {
  height: 40px;
  border: 1px solid var(--line);
  border-radius: var(--radius-control);
}

.uk-status {
  display: grid;
  gap: 10px;
  padding-top: 16px;
  margin-top: 16px;
  border-top: 1px solid color-mix(in srgb, var(--line) 86%, transparent);
}

.uk-status-row {
  display: grid;
  grid-template-columns: 14px 104px auto 1fr;
  gap: 12px;
  align-items: center;
}

.uk-dot {
  width: 10px;
  height: 10px;
  border-radius: 50%;
}

.uk-ink-sample {
  padding: 2px 10px;
  font-size: var(--text-sm);
  font-weight: 600;
  border-radius: var(--radius-md);
}

.uk-radius {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(112px, 1fr));
  gap: 14px 12px;
}

.uk-r-item {
  display: grid;
  gap: 4px;
}

.uk-r {
  display: grid;
  place-items: center;
  height: 64px;
  font-family: var(--font-mono);
  font-size: var(--text-sm);
  color: var(--brand-ink);
  background: color-mix(in srgb, var(--brand-600) 8%, var(--surface-panel));
  border: 1px solid color-mix(in srgb, var(--brand-600) 30%, transparent);
}

.uk-type {
  display: grid;
}

.uk-type-row {
  display: grid;
  grid-template-columns: 150px minmax(0, 1fr);
  gap: 12px;
  align-items: baseline;
  padding: 8px 0;

  & + & {
    border-top: 1px solid color-mix(in srgb, var(--line) 86%, transparent);
  }
}

.uk-type-sample {
  color: var(--ink-strong);

  &.is-num {
    font-family: var(--font-mono);
    font-weight: 600;
  }
}

.uk-rules {
  display: grid;
}

.uk-rule {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto auto;
  gap: 12px;
  align-items: center;
  padding: 9px 0;

  & + & {
    border-top: 1px solid color-mix(in srgb, var(--line) 86%, transparent);
  }
}

.uk-rule-name {
  font-weight: 600;
}

.uk-row {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: center;

  & + & {
    margin-top: 12px;
  }
}

.uk-controls {
  display: grid;
}

.uk-input {
  width: 280px;
  max-width: 100%;
}

.uk-select {
  width: 160px;
}

.uk-person {
  display: grid;
  line-height: 1.4;

  b {
    font-weight: 600;
    color: var(--ink-strong);
  }

  span {
    font-size: var(--text-sm);
    color: var(--ink-muted);
  }
}

.uk-num {
  font-family: var(--font-mono);
  font-variant-numeric: tabular-nums;
  color: var(--ink-strong);
}

.uk-neg {
  color: var(--danger-ink);
}

.uk-big {
  font-size: var(--text-xl);
  font-weight: 600;
}

.uk-nested {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

.uk-title-count {
  margin-left: 6px;
  vertical-align: 2px;
}

/* 细线只画在同一个父元素里的相邻行之间,跨容器的这一行自己补一条 */
.uk-row-sep {
  border-top: 1px solid color-mix(in srgb, var(--line) 72%, transparent);
}

.uk-row-icon {
  display: grid;
  flex: none;
  place-items: center;
  width: 32px;
  height: 32px;
  font-size: var(--text-base);
  font-weight: 600;
  color: var(--ink-body);
  background: var(--surface-sunken);
  border-radius: var(--radius-control);
}

.uk-motion-tokens {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px 16px;
  padding-bottom: 16px;
  margin-bottom: 16px;
  border-bottom: 1px solid color-mix(in srgb, var(--line) 86%, transparent);
}

.uk-motion-token {
  display: grid;
  gap: 2px;

  b {
    font-family: var(--font-mono);
    font-size: var(--text-base);
    font-weight: 600;
    color: var(--ink-strong);
  }
}

.uk-motion-demos {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
}

.uk-press-row {
  display: flex;
  gap: 14px;
}

/* 光影按压的样例:card 配方给静止态,press-surface 给悬停 / 按下 */
.uk-press-tile {
  @include studio.card;
  @include studio.press-surface;

  display: grid;
  place-items: center;
  width: 64px;
  height: 64px;
  font: inherit;
  font-weight: 600;
  color: var(--ink-body);
  cursor: pointer;
}

.uk-skeleton {
  display: grid;
  gap: 8px;
}

.uk-settled {
  margin: 0;
  font-size: var(--text-reading);
  color: var(--ink-body);
}

.uk-swap-grid {
  margin-top: 12px;
}

/* 染整行而不是逐格染:逐格染在深色下相邻格之间会露出细缝 */
.studio-table :deep(tr.is-loss) {
  background: color-mix(in srgb, var(--danger) 6%, var(--surface-panel));
}

.studio-table :deep(.is-loss td.el-table__cell:first-child) {
  box-shadow: inset 3px 0 0 var(--danger);
}

@media (width <= 900px) {
  .uk-grid-2,
  .uk-motion-demos {
    grid-template-columns: minmax(0, 1fr);
  }

  .uk-motion-tokens {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (width <= 640px) {
  .ui-kit {
    padding: 12px;
  }

  .uk-status-row {
    grid-template-columns: 14px minmax(0, 1fr);
    row-gap: 4px;
  }

  .uk-status-row > .uk-ink-sample,
  .uk-status-row > code:last-child {
    grid-column: 2;
    justify-self: start;
  }

  .uk-type-row {
    grid-template-columns: minmax(0, 1fr);
    gap: 2px;
  }
}
</style>
