<script setup lang="ts">
import {
  computed,
  nextTick,
  onBeforeUnmount,
  onMounted,
  ref,
  watch
} from "vue";
import PageHeader from "@/components/portal/PageHeader.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import TraceScanner from "./TraceScanner.vue";
import TraceExceptions from "./TraceExceptions.vue";
import {
  packageTraceExceptions,
  traceExceptionRecords,
  traceExceptionWarnings
} from "./traceExceptions";
import { parseTraceCode } from "./traceCode";
import PoUrgencyPanel from "./PoUrgencyPanel.vue";
import PoUrgencyBadge from "./PoUrgencyBadge.vue";
import { usePoUrgency } from "./usePoUrgency";
import { useRoute } from "vue-router";
import { InstantSearch } from "./instantSearch";
import {
  resolveTraceLabel,
  getRecentOrders,
  type TraceResult,
  type TraceExceptionTrace,
  type RecentOrder,
  type TracePackage
} from "@/api/warehouse-trace";

defineOptions({ name: "WarehouseAdminTrace" });

/**
 * 全流程追溯查询台（用户 2026-08-19）。
 *
 * 后端 trace.py 从设计之初就在（愿景 §0.1「这票货现在在哪、走过哪些环节」），
 * 但一直没有前端在用它 —— 这个页面就是把它接出来。
 *
 * 🔴 **不在这里合成「当前阶段」标签**。列表给的是各阶段各多少件（键就是
 *    units.status，既有词汇），要看「到底在哪」点进去看后端算的 location.primary
 *    和完整时间线。自己在前端再造一套状态说法，迟早跟后端算的对不上。
 */

const route = useRoute();
const q = ref(typeof route.query.po === "string" ? route.query.po : "");
const loading = ref(false);
const orders = ref<RecentOrder[]>([]);
/** 上游读不全时为 false —— 列表会少一半，必须说出来 */
const complete = ref(true);
const result = ref<TracePackage[] | null>(null);
const searched = ref("");
const readError = ref("");
const scannerOpen = ref(false);
const queryInput = ref<{ focus: () => void }>();
const label = ref<TraceResult["label"]>();
const truncated = ref(false);
const exceptionTrace = ref<TraceExceptionTrace>();
const exceptionPanel = ref<InstanceType<typeof TraceExceptions>>();
const exceptionRecords = computed(() =>
  traceExceptionRecords(exceptionTrace.value)
);
const urgencyLoaded = ref(false);
const urgencyQuery = computed(() => {
  try {
    const code = parseTraceCode(q.value);
    return code.kind === "text" ? code.value : "";
  } catch {
    return "";
  }
});
let recentTicket = 0;
let recentController: AbortController | undefined;
const packages = computed(() => result.value || []);
const { poUrgency, poUrgencyError, refreshPoUrgency } = usePoUrgency(
  packages,
  rows => ({ package_ids: rows.map(p => p.package_id) })
);

async function loadRecent() {
  const ticket = ++recentTicket;
  recentController?.abort();
  recentController = new AbortController();
  loading.value = true;
  readError.value = "";
  try {
    const got = await getRecentOrders({ limit: 50 }, recentController.signal);
    if (ticket !== recentTicket) return;
    orders.value = got.rows || [];
    complete.value = got.complete !== false;
  } catch (e: any) {
    if (ticket !== recentTicket || recentController.signal.aborted) return;
    readError.value = e?.message || "最近记录读取失败，请重试";
  } finally {
    if (ticket === recentTicket) loading.value = false;
  }
}
onMounted(() => (q.value ? search() : loadRecent()));

/**
 * 一个输入框认四种码,**输入即查**(用户 2026-08-20)。
 *
 * 🔴 时序逻辑全在 `./instantSearch.ts` —— 防抖 / 取消在途 / 乱序兜底 /
 * 输入法 / 最少字符数。**抽出去是为了能真跑测试**:竞态只在「两个请求乱序
 * 返回」时暴露,写在 .vue 里就只能靠「某个字符串在不在文件里」来守,
 * 而那种断言改坏了不会红。`instantSearch.test.ts` 用 node:test 真跑了 9 条,
 * 每条都做过变异验证。
 */
