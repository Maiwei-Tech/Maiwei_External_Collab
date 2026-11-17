<script setup lang="ts">
/**
 * 云仓入库(049)后台页 · 现场用 H5 扫码作业(扫面单 + 扫货架 + 填数量,一次提交),
 * 这里给办公室查和管。
 *
 * **一条入库记录 = 一个货架 = 一个数量(1:1)**:同一个 SKU 放两个架子就是两条独立记录,
 * 各自有独立幂等码和领星入库单 —— 所以列表里没有「绑定进度」,只有货架号那一列。
 *
 * 四块内容,共用一张 PageHeader:
 *   ① 入库记录 —— 货架号、良品/不良、领星单号,推不出去的能原地重推
 *   ② 货架档案(弹层)—— 列出 / 新增 / 改名 / **删除**
 *   ③ 加工单 —— 「待创建、等人去领星生成」的盯办清单(建单是人工的)
 *   ④ 数量核对 —— 应做 / 应收 / 实入 / 差额四个数放一起对(交接单 §5)
 *
 * 筛选一律交给后端,前端不自己过滤 —— 端点是分页的,在前端筛只筛得动当前这一页,
 * 最该被看见的那几行恰好会被翻到后面。
 */
import { ref, reactive, computed, onMounted } from "vue";
import { ElMessage, ElMessageBox, type TableInstance } from "element-plus";
import PageHeader from "@/components/portal/PageHeader.vue";
import FactList from "@/components/portal/FactList.vue";
import FactItem from "@/components/portal/FactItem.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import PoUrgencyBadge from "./PoUrgencyBadge.vue";
import { usePoUrgency } from "./usePoUrgency";
import {
  listInboundRecords,
  retryInboundPush,
  completeInboundOffline,
  listShelves,
  createShelf,
  renameShelf,
  deleteShelf,
  fetchShelfLabelsPdf,
  listProcessOrders,
  markProcessOrderDone,
  reconcileInbound,
  PROCESS_ORDER_STATUSES,
  type InboundRecordFilters,
  type InboundRecord,
  type InboundChild,
  type Shelf,
  type ProcessOrder,
  type ReconcileRow
} from "@/api/warehouse-inbound";

defineOptions({ name: "WarehouseInboundRecords" });

/** 两个视图共用一个页面壳:表格高度固定、分页永远在右下角,切换时版面不跳 */
const view = ref("records");

function fmtTime(iso?: string | null) {
  if (!iso) return "—";
  return iso.replace("T", " ").slice(0, 16);
}

// ---------------------------------------------------------------------------
// ① 入库记录
// ---------------------------------------------------------------------------
const rows = ref<InboundRecord[]>([]);
const inboundTable = ref<TableInstance>();
const expandedRecordIds = ref<number[]>([]);

function recordExpansionChanged(
  _row: InboundRecord,
  expandedRows: InboundRecord[]
) {
  expandedRecordIds.value = expandedRows.map(row => row.id);
}

function toggleRecordDetails(row: InboundRecord) {
  inboundTable.value?.toggleRowExpansion(
    row,
    !expandedRecordIds.value.includes(row.id)
  );
}
const { poUrgency, poUrgencyError } = usePoUrgency(rows, values => ({
  unit_ids: [...new Set(values.map(r => r.unit_id).filter(Boolean))] as number[]
}));
const loading = ref(false);
const page = ref(1);
const pageSize = ref(20);
/** 端点只回列表、不回 total,靠多取一条判断还有没有下一页(见 load) */
const hasMore = ref(false);

const dateRange = ref<[string, string] | null>(null);
const filters = reactive({
  /** 后端按**精确**等值匹配 —— 扫码枪扫出来的整串直接贴进来 */
  sku: "",
  keyword: "",
  operator: "",
  lingxingFailed: false
});

function currentFilters(): InboundRecordFilters {
  const f: InboundRecordFilters = {};
  if (dateRange.value?.[0]) f.date_from = dateRange.value[0];
  if (dateRange.value?.[1]) f.date_to = dateRange.value[1];
  if (filters.sku.trim()) f.sku = filters.sku.trim();
  if (filters.keyword.trim()) f.keyword = filters.keyword.trim();
  if (filters.operator.trim()) f.operator = filters.operator.trim();
  if (filters.lingxingFailed) f.lingxing_failed = true;
  return f;
}

async function load() {
  loading.value = true;
  try {
    // 多要一条:够就说明还有下一页。没有 total 的端点只能这样问,
    // 比让后端每页都跑一次 count 便宜,也不会像「按本页条数猜」那样在整页时算错。
    const res =
      (await listInboundRecords({
        ...currentFilters(),
        offset: (page.value - 1) * pageSize.value,
        limit: pageSize.value + 1
      })) ?? [];
    hasMore.value = res.length > pageSize.value;
    rows.value = res.slice(0, pageSize.value);
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || "加载失败");
  } finally {
    loading.value = false;
  }
}

/** el-pagination 认 page-count:当前页 +(还有下一页 ? 1 : 0),至少 1 页 */
const pageCount = computed(() =>
  Math.max(1, page.value + (hasMore.value ? 1 : 0))
);

/** 改筛选一律回第一页 —— 否则在第 5 页改条件会看到空列表,像是没数据 */
function search() {
  page.value = 1;
  load();
}

function reset() {
  dateRange.value = null;
  filters.sku = "";
  filters.keyword = "";
  filters.operator = "";
  filters.lingxingFailed = false;
  search();
}

const isEmpty = computed(() => !loading.value && rows.value.length === 0);

/**
 * 这条记录涉及的采购单号。
 *
 * 🔴 组合品**主 SKU 自己没有采购单** —— 实物是几个子件分别采购、组装出来的,
 *    所以行上的 `order_sn` 恒为空,PO 号要从子件上取,而且**可能不止一个**
 *    (一个子件一张 PO)。单品就是自己那一个。
 */
function poList(row: InboundRecord): string[] {
  if (row.kind === "combo") {
    // 两个子件来自同一张 PO 的情况也有,去个重
    const seen = new Set<string>();
    for (const c of row.combo?.children ?? []) {
      const po = (c.order_sn ?? "").trim();
      if (po) seen.add(po);
    }
    return [...seen];
  }
  return row.order_sn ? [row.order_sn] : [];
}

/** 人工登记与原接口同步结果分别展示。 */
function offlineCompleted(row: InboundRecord) {
  return row.lingxing?.offline_completed;
}

function lingxingText(row: InboundRecord) {
  if (offlineCompleted(row)) return "已在领星处理";
  if (row.lingxing_order_sn) return row.lingxing_order_sn;
  const lx = row.lingxing;
  if (!lx) return "未推送";
  if (lx.skipped) return lx.msg || "已跳过";
  if (lx.ok) return lx.msg || "领星已受理,未回单号";
  return lx.msg || "推送失败";
}

function lingxingTone(row: InboundRecord) {
  if (offlineCompleted(row) || row.lingxing_order_sn) return "";
  const lx = row.lingxing;
  if (lx?.ok) return "ok";
  if (lx && lx.ok === false && !lx.skipped) return "bad";
  return "warn";
}

const retrying = ref<number | null>(null);

function retryBlocked(row: InboundRecord) {
  return Boolean(
    offlineCompleted(row) ||
      row.lingxing?.retry_blocked ||
      row.combo?.children?.some(child => child.reconciliation_hold)
  );
}

function childStatus(child: InboundChild, row: InboundRecord) {
  if (offlineCompleted(row))
    return child.ok === true ? "原同步成功" : "原同步未完成";
  return child.ok === true ? "已同步" : "尚未同步成功";
}

