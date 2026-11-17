<script setup lang="ts">
/**
 * 执行看板 —— 每天每个店铺「查到了什么 / 写进去没有」。
 *
 * 影刀的执行结果只在它自己的日志里:哪个店铺没找到文件、哪张表结构被改了,第二天没人知道。
 * 这一页就是为了把它们摆出来,并且**三种状态分开说**,不合并成一句「失败」:
 *
 *   查过了确实 0 单   → 取数 ok、单量 0
 *   没查成            → 取数 failed,带原因
 *   压根没跑          → 既没有快照也没有执行记录(后端的 missing)
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import MetricCard from "@/components/portal/MetricCard.vue";
import MetricGrid from "@/components/portal/MetricGrid.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import { gradeSource } from "./grade-source";
import {
  getDailySheetRuns,
  getDailySheetSnapshots,
  triggerDailySheetRun,
  type DailySheetRun,
  type DailySheetRunList,
  type DailySheetShop,
  type DailySheetSnapshot
} from "@/api/amz-daily-sheet";

defineOptions({ name: "AmzDailySheetRunBoard" });

const props = defineProps<{ shops: DailySheetShop[]; isAdmin: boolean }>();

/** 未来的日期没有意义:`sale_all` 里根本没有那天的订单,跑了也只会写一列 0。
 *  统计日期最大就是昨天(今天的订单还没结束,影刀的口径也是昨天)。 */
function disableFuture(date: Date): boolean {
  const limit = new Date();
  limit.setDate(limit.getDate() - 1);
  limit.setHours(23, 59, 59, 999);
  return date.getTime() > limit.getTime();
}