const minChars = ref(2);
const composing = ref(false);
const stale = ref(false);
const tooShort = ref("");

const engine = new InstantSearch<TraceResult & { min_chars?: number }>({
  fetcher: (v, signal) => {
    recentTicket++;
    recentController?.abort();
    const code = parseTraceCode(v);
    return resolveTraceLabel(code.kind, code.value, signal);
  },
  onResult: (got, v) => {
    if (typeof got.min_chars === "number") minChars.value = got.min_chars;
    result.value = got.packages || [];
    label.value = got.label;
    truncated.value = got.truncated === true;
    exceptionTrace.value = got.exception_trace;
    searched.value = parseTraceCode(v).display;
    readError.value = "";
  },
  onError: e => {
    readError.value = (e as any)?.message || "查询失败，请重试";
    // 🔴 **不把 result 置空** —— 置空等于把「网络出错」显示成「查不到这票货」,
    //    那是两件完全不同的事(本模块的三态纪律)。
  },
  onCleared: () => {
    result.value = null;
    searched.value = "";
    label.value = undefined;
    truncated.value = false;
    exceptionTrace.value = undefined;
    loadRecent();
  },
  onTooShort: msg => {
    tooShort.value = msg;
  },
  onBusy: b => {
    loading.value = b;
    stale.value = b && result.value !== null;
    if (b) readError.value = "";
  }
});

watch(q, v => engine.input(v), { flush: "sync" });
watch(
  () => route.query.po,
  po => {
    if (typeof po === "string" && po !== q.value) {
      q.value = po;
      search();
    }
  }
);
onBeforeUnmount(() => {
  engine.dispose();
  recentController?.abort();
  recentTicket++;
});

function onCompositionStart() {
  composing.value = true;
  engine.compositionStart();
}
function onCompositionEnd() {
  composing.value = false;
  engine.compositionEnd(q.value);
}
/** 点「查」或回车 —— 不等防抖 */
function search() {
  if (composing.value) return;
  // 显式查询一位数字仍交后端先判运单，不擅自改成单元身份。
  engine.flush(q.value, { allowShort: /^\d$/.test(q.value.trim()) });
}
function toggleUrgency(event: Event) {
  if ((event.target as HTMLDetailsElement).open) urgencyLoaded.value = true;
}

function scan() {
  engine.dispose();
  recentController?.abort();
  recentTicket++;
  loading.value = false;
  stale.value = false;
  scannerOpen.value = true;
}
async function closeScanner() {
  scannerOpen.value = false;
  await nextTick();
  queryInput.value?.focus();
}
function scanned(raw: string) {
  scannerOpen.value = false;
  try {
    const code = parseTraceCode(raw);
    q.value = code.display;
    search();
  } catch (e: any) {
    readError.value = e?.message || "标签无法识别，请输入单号";
    void closeScanner();
  }
}

function shownUnits(p: TracePackage) {
  return label.value?.unit_id
    ? p.units.filter(unit => unit.unit_id === label.value.unit_id)
    : p.units;
}

function openOrder(sn: string) {
  q.value = sn;
  search();
}

function back() {
  q.value = "";
  engine.flush("");
}

const statusOrder = [
  "待质检",
  "质检中",
  "挂起",
  "待运营确认",
  "运营驳回",
  "已终止",
  "质检完成"
];

/** 按流程顺序排，不按字典序 —— 字典序会把「质检完成」排到「质检中」前面 */
function sortedStatus(by: Record<string, number>) {
  return Object.entries(by || {}).sort(
    (a, b) => statusOrder.indexOf(a[0]) - statusOrder.indexOf(b[0])
  );
}

function tone(st: string) {
  if (st === "质检完成") return "tone-ok";
  if (st === "挂起" || st === "运营驳回" || st === "已终止") return "tone-bad";
  if (st === "待运营确认") return "tone-warn";
  return "tone-muted";
}

function hhmm(iso?: string | null) {
  return iso ? String(iso).replace("T", " ").slice(0, 16) : "";
}