function canCompleteOffline(row: InboundRecord) {
  return (
    !offlineCompleted(row) &&
    !row.lingxing_order_sn &&
    row.lingxing?.ok !== true
  );
}

const offlineDialog = ref(false);
const offlineRecord = ref<InboundRecord | null>(null);
const offlineSaving = ref(false);
const offlineError = ref("");

function openOfflineCompletion(row: InboundRecord) {
  offlineRecord.value = row;
  offlineError.value = "";
  offlineDialog.value = true;
}

async function saveOfflineCompletion() {
  if (!offlineRecord.value || offlineSaving.value) return;
  offlineSaving.value = true;
  offlineError.value = "";
  try {
    await completeInboundOffline(offlineRecord.value.id);
    offlineDialog.value = false;
    ElMessage.success("已确认在领星处理，本笔网站待办已结束");
    await load();
  } catch (error: any) {
    const detail = error?.response?.data?.detail;
    offlineError.value =
      typeof detail === "string" ? detail : "保存结果暂未确认，请重试。";
  } finally {
    offlineSaving.value = false;
  }
}

function closeOfflineCompletion(done: () => void) {
  if (!offlineSaving.value) done();
}

/**
 * 重推。后端复用原幂等码、已有单号的记录一个请求都不发,所以点重了不会重复建单。
 */
async function retryPush(row: InboundRecord) {
  if (retryBlocked(row)) return;
  retrying.value = row.id;
  try {
    const res = await retryInboundPush(row.id);
    if (res.lingxing_order_sn) {
      ElMessage.success(`已同步领星(${res.lingxing_order_sn})`);
    } else {
      ElMessage.warning(res.lingxing?.msg || "还是没推成功,稍后再试");
    }
    await load();
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || "重推失败");
  } finally {
    retrying.value = null;
  }
}

// ---------------------------------------------------------------------------
// ② 货架档案 —— 🔴 2026-08-17 去掉了「停用」(现场是扫码进来的、后端也不校验存在性,
//    停用既拦不住扫码也不影响记录);改成删除,且架子上有货时删不掉。
//    改名会由后端**同步改写引用它的入库记录** —— 货架是「货现在在哪」不是「曾经叫什么」。
// ---------------------------------------------------------------------------
const shelfDialog = ref(false);
const shelves = ref<Shelf[]>([]);
const shelfSaving = ref(false);
const newShelfCode = ref("");
/** 正在改名的那一行;null 表示没有行在编辑态 */
const editingId = ref<number | null>(null);
/** 正在编辑的**名称** —— 改名改的是别名,条形码是系统发的、永不改 */
const editingName = ref("");

async function loadShelves() {
  try {
    // 去掉停用之后名录里每一行都是在用的,没有筛选参数
    shelves.value = (await listShelves()) ?? [];
  } catch {
    // 名录拉不到不该让整页打不开
    shelves.value = [];
  }
}

async function addShelf() {
  const code = newShelfCode.value.trim();
  if (!code) return;
  shelfSaving.value = true;
  try {
    await createShelf(code);
    newShelfCode.value = "";
    await loadShelves();
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || "添加失败");
  } finally {
    shelfSaving.value = false;
  }
}

function startEdit(row: Shelf) {
  editingId.value = row.id;
  // 🔴 预填**别名**不是条形码 —— 改名改的就是它。写成 row.code 的话点开改名
  //    看到的是一串系统发的数字,一保存就把名称覆盖成那串数字了。
  editingName.value = row.name;
}

async function saveEdit() {
  const name = editingName.value.trim();
  if (editingId.value == null || !name) return;
  shelfSaving.value = true;
  try {
    await renameShelf(editingId.value, name);
    editingId.value = null;
    await loadShelves();
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || "保存失败");
  } finally {
    shelfSaving.value = false;
  }
}

/** 单张打印:走的还是批量那条路,只是清单里只有它一个 */
function printShelf(row: Shelf) {
  printLabels([row]);
}

/**
 * 热敏纸尺寸(mm)。**记在浏览器里**,填一次以后自动带出来。
 *
 * 这两个数直接就是 PDF 的页面尺寸,阅读器按 1:1 打 —— 换纸只要改这里,
 * 版面按比例自适应。默认 80×40 = 仓库那台机器在用的 40×80 标签纸。
 */
const PAPER_KEY = "shelfLabelPaperMM";
const paper = reactive({ w: 80, h: 40 });
try {
  const saved = JSON.parse(localStorage.getItem(PAPER_KEY) || "");
  if (Array.isArray(saved) && saved.length === 2) {
    if (+saved[0] > 0) paper.w = +saved[0];
    if (+saved[1] > 0) paper.h = +saved[1];
  }
} catch {
  /* 存过脏值就当没存 */
}

const downloading = ref(false);

/**
 * 下载货架标签 PDF —— 存成文件(想留档或直接打印失败时走这条)。
 *
 * ## 这条路和「直接打印」的关系(2026-08-19 起两条都留着)
 *
 * 2026-08-18 现场实测过「浏览器打印小一号」,当时归因到「热敏机 203dpi 而 Chrome
 * 按 600dpi 光栅化」,结论是「必须用系统阅读器打」—— 原来那个 shelf-labels.html
 * 也是因此删掉的。**那个归因是错的**(见下)。
 *
 * 🔴 **但 2026-08-19 用户装上热敏机驱动后,浏览器打印就正常了。** 所以那个失配是
 *    **驱动没装好**造成的,不是浏览器打印这条路本身不行 —— 这一条很重要,
 *    否则下一个人看到 `qc/pdf.py` 里那段结论又会绕一圈回到「只能下载」。
 *
 * 于是两条并存,各自的适用场景不同:
 *   · `printLabels` —— 驱动装好的机器,点一下直接出纸,省掉下载和找文件
 *   · `downloadLabels`(本函数)—— 想留个文件,或者浏览器不让在 iframe 里打印时的退路
 *
 * ⚠️ 2026-08-25:这条更正终于传播到了 `qc/pdf.py`、位置管理页和模块文档 ——
 *    在此之前它只写在这一个文件里,而上面那句「否则下一个人看到 qc/pdf.py 里那段
 *    结论又会绕一圈回到只能下载」**真的应验了**。
 */
async function downloadLabels(rows: Shelf[]) {
  if (!rows.length) return;
  downloading.value = true;
  try {
    const blob = await fetchShelfLabelsPdf(
      rows.map(r => r.id),
      paper.w,
      paper.h
    );
    localStorage.setItem(PAPER_KEY, JSON.stringify([paper.w, paper.h]));
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `货架标签-${rows.length}张.pdf`;
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
    ElMessage.success({
      message: `已下载 ${rows.length} 张标签`,
      duration: 3000,
      dangerouslyUseHTMLString: false
    });
  } catch (e: any) {
    ElMessage.error(`生成标签失败: ${e?.message || e}`);
  } finally {
    downloading.value = false;
  }
}

const printing = ref(false);

/**
 * **直接打印**货架标签 —— 生成同一份 PDF,塞进隐藏 iframe 里调起打印对话框,
 * 不落文件、不用去下载夹里找。
 *
 * ⚠️ 为什么还是 PDF 而不是拿 HTML 来打:页面尺寸要**精确等于那张热敏纸**,
 *    这件事只有 PDF 做得到(HTML 那条试过四轮都不行,见 labels_pdf.py 的模块注释)。
 *    这里换掉的只是「怎么把它送到打印机」,不是「怎么画」。
 *
 * 🔴 iframe **不能用 `display:none`** —— 那样 Chrome 不给打印。
 *    用 0×0 + 移出视口,元素仍然「可见」,打印才拿得到它。
 *
 * blob URL 与 iframe 都要等打印对话框走完再清 —— 提前 revoke 会让对话框里空白。
 * 没有可靠的「对话框关闭」事件,所以用一个宽松的延时兜底(泄漏一个 0×0 iframe
 * 的代价远小于打印到一半资源被抽走)。
 */