/** 统计日期默认昨天 —— 与跑批同口径 */
function yesterday(): string {
  const d = new Date();
  d.setDate(d.getDate() - 1);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(
    d.getDate()
  ).padStart(2, "0")}`;
}

/**
 * `2026-09-15T18:04:31` → `2026-09-15 18:04`。
 *
 * **日期不能省**:补跑历史数据时,跑的那一天和统计日期根本不是同一天
 * (筛 09-16 的记录,可能是今天补跑的),只显示时分会让人以为就是当天跑的。
 * **秒不要**:这一列是给人看「什么时候跑的」,精确到分钟够了;真要算时长有旁边的耗时列。
 */
function stampOf(iso: string | null): string | null {
  if (!iso) return null;
  const [d, t] = iso.includes("T") ? iso.split("T") : iso.split(" ");
  if (!d) return null;
  return t ? `${d} ${t.slice(0, 5)}` : d;
}

const STAGE_TEXT: Record<string, string> = {
  collect: "取数",
  locate: "找文件",
  write: "写表"
};

interface BoardRow {
  shop: string;
  operator: string;
  team: string;
  /** 业务线:精铺 / 铺货。跟着清单走,看板只用来筛 */
  line: string;
  /** 取数:ok / failed / none(压根没跑) */
  collectStatus: string;
  collectError: string | null;
  sales: number | null;
  fba: number | null;
  grades: number | null;
  gradeDate: string | null;
  gradeSource: ReturnType<typeof gradeSource>;
  /** 写表:ok / failed / skipped / none */
  writeStatus: string;
  stage: string | null;
  message: string | null;
  output: string | null;
  wroteBack: boolean;
  durationMs: number | null;
  timingsMs: Record<string, number> | null;
  /** 这一行是什么时候跑完的,`YYYY-MM-DD HH:MM:SS` —— 补跑时它和统计日期不是同一天 */
  finishedAt: string | null;
  feishuStatus: DailySheetRun["feishu_status"];
  feishuError: string | null;
  feishuDurationMs: number | null;
}

const statDate = ref(yesterday());
/** 选的不是昨天 = 在补历史数据。这事能做,但要先说清楚它会往表里干什么 */
const isBackfill = computed(() => statDate.value < yesterday());
const loading = ref(false);
const running = ref(false);
const keyword = ref("");
const operatorFilter = ref("");
/** 铺货 / 精铺两条业务线,平时只盯其中一条 */
const lineFilter = ref<"all" | "铺货" | "精铺">("all");
const hasFilters = computed(() =>
  Boolean(keyword.value.trim() || operatorFilter.value || lineFilter.value !== "all")
);
const nasWriteEnabled = ref(false);
const outputDir = ref<string | null>(null);
const snapshots = ref<DailySheetSnapshot[]>([]);
const runs = ref<DailySheetRun[]>([]);
const dailyTiming = ref<DailySheetRunList["daily_timing"]>(null);
const missing = ref<string[]>([]);
let pollTimer: ReturnType<typeof setInterval> | null = null;
let pollUntil = 0;
let ticking = false;
let disposed = false;
let loadSequence = 0;

const PHASE_LABELS: Record<string, string> = {
  collect: "取单量、FBA和档位",
  locate: "定位文件",
  source_copy: "读取原表副本",
  read_layout: "解析表格",
  local_stock: "取本地库存",
  rewrite: "生成表格",
  verify: "校验数据与格式",
  publish: "保存R盘产出",
  backup: "备份原表",
  writeback: "回写原表",
  source_retry_wait: "等待原表重试",
  other: "检查及其他处理"
};

function phaseRows(timings: Record<string, number>) {
  return Object.entries(PHASE_LABELS)
    .filter(([key]) => timings[key] != null)
    .map(([key, label]) => ({ label, seconds: (timings[key] / 1000).toFixed(2) }));
}

const operatorOf = computed(() => {
  const map: Record<string, string> = {};
  props.shops.forEach(s => (map[s.shop_name] = s.operator_name));
  return map;
});

const teamOfShop = computed(() => {
  const map: Record<string, string> = {};
  props.shops.forEach(s => (map[s.shop_name] = s.team || ""));
  return map;
});

const lineOfShop = computed(() => {
  const map: Record<string, string> = {};
  props.shops.forEach(s => (map[s.shop_name] = s.business_line || ""));
  return map;
});

const rows = computed<BoardRow[]>(() => {
  const byShop = new Map<string, BoardRow>();
  const ensure = (shop: string): BoardRow => {
    let row = byShop.get(shop);
    if (!row) {
      row = {
        shop,
        operator: operatorOf.value[shop] ?? "",
        team: teamOfShop.value[shop] ?? "",
        line: lineOfShop.value[shop] ?? "",
        collectStatus: "none",
        collectError: null,
        sales: null,
        fba: null,
        grades: null,
        gradeDate: null,
        gradeSource: gradeSource(
          props.shops.find(s => s.shop_name === shop)?.backfill_cols
        ),
        writeStatus: "none",
        stage: null,
        message: null,
        output: null,
        wroteBack: false,
        durationMs: null,
        timingsMs: null,
        finishedAt: null,
        feishuStatus: null,
        feishuError: null,
        feishuDurationMs: null
      };
      byShop.set(shop, row);
    }
    return row;
  };

  snapshots.value.forEach(s => {
    const row = ensure(s.shop_name);
    row.collectStatus = s.status;
    row.collectError = s.error;
    row.sales = s.sales_count;
    row.fba = s.fba_count;
    row.grades = s.grade_count;
    row.gradeDate = s.grade_snapshot_date;
    row.gradeSource = gradeSource(
      props.shops.find(shop => shop.shop_name === s.shop_name)?.backfill_cols,
      s
    );
  });
  runs.value.forEach(r => {
    const row = ensure(r.shop_name);
    row.writeStatus = r.status;
    row.stage = r.stage;
    row.message = r.message;
    row.output = r.output_path;
    row.wroteBack = r.wrote_back;
    row.durationMs = r.duration_ms;
    row.timingsMs = r.timings_ms ?? null;
    row.finishedAt = stampOf(r.finished_at);
    row.feishuStatus = r.feishu_status;
    row.feishuError = r.feishu_error;
    row.feishuDurationMs = r.feishu_duration_ms ?? null;
  });
  missing.value.forEach(shop => ensure(shop));

  const q = keyword.value.trim().toLowerCase();
  return Array.from(byShop.values()).filter(
    r =>
      (!q || r.shop.toLowerCase().includes(q) || r.operator.toLowerCase().includes(q)) &&
      (!operatorFilter.value || r.operator === operatorFilter.value) &&
      (lineFilter.value === "all" || r.line === lineFilter.value)
  );
});

const visibleRows = computed(() =>
  [...rows.value].sort((a, b) => a.shop.localeCompare(b.shop))
);

const counts = computed(() => {
  const c = { ok: 0, failed: 0, skipped: 0, none: 0, running: 0, queued: 0, paused: 0 };
  rows.value.forEach(r => {
    if (r.writeStatus === "ok") c.ok += 1;
    else if (r.writeStatus === "failed") c.failed += 1;
    else if (r.writeStatus === "skipped") c.skipped += 1;
    else if (r.writeStatus === "running") c.running += 1;
    else if (r.writeStatus === "queued") c.queued += 1;
    else if (r.writeStatus === "paused") c.paused += 1;
    else c.none += 1;
  });
  return c;
});

const pendingCount = computed(() => counts.value.running + counts.value.queued + counts.value.paused);
const activeStatuses = ["queued", "running", "paused"];

/** 还有行在跑就继续轮询;都落定了就停 —— 跑完还一直转,人不知道到底完了没有。
 *
 * ⚠️ 判据是**服务端返回的原始行**,不是 `counts`。`counts` 从 `rows` 来,而 `rows` 被
 *    运营 / 业务线筛过 —— 筛成「精铺」的时候铺货那几个还在跑,`counts.running` 却是 0,
 *    轮询当场停掉,页面就此定格。筛选是看的人的事,不该决定后台跑没跑完。 */
const inFlight = computed(() =>
  runs.value.some(r => activeStatuses.includes(r.status) || r.feishu_status === "pending" || r.feishu_status === "sending")
);
const writing = computed(() => runs.value.some(r => activeStatuses.includes(r.status)));

/** 比较快照自身的统计日；正常当天采集昨天销量，档位日期可比统计日新一天。 */
function isStaleGrade(row: BoardRow): boolean {
  return row.gradeSource.state === "older";
}

const staleGrades = computed(() => rows.value.filter(isStaleGrade).length);
const missingGrades = computed(
  () => rows.value.filter(row => row.gradeSource.state === "missing").length
);

/** 按所选统计日累计，不随单店重跑或列表筛选变化；缺失计时不当成零。 */
const secondsOf = (ms: number | null | undefined) => ms == null ? "—" : Math.round(ms / 100) / 10;
const writeSeconds = computed(() => secondsOf(dailyTiming.value?.write_elapsed_ms));
const sendSeconds = computed(() => secondsOf(dailyTiming.value?.send_duration_ms));
const writeCaption = computed(() => {
  const timing = dailyTiming.value;
  if (!timing) return "暂无耗时记录";
  if (timing.write_elapsed_ms == null) return "旧记录或部分批次未分开计时";
  return `定时 ${secondsOf(timing.scheduled_elapsed_ms)} 秒 / 手动 ${secondsOf(timing.manual_elapsed_ms)} 秒`;
});
const sendCaption = computed(() => {
  const timing = dailyTiming.value;
  if (!timing) return "暂无耗时记录";
  const prefix = timing.send_duration_ms == null ? "部分记录未计时；" : "";
  return `${prefix}当日待发 ${timing.send_pending} / 发送中 ${timing.send_running} / 异常 ${timing.send_failed}`;
});

/**
 * 运营下拉**按运营小组分组** —— 和配置页同一套分法(来自 `amz_shop_list.Marketing_Team`)。
 */
const operatorGroups = computed(() => {
  const teamOf: Record<string, Set<string>> = {};
  const shops: Record<string, number> = {};
  props.shops.forEach(s => {
    const team = s.team || "未归组";
    (teamOf[team] ??= new Set()).add(s.operator_name);
    shops[team] = (shops[team] ?? 0) + 1;
  });
  const byPinyin = (a: string, b: string) => a.localeCompare(b, "zh-Hans-CN");
  return Object.keys(teamOf)
    .sort((a, b) => shops[b] - shops[a] || byPinyin(a, b))
    .map(team => ({
      label: `${team} (${teamOf[team].size})`,
      options: Array.from(teamOf[team]).sort(byPinyin)
    }));
});

/** 悬停才看的排查信息。这个店铺不查档位时就不提 —— 写「档位 0」是制造一个假故障 */
function collectDetail(row: BoardRow): string {
  const parts = [`FBA 匹配上 ${row.fba} 个 MSKU`];
  if (row.grades) {
    parts.push(`档位 ${row.grades} 条`);
    if (row.gradeDate && row.gradeDate !== statDate.value) {
      parts.push(`档位快照是 ${row.gradeDate}`);
    }
  } else {
    parts.push(row.gradeSource.text);
  }
  return parts.join(" · ");
}

function detailOf(error: unknown): string {
  const data = (error as any)?.response?.data;
  return data?.detail || (error as any)?.message || "请求失败";
}

async function load() {
  if (disposed) return;
  const sequence = ++loadSequence;
  const requestedDate = statDate.value;
  loading.value = true;
  try {
    const [snap, run] = await Promise.all([
      getDailySheetSnapshots(requestedDate),
      getDailySheetRuns(requestedDate)
    ]);
    if (disposed || sequence !== loadSequence || requestedDate !== statDate.value) return;
    snapshots.value = snap.items ?? [];
    runs.value = run.items ?? [];
    dailyTiming.value = run.daily_timing ?? null;
    missing.value = run.missing ?? [];
    nasWriteEnabled.value = run.nas_write_enabled;
    outputDir.value = run.output_dir;
    // 谁触发的不重要,有行在跑就得刷 —— 从店铺清单点「跑」会切过来把本组件整个重挂,
    // 定时任务跑到一半有人打开页面也一样,这两种情况原来都是一张静止的表
    running.value = writing.value;
    if (inFlight.value) ensurePolling();
  } catch (error) {
    if (!disposed && sequence === loadSequence) ElMessage.error(detailOf(error));
  } finally {
    if (!disposed && sequence === loadSequence) loading.value = false;
  }
}

/** 接口登记批次后返回，调度进程负责执行；排队和待恢复时也要继续刷新。
 *
 *  可以重复调:已经在轮询就只把上限往后推,不会开出第二个定时器。 */
function ensurePolling(seconds = 1800) {
  if (disposed) return;
  pollUntil = Date.now() + seconds * 1000;
  if (pollTimer) return;
  pollTimer = setInterval(async () => {
    // 两个接口偶尔要好几秒,超过一拍就会堆起来 —— 上一拍没回来这一拍直接跳过
    if (disposed || ticking) return;
    ticking = true;
    try {
      await load();
    } finally {
      ticking = false;
    }
    if (!inFlight.value || Date.now() > pollUntil) stopPolling();
  }, 3000);
}

function stopPolling() {
  if (pollTimer) clearInterval(pollTimer);
  pollTimer = null;
  running.value = false;
}

async function run(scope: { shop_name?: string; operator_name?: string }) {
  running.value = true;
  try {
    const res = await triggerDailySheetRun({ ...scope, stat_date: statDate.value });
    if (disposed) return;
    ElMessage.success(`已加入队列:${res.scope}`);
    await load();
    ensurePolling();
    // 请求已登记，继续刷新调度进程返回的处理状态。
    running.value = true;
  } catch (error) {
    if (disposed) return;
    running.value = false;
    ElMessage.error(detailOf(error));
  }
}

watch(statDate, value => {
  // 清空 = 回到默认的昨天,而不是留一个空日期(空日期查不出东西,只会是一页空白)。
  // 回的是昨天不是今天:统计日期的口径就是昨天,今天的订单还没结束,日历里也是禁选的。
  if (!value) {
    statDate.value = yesterday();
    return;
  }
  load();
});
onMounted(load);
onBeforeUnmount(() => {
  disposed = true;
  ++loadSequence;
  stopPolling();
});
</script>

<template>
  <div class="rb">
    <div class="rb-toolbar">
      <el-date-picker
        v-model="statDate"
        type="date"
        value-format="YYYY-MM-DD"
        clearable
        :disabled-date="disableFuture"
        class="rb-date"
      />
      <el-input
        v-model="keyword"
        class="rb-search"
        placeholder="搜店铺或运营"
        clearable
      />
      <el-select
        v-model="operatorFilter"
        class="rb-filter"
        placeholder="全部运营"
        clearable
        filterable
      >
        <el-option-group
          v-for="group in operatorGroups"
          :key="group.label"
          :label="group.label"
        >
          <el-option
            v-for="name in group.options"
            :key="name"
            :label="name"
            :value="name"
          />
        </el-option-group>
      </el-select>
      <el-radio-group v-model="lineFilter" size="default">
        <el-radio-button value="all">全部</el-radio-button>
        <el-radio-button value="铺货">铺货</el-radio-button>
        <el-radio-button value="精铺">精铺</el-radio-button>
      </el-radio-group>
      <div class="rb-toolbar-right">
      <el-button :loading="loading" @click="load">刷新</el-button>
      <el-button
        v-if="isAdmin && operatorFilter"
        :loading="running"
        @click="run({ operator_name: operatorFilter })"
      >
        跑 {{ operatorFilter }} 的全部店铺
      </el-button>
      <el-button v-if="isAdmin" type="primary" :loading="running" @click="run({})">
        跑这一天
      </el-button>
      </div>
    </div>

    <!-- 补历史数据是允许的,但要先说明白它往表里插到哪、会影响什么 -->
    <div v-if="isBackfill" class="rb-note rb-note--info">
      <IconifyIconOffline class="rb-note-icon rb-note-icon--info" icon="ph/info" />
      <span>
        你选的是 <b>{{ statDate }}</b>，不是昨天 —— 这是<b>补历史数据</b>。
        新列会<b>按日期插到该在的位置</b>（不是插在最前面），所以日期序列仍然是从新到旧，
        「最近 7/15/30 天」这些公式也跟着把这一天算进去。
        <template v-if="nasWriteEnabled">原表已有这一天的日期列时会<b>跳过，不重复插列</b>。</template>
        <template v-else>观察期只生成对比文件；原表已有这一天时，产出中会再插一列同日期的。</template>
      </span>
    </div>

    <!-- 回写总闸关着时必须常驻说明产出落在哪:不说的话,看的人会以为运营的表已经更新了 -->
    <div v-if="!nasWriteEnabled" class="rb-note">
      <IconifyIconOffline class="rb-note-icon" icon="ph/info" />
      <span>
        回写运营原文件的总闸是关的 ——
        <b>产出只落在 {{ outputDir || "配置的产出目录" }}，运营正在用的表一个字都没动。</b>
        等 NAS 共享挂好、备份策略定好之后再打开
        <code>amz_daily_sheet.nas_write_enabled</code>。
      </span>
    </div>

    <NoticeBar
      v-if="staleGrades || missingGrades"
      class="mb-3"
      title="档位来源需要核对"
      :description="`当前筛选中 ${staleGrades} 家使用早于统计日的快照，${missingGrades} 家缺少档位来源。来源缺失的单元格保留原值；历史快照仍按现有规则参与回填，公式保护不变。写表成功不代表档位已刷新。`"
    />

    <MetricGrid class="rb-metrics">
      <MetricCard
        v-if="pendingCount"
        label="待完成"
        :value="pendingCount"
        tone="brand"
        :caption="`处理 ${counts.running} / 排队 ${counts.queued} / 待恢复 ${counts.paused}`"
      />
      <MetricCard label="写表成功" :value="counts.ok" tone="success" />
      <MetricCard
        label="失败"
        :value="counts.failed"
        :tone="counts.failed ? 'danger' : 'default'"
      />
      <MetricCard label="跳过" :value="counts.skipped" caption="时间没到 / 今天已写过" />
      <MetricCard
        label="没跑"
        :value="counts.none"
        :tone="counts.none ? 'warning' : 'default'"
        caption="与「跑了但没订单」不是一回事"
      />
      <MetricCard
        label="档位早于统计日"
        :value="staleGrades"
        :tone="staleGrades ? 'warning' : 'default'"
        caption="快照日期比统计日还旧"
      />
      <MetricCard
        label="写表累计耗时"
        :value="writeSeconds"
        unit="秒"
        :caption="writeCaption"
        title="所选日期全部批次累计，含各批次内排队和暂停，不含批次之间的空闲及飞书发送；手动包含单店和整批重跑"
      />
      <MetricCard
        label="飞书累计耗时"
        :value="sendSeconds"
        unit="秒"
        :caption="sendCaption"
        title="所选日期全部投递的处理耗时累计，不含等待发送的排队时间；与写表同时进行，两项不能相加当作总等待时间"
      />
    </MetricGrid>

    <EmptyState
      v-if="!loading && !visibleRows.length"
      icon="ph/tray"
      :title="hasFilters ? '没有匹配的记录' : '这一天还没有记录'"
      :description="hasFilters ? '试试其他关键词或调整筛选条件' : `${statDate} 没有任何取数或写表记录`"
    />

    <el-table v-else v-loading="loading" class="rb-table" :data="visibleRows" row-key="shop">
      <el-table-column label="店铺" width="110">
        <template #default="{ row }">
          <span class="rb-code">{{ row.shop }}</span>
        </template>
      </el-table-column>

      <el-table-column label="运营" width="92" prop="operator" />

      <el-table-column label="组" width="84">
        <template #default="{ row }">
          <span v-if="row.team">{{ row.team }}</span>
          <span v-else class="rb-muted">未归组</span>
        </template>
      </el-table-column>

      <!-- 单量与档位来源分开：没有档位数据不能被写表成功掩盖。 -->
      <el-table-column label="单量" width="76" align="right">
        <template #default="{ row }">
          <el-tooltip
            v-if="row.collectStatus === 'ok'"
            placement="top"
            :content="collectDetail(row)"
          >
            <span v-if="row.sales" class="rb-sales">{{ row.sales }}</span>
            <span v-else class="rb-muted">没单</span>
          </el-tooltip>
          <span v-else-if="row.collectStatus === 'failed'" class="rb-bad">没查成</span>
          <span v-else class="rb-muted">没跑</span>
        </template>
      </el-table-column>

      <el-table-column label="档位来源" min-width="240">
        <template #default="{ row }">
          <span
            :class="
              ['older', 'missing'].includes(row.gradeSource.state)
                ? 'rb-warn'
                : 'rb-muted'
            "
          >
            {{ row.gradeSource.text }}
          </span>
        </template>
      </el-table-column>

      <el-table-column label="写表" width="110">
        <template #default="{ row }">
          <span v-if="row.writeStatus === 'ok'" class="rb-tag rb-tag--ok">
            {{ row.wroteBack ? "已写回" : "已产出" }}
          </span>
          <span v-else-if="row.writeStatus === 'failed'" class="rb-tag rb-tag--danger">
            {{ STAGE_TEXT[row.stage ?? ""] || "失败" }}失败
          </span>
          <span v-else-if="row.writeStatus === 'running'" class="rb-tag rb-tag--running">
            正在处理
          </span>
          <span v-else-if="row.writeStatus === 'queued'" class="rb-tag rb-tag--muted">
            排队中
          </span>
          <span v-else-if="row.writeStatus === 'paused'" class="rb-tag rb-tag--warning">
            待恢复
          </span>
          <span v-else-if="row.writeStatus === 'skipped'" class="rb-tag rb-tag--muted">
            跳过
          </span>
          <span v-else class="rb-muted">没跑</span>
        </template>
      </el-table-column>

      <el-table-column label="飞书" width="92">
        <template #default="{ row }">
          <span v-if="row.feishuStatus === 'sent'" class="rb-tag rb-tag--ok">已发送</span>
          <span v-else-if="row.feishuStatus === 'sending'" class="rb-tag rb-tag--running">发送中…</span>
          <span v-else-if="row.feishuStatus === 'pending'" class="rb-tag rb-tag--muted">待发送</span>
          <el-tooltip v-else-if="row.feishuStatus === 'unknown'" :content="row.feishuError || '未自动重复发送，请核实送达情况'">
            <span class="rb-tag rb-tag--warning">待核实</span>
          </el-tooltip>
          <el-tooltip v-else-if="row.feishuStatus === 'skipped'" :content="row.feishuError || '当前发送条件未开启'">
            <span class="rb-tag rb-tag--muted">未发送</span>
          </el-tooltip>
          <el-tooltip v-else-if="row.feishuStatus === 'failed'" :content="row.feishuError || '发送失败'">
            <span class="rb-tag rb-tag--danger">发送失败</span>
          </el-tooltip>
          <span v-else class="rb-muted">—</span>
        </template>
      </el-table-column>

      <!-- 说明是唯一不设固定宽的列,剩余宽度归它 —— 给它固定宽的话表格右边会空一大片,
           比它自己宽一点更难看。路径可能很长,溢出交给 tooltip。 -->
      <el-table-column label="说明" min-width="260" show-overflow-tooltip>
        <template #default="{ row }">
          <span v-if="activeStatuses.includes(row.writeStatus)" class="rb-muted">{{ row.message }}</span>
          <span v-else-if="row.collectError" class="rb-msg">{{ row.collectError }}</span>
          <span v-else-if="row.message" class="rb-msg">{{ row.message }}</span>
          <span v-else-if="row.output" class="rb-path">{{ row.output }}</span>
          <span v-else class="rb-muted">—</span>
        </template>
      </el-table-column>

      <!-- 左对齐:表头「运行时间」只有 54px,数据 `2026-09-17 14:16` 有 130px。
           右对齐的话右边缘虽然齐,左边缘却差 76px —— 表头缩在右上角、数据从左边凸出来一截,
           旁边「耗时」列的同一落差只有 13px,就这一列扎眼。左对齐两边起点严格对齐。 -->
      <el-table-column label="运行时间" width="160">
        <template #default="{ row }">
          <span v-if="row.finishedAt" class="rb-stamp">{{ row.finishedAt }}</span>
          <span v-else class="rb-muted">—</span>
        </template>
      </el-table-column>

      <el-table-column label="写表耗时" width="100" align="right">
        <template #default="{ row }">
          <el-popover v-if="row.timingsMs && row.durationMs != null" trigger="click" placement="left" width="300">
            <template #reference>
              <el-button link type="primary" :aria-label="`${row.shop} 分段耗时`">
                <span class="rb-code">{{ (row.durationMs / 1000).toFixed(1) }}s</span>
              </el-button>
            </template>
            <div class="rb-phase-title">{{ row.shop }} · 最近一次处理</div>
            <div v-for="phase in phaseRows(row.timingsMs)" :key="phase.label" class="rb-phase-row">
              <span>{{ phase.label }}</span><span>{{ phase.seconds }} 秒</span>
            </div>
          </el-popover>
          <span v-else-if="row.durationMs != null" class="rb-code" title="旧记录未分段计时">
            {{ (row.durationMs / 1000).toFixed(1) }}s
          </span>
          <span v-else class="rb-muted">—</span>
        </template>
      </el-table-column>

      <el-table-column label="发送耗时" width="100" align="right">
        <template #default="{ row }">
          <span v-if="row.feishuDurationMs != null" class="rb-code">
            {{ (row.feishuDurationMs / 1000).toFixed(1) }}s
          </span>
          <span v-else class="rb-muted">—</span>
        </template>
      </el-table-column>

      <el-table-column v-if="isAdmin" label="操作" width="84" align="right">
        <template #default="{ row }">
          <el-button
            link
            type="primary"
            :disabled="running || activeStatuses.includes(row.writeStatus)"
            @click="run({ shop_name: row.shop })"
          >
            重跑
          </el-button>
        </template>
      </el-table-column>
    </el-table>
  </div>
</template>

<style scoped lang="scss">
.rb-toolbar {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: center;
  margin-bottom: 14px;
}

.rb-date {
  width: 160px;
}

.rb-search {
  width: 220px;
}

.rb-filter {
  width: 160px;
}

/* 与店铺清单的工具栏对齐:筛选在左、操作在右 */
.rb-toolbar-right {
  display: inline-flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-left: auto;
}

.rb-note--info {
  color: var(--ink-body);
  background: color-mix(in srgb, var(--brand-600) 10%, transparent);
}

.rb-note-icon--info :deep(svg) {
  color: var(--brand-600);
}

.rb-note {
  display: flex;
  gap: 8px;
  align-items: flex-start;
  padding: 10px 14px;
  margin-bottom: 14px;
  font-size: 13.5px;
  line-height: 1.6;
  color: var(--ink-body);
  background: color-mix(in srgb, var(--warning) 12%, transparent);
  border-radius: var(--radius-md);

  b {
    color: var(--ink-strong);
  }

  code {
    font-family: var(--font-mono);
    font-size: 13px;
  }
}

.rb-note-icon {
  flex-shrink: 0;
  margin-top: 2px;

  :deep(svg) {
    width: 16px;
    height: 16px;
    color: var(--warning);
  }
}

.rb-metrics {
  margin-bottom: 16px;

  /* 这一排卡片**不许换行**:卡片数会在 7 / 8 之间变(「待完成」只在未结束时出现),
     用 auto-fit 的话最后一张会掉到第二行独占一整排,看着像出了什么事。
     改成单行排列,窄屏交给横向滚动(STYLE.md §6:宽内容在自己的容器里滚)。 */
  grid-template-columns: none;
  grid-auto-flow: column;
  grid-auto-columns: minmax(136px, 1fr);
  overflow-x: auto;
}

.rb-table {
  --el-table-border-color: var(--line);

  font-size: 13.5px;
}

.rb-code {
  font-family: var(--font-mono);
  font-size: 13.5px;
  color: var(--ink-strong);
}

.rb-tag {
  display: inline-block;
  padding: 1px 6px;
  font-size: var(--text-sm);
  border-radius: var(--radius-md);
}

.rb-tag--ok {
  color: var(--success);
  background: color-mix(in srgb, var(--success) 12%, transparent);
}

.rb-tag--warning {
  color: var(--warning-ink);
  background: var(--warning-bg);
}

.rb-tag--danger {
  color: var(--danger);
  background: color-mix(in srgb, var(--danger) 12%, transparent);
}

.rb-tag--running {
  color: var(--brand-600);
  background: color-mix(in srgb, var(--brand-600) 12%, transparent);
}

.rb-tag--muted {
  color: var(--ink-muted);
  background: var(--surface-sunken);
}

.rb-bad {
  font-size: 13.5px;
  color: var(--danger);
}

.rb-sales {
  font-family: var(--font-mono);
  font-size: 14px;
  font-weight: 600;
  color: var(--ink-strong);
}

/* 时间戳必须待在一行。两件事都要做:
   ① `white-space: nowrap` —— el-table 的 `.cell` 自带 `word-break: break-all`,
      日期和时分秒之间那个空格会被拿来断行,挤成两行;
   ② 列宽要够 —— 等宽字体 13.5px 下 `2026-09-17 14:16` 约 130px,
      加上 `.cell` 左右各 12px 的内边距才放得下,不然换成省略号截断。 */
.rb-stamp {
  font-family: var(--font-mono);
  font-size: 13.5px;
  color: var(--ink-body);
  white-space: nowrap;
}

.rb-warn {
  color: var(--warning-ink);
}

.rb-muted {
  font-size: 13.5px;
  color: var(--ink-muted);
}

.rb-msg {
  font-size: 13.5px;
  color: var(--ink-body);
  overflow-wrap: anywhere;
}

.rb-phase-title {
  margin-bottom: 8px;
  font-size: var(--text-reading);
  font-weight: 600;
  color: var(--ink-strong);
}

.rb-phase-row {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  font-size: var(--text-reading);
  line-height: 1.8;
  color: var(--ink-body);
}

.rb-path {
  font-family: var(--font-mono);
  font-size: 13px;
  color: var(--ink-muted);
  overflow-wrap: anywhere;
}

@media (max-width: 720px) {
  .rb-date,
  .rb-search,
  .rb-filter {
    width: 100%;
  }
}
</style>