const stageName: Record<string, string> = {
  receiving: "收货",
  qc: "质检",
  assembly: "组装",
  inbound: "入库",
  exception: "异常"
};

const total = computed(() => (result.value || []).length);
</script>

<template>
  <div class="tr-page">
    <PageHeader title="全流程追溯" subtitle="这票货现在在哪、走过哪些环节">
      <el-button v-if="searched" text @click="back">← 回最近列表</el-button>
    </PageHeader>

    <el-button class="tr-scan studio-primary" type="primary" @click="scan"
      >扫码查询</el-button
    >
    <div class="tr-search">
      <el-input
        ref="queryInput"
        v-model="q"
        aria-label="输入 PO、SKU、快递单、单元号或板号查询"
        placeholder="PO / SKU / 快递单 / 单元号 / 板号"
        clearable
        @keyup.enter="search"
        @compositionstart="onCompositionStart"
        @compositionend="onCompositionEnd"
      />
      <el-button class="studio-ghost" :loading="loading" @click="search"
        >查询</el-button
      >
    </div>
    <!-- 🔴 字数不够时**说出来**。静默不查会被读成「查不到」——
         人会以为这个号在系统里不存在,而其实我们根本没去查。 -->
    <p v-if="tooShort" class="tr-hint">{{ tooShort }}</p>
    <details class="tr-management" @toggle="toggleUrgency">
      <summary>采购加急管理</summary>
      <PoUrgencyPanel
        v-if="urgencyLoaded"
        :query="urgencyQuery"
        @changed="refreshPoUrgency"
      />
    </details>
    <p v-if="readError" class="tr-error" role="status">
      {{ readError
      }}<span v-if="result !== null"
        >。下方保留上次结果，本次查询尚未确认。</span
      >
      <el-button text @click="q ? search() : loadRecent()">重试</el-button>
    </p>
    <p v-if="poUrgencyError" class="tr-warn" role="status">
      {{ poUrgencyError }}
    </p>
    <p v-if="loading && !searched" class="tr-hint" role="status">
      正在读取追溯记录…
    </p>

    <!-- ==================================================== 查询结果
         🔴 `stale` 时**只降透明度,不清空** —— 每敲一个字符就把整片列表清掉,
            读起来像页面坏了(输入即查最常见的观感问题)。旧结果留着,
            新结果到了原地替换。 -->
    <template v-if="searched">
      <p class="tr-note" :class="{ 'is-stale': stale }">
        查「<b>{{ searched }}</b
        >」<span v-if="total">，命中 {{ total }} 票</span>
        <span v-if="stale" class="tr-stale-tip">· 正在查新的…</span>
      </p>
      <p v-if="truncated" class="tr-warn" role="status">
        本次最多显示 20 票，请输入更完整的单号或 SKU 缩小范围。
      </p>
      <p
        v-if="label?.unit_id || label?.qc_item_id || label?.board_no"
        class="tr-hint"
      >
        <template v-if="label.qc_item_id"
          >已定位子件 {{ label.qc_item_id
          }}<template v-if="label.sku"> · {{ label.sku }}</template
          ><template v-if="label.status">（{{ label.status }}）</template
          >，</template
        >
        <template v-else-if="label.unit_id"
          >已定位单元 {{ label.unit_id }}，</template
        >
        <template v-else>板号 {{ label.board_no }}，</template>
        以下保留所属包裹的完整流转记录。
      </p>
      <EmptyState
        v-if="
          result &&
          !result.length &&
          !exceptionRecords.length &&
          exceptionTrace &&
          !exceptionTrace.truncated &&
          !traceExceptionWarnings(exceptionTrace).length
        "
        icon="ph/magnifying-glass"
        title="未查到包裹或异常记录"
        description="请核对单号，或改用完整 PO、SKU、快递单查询；查不到不代表实物没有到货"
      />
      <TraceExceptions
        ref="exceptionPanel"
        :key="searched"
        :data="exceptionTrace"
        :stale="stale"
      />
      <p
        v-if="result && !result.length && exceptionRecords.length"
        class="tr-note"
      >
        本次查到相关异常，尚未匹配到包裹流转记录；异常和原历史仍保留在上方。
      </p>
      <section v-for="p in result || []" :key="p.package_id" class="tr-card">
        <header class="tc-head">
          <div>
            <p class="tc-location-label">当前在哪</p>
            <p class="tc-location">{{ p.location?.primary || "位置不明" }}</p>
            <h3 class="tc-title">
              <span class="mono">{{ p.logistics_no }}</span>
            </h3>
            <p class="tc-sub">
              <span v-if="p.order_sns?.length" class="mono">{{
                p.order_sns.join(" / ")
              }}</span>
              <span v-if="p.staging_location">
                · 暂存位 {{ p.staging_location }}</span
              >
              <span v-if="p.company"> · {{ p.company }}</span>
              <span v-if="p.is_resupply" class="tag tone-warn">补发</span>
            </p>
            <PoUrgencyBadge
              :flags="poUrgency.packages[p.package_id]"
              package-scope
            />
          </div>
          <span class="tag" :class="tone(p.status)">{{ p.status }}</span>
        </header>

        <section class="tc-units" aria-label="本箱与本件">
          <h4>本箱 / 本件</h4>
          <div v-for="u in shownUnits(p)" :key="u.unit_id" class="tc-unit">
            <strong>{{ u.target_sku || "SKU 未记录" }}</strong>
            <span class="tag" :class="tone(u.status)">{{
              u.status === "已终止" ? "已终止 · 转异常" : u.status
            }}</span>
            <span
              >单元 {{ u.unit_id
              }}<template v-if="u.target_product_name">
                · {{ u.target_product_name }}</template
              ></span
            >
            <p v-if="u.termination?.reason">
              结束原因：{{ u.termination.reason }}
            </p>
          </div>
          <p v-if="!shownUnits(p).length" class="tr-note">
            本箱尚无质检单元记录，以收货和时间线记录为准。
          </p>
        </section>
        <div
          v-if="packageTraceExceptions(exceptionTrace, p.package_id).length"
          class="tc-exceptions"
        >
          <b>本箱有记录依据的关联异常</b>
          <el-button
            v-for="record in packageTraceExceptions(
              exceptionTrace,
              p.package_id
            )"
            :key="record.id"
            text
            :disabled="stale"
            @click="exceptionPanel?.showRecord(record.id)"
            >异常 #{{ record.id }} · {{ record.status }} · 查看过程</el-button
          >
        </div>

        <!-- 🔴 入库模块的表可能还没建 —— 显示「尚未上线」而不是让人以为「还没入库」 -->
        <p v-if="p.inbound_live === false" class="tr-warn">
          入库环节尚未上线，下面的时间线到质检 / 组装为止
        </p>
        <!-- 与 inbound_live 对等：空列表 + live=false 是「没查成」，
             空列表 + live=true 才是「确实没走到组装」。不分开的话，
             一票走完全流程的货会看着像从没组装过。 -->
        <p v-if="p.assembly_live === false" class="tr-warn">
          组装记录这会儿读不到，时间线里缺的组装那几步<b>不代表没做过</b>
        </p>

        <h4 class="tc-timeline-title">时间线</h4>
        <ol class="tl">
          <li v-for="(n, i) in p.timeline || []" :key="i" class="tl-row">
            <span class="tl-stage" :class="'st-' + n.stage">{{
              stageName[n.stage] || n.stage
            }}</span>
            <span class="tl-what"
              >{{ n.what
              }}<span v-if="n.detail" class="tl-detail">{{
                n.detail
              }}</span></span
            >
            <span class="tl-who">{{ n.who || "" }}</span>
            <span class="tl-at mono">{{ hhmm(n.at) }}</span>
          </li>
        </ol>
        <p v-if="!(p.timeline || []).length" class="tr-note">
          这票还没有任何环节留下记录
        </p>
      </section>
    </template>

    <!-- ============================================== 最近的 PO -->
    <template v-else>
      <!-- 🔴 ERP 读不到时列表会少一半 —— 必须说出来，静默少列会让人以为货没到 -->
      <p v-if="!complete" class="tr-warn">
        上游（收货的包裹表 / ERP 采购单↔快递单映射）这会儿读不全，下面<b
          >只列出了质检那边已知的 PO</b
        >—— 刚收货还没扫过的这次不会出现。
      </p>
      <p class="tr-note">
        最近收到货的采购单，按时间倒序。<b>「还没质检」那一行是刚收到、还没在质检台扫过的</b>。
      </p>
      <EmptyState
        v-if="!orders.length && !loading && !readError"
        icon="ph/file-search"
        title="还没有收到货的采购单"
        description="收货登记之后就会出现在这里"
      />
      <ul v-else class="po-list">
        <li
          v-for="o in orders"
          :key="o.order_sn"
          class="po-row"
          @click="openOrder(o.order_sn)"
        >
          <span class="po-sn mono">{{ o.order_sn }}</span>
          <span class="po-sku"
            >{{ o.packages }} 包<template v-if="o.sku_count">
              · {{ o.sku_count }} 个 SKU</template
            ></span
          >
          <span class="po-st">
            <!-- 🔴 空的 by_status **不是**「没有数据」，是「已收货、还没扫质检」。
                 显示成空白会让人以为查漏了。 -->
            <span
              v-if="!Object.keys(o.by_status || {}).length"
              class="tag tone-muted"
              >还没质检</span
            >
            <span
              v-for="[st, n] in sortedStatus(o.by_status)"
              :key="st"
              class="tag"
              :class="tone(st)"
              >{{ st }} {{ n }}</span
            >
          </span>
          <span class="po-at mono">{{
            hhmm(o.last_qc_at || o.received_at)
          }}</span>
        </li>
      </ul>
    </template>
    <Teleport to="body">
      <TraceScanner
        v-if="scannerOpen"
        @code="scanned"
        @cancel="closeScanner"
        @manual="closeScanner"
      />
    </Teleport>
  </div>