async function printLabels(rows: Shelf[]) {
  if (!rows.length || printing.value) return;
  printing.value = true;
  try {
    const blob = await fetchShelfLabelsPdf(
      rows.map(r => r.id),
      paper.w,
      paper.h
    );
    localStorage.setItem(PAPER_KEY, JSON.stringify([paper.w, paper.h]));
    const url = URL.createObjectURL(blob);
    const frame = document.createElement("iframe");
    frame.style.cssText =
      "position:fixed;right:0;bottom:0;width:0;height:0;border:0";
    frame.src = url;
    frame.onload = () => {
      try {
        frame.contentWindow?.focus();
        frame.contentWindow?.print();
      } catch {
        // 浏览器不让在 iframe 里打印(少见)—— 别把人卡住,退回下载那条
        ElMessage.warning("这个浏览器不支持直接打印,已改为下载");
        downloadLabels(rows);
      }
      setTimeout(() => {
        frame.remove();
        URL.revokeObjectURL(url);
      }, 60000);
    };
    document.body.appendChild(frame);
  } catch (e: any) {
    ElMessage.error(`生成标签失败: ${e?.message || e}`);
  } finally {
    printing.value = false;
  }
}

/** 勾中要打的货架(id)。一个都没勾 = 打全部,见 printBatch / downloadBatch */
const pickedShelves = ref<number[]>([]);

/** 勾了就是选中那几张,一个没勾就是全部 —— 打印和下载共用这一份 */
const targetShelves = computed(() =>
  pickedShelves.value.length
    ? shelves.value.filter(s => pickedShelves.value.includes(s.id))
    : shelves.value
);

const batchScope = computed(() =>
  pickedShelves.value.length ? "选中" : "全部"
);

/**
 * 批量打印 / 下载:勾了就处理勾的,一个没勾就处理全部 —— 按钮兼两用,
 * 不做「全选」那种还要先点一下的多余交互(新建一批货架后最常见的动作就是全打)。
 */
function printBatch() {
  printLabels(targetShelves.value);
}

function downloadBatch() {
  downloadLabels(targetShelves.value);
}

/**
 * 删除货架。**架子上还有货时后端返 400**,原样把中文原因显示出来。
 *
 * 🔴 提示里用**别名**不用条形码:别名是给人看的,条形码是给扫码枪看的
 *    (用户 2026-08-19)。弹一句「删除后就没有 2061552201 了」,人根本认不出
 *    那是哪个架子 —— 他记得的是「迈为-铺货-演示业务组01A1」。
 */
async function removeShelf(row: Shelf) {
  try {
    await ElMessageBox.confirm(
      `删除后档案里就没有「${row.name}」了。` +
        `只有架子上没货时才删得掉 —— 有入库记录挂着会被拦下。`,
      "删除货架",
      { type: "warning", confirmButtonText: "删除", cancelButtonText: "取消" }
    );
  } catch {
    return; // 用户取消
  }
  try {
    await deleteShelf(row.id);
    await loadShelves();
  } catch (e: any) {
    // 后端的 400 原文就是给人看的(「货架 X 上还有 N 笔入库记录…」),别覆盖成通用文案
    ElMessage.error(e?.response?.data?.detail || e?.message || "删除失败");
  }
}

// ---------------------------------------------------------------------------
// ③ 加工单 —— 「待创建、等人去领星生成」的盯办清单
// ---------------------------------------------------------------------------
const poRows = ref<ProcessOrder[]>([]);
const poLoading = ref(false);
const poPage = ref(1);
const poPageSize = ref(20);
const poHasMore = ref(false);
const poFilters = reactive({
  // 🔴 默认盯「待创建」= **登记了、还没人去领星生成加工单**(2026-08-18 起建单改人工)。
  //    这份清单没人盯,组合品的主 SKU 可用量就一直不到账。
  //    (改这个默认值之前先想清楚:「已创建」现在没有任何东西会写,选它清单恒空。)
  status: "待创建",
  ptpNo: "",
  staleFirst: true
});

async function loadProcessOrders() {
  poLoading.value = true;
  try {
    const res =
      (await listProcessOrders({
        status: poFilters.status || undefined,
        ptp_no: poFilters.ptpNo.trim() || undefined,
        // 排序在 SQL 里做:翻页之后前端只排得动当前这一页,卡最久的那张反而看不见
        stale_first: poFilters.staleFirst,
        offset: (poPage.value - 1) * poPageSize.value,
        limit: poPageSize.value + 1
      })) ?? [];
    poHasMore.value = res.length > poPageSize.value;
    poRows.value = res.slice(0, poPageSize.value);
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || "加载失败");
  } finally {
    poLoading.value = false;
  }
}

const poPageCount = computed(() =>
  Math.max(1, poPage.value + (poHasMore.value ? 1 : 0))
);

function poSearch() {
  poPage.value = 1;
  loadProcessOrders();
}

const poCompletingId = ref<number | null>(null);

async function finishProcessOrder(row: ProcessOrder) {
  const source = row.inbound_record_id
    ? `对应入库记录 #${row.inbound_record_id}`
    : "历史待办，入库关联未记录，请按原资料核对";
  try {
    await ElMessageBox.confirm(
      `${row.ptp_no || "未记录计划号"} · ${row.combo_sku || "未记录SKU"} · 本笔 ${row.quantity_num} 套。${source}。确认这一笔已在领星生成并完成加工单？网站仅记录人工确认，不会代为办理或核验领星。`,
      "确认本笔已在领星办理",
      { confirmButtonText: "确认本笔已办完", cancelButtonText: "返回核对" }
    );
    poCompletingId.value = row.id;
    await markProcessOrderDone(row.id);
    ElMessage.success("已保存本笔人工确认");
    await loadProcessOrders();
  } catch (e: any) {
    if (e === "cancel" || e === "close") return;
    ElMessage.error(
      e?.response?.data?.detail || e?.message || "保存失败，请刷新核对本笔状态"
    );
  } finally {
    poCompletingId.value = null;
  }
}

const poIsEmpty = computed(() => !poLoading.value && poRows.value.length === 0);

/**
 * 这张单子多久没动了(小时)。
 *
 * `updated_at` 是数据库时钟写的**裸时间戳**(没有时区后缀),浏览器按本地时区解析 ——
 * 本机时钟必须是 UTC+8、与生产库一致(CLAUDE.md 那条铁律),差多少这里就显示偏多少。
 */
function staleHours(row: ProcessOrder): number | null {
  if (!row.updated_at) return null;
  const t = new Date(row.updated_at).getTime();
  if (Number.isNaN(t)) return null;
  return (Date.now() - t) / 3600000;
}

function waitedText(row: ProcessOrder) {
  const h = staleHours(row);
  if (h === null) return "—";
  if (h < 1) return `${Math.max(0, Math.round(h * 60))} 分钟`;
  if (h < 24) return `${Math.floor(h)} 小时`;
  const d = Math.floor(h / 24);
  const rest = Math.floor(h % 24);
  return rest ? `${d} 天 ${rest} 小时` : `${d} 天`;
}

/**
 * 「已完成」之外都算在等人 —— 越久越该催。
 *
 * 🔴 2026-08-18 起**「待创建」才是主力**:它的含义从「建单没成功」变成了
 *    「登记了、等人去领星生成」。只染「已创建」的话整列永远不会亮。
 */
function waitedTone(row: ProcessOrder) {
  if (row.status === "已完成") return "";
  const h = staleHours(row);
  if (h === null) return "";
  if (h >= 72) return "bad";
  if (h >= 24) return "warn";
  return "";
}

// ---------------------------------------------------------------------------
// ③ 数量核对 —— 入库最后一道关(交接单 §5)
//
// 四个数放一起对:应做(跨库 process_plan) / 应收(实收扣异常后按配比取木桶) /
// 实入(Σ good_num) / 差额。
//
// 🔴 三处 null 与 0 **语义完全不同**,渲染一律走 dash():
//    应做 null = 业务库拿不到或那张表当晚还没重灌(T+1);
//    应收 null = 有子件还没点数,套数算不出来;差额 null 同理。
//    折成 0 会让「算不出来」看起来像「已经对平了」,而那恰恰是最该看一眼的行。
// ---------------------------------------------------------------------------
const rcRows = ref<ReconcileRow[]>([]);
const rcLoading = ref(false);
const rcPage = ref(1);
const rcHasMore = ref(false);
const rcDateRange = ref<[string, string] | null>(null);
const rcOnlyDiff = ref(false);
const rcIsEmpty = computed(() => !rcLoading.value && rcRows.value.length === 0);

/** null → 「—」。0 是真实的 0,照常显示 —— 两者不能混 */
function dash(v: number | null | undefined) {
  return v === null || v === undefined ? "—" : String(v);
}

async function loadReconcile() {
  rcLoading.value = true;
  try {
    const params: any = {
      offset: (rcPage.value - 1) * pageSize.value,
      limit: pageSize.value + 1
    };
    if (rcOnlyDiff.value) params.only_diff = true;
    if (rcDateRange.value?.length === 2) {
      params.date_from = rcDateRange.value[0];
      params.date_to = rcDateRange.value[1];
    }
    const data = (await reconcileInbound(params)) || [];
    rcHasMore.value = data.length > pageSize.value;
    rcRows.value = data.slice(0, pageSize.value);
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || "加载数量核对失败");
  } finally {
    rcLoading.value = false;
  }
}

function rcSearch() {
  rcPage.value = 1;
  loadReconcile();
}

/** 非「入库记录」的视图**首次**切进来才拉 —— 来回切不该每次都打接口,要新数据点「刷新」 */
function onViewChange() {
  if (view.value === "process" && !poRows.value.length) loadProcessOrders();
  if (view.value === "reconcile" && !rcRows.value.length) loadReconcile();
}

/** 当前视图的加载态 / 刷新动作 —— 三个视图共用一个页面壳,别在模板里写三元套三元 */
const viewLoading = computed(() =>
  view.value === "records"
    ? loading.value
    : view.value === "process"
      ? poLoading.value
      : rcLoading.value
);

function refreshCurrent() {
  if (view.value === "records") load();
  else if (view.value === "process") loadProcessOrders();
  else loadReconcile();
}

const headSubtitle = computed(() => {
  if (view.value === "records")
    return `第 ${page.value} 页 · 本页 ${rows.value.length} 条`;
  if (view.value === "process")
    return `第 ${poPage.value} 页 · 本页 ${poRows.value.length} 张`;
  return `第 ${rcPage.value} 页 · 本页 ${rcRows.value.length} 个单元`;
});

onMounted(() => {
  load();
  loadShelves();
});
</script>