</template>

<style scoped>
.tr-page {
  padding: 16px 20px 32px;
  font-size: var(--text-base);
  overflow-wrap: anywhere;
}
.tr-scan {
  min-height: 44px;
  margin-top: 16px;
}
.tr-search > :first-child {
  flex: 1;
  min-width: 0;
}
.tr-management {
  margin-bottom: 12px;
  border-bottom: 1px solid var(--line);
}
.tr-management summary {
  display: flex;
  align-items: center;
  min-height: 44px;
  cursor: pointer;
  color: var(--ink-body);
  font-size: var(--text-reading);
}
.tr-error {
  padding: 12px;
  border-radius: var(--radius-control);
  background: var(--danger-bg);
  color: var(--danger-ink);
  font-size: var(--text-reading);
}
.tc-location-label {
  margin: 0;
  color: var(--ink-muted);
  font-size: var(--text-reading);
}
.tc-location {
  margin: 4px 0 12px;
  font-size: var(--text-md);
  font-weight: 600;
  color: var(--ink-strong);
}
.tc-units {
  margin-bottom: 16px;
  border-block: 1px solid var(--line);
}
.tc-exceptions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin-bottom: 16px;
  font-size: var(--text-reading);
  color: var(--ink-body);
}
.tc-exceptions .el-button {
  min-height: 44px;
  margin: 0;
  white-space: normal;
  text-align: left;
  color: var(--ink-muted);
}
.tl-detail {
  display: block;
  margin-top: 4px;
  font-size: var(--text-reading);
  color: var(--ink-muted);
  white-space: pre-wrap;
}
.tc-units h4,
.tc-timeline-title {
  margin: 12px 0;
  font-size: var(--text-base);
  color: var(--ink-strong);
}
.tc-unit {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  padding: 12px 0;
  border-top: 1px solid var(--line);
  font-size: var(--text-reading);
}
.tc-unit > span:last-of-type {
  width: 100%;
  color: var(--ink-muted);
}
.tc-unit p {
  margin: 0;
  width: 100%;
  color: var(--danger-ink);
}