<template>
  <div class="ib-page">
    <PageHeader title="云仓入库" :subtitle="headSubtitle">
      <el-radio-group v-model="view" @change="onViewChange">
        <el-radio-button value="records">入库记录</el-radio-button>
        <el-radio-button value="process">加工单</el-radio-button>
        <el-radio-button value="reconcile">数量核对</el-radio-button>
      </el-radio-group>
      <el-button @click="shelfDialog = true">货架档案</el-button>
      <el-button :loading="viewLoading" @click="refreshCurrent">刷新</el-button>
    </PageHeader>

    <!-- ---------------- ① 入库记录 ---------------- -->
    <template v-if="view === 'records'">
      <div class="ib-filters">
        <!-- EP 的 daterange 宽度由 --el-date-editor-daterange-width 决定(默认 350),
             scoped 里写 !important 压不稳,直接行内改这个变量(同收货记录页)。 -->
        <el-date-picker
          v-model="dateRange"
          style="--el-date-editor-daterange-width: 228px; width: 228px"
          type="daterange"
          value-format="YYYY-MM-DD"
          start-placeholder="起始日"
          end-placeholder="结束日"
          range-separator="~"
          :clearable="true"
          @change="search"
        />
        <!-- SKU 走后端**精确**等值,keyword 才是模糊 —— 两个都留着:
             扫码枪贴进来的整串用上面这个,记不全时用下面那个 -->
        <el-input
          v-model="filters.sku"
          placeholder="SKU(精确)"
          clearable
          style="width: 170px"
          @keyup.enter="search"
          @clear="search"
        />
        <el-input
          v-model="filters.keyword"
          placeholder="SKU / 采购单号 模糊"
          clearable
          style="width: 190px"
          @keyup.enter="search"
          @clear="search"
        />
        <el-input
          v-model="filters.operator"
          placeholder="操作人"
          clearable
          style="width: 116px"
          @keyup.enter="search"
          @clear="search"
        />
        <el-checkbox v-model="filters.lingxingFailed" @change="search">
          领星未成功
        </el-checkbox>
        <el-button @click="search">查询</el-button>
        <el-button text @click="reset">重置</el-button>
      </div>

      <div class="ib-table-wrap">
        <el-table
          ref="inboundTable"
          v-loading="loading"
          :data="rows"
          class="ib-table"
          height="100%"
          size="default"
          row-key="id"
          :row-class-name="
            ({ row }) =>
              row.kind === 'combo' || offlineCompleted(row)
                ? ''
                : 'single-record'
          "
          :show-overflow-tooltip="true"
          @expand-change="recordExpansionChanged"
        >
          <el-table-column type="expand" width="44">
            <template #default="{ row }">
              <div
                v-if="row.kind === 'combo' || offlineCompleted(row)"
                :id="`inbound-children-${row.id}`"
                class="inbound-children"
              >
                <FactList v-if="offlineCompleted(row)" class="offline-history">
                  <FactItem label="处理结果">已在领星处理</FactItem>
                  <FactItem label="登记人 / 时间">
                    {{ offlineCompleted(row).by_name || "—" }} ·
                    {{ fmtTime(offlineCompleted(row).at) }}
                  </FactItem>
                  <FactItem
                    v-if="offlineCompleted(row).reference"
                    label="单号 / 参考信息"
                  >
                    {{ offlineCompleted(row).reference }}
                  </FactItem>
                  <FactItem
                    v-if="offlineCompleted(row).note"
                    label="处理说明"
                    >{{ offlineCompleted(row).note }}</FactItem
                  >
                </FactList>
                <template v-if="row.kind === 'combo'">
                  <div class="child-summary">
                    <strong>{{
                      offlineCompleted(row)
                        ? "原同步记录（历史）"
                        : "子件领星同步记录"
                    }}</strong>
                    <span v-if="offlineCompleted(row)" class="faint"
                      >本笔网站待办已结束，以下保留原同步结果。</span
                    >
                  </div>
                  <div
                    v-for="(child, childIndex) in row.combo?.children ?? []"
                    :key="childIndex"
                    class="inbound-child"
                  >
                    <div class="child-heading">
                      <strong>{{ child.sku || "子件" }}</strong>
                      <StatusBadge
                        :tone="
                          offlineCompleted(row)
                            ? 'neutral'
                            : child.ok === true
                              ? 'success'
                              : 'warning'
                        "
                      >
                        {{ childStatus(child, row) }}
                      </StatusBadge>
                    </div>
                    <p>
                      采购单 {{ child.order_sn || "—" }} · 本笔数量
                      {{ child.good_num ?? "—" }} 件
                      <span v-if="child.lingxing_order_sn">
                        · 领星单号 {{ child.lingxing_order_sn }}</span
                      >
                    </p>
                    <p v-if="child.msg" class="faint">{{ child.msg }}</p>
                  </div>
                  <p v-if="!row.combo?.children?.length" class="faint">
                    本笔没有子件同步明细。
                  </p>
                </template>
              </div>
            </template>
          </el-table-column>
          <!-- 140:SKU 大多十来个字符。给 min-width 而不是 width,长 SKU 还能撑开;
               但别给太大 —— 没有 width 的列会平分剩余空间,给多了它会把货架挤没 -->
          <el-table-column label="SKU" min-width="140">
            <template #default="{ row }">
              <span v-if="row.sku" class="mono">{{ row.sku }}</span>
              <!-- 建行时质检记录取不到就是空的(fail-soft),重推会再取一次 -->
              <span v-else class="warn">未取到 SKU</span>
              <PoUrgencyBadge :flags="poUrgency.units[row.unit_id]" />
              <span v-if="poUrgencyError" class="faint" role="status">{{
                poUrgencyError
              }}</span>
            </template>
          </el-table-column>

          <!-- 品名是反查质检单元来的(不落库),质检改了名这里自动跟着变;
               取不到就留空 —— SKU 那列已经能定位到货,品名只是让人好认 -->
          <el-table-column label="品名" min-width="150">
            <template #default="{ row }">
              <span v-if="row.product_name">{{ row.product_name }}</span>
              <span v-else class="faint">—</span>
            </template>
          </el-table-column>

          <!-- 🔴 组合品的 PO 号在**子件**上,不在这一行上 —— 主 SKU 自己没有采购单,
               货是几个子件分别采购来的,所以 `order_sn` 恒为空(2026-08-18 用户指出
               「这个是个组合产品按理说有几个po号」)。多个 PO 一行一个。 -->
          <el-table-column label="采购单" min-width="150">
            <template #default="{ row }">
              <div v-if="poList(row).length" class="po-lines">
                <span v-for="po in poList(row)" :key="po" class="mono">
                  {{ po }}
                </span>
              </div>
              <span v-else class="faint">—</span>
            </template>
          </el-table-column>

          <!-- 记录里存的是条形码,这里显示反查出来的别名(改名后自动是新的);
               货架被删了就没有别名,回落显示条形码本身 —— 还看得见,只是没名字。
               🔴 min-width 不用 width:别名是中文(「迈为-铺货-演示业务组01A1」这种),
               固定 140 会截成「迈为-铺货-迈海…」,而货架号截了就没意义了 -->
          <el-table-column label="货架" min-width="180">
            <template #default="{ row }">
              <span v-if="row.shelf_name" class="strong">{{
                row.shelf_name
              }}</span>
              <span v-else-if="row.shelf_code" class="mono faint">
                {{ row.shelf_code }}
              </span>
              <span v-else class="faint">—</span>
            </template>
          </el-table-column>

          <!-- 良品数 = 报给领星的数,同时就是放上这个货架的数量(1:1) -->
          <el-table-column label="良品" width="110" align="right">
            <template #default="{ row }">
              <span class="mono strong">{{ row.good_num }}</span>
              <!-- 现场在「疑似重复扫」那一屏确认过「确实是另一笔」的记录(2026-09-17)。
                   原因挂 title:事后分辨「真的两批」还是「手滑确认」就靠它 -->
              <span
                v-if="row.force_reason"
                class="chip warn"
                :title="`现场确认再记一笔:${row.force_reason}`"
              >
                再记
              </span>
            </template>
          </el-table-column>

          <!-- 不良只存本地不进领星,现场只填不查 —— 后台是唯一看得到它的地方 -->
          <el-table-column label="不良" width="78" align="right">
            <template #default="{ row }">
              <span v-if="row.bad_num > 0" class="mono bad">
                {{ row.bad_num }}
              </span>
              <span v-else class="mono faint">0</span>
            </template>
          </el-table-column>

          <el-table-column label="领星入库单" min-width="200">
            <template #default="{ row }">
              <div v-if="offlineCompleted(row)">
                <StatusBadge tone="neutral">已在领星处理</StatusBadge>
                <p class="offline-meta">
                  {{ offlineCompleted(row).by_name || "—" }} ·
                  {{ fmtTime(offlineCompleted(row).at) }}
                </p>
              </div>
              <span v-else-if="row.lingxing_order_sn" class="mono">
                {{ row.lingxing_order_sn }}
              </span>
              <!-- 报错时把报上去的两个 id 挂在 title 上:领星只回一句「内部错误」,
                   排查第一步就是确认仓库/供应商传的是不是对的 -->
              <span
                v-else
                :class="['chip', lingxingTone(row)]"
                :title="`仓库 wid=${row.wid ?? '—'} · 供应商 supplier_id=${row.supplier_id ?? '—'}`"
              >
                {{ lingxingText(row) }}
              </span>
            </template>
          </el-table-column>

          <el-table-column label="操作人" width="90">
            <template #default="{ row }">
              {{ row.operator_name || "—" }}
            </template>
          </el-table-column>

          <!-- 160:「2026-08-15 13:47」等宽 16 字符 + 单元格内边距,140 会被截 -->
          <el-table-column label="入库时间" width="160">
            <template #default="{ row }">
              <span class="mono faint">{{ fmtTime(row.created_at) }}</span>
            </template>
          </el-table-column>

          <el-table-column label="操作" width="110" fixed="right">
            <template #default="{ row }">
              <div class="record-actions">
                <el-button
                  v-if="row.kind === 'combo' || offlineCompleted(row)"
                  text
                  class="child-action"
                  :aria-expanded="expandedRecordIds.includes(row.id)"
                  :aria-controls="
                    expandedRecordIds.includes(row.id)
                      ? `inbound-children-${row.id}`
                      : undefined
                  "
                  @click="toggleRecordDetails(row)"
                >
                  {{ offlineCompleted(row) ? "处理记录" : "子件明细" }}
                </el-button>
                <el-button
                  v-if="canCompleteOffline(row)"
                  text
                  class="child-action"
                  :disabled="loading || retrying === row.id"
                  @click="openOfflineCompletion(row)"
                >
                  已在领星处理
                </el-button>
                <el-button
                  v-if="!row.lingxing_order_sn && !offlineCompleted(row)"
                  text
                  class="child-action"
                  :loading="retrying === row.id"
                  :disabled="retryBlocked(row) || loading"
                  :title="
                    retryBlocked(row)
                      ? '本笔已暂停重推；已在领星完成时可确认处理结果'
                      : undefined
                  "
                  @click="retryPush(row)"
                >
                  重推
                </el-button>
                <span
                  v-else-if="row.kind !== 'combo' && !offlineCompleted(row)"
                  class="faint"
                  >—</span
                >
              </div>
            </template>
          </el-table-column>

          <template #empty>
            <!-- 不用共享 EmptyState:它是给窄面板设计的(32px 图标 / 14px 字 / 自带承载面),
                 嵌在整张表的空白里又小又是框中框。icon 必须是已 addIcon 过的 token。 -->
            <div v-if="isEmpty" class="ib-empty">
              <IconifyIconOffline icon="ph/tray" />
              <span>没有符合条件的入库记录</span>
            </div>
          </template>
        </el-table>
      </div>

      <div class="ib-pager">
        <el-pagination
          v-model:current-page="page"
          v-model:page-size="pageSize"
          :page-count="pageCount"
          :page-sizes="[20, 50, 100]"
          layout="sizes, prev, pager, next"
          background
          @current-change="load"
          @size-change="search"
        />
      </div>
    </template>

    <!-- ---------------- ③ 加工单 ---------------- -->
    <template v-else>
      <div class="po-note">
        <IconifyIconOffline icon="ph/hourglass-medium" />
        <p>
          <b>「待创建」= 子件已入库,等人去领星把加工单生成出来。</b>
          子件一入库就被加工计划锁住了,而领星的建单接口挂不上加工计划 ——
          这一步只能人到 ERP 打开对应的加工计划、点「生成加工单」,
          <b>加工量照「下一步」那一列里的数字填</b
          >(默认带出来的是计划全量,不是这次入库的量)。
          同一计划分笔入库时，每笔分别办理；生成并做完本笔之后回来点「标记完成」。
          网站只记录本笔人工确认，其他笔继续保留；领星库存以领星实际结果为准。
        </p>
      </div>

      <div class="ib-filters">
        <el-select
          v-model="poFilters.status"
          placeholder="全部状态"
          clearable
          style="width: 130px"
          @change="poSearch"
        >
          <el-option
            v-for="s in PROCESS_ORDER_STATUSES"
            :key="s"
            :label="s"
            :value="s"
          />
        </el-select>
        <el-input
          v-model="poFilters.ptpNo"
          placeholder="PTP 单号"
          clearable
          style="width: 170px"
          @keyup.enter="poSearch"
          @clear="poSearch"
        />
        <el-checkbox v-model="poFilters.staleFirst" @change="poSearch">
          最久没动的排最前
        </el-checkbox>
        <el-button @click="poSearch">查询</el-button>
      </div>

      <div class="ib-table-wrap">
        <el-table
          v-loading="poLoading"
          :data="poRows"
          class="ib-table"
          height="100%"
          size="default"
          :show-overflow-tooltip="true"
        >
          <el-table-column label="PTP 单号" min-width="150">
            <template #default="{ row }">
              <span class="mono strong">{{ row.ptp_no || "—" }}</span>
            </template>
          </el-table-column>

          <el-table-column label="组合品 SKU" min-width="170">
            <template #default="{ row }">
              <span class="mono">{{ row.combo_sku || "—" }}</span>
            </template>
          </el-table-column>

          <el-table-column label="对应入库" width="140">
            <template #default="{ row }">
              <span v-if="row.inbound_record_id" class="mono"
                >#{{ row.inbound_record_id }}</span
              >
              <span v-else class="faint">历史未关联</span>
            </template>
          </el-table-column>

          <el-table-column label="加工数量" width="94" align="right">
            <template #default="{ row }">
              <span class="mono strong">{{ row.quantity_num }}</span>
            </template>
          </el-table-column>

          <el-table-column label="状态" width="104">
            <template #default="{ row }">
              <!-- 🔴「待创建」是**待办**不是错误,用琥珀不用红:它现在的含义是
                   「等人去领星生成」,每一条组合品入库都会有,红成一片就没人看了 -->
              <span :class="['chip', row.status === '已完成' ? 'ok' : 'warn']">
                {{ row.status }}
              </span>
            </template>
          </el-table-column>

          <!-- 距上次状态变化多久。「已完成」之外都在等人,越久越该催。 -->
          <el-table-column label="停留时长" width="120">
            <template #default="{ row }">
              <span :class="['chip', waitedTone(row)]">
                {{ waitedText(row) }}
              </span>
            </template>
          </el-table-column>

          <el-table-column label="最近更新" width="160">
            <template #default="{ row }">
              <span class="mono faint">{{ fmtTime(row.updated_at) }}</span>
            </template>
          </el-table-column>

          <!-- 🔴 这一列装的是**给人照着做的提示**(PTP 号 + 加工量都在里面),
               不再是领星的返回。min-width 给足,截断了就失去意义。 -->
          <el-table-column label="下一步" min-width="330">
            <template #default="{ row }">
              <span v-if="row.status === '已完成'">
                人工确认已办理<span v-if="row.lingxing?.done_by">
                  · {{ row.lingxing.done_by }}</span
                >
                <span v-if="row.lingxing?.done_at">
                  · {{ fmtTime(row.lingxing.done_at) }}</span
                >
              </span>
              <span
                v-else-if="row.lingxing?.msg"
                :class="{ bad: row.lingxing?.ok === false }"
              >
                {{ row.lingxing.msg }}
              </span>
              <span v-else class="faint">—</span>
            </template>
          </el-table-column>

          <el-table-column label="操作" width="130" fixed="right">
            <template #default="{ row }">
              <el-button
                v-if="row.status !== '已完成'"
                text
                class="child-action"
                :loading="poCompletingId === row.id"
                :disabled="poCompletingId !== null"
                @click="finishProcessOrder(row)"
                >标记完成</el-button
              >
              <span v-else class="faint">本笔已办</span>
            </template>
          </el-table-column>

          <template #empty>
            <div v-if="poIsEmpty" class="ib-empty">
              <IconifyIconOffline icon="ph/hourglass-medium" />
              <span>没有符合条件的加工单</span>
            </div>
          </template>
        </el-table>
      </div>

      <div class="ib-pager">
        <el-pagination
          v-model:current-page="poPage"
          v-model:page-size="poPageSize"
          :page-count="poPageCount"
          :page-sizes="[20, 50, 100]"
          layout="sizes, prev, pager, next"
          background
          @current-change="loadProcessOrders"
          @size-change="poSearch"
        />
      </div>
    </template>

    <!-- ---------------- ② 货架档案 ---------------- -->
    <!-- ---------------- ③ 数量核对 ---------------- -->
    <template v-if="view === 'reconcile'">
      <div class="ib-filters">
        <el-date-picker
          v-model="rcDateRange"
          style="--el-date-editor-daterange-width: 228px; width: 228px"
          type="daterange"
          value-format="YYYY-MM-DD"
          start-placeholder="起始日"
          end-placeholder="结束日"
          range-separator="~"
          :clearable="true"
          @change="rcSearch"
        />
        <!-- 「算不出来」的行也会留下 —— 那本身就是要人去看的情况,不是噪音 -->
        <el-checkbox v-model="rcOnlyDiff" @change="rcSearch">
          只看对不平的
        </el-checkbox>
        <el-button @click="rcSearch">查询</el-button>
      </div>

      <div class="ib-table-wrap">
        <el-table
          v-loading="rcLoading"
          :data="rcRows"
          class="ib-table"
          height="100%"
          size="default"
          :show-overflow-tooltip="true"
        >
          <el-table-column label="SKU" min-width="180">
            <template #default="{ row }">
              <span v-if="row.sku" class="mono">{{ row.sku }}</span>
              <span v-else class="warn">未取到 SKU</span>
              <span v-if="row.kind === 'combo'" class="chip ok">组合品</span>
            </template>
          </el-table-column>

          <el-table-column label="板号" width="120">
            <template #default="{ row }">
              <span v-if="row.board_no" class="mono">{{ row.board_no }}</span>
              <span v-else class="faint">—</span>
            </template>
          </el-table-column>

          <!-- ① 应做:跨库读 process_plan。那张表每晚 22:00 全量重灌,当天下的计划
               当晚才可见(T+1),所以把同步时间挂在 title 上 -->
          <el-table-column label="应做" width="86" align="right">
            <template #default="{ row }">
              <span
                class="mono"
                :title="
                  row.plan_sync_time
                    ? '业务库同步于 ' + fmtTime(row.plan_sync_time)
                    : '业务库没取到'
                "
              >
                {{ dash(row.plan_sets) }}
              </span>
            </template>
          </el-table-column>

          <!-- ② 应收:实收扣掉「退回供应商 + 报废」后按配比取木桶最小值 -->
          <el-table-column label="应收" width="86" align="right">
            <template #default="{ row }">
              <span class="mono strong">{{ dash(row.expected_sets) }}</span>
            </template>
          </el-table-column>

          <!-- ④ 实入:同一 SKU 分几个货架就是几笔,这里是合计 -->
          <el-table-column label="实入" width="96" align="right">
            <template #default="{ row }">
              <span class="mono strong">{{ row.inbound_sets }}</span>
              <span v-if="row.times > 1" class="faint"> ×{{ row.times }}</span>
            </template>
          </el-table-column>

          <el-table-column label="差额" width="92" align="right">
            <template #default="{ row }">
              <span v-if="row.diff === null" class="faint">—</span>
              <span v-else-if="row.diff === 0" class="mono ok-txt">0</span>
              <span v-else class="mono bad">{{ row.diff }}</span>
            </template>
          </el-table-column>

          <!-- ③ 异常:扣掉的 / 还没结论的。后者**没扣**,只是提醒 -->
          <el-table-column label="异常" min-width="150">
            <template #default="{ row }">
              <span v-if="row.gone_qty" class="chip bad-chip">
                已扣 {{ row.gone_qty }}
              </span>
              <span v-if="row.pending_qty" class="chip warn-chip">
                待定 {{ row.pending_qty }}
              </span>
              <span v-if="!row.gone_qty && !row.pending_qty" class="faint"
                >—</span
              >
            </template>
          </el-table-column>

          <el-table-column label="不良" width="72" align="right">
            <template #default="{ row }">
              <span v-if="row.bad_num > 0" class="mono bad">{{
                row.bad_num
              }}</span>
              <span v-else class="mono faint">0</span>
            </template>
          </el-table-column>

          <el-table-column label="最近入库" width="160">
            <template #default="{ row }">
              <span class="mono faint">{{ fmtTime(row.last_at) }}</span>
            </template>
          </el-table-column>

          <template #empty>
            <div v-if="rcIsEmpty" class="ib-empty">
              <IconifyIconOffline icon="ph/tray" />
              <span>没有符合条件的入库单元</span>
            </div>
          </template>
        </el-table>
      </div>

      <div class="ib-pager">
        <el-button
          :disabled="rcPage === 1 || rcLoading"
          @click="(rcPage--, loadReconcile())"
        >
          上一页
        </el-button>
        <span class="pageno">第 {{ rcPage }} 页</span>
        <el-button
          :disabled="!rcHasMore || rcLoading"
          @click="(rcPage++, loadReconcile())"
        >
          下一页
        </el-button>
      </div>
    </template>

    <el-dialog
      v-model="offlineDialog"
      title="确认已在领星处理"
      width="min(520px, calc(100vw - 24px))"
      append-to-body
      :before-close="closeOfflineCompletion"
      :close-on-click-modal="!offlineSaving"
      :close-on-press-escape="!offlineSaving"
    >
      <div v-if="offlineRecord" class="offline-panel">
        <FactList>
          <FactItem label="本笔货品"
            >#{{ offlineRecord.id }} · {{ offlineRecord.sku || "—" }}</FactItem
          >
          <FactItem label="货架">{{
            offlineRecord.shelf_name || offlineRecord.shelf_code || "—"
          }}</FactItem>
          <FactItem label="本次数量">
            良品 {{ offlineRecord.good_num }} / 不良 {{ offlineRecord.bad_num }}
            {{ offlineRecord.kind === "combo" ? "套" : "件" }}
          </FactItem>
        </FactList>
        <p class="offline-help">
          确认本笔已在领星处理完成后，结束网站本笔待办并停止重推。原记录保留。
        </p>
        <NoticeBar
          v-if="offlineError"
          tone="danger"
          title="处理结果暂未确认"
          :description="offlineError"
        />
      </div>
      <template #footer>
        <el-button
          class="studio-ghost"
          :disabled="offlineSaving"
          @click="offlineDialog = false"
          >取消</el-button
        >
        <el-button
          class="studio-primary"
          :loading="offlineSaving"
          :disabled="offlineSaving"
          @click="saveOfflineCompletion"
          >确认已处理</el-button
        >
      </template>
    </el-dialog>

    <el-dialog
      v-model="shelfDialog"
      title="货架档案"
      width="520px"
      @open="loadShelves"
    >
      <p class="shelf-hint">
        每个货架有一个<b>系统生成的条形码</b>（贴在架子上、现场扫它）和一个<b>名称</b>（给人看的）。<br />
        <b>改名</b
        >：只改名称，条码不变，标签不用重新打印，以前的记录也会自动显示新名称。<br />
        <b>删除</b>：架子上还有货的时候删不掉，要先把货挪走。
      </p>

      <div class="shelf-add">
        <el-input
          v-model="newShelfCode"
          placeholder="新货架名称,如 A-01-3"
          maxlength="64"
          @keyup.enter="addShelf"
        />
        <el-button type="primary" :loading="shelfSaving" @click="addShelf">
          添加
        </el-button>
      </div>

      <div v-if="!shelves.length" class="shelf-empty">
        还没有货架。现场要能扫货架码,至少加一个。
      </div>

      <!-- 打标签:勾了打勾的,一个没勾就打全部 —— 新建一批货架之后最常做的就是全打。
           纸张尺寸就是 PDF 的页面尺寸,填一次记住。 -->
      <div v-if="shelves.length" class="shelf-batch">
        <span class="tip">
          纸张
          <el-input-number
            v-model="paper.w"
            :min="20"
            :max="300"
            :controls="false"
            size="small"
            class="paper-num"
          />
          ×
          <el-input-number
            v-model="paper.h"
            :min="20"
            :max="300"
            :controls="false"
            size="small"
            class="paper-num"
          />
          mm
        </span>
        <!-- 打印在前:装好驱动之后这是日常那条路,下载留给出问题时排查 -->
        <el-button type="primary" :loading="printing" @click="printBatch">
          打印{{ batchScope }} ({{ targetShelves.length }}) 张
        </el-button>
        <el-button plain :loading="downloading" @click="downloadBatch">
          下载{{ batchScope }}
        </el-button>
      </div>
      <p class="shelf-hint tight">
        <b>打印</b>直接调起打印机；<b>下载</b>存成 PDF 留档。<br />
        打出来尺寸不对先查<b>热敏机驱动装没装</b> —— 2026-08-19 那次「打小一号」
        就是驱动的事,装上就正常了。
      </p>

      <!-- 🔴 勾选框必须包在 checkbox-group 里:单个 el-checkbox 的 v-model 只收
           string|number|boolean,绑数组类型就不过 —— 收集成数组是 group 的活 -->
      <el-checkbox-group v-model="pickedShelves">
        <div v-for="row in shelves" :key="row.id" class="shelf-row">
          <template v-if="editingId === row.id">
            <el-input
              v-model="editingName"
              maxlength="64"
              @keyup.enter="saveEdit"
            />
            <el-button :loading="shelfSaving" @click="saveEdit">保存</el-button>
            <el-button text @click="editingId = null">取消</el-button>
          </template>
          <template v-else>
            <!-- 只要勾选框本身,不带文字 —— 名字就在紧邻的那一列,再写一遍是重复 -->
            <el-checkbox :value="row.id" class="shelf-pick" />
            <span class="shelf-name">
              {{ row.name }}
              <b class="shelf-code">{{ row.code }}</b>
            </span>
            <el-button text @click="printShelf(row)">打印</el-button>
            <el-button text @click="startEdit(row)">改名</el-button>
            <el-button text class="bad" @click="removeShelf(row)"
              >删除</el-button
            >
          </template>
        </div>
      </el-checkbox-group>
    </el-dialog>
  </div>
</template>

<style scoped lang="scss">
.record-actions {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 4px;

  :deep(.el-button + .el-button) {
    margin-left: 0;
  }
}

.ib-table :deep(.single-record .el-table__expand-icon) {
  visibility: hidden;
}

.inbound-children {
  padding: 16px 24px;
  font-size: var(--text-reading);
  line-height: 1.65;
  color: var(--ink-body);
  overflow-wrap: anywhere;
}

.child-summary,
.child-heading {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 16px;
  align-items: center;
}

.child-summary {
  margin-bottom: 12px;
}

.inbound-child {
  padding: 14px 0;
  border-top: 1px solid var(--line);

  p {
    margin: 6px 0 0;
  }
}

.child-action {
  color: var(--ink-muted);

  &:hover {
    color: var(--ink-strong);
    background: var(--surface-sunken);
  }
}

.offline-panel {
  display: flex;
  flex-direction: column;
  gap: 16px;
  color: var(--ink-body);
  font-size: var(--text-reading);
  line-height: 1.65;
}

.offline-help,
.offline-meta {
  margin: 6px 0 0;
  color: var(--ink-muted);
  font-size: var(--text-reading);
  line-height: 1.65;
}

.offline-history {
  margin-bottom: 20px;
  overflow-wrap: anywhere;
}