.tr-search {
  display: flex;
  gap: 8px;
  margin: 16px 0 12px;
  max-width: 560px;
}

.tr-hint {
  margin: 6px 0 0;
  font-size: 13.5px;
  color: var(--ink3, #909399);
}
.tr-stale-tip {
  margin-left: 6px;
  color: var(--ink3, #909399);
}
.is-stale {
  opacity: 0.55;
}
.tr-note {
  margin: 0 0 12px;
  font-size: 13.5px;
  line-height: 1.6;
  color: var(--ink-muted);
}

.tr-warn {
  margin: 0 0 10px;
  padding: 8px 10px;
  font-size: 13.5px;
  color: var(--warning-ink);
  border: 1px solid var(--warning);
  border-radius: var(--radius-control);
}

/* --------------------------------------------------------- 最近 PO */
.po-list {
  margin: 0;
  padding: 0;
  list-style: none;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: 16px;
  overflow: hidden;
}

.po-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
  padding: 12px 16px;
  border-bottom: 1px solid var(--line);
  cursor: pointer;
}

.po-row:last-child {
  border-bottom: none;
}

.po-row:hover {
  background: var(--surface-base);
}

.po-sn {
  flex: 0 0 auto;
  font-size: 14px;
  color: var(--ink-strong);
}

.po-sku {
  flex: 0 0 auto;
  font-size: 13.5px;
  color: var(--ink-muted);
}

.po-st {
  flex: 1 1 auto;
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.po-at {
  flex: 0 0 auto;
  font-size: 13px;
  color: var(--ink-muted);
}

/* --------------------------------------------------------- 追溯卡 */
.tr-card {
  margin-bottom: 16px;
  padding: 16px;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: 16px;
}

.tc-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 12px;
}

.tc-title {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 10px;
  margin: 0;
  font-size: 15px;
  font-weight: 600;
  color: var(--ink-strong);
}

.tc-sub {
  margin: 4px 0 0;
  font-size: 13.5px;
  color: var(--ink-muted);
}

/* ------------------------------------------------------- 时间线 */
.tl {
  margin: 0;
  padding: 0;
  list-style: none;
}

.tl-row {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 10px;
  padding: 7px 0;
  font-size: 13.5px;
  border-bottom: 1px solid var(--line);
}

.tl-row:last-child {
  border-bottom: none;
}

.tl-stage {
  flex: 0 0 42px;
  font-size: 12.5px;
  color: var(--ink-muted);
}

.tl-what {
  flex: 1 1 200px;
  min-width: 0;
  color: var(--ink-strong);
  overflow-wrap: anywhere;
}

.tl-who,
.tl-at {
  flex: 0 0 auto;
  color: var(--ink-muted);
  font-size: 13px;
}

.mono {
  font-family: var(--font-mono);
}

.tag {
  padding: 1px 7px;
  font-size: 12.5px;
  border-radius: 6px;
  border: 1px solid var(--line);
  color: var(--ink-muted);
  white-space: nowrap;
}

.tone-ok {
  color: var(--success-ink);
  border-color: var(--success);
}

.tone-warn {
  color: var(--warning-ink);
  border-color: var(--warning);
}

.tone-bad {
  color: var(--danger-ink);
  border-color: var(--danger);
}

.tone-muted {
  color: var(--ink-muted);
}

@media (max-width: 640px) {
  .tr-page {
    padding: 16px 12px 24px;
  }
  .tr-scan {
    width: 100%;
    margin-inline: 0;
  }
  .tr-search {
    max-width: none;
  }
  .tc-head {
    flex-direction: column;
  }
  .tr-card {
    padding: 14px;
  }
  .tl-row {
    display: grid;
    grid-template-columns: 48px minmax(0, 1fr);
    gap: 6px 10px;
    align-items: start;
  }
  .tl-stage,
  .tl-what,
  .tl-who,
  .tl-at {
    font-size: var(--text-reading);
  }
  .tl-who,
  .tl-at {
    grid-column: 2;
  }
  .tag,
  .po-sku {
    font-size: var(--text-reading);
  }
  .po-row {
    padding: 14px;
  }
}
</style>