/* 数量核对的三个语义标记。差额 0 用绿色是**唯一**给正常值上色的地方 ——
   这一列人是扫着看的,对平了要一眼过掉,不平的才停下来。 */
.ok-txt {
  color: var(--success);
}

.bad-chip {
  color: var(--danger);
  background: color-mix(in srgb, var(--danger) 12%, transparent);
}

.warn-chip {
  color: var(--warning);
  background: color-mix(in srgb, var(--warning) 16%, transparent);
}

/* 整页占满可视区,表格吃掉剩余高度 —— 数据多少都不改变版面,分页永远在右下角。
   112px 是门户顶栏 + 标签页的高度,与收货记录页同口径。 */
.ib-page {
  display: flex;
  flex-direction: column;
  height: calc(100vh - 112px);
  min-height: 420px;

  :deep(.pph-actions) {
    flex-wrap: wrap;
    max-width: 100%;
  }
}

/* 筛选靠左紧凑排,每项定宽、不给 flex-grow —— 撑满一行只会让眼睛横向跑很远 */
.ib-filters {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 12px;
  align-items: center;
  justify-content: flex-start;
  margin-bottom: 12px;

  > * {
    flex: 0 0 auto;
  }
}

/* flex 子项要能收缩,min-height:0 不能省,否则表格撑破容器把分页顶出屏幕 */
.ib-table-wrap {
  flex: 1;
  min-height: 0;
}

/* STYLE.md §5.3:表格正文不低于 13.5px */
.ib-table {
  height: 100%;
  font-size: 13.5px;

  :deep(.el-table__cell) {
    padding: 9px 0;
  }

  /* 空态:整张表的空白很大,图标和字都要撑得住,否则像坏了 */
  .ib-empty {
    display: flex;
    flex-direction: column;
    gap: 16px;
    align-items: center;
    padding: 72px 16px;
    font-size: 17px;
    color: var(--ink-muted);

    :deep(svg) {
      width: 88px;
      height: 88px;
      color: var(--ink-ghost);
    }
  }
}

.ib-pager {
  display: flex;
  flex: 0 0 auto;
  justify-content: flex-end;
  padding-top: 12px;
}

/* ---- 加工单的说明条:这个中间态必须解释清楚,不然没人知道该去 ERP 点什么 ---- */
.po-note {
  display: flex;
  gap: 10px;
  align-items: flex-start;
  margin-bottom: 12px;
  padding: 10px 14px;
  font-size: 13.5px;
  line-height: 1.65;
  color: var(--ink-body);
  background: color-mix(in srgb, var(--warning) 8%, var(--surface-panel));
  border: 1px solid color-mix(in srgb, var(--warning) 26%, transparent);
  border-radius: var(--radius-lg);

  p {
    margin: 0;
  }

  :deep(svg) {
    flex: 0 0 auto;
    width: 20px;
    height: 20px;
    margin-top: 2px;
    color: var(--warning);
  }
}

/* ---- 货架档案弹层 ---- */
.shelf-hint {
  margin: 0 0 14px;
  font-size: 13.5px;
  line-height: 1.65;
  color: var(--ink-muted);
}

.shelf-add {
  display: flex;
  gap: 8px;
  margin-bottom: 12px;
}

/* 纸张尺寸的两个小输入框 —— 跟文字排在一行,别撑高整条 */
.paper-num {
  width: 62px;
  margin: 0 2px;
}

/* 只在弹层里紧凑一档:这条提示挨着上面那行,不需要再拉开距离 */
.shelf-hint.tight {
  margin: 6px 0 2px;
}

/* 打标签那一条:纸张设置靠左、按钮靠右 */
.shelf-batch {
  display: flex;
  gap: 8px;
  align-items: center;
  justify-content: space-between;
  padding-bottom: 10px;
  margin-bottom: 4px;
  border-bottom: 1px solid var(--line);

  .tip {
    font-size: 13.5px;
    color: var(--ink-muted);
  }
}

/* 勾选框:压掉 Element 给 label 留的右边距(我们没有 label 文字) */
.shelf-pick {
  flex: none;
  margin-right: 0;
}

.shelf-row {
  display: flex;
  gap: 8px;
  align-items: center;
  padding: 8px 0;
  border-top: 1px solid var(--line);
}

.shelf-name {
  display: flex;
  flex: 1;
  gap: 10px;
  align-items: baseline;
  min-width: 0;
  font-size: 14px;
  color: var(--ink-strong);
  overflow-wrap: anywhere;
}

/* 条形码是次要信息:人认的是名称,码给机器扫 */
.shelf-code {
  flex: none;
  font-family: var(--font-mono);
  font-size: 12.5px;
  font-weight: 400;
  color: var(--ink-muted);
}

.shelf-empty {
  padding: 22px 0;
  font-size: 13.5px;
  color: var(--ink-muted);
  text-align: center;
  border-top: 1px solid var(--line);
}

/* ---- 公共小件 ---- */
.mono {
  font-family: var(--font-mono);
}

.strong {
  font-weight: 600;
  color: var(--ink-strong);
}

.faint {
  color: var(--ink-muted);
}

.bad {
  color: var(--danger);
}

.warn {
  color: var(--warning);
}

/* 组合品有几个子件就可能有几张 PO,一行一个 —— 挤在一行会被 tooltip 截掉 */
.po-lines {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

/* 短状态徽章:语义色只染这一小块,不整列铺色(STYLE.md §5.3) */
.chip {
  display: inline-block;
  padding: 1px 7px;
  font-size: 12.5px;
  line-height: 1.6;
  color: var(--ink-muted);
  white-space: nowrap;
  background: color-mix(in srgb, var(--ink-muted) 10%, transparent);
  border-radius: 999px;

  & + .chip,
  .mono + & {
    margin-left: 6px;
  }

  &.warn {
    color: var(--warning);
    background: color-mix(in srgb, var(--warning) 14%, transparent);
  }

  &.bad {
    color: var(--danger);
    background: color-mix(in srgb, var(--danger) 14%, transparent);
  }

  &.ok {
    color: var(--success);
    background: color-mix(in srgb, var(--success) 14%, transparent);
  }
}
</style>
