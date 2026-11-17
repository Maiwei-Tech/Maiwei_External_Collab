<script setup lang="ts">
/**
 * FBA 补货入仓工作台。
 *
 * 信息结构照搬 `D:\amz_hijacker` 的原页面(运营天天在用的那个),只把视觉换成门户语言:
 *   审批编号(必填) + 发货计划 → 读取并预览 → 选发货地址 / 对照固定规则
 *   → 勾选确认 → 开始规划(免费) → 复核方案 → 确认创建(花钱) → 取箱标 → 发审批评论
 *
 * ★ 「固定规则」那一栏不是装饰。它写明本工具**不会**替人做哪些决定(只接受费用为 0 的
 *   入仓方案、只用非 Amazon 合作承运人的 SPD……),运营靠它判断「这票货能不能用它发」。
 * ★ 「运行日志」也是原版就有的:规划一次要跑十几个 Amazon 调用、最坏十几分钟,只显示
 *   一行「正在处理」的话,运营分不清是卡住了还是在正常走。
 * ★ 审批编号**必填**:每票货的箱标最后都要发到对应审批,建单时不绑定,到发箱标那步
 *   就只能靠人回忆是哪一单。
 * ★ 管理员可以填**别人发起**的审批(后端 `_as_admin`,2026-09-10),普通员工照旧只能用自己的。
 */
import {
  computed,
  nextTick,
  onActivated,
  onBeforeUnmount,
  onMounted,
  reactive,
  ref,
  watch
} from "vue";
import { useRoute } from "vue-router";
import { useUserStoreHook } from "@/store/modules/user";
import { manualPlanningBlocked, runState } from "./run-state";
import { ElMessage, ElMessageBox } from "element-plus";
import PageHeader from "@/components/portal/PageHeader.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import CatalogIssues from "./CatalogIssues.vue";
import {
  abandonRun,
  checkCatalog,
  confirmRun,
  createManualAddress,
  createRun,
  downloadLabel,
  getRun,
  listAddresses,
  listApprovals,
  listFeishuComments,
  listRuns,
  listRunHistory,
  previewFeishuComment,
  previewPlan,
  replanRun,
  sendFeishuComment,
  type FbaAddress,
  type FbaApproval,
  type FbaCatalogCheck,
  type FbaCommentInfo,
  type FbaPreviewResponse,
  type FbaRun,
  type FbaRunEvent
} from "@/api/fba-inbound";
import {
  listVendors,
  retryInvoice,
  type InvoiceRun,
  type InvoiceVendor
} from "@/api/fba-invoice";

defineOptions({ name: "FbaInbound" });

/** 原版「固定规则」原文,一条不改 —— 这是运营判断「能不能用这个工具发」的依据。 */
const FIXED_RULES = [
  "实际发货数",
  "卖家贴标，默认无需预处理",
  "标准包装方式，一个组",
  "只接受费用为 0 的入仓方案",
  "统一使用非 Amazon 合作承运人小包裹快递（SPD）",
  "空运 15 天、卡航 36 天、海运 60 天（自然日）",
  "A4 每页一个箱标",
  "不提交追踪详情"
];

const TRANSPORT_LABEL: Record<string, string> = {
  AIR: "空运",
  TRUCK: "卡航",
  SEA: "海运"
};
const SOURCE_LABEL: Record<string, string> = {
  amazon: "Amazon 历史地址",
  lingxing: "领星地址",
  manual: "手工地址"
};
const isAdmin = computed(() => useUserStoreHook().roles?.includes("admin"));

const file = ref<File | null>(null);
const preview = ref<FbaPreviewResponse | null>(null);
const approvals = ref<FbaApproval[]>([]);
const addresses = ref<FbaAddress[]>([]);
const addressWarnings = ref<string[]>([]);
const addressLoaded = ref(false);
const addressSource = ref<string>("");
const addressRefreshedAt = ref<string | null>(null);
const runs = ref<FbaRun[]>([]);
const activeRun = ref<FbaRun | null>(null);
let runRequest = 0;
let previewRequest = 0;
let addressRequest = 0;
const dragging = ref(false);

const loading = reactive({
  preview: false,
  submit: false,
  runs: false,
  confirm: false,
  abandon: false,
  replan: false,
  comment: false,
  invoiceRetry: false,
  address: false,
  addresses: false,
  catalog: false
});

const form = reactive({
  serialNumber: "",
  addressKey: "",
  confirmed: false,
  /** 服务商发票联动:默认勾上;箱标发到审批后自动做,做完贴回同一张审批 */
  generateInvoice: true,
  invoiceVendor: ""
});

const invoiceVendors = ref<InvoiceVendor[]>([]);
const INVOICE_STATUS: Record<string, string> = {
  QUEUED: "排队中",
  RUNNING: "生成中",
  DONE: "已完成",
  FAILED: "已失败",
  WAITING_DATA: "等待补资料"
};

function invoiceTone(inv: InvoiceRun): string {
  if (inv.status === "DONE")
    return inv.missingHs || inv.missingImages ? "warn" : "ok";
  if (inv.status === "FAILED") return "bad";
  if (inv.status === "WAITING_DATA") return "warn";
  return "run";
}

function invoiceVendorName(key: string | null): string {
  return invoiceVendors.value.find(v => v.key === key)?.display || key || "";
}

async function loadInvoiceVendors() {
  try {
    invoiceVendors.value = (await listVendors()).items;
  } catch {
    // 服务商清单拉不到不影响建货件;发票那一步会自己报
  }
}

/** 有发票在排队 / 生成中,也要继续轮询 —— 它是箱标发出去之后才开始的,那时货件早就 COMPLETED 了。 */
const invoiceBusy = computed(() =>
  runs.value.some(
    r => r.invoice && ["QUEUED", "RUNNING", "WAITING_DATA"].includes(r.invoice.status)
  )
);

const commentSerial = computed(() => activeRun.value?.serialNumber || "");
const commentAllowFinished = ref(false);
const commentInfo = ref<FbaCommentInfo | null>(null);
/** 这票货已经发过的箱标评论(GET /runs/{id}/feishu-comment)。有就把「发送」置成「已发送」——
 *  原来按钮只看有没有审批号,刚发完、刷新后都还是蓝色可点(2026-09-14 用户提的)。 */
const commentHistory = ref<
  { serialNumber: string; commentId: string; postedAt: string }[]
>([]);
const commentPosted = computed(
  () =>
    commentHistory.value.length > 0 ||
    !!commentInfo.value?.posted ||
    !!commentInfo.value?.alreadyPosted
);
const commentPostedAt = computed(
  () => commentHistory.value[0]?.postedAt || commentInfo.value?.postedAt || ""
);
// 同一条门户记录可以重新规划；只读当前货件的箱标发送状态。
const labelAttempt = computed(() => {
  const run = activeRun.value;
  return run?.status === "COMPLETED" && run.labelCount
    ? `${run.id}/${run.attemptCount}/${run.shipmentConfirmationIds.join(",")}`
    : "";
});
watch(labelAttempt, async (key, _previous, onCleanup) => {
  commentInfo.value = null;
  commentHistory.value = [];
  commentAllowFinished.value = false;
  if (!key || !activeRun.value) return;
  let current = true;
  onCleanup(() => { current = false; });
  try {
    const history = await listFeishuComments(activeRun.value.id);
    if (current) commentHistory.value = history.items;
  } catch {
    // 服务端发送时会再次核对这份 PDF 是否已经发过。
  }
}, { flush: "sync" });

const showManualAddress = ref(false);
const manual = reactive({
  aliasName: "",
  senderName: "",
  countryCode: "CN",
  province: "",
  city: "",
  region: "",
  streetDetail1: "",
  streetDetail2: "",
  zipCode: "",
  phone: "",
  isDefault: false
});

/** 运行日志:规划要跑十几分钟,只显示一行「正在处理」运营分不清是不是卡住了。 */
type LogLine = {
  /** 毫秒时间戳,和服务端日志合并排序用 */
  at: number;
  time: string;
  text: string;
  kind: FbaRunEvent["kind"];
};
/** 浏览器本地的提示行,**按货件分开放**:key = run.id;0 = 还没提交的新计划(读文件 / 读地址)。
 *  ★ 真正的过程日志(规划 / 确认 / 箱标评论 / 发票)在服务端 `run.events` 里 —— 刷新页面、换记录都还在;
 *    这里只放服务端不知道的事(读文件、读地址、接口报错)。原来所有货件共用一个数组,
 *    切换记录会把日志串起来,刷新就全没了(2026-09-14 用户提的)。 */
const localLogs = ref<Record<number, LogLine[]>>({});
const logBox = ref<HTMLElement | null>(null);
const runCard = ref<HTMLElement | null>(null);
const lastLogged: Record<number, string> = {};

/** 新行进来时贴着底看最新的。
 * ★ 但只在用户本来就停在底部时才滚 —— 他要是往上翻着读某一条,
 *   每来一行就把他拽回底部,那条就永远读不完。 */
function scrollLogToBottom() {
  const box = logBox.value;
  if (!box) return;
  const nearBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 40;
  if (!nearBottom) return;
  void nextTick(() => {
    if (logBox.value) logBox.value.scrollTop = logBox.value.scrollHeight;
  });
}

function logKey(): number {
  return activeRun.value?.id ?? 0;
}
function fmtTime(d: Date): string {
  const pad = (n: number) => String(n).padStart(2, "0");
  const hms = `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
  const today = new Date();
  const sameDay =
    d.getFullYear() === today.getFullYear() &&
    d.getMonth() === today.getMonth() &&
    d.getDate() === today.getDate();
  return sameDay ? hms : `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${hms}`;
}
/** 本地行的时间戳要加的偏移(毫秒),让它们和服务端日志走同一个钟。第一次提交成功时算出来,见 submit()。 */
let clockShiftMs = 0;
function pushLog(
  text: string,
  kind: LogLine["kind"] = "info",
  key: number = logKey()
) {
  if (!text || text === lastLogged[key]) return;
  lastLogged[key] = text;
  const at = Date.now() + clockShiftMs;
  const lines = localLogs.value[key] ?? (localLogs.value[key] = []);
  lines.push({ at, time: fmtTime(new Date(at)), text, kind });
  if (lines.length > 200) lines.shift();
  scrollLogToBottom();
}
/** 服务端持久化的日志(详情接口的 `events`)。老记录没有这东西,那就退回下面那个按状态现推的 watch。
 *
 *  🔴 **服务端已经记的事,前端不要再 pushLog 一遍**(2026-09-17 踩过):本地那条的时间戳是
 *  「HTTP 响应回来的时刻」,服务端那条是「动作发生的时刻」,合并排序后本地的排在后面 ——
 *  于是「失败」红字之后又冒出一条「重新规划」黄字,运营分不清到底停了没有。那次 replan 的
 *  响应比后台任务结束还晚 9 秒,看着就像失败后自己又启动了一轮。
 *  本地只留服务端不知道的:读文件、读地址、接口报错。点击的即时反馈靠按钮 loading 态。 */
const serverLogs = computed<LogLine[]>(() =>
  (activeRun.value?.events ?? []).map(e => {
    const d = e.at ? new Date(e.at.replace(" ", "T")) : new Date(0);
    return {
      at: d.getTime(),
      time: e.at ? fmtTime(d) : "--:--:--",
      text: e.text,
      kind: e.kind
    };
  })
);
const currentRunError = computed(() =>
  activeRun.value ? runState(activeRun.value).error || "" : ""
);
const displayLogs = computed(() =>
  [...serverLogs.value, ...(localLogs.value[logKey()] ?? [])]
    .sort((a, b) => a.at - b.at)
    .map(line => ({
      ...line,
      repeatedError:
        line.kind === "error" &&
        !!currentRunError.value &&
        line.text.trim() === currentRunError.value.trim()
    }))
);

/** 只清本地提示行;服务端那份是记录的一部分,不给清。 */
function clearLog() {
  localLogs.value[logKey()] = [];
  delete lastLogged[logKey()];
}

let poller: number | null = null;

const plan = computed(() => preview.value?.plan ?? null);

/** 地址单选的 value 是 "source:id" —— 三个来源的 id 空间不同,不能只用 id。 */
/** 建货件前的商品资料体检:哪些 SKU 在 Amazon 上没填「包装后」的尺寸 / 重量。
 *  ★ 缺了 Amazon 会把整个入仓计划打成 ERRORED,而且只说「共 N 处」不说是哪几个 ——
 *    2026-09-17 DEMO-DFFB-UK 那票 29 个 SKU 缺 3 个,运营拿到报错完全无从下手。
 *  ★ 单独调、不拖慢预览(和发货地址一个道理:预览是本地解析毫秒级,这个要问 Amazon 几秒)。
 *  ★ 查出缺的就拦住「开始规划」,查的那几秒也拦(见 canSubmit):原来只是黄字提醒,2026-09-20 DEMO-3E84-AU
 *    体检还没回来运营就点了提交,Amazon 照拒,白失败一次 —— 提醒等于没提。 */
const catalogCheck = ref<FbaCatalogCheck | null>(null);
const catalogNotice = ref("");
const catalogDrawerOpen = ref(false);
let catalogRequest = 0;

function resetCatalogCheck() {
  catalogRequest++;
  catalogCheck.value = null;
  catalogNotice.value = "";
  catalogDrawerOpen.value = false;
  loading.catalog = false;
}

async function runCatalogCheck(f: File) {
  const request = ++catalogRequest;
  loading.catalog = true;
  catalogNotice.value = "";
  try {
    const result = await checkCatalog(f, form.serialNumber.trim());
    if (request !== catalogRequest) return;
    if (result.checked) {
      catalogCheck.value = result;
    } else {
      // 复查没成功不能清掉已知缺项、错误解锁提交。
      catalogNotice.value = result.note || "本次未能完成检查，请稍后重新检查。";
    }
  } catch {
    if (request === catalogRequest)
      catalogNotice.value = "本次检查失败，请稍后重新检查。";
  } finally {
    if (request === catalogRequest) loading.catalog = false;
  }
}

function recheckCatalog() {
  if (file.value && plan.value && !loading.catalog && !loading.preview && !loading.submit)
    void runCatalogCheck(file.value);
}

/** 体检查出缺包装资料的商品数。查到了就不让提交 —— 提了 Amazon 也必拒,白失败一次;
 *  没查成(checked=false)不挡:Amazon 那边真缺会在规划时报错,不会漏。 */
const catalogIssueCount = computed(() =>
  catalogCheck.value?.checked ? catalogCheck.value.issues.length : 0
);

const addressOptions = computed(() =>
  addresses.value.map(a => ({ key: `${a.source}:${a.id}`, address: a }))
);

// 原版预览只要文件(它连审批编号都不发给后端),编号是在「开始规划」时才校验。
const canPreview = computed(() => !!file.value && !loading.preview);
const canSubmit = computed(
  () =>
    !!file.value &&
    !!plan.value &&
    !manualPlanningBlocked(preview.value?.existingRun) &&
    !loading.catalog &&
    !catalogIssueCount.value &&
    !!form.addressKey &&
    !!form.serialNumber.trim() &&
    (!form.generateInvoice || !!form.invoiceVendor) &&
    form.confirmed &&
    !loading.submit
);

/** 「开始规划」点不了时,说清还差哪一样。
 *  ★ 原来只把按钮置灰、一句话不说,运营只能自己一项项回头找(2026-09-16 用户提的:
 *    没填审批编号时按钮就是灰的,没有任何提示)。
 *  ★ 顺序按页面从上往下排,一次只报第一个缺的 —— 报一串反而看不出先干哪个。 */
const submitBlockedBy = computed(() => {
  if (loading.submit) return "";
  if (!file.value && !form.serialNumber && activeRun.value?.status === "AWAITING_CONFIRMATION" &&
      activeRun.value.proposal && !activeRun.value.automationJob?.locked)
    return "已有待确认方案，可在下方核对后点击「确认创建货件」。";
  if (!form.serialNumber.trim()) return "还差飞书审批编号";
  if (!file.value) return "还差发货计划 Excel";
  if (!plan.value) return "先点「读取并预览」";
  if (manualPlanningBlocked(preview.value?.existingRun))
    return "这票货已交给自动服务，请管理员从原自动任务查看或恢复，不能在这里重新规划";
  if (loading.catalog) return "正在核对商品包装资料,几秒钟";
  if (catalogIssueCount.value)
    return `请先处理上方 ${catalogIssueCount.value} 个商品的缺失资料，再点「重新检查商品资料」`;
  if (!form.addressKey) return "还差发货地址";
  if (form.generateInvoice && !form.invoiceVendor) return "还差发票服务商";
  if (!form.confirmed) return "勾上左边的核对确认";
  return "";
});

/** 选中的那条发货地址有没有毛病。有就在提交区标出来 —— 不禁用按钮:
 *  校验是规则判的,万一真有特殊情况,拦死了运营就发不了货。 */
const selectedAddressIssues = computed<string[]>(() => {
  const picked = addressOptions.value.find(o => o.key === form.addressKey);
  return picked?.address.issues ?? [];
});

const liveRuns = computed(() =>
  runs.value.filter(r => runState(r).poll)
);
const historyItems = ref<FbaRun[]>([]);
const historyPage = ref(1);
const historyPageSize = ref(10);
const historyTotal = ref(0);
const historySearch = ref("");
const historyKeyword = ref("");
let historyRequest = 0;
function searchHistory() {
  historyKeyword.value = historySearch.value.trim();
  historyPage.value = 1;
  void refreshRuns();
}
function changeHistorySize() {
  historyPage.value = 1;
  void refreshRuns();
}


function statusTone(run: FbaRun): string {
  return runState(run).tone;
}
function statusText(run: FbaRun): string {
  return runState(run).label;
}
/** 地址副行:只放主行没说过的部分。
 *
 * ★ 后端的 `display` 是「别名｜发件人｜地址」,主行已经显示了别名,直接用它会把
 *   别名重复一遍。
 * ★ 光去掉别名还不够:Amazon 来源的别名是 `公司 · 城市`(见 addresses.py 的
 *   `_alias()`),而 `senderName` 就是那个公司 —— 副行再念一次发件人还是重复。
 *   所以只有当别名里**没有**发件人时才带上它(领星/手工地址的别名是「河北仓」
 *   这种,和公司名不一样,那时发件人是有信息量的)。 */
function addressLine(a: FbaAddress): string {
  const location = [
    a.region,
    a.streetDetail1,
    a.streetDetail2,
    a.city,
    a.province,
    a.zipCode,
    a.countryCode
  ]
    .filter(Boolean)
    .join(", ");
  const senderIsRedundant = !a.senderName || a.aliasName.includes(a.senderName);
  return senderIsRedundant
    ? location
    : [a.senderName, location].filter(Boolean).join(" · ");
}

function errText(e: any): string {
  return (
    e?.response?.data?.detail || e?.detail || e?.message || "操作失败,请重试"
  );
}

/** 跟着当前这一单的状态往日志里记 —— 轮询每次回来都过一遍。 */
watch(
  () =>
    activeRun.value &&
    `${activeRun.value.status}|${activeRun.value.step || ""}`,
  () => {
    const run = activeRun.value;
    if (!run) return;
    if (run.automationJob && run.automationJob.status !== "MANUAL_TAKEN_OVER") return;
    if (run.events?.length) return; // 服务端有持久日志的记录,不在浏览器里再推一遍(会重复)
    if (run.step) pushLog(run.step);
    if (run.status === "AWAITING_CONFIRMATION") {
      pushLog("规划完成,等待人工确认。到这里还没有产生任何费用。", "done");
    } else if (run.status === "COMPLETED") {
      pushLog(
        `货件已创建：${run.shipmentConfirmationIds.join("、") || "—"}`,
        "done"
      );
    } else if (run.status === "FAILED" && run.errorMessage) {
      pushLog(run.errorMessage, run.isAbandoned ? "warn" : "error");
    }
  }
);

/** 审批编号的输入提示。
 * ★ **只提示还在进行中(PENDING)的** —— 已经走完的审批不该再往里塞新货件。
 * ★ 只是提示,不是限制:手打一个不在列表里的照样能提交,后端只校验
 *   「是不是你发起的」,不卡状态。 */
function suggestApprovals(query: string, cb: (items: FbaApproval[]) => void) {
  const q = (query || "").trim().toLowerCase();
  const hit = q
    ? approvals.value.filter(
        a =>
          a.serialNumber.toLowerCase().includes(q) ||
          (a.deliveryStore || "").toLowerCase().includes(q)
      )
    : approvals.value;
  cb(hit.slice(0, 20));
}

async function loadApprovals() {
  try {
    // onlyLive:后端按 status = 'PENDING' 过滤,已完结的根本不返回
    approvals.value = (
      await listApprovals({ limit: 50, onlyLive: true })
    ).items;
  } catch {
    approvals.value = [];
  }
}

function pickFile(event: Event) {
  const input = event.target as HTMLInputElement;
  const chosen = input.files?.[0];
  if (chosen) setFile(chosen);
  input.value = "";
}
function onDrop(event: DragEvent) {
  dragging.value = false;
  const dropped = event.dataTransfer?.files?.[0];
  if (dropped) setFile(dropped);
}
function setFile(chosen: File) {
  if (!/\.(xlsx|xls)$/i.test(chosen.name)) {
    ElMessage.warning("请上传 Excel 发货计划表(.xlsx 或 .xls)");
    return;
  }
  file.value = chosen;
  resetPreview();
}
function resetPreview() {
  previewRequest++;
  addressRequest++;
  loading.preview = false;
  loading.addresses = false;
  resetCatalogCheck();
  preview.value = null;
  addresses.value = [];
  addressWarnings.value = [];
  addressLoaded.value = false;
  form.addressKey = "";
  form.invoiceVendor = "";
  form.confirmed = false;
}
/** 提交成功后把第 1 步的填写区清干净,下一票从头填。
 *  ★ 审批号也要清:一票货对一张审批,不该复用。留着它的话,接着传下一票的计划表、
 *    眼睛盯着文件区没看上面,点下去新货件就挂到上一票的审批号上了 —— 后端只校验
 *    「这张审批是不是你发起的」,不校验店铺对不对得上,这一步拦不住;要等发箱标评论时
 *    才提示「审批上的店铺和这票货对不上」,那时候货件已经建好了(2026-09-15 用户提的)。
 *  ★ 不影响发箱标评论:那一步用的是 commentSerial,openRun() 从记录自己的 serialNumber 取,
 *    和这个输入框是两个变量。 */
function clearFile() {
  file.value = null;
  resetPreview();
  form.serialNumber = "";
}

async function doPreview() {
  if (!file.value) return;
  const request = ++previewRequest;
  resetCatalogCheck();
  loading.preview = true;
  try {
    // 解析计划并补取审批服务商，不调用 Amazon。
    const data = await previewPlan(file.value, form.serialNumber.trim());
    if (request !== previewRequest) return;
    preview.value = data;
    // 换了文件 = 新的一票:把上一单的卡片、评论状态和本地日志收起来,从头开始。
    // 原来上一单一直挂着,新文件的「已读取」行接在它的日志后面(2026-09-14 用户提的)。
    runRequest++;
    activeRun.value = null;
    commentInfo.value = null;
    commentHistory.value = [];
    localLogs.value[0] = [];
    delete lastLogged[0];
    // 新一票重新识别，清空上一票的选择，避免误用服务商。
    form.invoiceVendor = data.guessedInvoiceVendor || "";
    pushLog(
      `已读取 ${data.plan.shopName} · ${data.plan.totalActualQuantity} 件 / ${data.plan.boxCount} 箱`,
      "done"
    );
    data.plan.warnings.forEach(w => pushLog(w, "warn"));
    if (manualPlanningBlocked(data.existingRun)) {
      await openRun(data.existingRun!.id);
      return;
    }
    // 地址单独取:它要问 Amazon 要历史入仓计划,慢几秒,不能拖着预览一起等。
    void loadAddressesFor(data.plan.shopName);
    // 商品资料体检同理,要问 Amazon 目录
    if (file.value) void runCatalogCheck(file.value);
  } catch (e) {
    if (request !== previewRequest) return;
    ElMessage.error(errText(e));
    pushLog(errText(e), "error");
  } finally {
    if (request === previewRequest) loading.preview = false;
  }
}

async function loadAddressesFor(shopName: string, refresh = false) {
  const request = ++addressRequest;
  loading.addresses = true;
  addressLoaded.value = false;
  addresses.value = [];
  addressWarnings.value = [];
  form.addressKey = "";
  try {
    const data = await listAddresses(shopName, refresh);
    if (request !== addressRequest) return;
    addresses.value = data.items;
    addressWarnings.value = data.warnings;
    addressSource.value = data.source;
    addressRefreshedAt.value = data.refreshedAt;
    // ★ 默认选中跳过有毛病的:同一家店可能既有 Amazon 历史地址又有领星地址,
    //   领星那条国家填错(2026-09-17 DEMO-92E8-AU)时别默认选它,自动落到干净的那条。
    //   全都有毛病才退回原来的规则,让人自己看着办。
    const clean = data.items.filter(a => !(a.issues?.length ?? 0));
    const pool = clean.length ? clean : data.items;
    const fallback = pool.find(a => a.isDefault) ?? pool[0];
    form.addressKey = fallback ? `${fallback.source}:${fallback.id}` : "";
    if (data.items.length) {
      const from =
        data.source === "cache"
          ? "(缓存)"
          : data.source === "stale-cache"
            ? "(旧缓存)"
            : "";
      pushLog(`读到 ${data.items.length} 个可用发货地址${from}`);
    }
    data.warnings.forEach(w => pushLog(w, "warn"));
  } catch (e) {
    if (request !== addressRequest) return;
    addressWarnings.value = [errText(e)];
    pushLog(errText(e), "warn");
  } finally {
    if (request === addressRequest) {
      loading.addresses = false;
      addressLoaded.value = true;
    }
  }
}

async function submit() {
  if (manualPlanningBlocked(preview.value?.existingRun)) return;
  if (!file.value || !form.addressKey) return;
  // 原版的两道前置校验,逐字保留(fba.py:1021-1022)
  const serial = form.serialNumber.trim();
  if (!serial) {
    ElMessage.warning("请填写飞书审批编号——每票货的箱标都要发到对应审批");
    return;
  }
  if (!/^\d{6,20}$/.test(serial)) {
    ElMessage.warning("飞书审批编号应该是一串数字,例如 202608260020");
    return;
  }
  const [source, id] = form.addressKey.split(":");
  loading.submit = true;
  try {
    const res = await createRun({
      file: file.value,
      addressSource: source,
      addressId: Number(id),
      serialNumber: serial,
      generateInvoice: form.generateInvoice,
      invoiceVendor: form.generateInvoice ? form.invoiceVendor : ""
    });
    const receivedAt = Date.now();
    ElMessage.success(
      "已开始规划,这一步不产生费用;上面的填写区已清空,下一票重新填"
    );
    clearFile();
    await Promise.all([refreshRuns(), loadApprovals()]);
    await openRun(res.runId);
    // ★ 浏览器和服务器的钟差几秒是常态:预览阶段的本地行按浏览器时间记,服务端的行按服务器时间记,
    //   直接合并会排成「已提交 10:33:30 → 已读取 10:33:33 → 正在创建入仓计划 10:33:36 → 读到地址
    //   10:33:36」(2026-09-20)。提交是两边都经历的同一件事:本地行都发生在响应回来之前,服务端
    //   第一条也记在响应回来之前 —— 拿两者的差当钟差,本地行整体挪过去(相对间隔不变),
    //   之后的本地行也按这个钟记。
    const serverStamps = (activeRun.value?.events ?? [])
      .map(e => (e.at ? new Date(e.at.replace(" ", "T")).getTime() : NaN))
      .filter(t => !Number.isNaN(t));
    const carried = localLogs.value[0] ?? [];
    if (serverStamps.length) {
      const shift = Math.min(...serverStamps) - receivedAt;
      const delta = shift - clockShiftMs;
      clockShiftMs = shift;
      for (const line of carried) {
        line.at += delta;
        line.time = fmtTime(new Date(line.at));
      }
    }
    localLogs.value[res.runId] = [
      ...carried,
      ...(localLogs.value[res.runId] ?? [])
    ];
    localLogs.value[0] = [];
  } catch (e) {
    ElMessage.error(errText(e));
    pushLog(errText(e), "error");
  } finally {
    loading.submit = false;
  }
}

async function refreshRuns() {
  const request = ++historyRequest;
  loading.runs = true;
  try {
    const [data, history] = await Promise.all([
      listRuns(30),
      listRunHistory({ page: historyPage.value, pageSize: historyPageSize.value, keyword: historyKeyword.value })
    ]);
    if (request !== historyRequest) return;
    historyItems.value = history.items;
    historyTotal.value = history.total;
    historyPage.value = history.page;
    runs.value = data.items;
    if (activeRun.value) {
      const fresh = data.items.find(r => r.id === activeRun.value!.id);
      // 列表项不带 events,别把详情里的持久日志冲掉
      if (fresh) activeRun.value = { ...fresh, events: activeRun.value.events };
    }
  } catch (e) {
    ElMessage.error(errText(e));
  } finally {
    if (request === historyRequest) loading.runs = false;
  }
}

async function openRun(runId: number) {
  const request = ++runRequest;
  if (activeRun.value?.id !== runId) {
    activeRun.value = null;
    commentAllowFinished.value = false;
  }
  try {
    const run = await getRun(runId);
    if (request !== runRequest) return;
    activeRun.value = run;
    // ★ 卡片在第 2 步最底下,而「这份计划已经提交过,点击查看」那条提示在第 1 步,
    //   中间隔着整张商品明细和地址选择 —— 不滚过去,点了就是页面纹丝不动,
    //   看着像坏的(2026-09-16 用户提的)。
    void nextTick(() => {
      runCard.value?.scrollIntoView({ behavior: "smooth", block: "center" });
    });
  } catch (e) {
    if (request === runRequest) ElMessage.error(errText(e));
  }
}

/** 重拉当前这一单的详情(带持久日志)。轮询和右上角「刷新」都用它。 */
async function refreshActive() {
  const current = activeRun.value;
  if (!current) return;
  try {
    const fresh = await getRun(current.id);
    if (activeRun.value?.id === fresh.id) activeRun.value = fresh;
  } catch {
    // 详情刷不到就留着上一次的,下一轮再来
  }
}

/** 右上角「刷新」:记录列表 + 审批提示 + 当前这一单的详情和日志。不清页面上正在填的东西。 */
async function refreshAll() {
  await Promise.all([refreshRuns(), loadApprovals(), refreshActive()]);
}

async function doConfirm(run: FbaRun) {
  const warehouses =
    (run.proposal?.shipments ?? [])
      .map(s => s.destination_warehouse)
      .filter(Boolean)
      .join("、") || "Amazon 指定仓";
  try {
    await ElMessageBox.confirm(
      "确认后 Amazon 会立即创建正式货件,这一步会产生真实费用且无法撤销。\n\n" +
        `店铺：${run.shopName}\n` +
        `数量：${run.totalActualQuantity} 件 / ${run.boxCount} 箱\n` +
        `目的仓：${warehouses}\n` +
        `入仓配置费用：${run.proposal?.placement_fee_total ?? "0"}`,
      "确认创建 FBA 货件",
      {
        confirmButtonText: "确认创建",
        cancelButtonText: "再看看",
        type: "warning"
      }
    );
  } catch {
    return;
  }
  loading.confirm = true;
  try {
    await confirmRun(run.id, run.attemptCount);
    await Promise.all([refreshRuns(), loadApprovals()]);
    await openRun(run.id);
  } catch (e) {
    ElMessage.error(errText(e));
    pushLog(errText(e), "error");
  } finally {
    loading.confirm = false;
  }
}

/** 放弃 / 失败后原样再来一次:同一份计划表、同一个审批号、同一个发货地址。
 *  ★ 运营嫌 Amazon 分的收货仓不好才放弃的,重来时那四样输入一个都没变 —— 原来却要
 *    重填审批号、重传计划表、重选地址、重勾确认走一整遍(2026-09-16 用户提的)。 */
async function doReplan(run: FbaRun) {
  try {
    await ElMessageBox.confirm(
      "会用同一份发货计划和同一个发货地址,再向 Amazon 要一次方案。这一步不产生费用," +
        "Amazon 可能给出和上次不同的收货仓。",
      "重新规划",
      { confirmButtonText: "重新规划", cancelButtonText: "取消" }
    );
  } catch {
    return;
  }
  loading.replan = true;
  try {
    await replanRun(run.id);
    ElMessage.success("已重新开始规划,这一步不产生费用");
    await Promise.all([refreshRuns(), refreshActive()]);
  } catch (e) {
    ElMessage.error(errText(e));
    pushLog(errText(e), "error");
  } finally {
    loading.replan = false;
  }
}

async function doAbandon(run: FbaRun) {
  try {
    await ElMessageBox.confirm(
      "放弃后这份发货计划可以重新规划。Amazon 上留下的入仓计划不占库存,一般不需要处理。",
      "放弃这个方案",
      { confirmButtonText: "放弃方案", cancelButtonText: "取消" }
    );
  } catch {
    return;
  }
  loading.abandon = true;
  try {
    await abandonRun(run.id, run.attemptCount);
    await Promise.all([refreshRuns(), loadApprovals()]);
    await openRun(run.id);
  } catch (e) {
    ElMessage.error(errText(e));
  } finally {
    loading.abandon = false;
  }
}

async function saveLabel(run: FbaRun, index: number) {
  try {
    const blob = await downloadLabel(run.id, index);
    const url = URL.createObjectURL(blob as any);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${run.shipmentConfirmationIds[index] ?? run.shopName}_箱标.pdf`;
    a.click();
    URL.revokeObjectURL(url);
  } catch (e) {
    ElMessage.error(errText(e));
  }
}

async function saveManualAddress() {
  if (!plan.value) return;
  loading.address = true;
  try {
    const created = await createManualAddress({
      shopName: plan.value.shopName,
      aliasName: manual.aliasName,
      senderName: manual.senderName,
      countryCode: manual.countryCode,
      province: manual.province,
      city: manual.city,
      region: manual.region,
      streetDetail1: manual.streetDetail1,
      streetDetail2: manual.streetDetail2,
      zipCode: manual.zipCode,
      phone: manual.phone,
      isDefault: manual.isDefault
    });
    addresses.value = [...addresses.value, created];
    form.addressKey = `${created.source}:${created.id}`;
    showManualAddress.value = false;
    ElMessage.success("地址已保存");
  } catch (e) {
    ElMessage.error(errText(e));
  } finally {
    loading.address = false;
  }
}

async function doPreviewComment(run: FbaRun) {
  if (!commentSerial.value) return;
  const request = runRequest;
  const key = labelAttempt.value;
  loading.comment = true;
  commentInfo.value = null;
  try {
    const info = await previewFeishuComment(
      run.id,
      commentSerial.value,
      commentAllowFinished.value
    );
    if (request === runRequest && labelAttempt.value === key) commentInfo.value = info;
  } catch (e) {
    ElMessage.error(errText(e));
  } finally {
    loading.comment = false;
  }
}

async function doSendComment(run: FbaRun, invoiceOnly = false) {
  const request = runRequest;
  const key = labelAttempt.value;
  const serial = run.serialNumber;
  const allowFinished = commentAllowFinished.value;
  if (!serial) return;
  try {
    await ElMessageBox.confirm(
      invoiceOnly
        ? `为货件 ${run.shipmentConfirmationIds.join("、")} 生成服务商发票，完成后贴回审批 ${serial}。`
        : `会往审批 ${serial} 里发一条评论并附上箱标 PDF。同一份箱标不会重复发送。`,
      invoiceOnly ? "补生成服务商发票" : "发送到飞书审批",
      { confirmButtonText: invoiceOnly ? "补生成" : "发送", cancelButtonText: "取消" }
    );
  } catch {
    return;
  }
  if (request !== runRequest || activeRun.value?.attemptCount !== run.attemptCount) return;
  loading.comment = true;
  try {
    const info = await sendFeishuComment(
      run.id,
      serial,
      allowFinished,
      run.attemptCount,
      invoiceOnly
    );
    if (request !== runRequest || key !== labelAttempt.value) return;
    commentInfo.value = info;
    if (info.posted) {
      commentHistory.value = [
        {
          serialNumber: info.serialNumber,
          commentId: info.commentId || "",
          postedAt: info.postedAt || fmtTime(new Date())
        },
        ...commentHistory.value
      ];
    }
    if (info.invoice) {
      ElMessage.success(invoiceOnly ? "已关联当前货件的发票记录" : info.note || "已发送");
      await Promise.all([refreshRuns(), refreshActive()]);
    } else if (run.invoiceWanted) {
      const note = info.invoiceNote || "箱标已发，当前货件尚未关联发票。请核对服务商、审批部门和打包表后补生成。";
      ElMessage.warning(note);
      pushLog(note, "warn", run.id);
    } else ElMessage.success(info.note || "已发送");
  } catch (e) {
    ElMessage.error(errText(e));
    pushLog(errText(e), "error");
  } finally {
    loading.comment = false;
  }
}

/** 发票失败了在这一页直接重试(走发票模块的 /runs/{id}/retry,同一条记录换一轮)。
 *  原来失败文案写着「可以直接点重试」,这一页却没有重试按钮(2026-09-14 用户提的)。 */
async function doRetryInvoice(run: FbaRun) {
  const inv = run.invoice;
  if (!inv) return;
  loading.invoiceRetry = true;
  try {
    const res = await retryInvoice(inv.id);
    pushLog(`服务商发票已重新排队（${res.invoice.vendorDisplay}）`, "done");
    ElMessage.success(res.note || "已重新排队");
    await Promise.all([refreshRuns(), refreshActive()]);
  } catch (e) {
    ElMessage.error(errText(e));
    pushLog(errText(e), "error");
  } finally {
    loading.invoiceRetry = false;
  }
}

/** 进页面滚到顶。
 * ★ 路由自带的 `scrollBehavior` 有个 pure-admin 的老 bug:`savedPosition` 分支在
 *   Promise 执行器里 `return` 而不是 `resolve`,且 `saveSrollTop` 为假时(绝大多数
 *   页面都是)那个 Promise **永远不 resolve** —— Vue Router 等不到结果,干脆不调整
 *   滚动,于是保留上一页的位置。那是全局问题,不在本次范围内,这里先把本页管好。
 * ★ 滚的不是 window:pure-admin 的滚动容器是 layout 里的 `.el-scrollbar__wrap`,
 *   对 window 调 scrollTo 没有任何效果。
 * ★ 但**不能**用裸的 `.el-scrollbar__wrap` 选:`NavVertical`(左侧菜单)在 layout
 *   里排在 `.main-container` **前面**,而它自己也是个 el-scrollbar,于是
 *   `document.querySelector` 命中的是菜单那个,滚它对正文毫无影响。必须带上祖先。
 * ★ 两个候选对应 layout 的两条分支,和那里两个 `el-backtop` 的 target 一一对应:
 *   `FixedHeader: true` 时内容滚 `.app-main`,false 时滚 `.main-container` 外层那个。 */
function scrollPageToTop() {
  void nextTick(() => {
    const box =
      document.querySelector(".app-main .el-scrollbar__wrap") ??
      document.querySelector(".main-container .el-scrollbar__wrap");
    box?.scrollTo({ top: 0, behavior: "auto" });
  });
}

/** ★ `KeepAlive: true`(platform-config.json),再次进页面时组件是从缓存复活的,
 *   `onMounted` 不会再跑 —— 只有 `onActivated` 会。少了这一句,除了第一次进来,
 *   之后每次都停在上次离开时的滚动位置。 */
const route = useRoute();
let lastHandoffSerial = "";
function openLinkedRun() {
  if (route.path !== "/fba-inbound/index") return;
  const serial = route.query.handoffSerial;
  if (typeof serial !== "string" || !/^\d{6,20}$/.test(serial)) {
    lastHandoffSerial = "";
  } else if (serial !== lastHandoffSerial) {
    lastHandoffSerial = serial;
    clearFile();
    form.serialNumber = serial;
    runRequest++;
    activeRun.value = null;
    commentAllowFinished.value = false;
    commentInfo.value = null;
    commentHistory.value = [];
  }
  const id = String(route.query.runId || "");
  if (/^[1-9]\d*$/.test(id) && Number.isSafeInteger(Number(id)))
    void openRun(Number(id));
}
watch([() => route.path, () => route.query.runId, () => route.query.handoffSerial], openLinkedRun, { immediate: true });
onActivated(scrollPageToTop);

onMounted(async () => {
  scrollPageToTop();
  await Promise.all([refreshRuns(), loadApprovals(), loadInvoiceVendors()]);
  poller = window.setInterval(() => {
    if (liveRuns.value.length > 0 || invoiceBusy.value || (activeRun.value && runState(activeRun.value).poll)) {
      void refreshRuns();
      void refreshActive();
    }
  }, 5000);
});
onBeforeUnmount(() => {
  runRequest++;
  previewRequest++;
  addressRequest++;
  catalogRequest++;
  if (poller !== null) window.clearInterval(poller);
});
</script>

<template>
  <div class="fba-page">
    <PageHeader
      title="FBA补货入仓"
      subtitle="先预览并核对;只有勾选确认并点击开始规划后才会调用 Amazon"
    >
      <el-button
        text
        :loading="loading.runs"
        class="fba-mini"
        @click="refreshAll"
      >
        <IconifyIconOffline icon="ph/arrow-clockwise" />
        <span>刷新</span>
      </el-button>
    </PageHeader>

    <!-- ========== 1 · 读取并预览 ========== -->
    <section class="fba-card">
      <div class="fba-card-head">
        <h3>1 · 读取并预览</h3>
        <span class="fba-hint">
          解析和预览都不碰
          Amazon,不产生任何费用;每票货的箱标都要发到对应审批,所以审批编号必填
        </span>
      </div>

      <div class="fba-intake">
        <div class="fba-field fba-field-serial">
          <span class="fba-label">飞书审批编号<em class="req">必填</em></span>
          <!-- ★ 用 autocomplete 不用 el-select:select 的 allow-create 打完字还得
               再点一下候选项才算数,粘贴单号直接提交会是空的。autocomplete 的
               v-model 绑的就是输入框原文,打字即生效,下拉纯提示。 -->
          <el-autocomplete
            v-model="form.serialNumber"
            class="fba-control"
            placeholder="例如 202608260020"
            clearable
            :fetch-suggestions="suggestApprovals"
            value-key="serialNumber"
          >
            <template #default="{ item }">
              <div class="fba-ac">
                <span class="mono">{{ item.serialNumber }}</span>
                <span class="fba-ac-sub">{{ item.deliveryStore || "—" }}</span>
              </div>
            </template>
          </el-autocomplete>
          <span class="fba-sub"
            >提示里只有你自己发起、还在进行中的;也可以直接粘贴单号</span
          >
        </div>

        <div class="fba-field fba-field-file">
          <span class="fba-label">
            发货计划 Excel<em>.xls / .xlsx</em>
            <em class="alarm">注意！是打包节点、有装箱数据的 Excel 文件！</em>
          </span>
          <!-- ★ 单行,高度和旁边的输入框对齐。第一版用 flex-wrap,文件名一长就折成
               三行(图标一行、名字一行、按钮一行),和左边 32px 的输入框完全不齐。
               现在不换行,文件名用省略号截断,完整名字挂在 title 上。 -->
          <div
            :class="['fba-drop', { 'is-over': dragging, 'has-file': !!file }]"
            @dragover.prevent="dragging = true"
            @dragleave.prevent="dragging = false"
            @drop.prevent="onDrop"
          >
            <IconifyIconOffline
              class="fba-drop-icon"
              :icon="file ? 'ph/file' : 'ri/upload-2-line'"
            />
            <span v-if="file" class="fba-file mono" :title="file.name">
              {{ file.name }}
            </span>
            <span v-else class="fba-file-hint">拖到这里,或</span>
            <label v-if="!file" class="fba-pick">
              <input
                type="file"
                accept=".xlsx,.xls"
                hidden
                @change="pickFile"
              />
              选择文件
            </label>
            <button v-else class="fba-clear" title="清除" @click="clearFile">
              <IconifyIconOffline icon="ph/x" />
            </button>
          </div>
          <span class="fba-sub">单个文件不超过 10MB</span>
        </div>

        <div class="fba-field fba-field-btn">
          <span class="fba-label">&nbsp;</span>
          <el-button
            type="primary"
            :disabled="!canPreview"
            :loading="loading.preview"
            @click="doPreview"
          >
            读取并预览
          </el-button>
        </div>
      </div>

      <div v-if="!plan" class="fba-slot">尚未读取文件</div>
      <template v-else>
        <dl class="fba-summary">
          <div>
            <dt>店铺</dt>
            <dd class="mono strong">{{ plan.shopName }}</dd>
          </div>
          <div>
            <dt>服务商单号</dt>
            <dd class="mono">{{ plan.serviceOrder }}</dd>
          </div>
          <div>
            <dt>实际发货</dt>
            <dd class="mono strong">{{ plan.totalActualQuantity }} 件</dd>
          </div>
          <div>
            <dt>箱数</dt>
            <dd class="mono">{{ plan.boxCount }} 箱</dd>
          </div>
          <div>
            <dt>总重</dt>
            <dd class="mono">{{ plan.totalWeightKg }} kg</dd>
          </div>
          <div>
            <dt>运输方式</dt>
            <dd>
              {{ TRANSPORT_LABEL[plan.transportKind] || plan.transportKind }}
            </dd>
          </div>
          <div>
            <dt>发货日期</dt>
            <dd class="mono">
              {{ plan.shipDate }}
              <em v-if="plan.sourceShipDate" class="fba-rewritten">
                原 {{ plan.sourceShipDate }} 已过期
              </em>
            </dd>
          </div>
          <div class="wide">
            <dt>物流渠道</dt>
            <dd>{{ plan.logisticsChannel }}</dd>
          </div>
        </dl>

        <div v-if="plan.warnings.length" class="fba-warn-box">
          <div v-for="(w, i) in plan.warnings" :key="i" class="fba-warn-row">
            <IconifyIconOffline icon="ph/warning" /><span>{{ w }}</span>
          </div>
        </div>

        <div
          v-if="preview?.existingRun"
          class="fba-existing"
          @click="openRun(preview!.existingRun!.id)"
        >
          <span :class="['fba-badge', `is-${statusTone(preview.existingRun)}`]">
            {{ statusText(preview.existingRun) }}
          </span>
          <span>
            {{ preview.existingRun.automationJob ? '这份计划由自动服务处理' : '这份发货计划你已经提交过' }}(第
            {{ preview.existingRun.attemptCount }} 次尝试),点击查看。
          </span>
        </div>

        <!-- 默认收起长表，保留商品数和箱数，按需展开核对。 -->
        <details class="fba-details">
          <summary>
            商品明细({{ plan.items.length }} 个 SKU)与箱规({{
              plan.boxes.length
            }}
            箱)
          </summary>
          <div class="fba-tables">
            <table class="fba-table">
              <thead>
                <tr>
                  <th>SKU</th>
                  <th>品名</th>
                  <th>MSKU</th>
                  <th>FNSKU</th>
                  <th class="num">计划</th>
                  <th class="num">实发</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="it in plan.items" :key="it.msku">
                  <td class="mono">{{ it.sku }}</td>
                  <td>{{ it.name }}</td>
                  <td class="mono">{{ it.msku }}</td>
                  <td class="mono">{{ it.fnsku }}</td>
                  <td class="num mono">{{ it.plannedQuantity }}</td>
                  <td class="num mono strong">{{ it.actualQuantity }}</td>
                </tr>
              </tbody>
            </table>
            <table class="fba-table">
              <thead>
                <tr>
                  <th class="col-box">箱号</th>
                  <th>尺寸 长×宽×高 (cm)</th>
                  <th class="num">重量 kg</th>
                  <th>装箱内容</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="b in plan.boxes" :key="b.number">
                  <td class="col-box mono">{{ b.number }}</td>
                  <td class="mono">
                    {{ b.lengthCm }} × {{ b.widthCm }} × {{ b.heightCm }}
                  </td>
                  <td class="num mono">{{ b.weightKg }}</td>
                  <td class="mono">
                    {{
                      b.contents.map(c => `${c.msku}×${c.quantity}`).join("；")
                    }}
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </details>
      </template>
    </section>

    <!-- ========== 2 · 确认创建 ========== -->
    <section class="fba-card">
      <div class="fba-card-head">
        <h3>2 · 确认创建</h3>
        <span class="fba-hint"
          >规划阶段只读取 Amazon 的方案,不会创建正式货件</span
        >
      </div>

      <div class="fba-two-col">
        <div>
          <div class="fba-addr-head">
            <p class="fba-label">FBA 发货地址</p>
            <span v-if="plan && addressLoaded" class="fba-addr-meta-line">
              <span v-if="addressSource === 'cache'">
                缓存于 {{ addressRefreshedAt }}
              </span>
              <span
                v-else-if="addressSource === 'stale-cache'"
                class="is-stale"
              >
                Amazon 没拉到,显示的是 {{ addressRefreshedAt }} 的旧缓存
              </span>
              <span v-else>刚从 Amazon 读取</span>
              <el-button
                text
                size="small"
                :loading="loading.addresses"
                @click="loadAddressesFor(plan.shopName, true)"
              >
                刷新地址
              </el-button>
            </span>
          </div>
          <div v-if="!plan" class="fba-slot small">请先上传并预览发货计划</div>
          <div v-else-if="loading.addresses" class="fba-slot small">
            <span class="fba-spinner" />
            正在读取发货地址…(要问 Amazon 要历史入仓计划,慢几秒)
          </div>
          <div v-else-if="!addresses.length" class="fba-slot small">
            没有可用的发货地址。这家店可能没在 Amazon 发过货、领星也没维护地址簿
            —— 可以手工填一个。
          </div>
          <!-- ★ 不用 el-radio 包多行内容:它的 label 槽会把第二行缩到圆点右边、
               和第一行对不齐,还带一圈自己的间距。这里自己画圆点,
               走门户的 hairline 列表(STYLE.md §5.3)。 -->
          <div v-else class="fba-addr-group" role="radiogroup">
            <button
              v-for="opt in addressOptions"
              :key="opt.key"
              type="button"
              role="radio"
              :aria-checked="form.addressKey === opt.key"
              :class="['fba-addr', { 'is-on': form.addressKey === opt.key }]"
              @click="form.addressKey = opt.key"
            >
              <span class="fba-dot" />
              <span class="fba-addr-body">
                <span class="fba-addr-name">{{ opt.address.aliasName }}</span>
                <span class="fba-addr-sub">{{ addressLine(opt.address) }}</span>
                <span
                  v-for="issue in opt.address.issues || []"
                  :key="issue"
                  class="fba-addr-issue"
                >
                  <IconifyIconOffline icon="ph/warning" />
                  {{ issue }}
                </span>
              </span>
              <span class="fba-addr-meta">
                <span v-if="opt.address.isDefault" class="fba-def">默认</span>
                <span>{{ SOURCE_LABEL[opt.address.source] }}</span>
              </span>
            </button>
          </div>
          <div v-if="addressWarnings.length" class="fba-warn-box">
            <div
              v-for="(w, i) in addressWarnings"
              :key="i"
              class="fba-warn-row"
            >
              <IconifyIconOffline icon="ph/info" /><span>{{ w }}</span>
            </div>
          </div>
          <span class="fba-sub">
            按 Amazon 历史地址 → 领星地址 →
            手工地址的顺序取,前一个有就不看后一个。
          </span>

          <div class="fba-actions left">
            <el-button
              v-if="plan"
              size="small"
              @click="showManualAddress = !showManualAddress"
            >
              手工填写新地址
            </el-button>
          </div>

          <div v-if="showManualAddress && plan" class="fba-manual">
            <div class="fba-manual-grid">
              <label
                ><span>地址名称 *</span
                ><el-input v-model="manual.aliasName" placeholder="例如:河北仓"
              /></label>
              <label
                ><span>公司名称 / 发件人 *</span
                ><el-input v-model="manual.senderName"
              /></label>
              <label
                ><span>国家二字码 *</span
                ><el-input v-model="manual.countryCode" maxlength="2"
              /></label>
              <label
                ><span>省 / 州</span><el-input v-model="manual.province"
              /></label>
              <label
                ><span>城市 *</span><el-input v-model="manual.city"
              /></label>
              <label
                ><span>区 / 县</span><el-input v-model="manual.region"
              /></label>
              <label class="wide"
                ><span>街道地址1 *</span
                ><el-input
                  v-model="manual.streetDetail1"
                  type="textarea"
                  :rows="2"
              /></label>
              <label class="wide"
                ><span>街道地址2(选填)</span
                ><el-input
                  v-model="manual.streetDetail2"
                  type="textarea"
                  :rows="2"
              /></label>
              <label
                ><span>邮政编码 *</span><el-input v-model="manual.zipCode"
              /></label>
              <label
                ><span>联系电话 *</span><el-input v-model="manual.phone"
              /></label>
            </div>
            <div class="fba-manual-foot">
              <el-checkbox
                v-model="manual.isDefault"
                label="设为该店铺的默认地址"
              />
              <el-button
                type="primary"
                size="small"
                :loading="loading.address"
                @click="saveManualAddress"
              >
                保存地址
              </el-button>
              <el-button size="small" @click="showManualAddress = false"
                >取消</el-button
              >
            </div>
          </div>
        </div>

        <div>
          <p class="fba-label">固定规则</p>
          <ul class="fba-rules">
            <li v-for="(r, i) in FIXED_RULES" :key="i">{{ r }}</li>
          </ul>
          <span class="fba-sub">
            这些是本工具写死的行为。不符合这些前提的货件,请到 Seller Central
            手工处理。
          </span>
        </div>
      </div>

      <!-- 服务商发票联动:默认勾上。箱标发到审批之后自动做,做完贴回同一张审批 -->
      <div class="fba-invoice-opt">
        <el-checkbox
          v-model="form.generateInvoice"
          :disabled="!plan"
          label="同时生成服务商发票（箱标发到审批后自动做，做完贴回同一张审批）"
        />
        <el-select
          v-if="form.generateInvoice"
          v-model="form.invoiceVendor"
          class="fba-invoice-vendor"
          placeholder="选服务商"
          :disabled="!plan"
        >
          <el-option
            v-for="v in invoiceVendors"
            :key="v.key"
            :label="v.display + (v.hasImages ? '（带图）' : '')"
            :value="v.key"
            :disabled="!v.templateOk"
          />
        </el-select>
        <span
          v-if="form.generateInvoice && !form.invoiceVendor"
          class="fba-sub inline"
        >
          表格、文件名和审批未能确定服务商，请手动选择
        </span>
      </div>

      <section v-if="plan" class="fba-catalog" aria-label="商品资料检查" :aria-busy="loading.catalog">
        <NoticeBar
          :tone="catalogIssueCount || catalogNotice ? 'warning' : 'info'"
          :title="loading.catalog ? '正在检查商品包装资料…' : catalogIssueCount ? `有 ${catalogIssueCount} 个商品需要补资料，暂不能开始规划` : catalogNotice ? '商品资料检查未完成' : catalogCheck?.checked ? '已检查商品未发现缺失的包装尺寸或重量' : '商品资料待检查'"
          :description="catalogIssueCount ? '请在 Amazon 卖家后台补齐包装后的长、宽、高或重量，待目录更新后在这里重新检查。' : '只检查商品资料，保留当前文件、审批编号、发货地址和服务商。'"
        >
          <template #actions>
            <el-button v-if="catalogIssueCount > 3" class="studio-ghost" @click="catalogDrawerOpen = true">
              查看全部 {{ catalogIssueCount }} 个商品
            </el-button>
            <el-button class="studio-ghost" :loading="loading.catalog" :disabled="loading.preview || loading.submit" @click="recheckCatalog">
              重新检查商品资料
            </el-button>
          </template>
        </NoticeBar>
        <p v-if="catalogNotice" class="fba-catalog-note" role="status">
          {{ catalogNotice }}{{ catalogIssueCount ? ' 保留上次发现的缺失清单，检查通过后才能开始规划。' : '' }}
        </p>
        <p v-if="catalogCheck?.note" class="fba-catalog-note">{{ catalogCheck.note }}</p>
        <CatalogIssues v-if="catalogIssueCount > 0 && catalogIssueCount <= 3" :issues="catalogCheck!.issues" />
      </section>

      <div class="fba-confirm-row">
        <el-checkbox
          v-model="form.confirmed"
          :disabled="!plan"
          label="我已核对发货计划与发货地址,开始向 Amazon 规划货件"
        />
        <el-button
          type="primary"
          :disabled="!canSubmit"
          :loading="loading.submit"
          @click="submit"
        >
          开始规划(不产生费用)
        </el-button>
        <span v-if="submitBlockedBy" class="fba-sub inline">{{
          submitBlockedBy
        }}</span>
        <span v-if="preview?.existingRun?.automationJob?.canTakeover" class="fba-sub inline">
          开始规划将转为人工接管，原自动任务不再重试。
        </span>
        <span
          v-for="issue in selectedAddressIssues"
          :key="issue"
          class="fba-addr-issue"
        >
          <IconifyIconOffline icon="ph/warning" />
          选中的发货地址有问题:{{ issue }}
        </span>
      </div>

      <div v-if="!activeRun" class="fba-slot">尚未开始</div>
      <div v-else ref="runCard" class="fba-run">
        <div v-if="activeRun.automationJob" class="fba-sub">
          <template v-if="activeRun.automationJob.status === 'MANUAL_TAKEN_OVER'">
            来源：自动服务，已转门户人工处理。
          </template>
          <template v-else-if="activeRun.automationJob.canTakeover">
            自动任务已失败，尚未确认货件。重新读取并预览后，可在此开始规划并接管；原自动任务将停止重试。
          </template>
          <template v-else>
            来源：自动服务 · {{ statusText(activeRun) }}。此处仅查看记录，请管理员从原自动任务查看或恢复。
          </template>
          <router-link v-if="isAdmin" :to="`/fba-automation/jobs/${activeRun.automationJob.jobId}`">
            查看自动任务
          </router-link>
          任务号：{{ activeRun.automationJob.jobId }}
        </div>
        <div class="fba-run-head">
          <span :class="['fba-badge', `is-${statusTone(activeRun)}`]">
            {{ statusText(activeRun) }}
          </span>
          <span class="mono">{{ activeRun.shopName }}</span>
          <span class="sep">·</span>
          <span class="mono">{{ activeRun.serviceOrder }}</span>
          <span class="sep">·</span>
          <span
            >{{ activeRun.totalActualQuantity }} 件 /
            {{ activeRun.boxCount }} 箱</span
          >
          <template v-if="activeRun.attemptCount > 1">
            <span class="sep">·</span
            ><span>第 {{ activeRun.attemptCount }} 次尝试</span>
          </template>
          <template v-if="activeRun.serialNumber">
            <span class="sep">·</span>
            <span class="mono">审批 {{ activeRun.serialNumber }}</span>
          </template>
          <template v-if="activeRun.createdByAdmin">
            <span class="sep">·</span>
            <span :title="`代建人 ${activeRun.createdByAdmin}`"
              >管理员代建</span
            >
          </template>
        </div>

        <div
          v-if="runState(activeRun).busy"
          class="fba-progress"
        >
          <span class="fba-spinner" />
          <span>{{ runState(activeRun).step || "正在处理…" }}</span>
        </div>

        <template
          v-if="
            activeRun.status === 'AWAITING_CONFIRMATION' && activeRun.proposal
          "
        >
          <div class="fba-proposal">
            <div class="fba-proposal-head">
              <span>Amazon 给出的方案</span>
              <span class="mono"
                >入仓配置费用 {{ activeRun.proposal.placement_fee_total }}</span
              >
            </div>
            <div
              v-for="s in activeRun.proposal.shipments"
              :key="s.shipment_id"
              class="fba-ship"
            >
              <div class="fba-ship-main">
                <span class="fba-wh mono">{{
                  s.destination_warehouse || "待定"
                }}</span>
                <span>{{ s.carrier_name || "自有承运" }}</span>
              </div>
              <div class="fba-ship-sub">
                <template v-if="s.delivery_window_start">
                  送达窗口 {{ s.delivery_window_start }} ~
                  {{ s.delivery_window_end }}
                </template>
                <template v-else
                  >Amazon 未提供送达窗口(该组合可以不选)</template
                >
              </div>
            </div>
            <div class="fba-arrival">
              预计到货 {{ activeRun.proposal.expected_arrival_date }}
            </div>
          </div>
          <div class="fba-danger-note">
            <IconifyIconOffline icon="ph/warning" />
            <span>
              确认后 Amazon
              会立即创建正式货件,<strong>产生真实费用且无法撤销</strong>。
              请先核对目的仓、承运方式和数量。
            </span>
          </div>
          <div class="fba-actions">
            <el-button
              :disabled="!!activeRun.automationJob?.locked"
              :loading="loading.abandon"
              @click="doAbandon(activeRun)"
            >
              放弃方案
            </el-button>
            <el-button
              type="danger"
              :loading="loading.confirm"
              :disabled="!!activeRun.automationJob?.locked"
              @click="doConfirm(activeRun)"
            >
              确认创建货件
            </el-button>
          </div>
        </template>

        <template v-if="activeRun.status === 'COMPLETED'">
          <div class="fba-done">
            <div class="fba-done-row">
              <span>货件号</span>
              <b class="mono">{{
                activeRun.shipmentConfirmationIds.join("、") || "—"
              }}</b>
            </div>
            <div class="fba-done-row">
              <span>目的仓</span>
              <b class="mono">{{
                activeRun.destinationWarehouseIds.join("、") || "—"
              }}</b>
            </div>
            <div class="fba-done-row">
              <span>预计到货</span>
              <b class="mono">{{ activeRun.expectedArrivalDate || "—" }}</b>
            </div>
          </div>
          <div v-if="activeRun.labelCount" class="fba-actions left">
            <el-button
              v-for="i in activeRun.labelCount"
              :key="i"
              @click="saveLabel(activeRun, i - 1)"
            >
              <IconifyIconOffline icon="ri/download-2-line" />
              <span>下载箱标{{ activeRun.labelCount > 1 ? ` ${i}` : "" }}</span>
            </el-button>
          </div>
          <span v-else class="fba-sub">
            箱标还没保存下来,可以到 Seller Central 直接打印。
          </span>

          <div class="fba-feishu">
            <div class="fba-feishu-head">
              <span>发到飞书审批</span>
              <span class="fba-hint">把箱标贴到审批里,只能贴你自己发起的</span>
            </div>
            <!-- ★ 不再问一遍审批编号:第一步已经填过、也跟着这一单存下来了。
                 原实现的评论函数读的就是顶部那个输入框,没有第二个选择器。 -->
            <div class="fba-feishu-row">
              <span class="fba-feishu-target">
                发到审批
                <b class="mono">{{ activeRun.serialNumber || "—" }}</b>
              </span>
              <el-checkbox
                v-model="commentAllowFinished"
                label="审批已结束也发"
              />
              <el-button
                :disabled="!commentSerial"
                :loading="loading.comment"
                @click="doPreviewComment(activeRun)"
              >
                预览
              </el-button>
              <el-button
                type="primary"
                :disabled="
                  !commentSerial ||
                  commentPosted ||
                  !!activeRun.automationJob?.locked
                "
                :loading="loading.comment"
                @click="doSendComment(activeRun)"
              >
                {{ commentPosted ? "已发送" : "发送" }}
              </el-button>
            </div>
            <div v-if="commentPosted" class="fba-note">
              <IconifyIconOffline icon="ph/info" />
              <span>
                箱标已于 {{ commentPostedAt || "刚才" }} 发到审批
                {{
                  commentHistory[0]?.serialNumber || commentSerial
                }},不会重复贴。
              </span>
            </div>
            <div v-if="commentInfo" class="fba-feishu-preview">
              <div v-if="!commentInfo.storeMatches" class="fba-warn-box">
                <div class="fba-warn-row">
                  <IconifyIconOffline icon="ph/warning" />
                  <span>
                    审批上的店铺是「{{
                      commentInfo.deliveryStore || "—"
                    }}」,和这票货的
                    {{ activeRun.shopName }} 对不上。确认没选错审批。
                  </span>
                </div>
              </div>
              <pre class="fba-feishu-text">{{ commentInfo.text }}</pre>
              <span class="fba-sub">
                附件 {{ commentInfo.attachmentName }} ·
                {{ Math.round(commentInfo.pdfBytes / 1024) }} KB
              </span>
            </div>
          </div>
        </template>

        <div
          v-if="currentRunError"
          :class="['fba-error', { 'is-muted': activeRun.isAbandoned }]"
        >
          {{ currentRunError }}
        </div>
        <div v-if="activeRun.canReplan" class="fba-actions left">
          <el-button
            :disabled="!!activeRun.automationJob?.locked"
            :loading="loading.replan"
            @click="doReplan(activeRun)"
          >
            <IconifyIconOffline icon="ri/refresh-line" />
            <span>重新规划</span>
          </el-button>
          <span class="fba-sub inline">
            同一份计划表和发货地址,不用重填;Amazon 可能给出别的收货仓
          </span>
        </div>
        <div v-if="activeRun.supersededInboundPlanIds.length" class="fba-note">
          <IconifyIconOffline icon="ph/info" />
          <span>
            之前的尝试在 Amazon 留下了入仓计划
            <span class="mono">{{
              activeRun.supersededInboundPlanIds.join("、")
            }}</span
            >, 它们不占库存,一般不需要处理。
          </span>
        </div>

        <!-- 服务商发票联动:建单时勾了才显示;排上之后跟着轮询走 -->
        <div v-if="activeRun.invoiceWanted" class="fba-invoice-state">
          <span class="fba-label">服务商发票</span>
          <template v-if="activeRun.invoice">
            <span
              :class="['fba-badge', `is-${invoiceTone(activeRun.invoice)}`]"
            >
              {{
                INVOICE_STATUS[activeRun.invoice.status] ||
                activeRun.invoice.status
              }}
            </span>
            <span>{{ activeRun.invoice.vendorDisplay }}</span>
            <router-link v-if="activeRun.invoice.status === 'WAITING_DATA'" :to="`/fba-invoice/index?invoice=${activeRun.invoice.id}`">查看缺项并补齐</router-link>
            <span v-if="activeRun.invoice.step" class="fba-sub inline">{{
              activeRun.invoice.step
            }}</span>
            <span
              v-if="activeRun.invoice.errorMessage"
              class="fba-sub inline"
              >{{ activeRun.invoice.errorMessage }}</span
            >
            <el-button
              v-if="activeRun.invoice.status === 'FAILED'"
              size="small"
              :loading="loading.invoiceRetry"
              :disabled="!!activeRun.automationJob?.locked"
              @click="doRetryInvoice(activeRun)"
            >
              重试
            </el-button>
            <span
              v-if="activeRun.invoice.status === 'DONE'"
              class="fba-sub inline"
            >
              已生成{{ activeRun.invoice.hasApproval ? "并贴回审批" : ""
              }}{{
                activeRun.invoice.missingHs || activeRun.invoice.missingImages
                  ? `；缺海关编码 ${activeRun.invoice.missingHs} 行、缺图 ${activeRun.invoice.missingImages} 行`
                  : ""
              }}
            </span>
          </template>
          <template v-else-if="commentPosted && !activeRun.automationJob?.locked">
            <span class="fba-sub">{{ commentInfo?.invoiceNote || "当前箱标已发，尚未关联本货件的发票。" }}</span>
            <el-button :loading="loading.comment" @click="doSendComment(activeRun, true)">补生成发票</el-button>
          </template>
          <span v-else class="fba-sub inline">
            箱标发到审批后自动生成{{
              activeRun.invoiceVendor
                ? "（" + invoiceVendorName(activeRun.invoiceVendor) + "）"
                : ""
            }}{{
              activeRun.hasPlanFile
                ? ""
                : "；计划表原件没存上，到「服务商发票」页补做"
            }}
          </span>
        </div>
      </div>

      <div class="fba-log-head">
        <h4>运行日志</h4>
        <el-button text size="small" @click="clearLog">清空日志</el-button>
      </div>
      <div ref="logBox" class="fba-log">
        <p v-if="!displayLogs.length" class="fba-log-empty">尚未开始</p>
        <div
          v-for="(l, i) in displayLogs"
          :key="`${logKey()}:${l.at}:${i}`"
          :class="['fba-log-line', `is-${l.kind}`]"
        >
          <span class="fba-log-time mono">{{ l.time }}</span>
          <details v-if="l.repeatedError" class="fba-log-text fba-log-detail">
            <summary>执行失败，原因见上方（查看当次报错）</summary>
            <p>{{ l.text }}</p>
          </details>
          <span v-else class="fba-log-text">{{ l.text }}</span>
        </div>
      </div>
    </section>

    <!-- ========== 3 · 记录 ========== -->
    <section class="fba-card">
      <div class="fba-card-head">
        <h3>创建记录</h3>
        <span class="fba-hint">
          包含人工与自动服务记录。管理员能看到所有人的记录，其他人看到自己的。自动任务失败后按记录提示接管或核实。支持按审批编号、店铺搜索。
        </span>
      </div>
      <el-form inline @submit.prevent="searchHistory">
        <el-form-item label="审批号 / 店铺">
          <el-input v-model="historySearch" clearable maxlength="100" placeholder="输入审批编号或店铺" @clear="searchHistory" />
        </el-form-item>
        <el-form-item>
          <el-button type="primary" native-type="submit" :loading="loading.runs">搜索</el-button>
        </el-form-item>
      </el-form>
      <EmptyState
        v-if="!historyItems.length && !loading.runs"
        icon="ph/tray"
        title="没有符合条件的记录"
        description="可修改搜索条件或清空搜索，查看历史记录。"
      />
      <div v-else class="fba-list">
        <button
          v-for="r in historyItems"
          :key="r.id"
          :class="['fba-row', { 'is-active': activeRun?.id === r.id }]"
          @click="openRun(r.id)"
        >
          <span class="fba-row-main">
            <span class="mono strong">{{ r.shopName }}</span>
            <!-- 第二行是审批号,不是计划表 K3 的服务商单号 —— 和「服务商发票」记录列表、按审批号搜索保持一致 -->
            <span class="fba-row-sub mono">{{ r.serialNumber }}</span>
          </span>
          <span class="fba-row-mid">
            {{ r.totalActualQuantity }} 件 / {{ r.boxCount }} 箱
            <template v-if="r.transportKind">
              · {{ TRANSPORT_LABEL[r.transportKind] || r.transportKind }}
            </template>
            <template v-if="r.createdByAdmin"> · 管理员代建</template>
            <template v-if="r.automationJob"> · 自动服务</template>
          </span>
          <span class="fba-row-step">
            {{ runState(r).poll ? (runState(r).step || statusText(r)) : r.updatedAt
            }}<template v-if="r.invoice">
              · 发票{{ INVOICE_STATUS[r.invoice.status] || r.invoice.status }}
            </template>
          </span>
          <span :class="['fba-badge', `is-${statusTone(r)}`]">{{
            statusText(r)
          }}</span>
        </button>
      </div>
      <el-pagination
        v-model:current-page="historyPage"
        v-model:page-size="historyPageSize"
        :total="historyTotal"
        :page-sizes="[10, 20, 50]"
        layout="total, sizes, prev, pager, next"
        @current-change="refreshRuns"
        @size-change="changeHistorySize"
      />
    </section>
    <el-drawer v-model="catalogDrawerOpen" class="studio-drawer" title="需要补齐的商品资料" size="min(760px, calc(100vw - 24px))" append-to-body>
      <NoticeBar
        :tone="catalogIssueCount || catalogNotice ? 'warning' : 'info'"
        :title="loading.catalog ? '正在重新检查…' : catalogIssueCount ? `共 ${catalogIssueCount} 个商品需要补资料` : catalogNotice ? '本次检查未完成' : '已检查商品未发现缺失的包装尺寸或重量'"
        description="在 Amazon 补齐包装后的尺寸或重量后，可在此重新检查，无需重新上传文件。"
      />
      <p v-if="catalogNotice" class="fba-catalog-note" role="status">{{ catalogNotice }}{{ catalogIssueCount ? ' 以下保留上次检查结果。' : '' }}</p>
      <p v-if="catalogCheck?.note" class="fba-catalog-note">{{ catalogCheck.note }}</p>
      <CatalogIssues v-if="catalogIssueCount" :issues="catalogCheck!.issues" />
      <template #footer>
        <el-button class="studio-ghost" @click="catalogDrawerOpen = false">返回确认创建</el-button>
        <el-button class="studio-primary" :loading="loading.catalog" :disabled="!file || !plan || loading.preview || loading.submit" @click="recheckCatalog">重新检查商品资料</el-button>
      </template>
    </el-drawer>
  </div>
</template>

<style scoped lang="scss">
.fba-catalog {
  margin-top: 16px;
}
.fba-catalog-note {
  margin: 10px 0;
  color: var(--ink-body);
  font-size: var(--text-reading);
  overflow-wrap: anywhere;
}

.fba-page {
  display: flex;
  flex-direction: column;
  gap: 16px;
  padding-bottom: 32px;
}

.fba-mini {
  display: inline-flex;
  gap: 6px;
  align-items: center;
  font-size: 13px;
}

.fba-card {
  padding: 16px;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: 10px;
}

.fba-card-head {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: baseline;
  padding-bottom: 10px;
  margin-bottom: 14px;
  border-bottom: 1px solid var(--line);

  h3 {
    margin: 0;
    font-size: 15px;
    font-weight: 600;
    color: var(--ink-strong);
  }
}

.fba-hint {
  font-size: 13px;
  color: var(--ink-muted);
}

.fba-sub {
  display: block;
  margin-top: 6px;
  font-size: 13px;
  line-height: 1.6;
  color: var(--ink-muted);

  &.inline {
    display: inline;
    margin-top: 0;
  }
}

.fba-invoice-opt {
  display: flex;
  flex-wrap: wrap;
  gap: 10px 14px;
  align-items: center;
  margin-top: 14px;
}

.fba-invoice-vendor {
  width: 200px;
}

/* 发票状态一行:和箱标评论块并列,只用 badge 上色,不做卡片 */
.fba-invoice-state {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: center;
  padding: 10px 12px;
  margin-top: 12px;
  font-size: 13.5px;
  color: var(--ink-body);
  border: 1px solid var(--line);
  border-radius: 8px;
}

/* ★ 不用 1fr 栅格:在宽屏上会把一个 12 位的审批编号和一个文件名拉到半屏宽,
   下拉浮层跟着变得又宽又空,上传区变成一根细长条。改成按内容给固定宽度、
   一行排开、窄屏再换行。 */
.fba-intake {
  display: flex;
  flex-wrap: wrap;
  gap: 16px 20px;
  align-items: flex-start;
}

.fba-field {
  display: flex;
  flex: 0 1 auto;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
}

/* ★ 不给字段容器写死宽度 —— 写死了标签一长就折行,把控件顶下去、和旁边错开。
   宽度只给控件本身,容器由内容(标签或控件,谁宽算谁)自己撑开。 */
.fba-field-serial .fba-control {
  width: 300px;
}

/* 说明文字钉到和输入框一样宽 —— 文案一长就会把整个字段撑开,输入框跟着拉到半屏(2026-09-10 踩过) */
.fba-field-serial .fba-sub {
  max-width: 300px;
}

.fba-ac {
  display: flex;
  gap: 10px;
  align-items: baseline;
  justify-content: space-between;
  font-size: 13.5px;
}

.fba-ac-sub {
  font-size: 12.5px;
  color: var(--ink-muted);
}

.fba-field-file .fba-drop {
  min-width: 380px;
}

.fba-field-btn {
  justify-content: flex-start;
}

.fba-label {
  margin: 0;
  font-size: 13.5px;
  font-weight: 600;
  color: var(--ink-body);

  /* 标签这一行整体不折行 —— 折了就会把下面的控件顶下去 */
  white-space: nowrap;

  em {
    margin-left: 6px;
    font-style: normal;
    font-weight: 400;
    color: var(--ink-muted);

    &.req {
      color: var(--danger);
    }

    /* 传错文件是这一步最常见的返工,值得用最重的字重和颜色喊一句 */
    &.alarm {
      font-weight: 700;
      color: var(--danger);
    }
  }
}

.fba-control {
  width: 100%;
}

/* 提示文字跟着字段宽度走,不要撑开整行 */
.fba-field .fba-sub {
  max-width: 100%;
}

.fba-drop {
  display: flex;
  flex-wrap: nowrap;
  gap: 8px;
  align-items: center;

  /* 跟着 Element 的控件尺寸走,别写死 —— 旁边就是 el-input,主题改了要一起变 */
  height: var(--el-component-size, 32px);
  padding: 0 10px;
  font-size: 13.5px;
  color: var(--ink-body);
  border: 1px solid var(--el-border-color, var(--line-strong));
  border-radius: var(--el-border-radius-base, 4px);

  &:hover {
    border-color: var(--ink-muted);
  }

  &.is-over {
    background: color-mix(in srgb, var(--brand-600) 6%, transparent);
    border-color: var(--brand-600);
  }

  &.has-file {
    border-color: var(--brand-600);
  }
}

.fba-drop-icon {
  flex-shrink: 0;
  font-size: 15px;
  color: var(--ink-muted);
}

.fba-file {
  flex: 1 1 auto;
  min-width: 0;
  overflow: hidden;
  color: var(--ink-strong);
  text-overflow: ellipsis;
  white-space: nowrap;
}

.fba-file-hint {
  flex-shrink: 0;
  color: var(--ink-muted);
}

.fba-clear {
  display: inline-flex;
  flex-shrink: 0;
  align-items: center;
  padding: 2px;
  color: var(--ink-muted);
  cursor: pointer;
  background: none;
  border: none;

  &:hover {
    color: var(--danger);
  }
}

.fba-pick {
  color: var(--brand-600);
  cursor: pointer;

  &:hover {
    text-decoration: underline;
  }
}

.fba-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  justify-content: flex-end;
  margin-top: 14px;

  &.left {
    justify-content: flex-start;
  }
}

.fba-slot {
  display: flex;
  gap: 8px;
  align-items: center;
  justify-content: center;
  padding: 20px;
  margin-top: 14px;
  font-size: 13.5px;
  line-height: 1.6;
  color: var(--ink-muted);
  text-align: center;
  border: 1px solid var(--line);
  border-radius: 8px;

  &.small {
    justify-content: flex-start;
    padding: 12px;
    margin-top: 8px;
    text-align: left;
  }
}

/* ★ 不用等宽栅格:8 个短值在宽屏上会被拉成 8 个大半空的格子。
   改成按内容宽度排、竖线分隔、自动换行 —— 值多长格子就多宽。 */
.fba-summary {
  display: flex;
  flex-wrap: wrap;
  gap: 0;
  padding: 4px 0;
  margin: 14px 0 0;
  border: 1px solid var(--line);
  border-radius: 8px;

  > div {
    display: flex;
    gap: 8px;
    align-items: baseline;
    padding: 5px 14px;
    border-right: 1px solid var(--line);

    &:last-child,
    &.wide {
      border-right: none;
    }
  }

  dt {
    flex-shrink: 0;
    font-size: 12.5px;
    color: var(--ink-muted);
  }

  dd {
    margin: 0;
    font-size: 14px;
    color: var(--ink-strong);
  }
}

.fba-rewritten {
  margin-left: 6px;
  font-size: 12.5px;
  font-style: normal;
  font-weight: 400;
  color: var(--warning);
}

.fba-two-col {
  display: grid;
  grid-template-columns: minmax(0, 1.7fr) minmax(210px, 1fr);
  gap: 24px;
}

@media (width <= 900px) {
  .fba-two-col {
    grid-template-columns: 1fr;
  }
}

.fba-rules {
  /* 全局 reset 去掉了 list-style,这里显式加回来 —— 没有圆点这 8 条会读成一段散文 */
  padding-left: 18px;
  margin: 8px 0 0;
  list-style: disc;
  font-size: 13.5px;
  line-height: 1.95;
  color: var(--ink-body);
}

.fba-addr-head {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: baseline;
  justify-content: space-between;
}

.fba-addr-meta-line {
  display: inline-flex;
  gap: 6px;
  align-items: center;
  font-size: 12.5px;
  color: var(--ink-muted);

  .is-stale {
    color: var(--warning);
  }
}

.fba-addr-group {
  width: 100%;
  margin-top: 8px;
  overflow: hidden;
  border: 1px solid var(--line);
  border-radius: 8px;
}

.fba-addr {
  display: grid;
  grid-template-columns: 14px minmax(0, 1fr) auto;
  gap: 10px;
  align-items: start;
  width: 100%;
  padding: 10px 12px;
  font: inherit;
  text-align: left;
  cursor: pointer;
  background: none;
  border: none;
  border-bottom: 1px solid var(--line);

  &:last-child {
    border-bottom: none;
  }

  &:hover {
    background: color-mix(in srgb, var(--ink-muted) 4%, transparent);
  }

  /* 选中只用一道细 brand 竖条 + 加重标题,不铺整片色块 */
  &.is-on {
    box-shadow: inset 2px 0 0 var(--brand-600);

    .fba-dot {
      background: var(--brand-600);
      border-color: var(--brand-600);
      box-shadow: inset 0 0 0 2.5px var(--surface-panel);
    }

    .fba-addr-name {
      font-weight: 600;
      color: var(--ink-strong);
    }
  }
}

.fba-dot {
  width: 13px;
  height: 13px;
  margin-top: 3px;
  border: 1px solid var(--line-strong);
  border-radius: 50%;
}

.fba-addr-body {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.fba-addr-name {
  overflow-wrap: anywhere;
  font-size: 14px;
  color: var(--ink-body);
}

.fba-addr-sub {
  overflow-wrap: anywhere;
  font-size: 13px;
  line-height: 1.6;
  color: var(--ink-muted);
}

/* 来源和「默认」退到行尾,不做成方框徽章 —— 每行都顶一个灰框太吵 */
.fba-addr-meta {
  display: flex;
  flex-shrink: 0;
  gap: 8px;
  align-items: center;
  margin-top: 2px;
  font-size: 12.5px;
  color: var(--ink-muted);
}

.fba-def {
  color: var(--brand-600);
}

.fba-manual {
  padding: 12px;
  margin-top: 10px;
  border: 1px solid var(--line);
  border-radius: 8px;
}

.fba-manual-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
  gap: 10px;

  label {
    display: flex;
    flex-direction: column;
    gap: 4px;
    font-size: 13px;
    color: var(--ink-body);
  }

  .wide {
    grid-column: 1 / -1;
  }
}

.fba-manual-foot {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: center;
  margin-top: 12px;
}

/* ★ 勾选框和它解锁的按钮必须挨着。
   原来用 space-between,在宽屏上被甩到一条 1700px 长带子的两端,
   眼睛要横穿整屏才看得出这俩是一回事。 */
.fba-confirm-row {
  display: flex;
  flex-wrap: wrap;
  gap: 16px;
  align-items: center;
  justify-content: flex-start;
  padding: 12px 14px;
  margin-top: 18px;
  background: color-mix(in srgb, var(--ink-muted) 5%, transparent);
  border-radius: 8px;

  :deep(.el-checkbox) {
    margin-right: 0;
  }
}

.fba-run {
  padding: 12px;
  margin-top: 14px;
  border: 1px solid var(--line);
  border-radius: 8px;
}

.fba-run-head {
  display: flex;
  flex-wrap: wrap;
  gap: 7px;
  align-items: center;
  font-size: 13.5px;
  color: var(--ink-body);

  .sep {
    color: var(--ink-muted);
  }
}

.fba-progress {
  display: flex;
  gap: 10px;
  align-items: center;
  padding: 10px 12px;
  margin-top: 10px;
  font-size: 13.5px;
  background: color-mix(in srgb, var(--brand-600) 5%, transparent);
  border-radius: 8px;
}

.fba-spinner {
  width: 12px;
  height: 12px;
  border: 2px solid color-mix(in srgb, var(--brand-600) 30%, transparent);
  border-top-color: var(--brand-600);
  border-radius: 50%;
  animation: fba-spin 0.8s linear infinite;
}

@keyframes fba-spin {
  to {
    transform: rotate(360deg);
  }
}

.fba-proposal {
  margin-top: 12px;
  border: 1px solid var(--line);
  border-radius: 8px;
}

.fba-proposal-head {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  justify-content: space-between;
  padding: 9px 12px;
  font-size: 13px;
  font-weight: 600;
  color: var(--ink-muted);
  border-bottom: 1px solid var(--line);
}

.fba-ship {
  padding: 9px 12px;
  border-bottom: 1px solid var(--line);
}

.fba-ship-main {
  display: flex;
  gap: 10px;
  align-items: baseline;
  font-size: 14px;
  color: var(--ink-body);
}

.fba-wh {
  font-weight: 600;
  color: var(--ink-strong);
}

.fba-ship-sub {
  margin-top: 3px;
  font-size: 13px;
  color: var(--ink-muted);
}

.fba-arrival {
  padding: 9px 12px;
  font-size: 13.5px;
  color: var(--ink-body);
}

.fba-done {
  margin-top: 12px;
  border: 1px solid var(--line);
  border-radius: 8px;
}

.fba-done-row {
  display: flex;
  gap: 12px;
  padding: 8px 12px;
  font-size: 13.5px;
  border-bottom: 1px solid var(--line);

  &:last-child {
    border-bottom: none;
  }

  span {
    width: 76px;
    color: var(--ink-muted);
  }
}

.fba-note,
.fba-warn-row,
.fba-danger-note {
  display: flex;
  gap: 8px;
  align-items: flex-start;
  padding: 10px 12px;
  margin-top: 10px;
  font-size: 13.5px;
  line-height: 1.6;
  color: var(--ink-body);
  border-radius: 8px;
}

.fba-note {
  background: color-mix(in srgb, var(--ink-muted) 7%, transparent);
}

.fba-warn-row {
  background: color-mix(in srgb, var(--warning) 10%, transparent);
}

.fba-danger-note {
  background: color-mix(in srgb, var(--danger) 9%, transparent);
}

.fba-addr-issue {
  display: flex;
  gap: 6px;
  align-items: flex-start;
  margin-top: 4px;
  font-size: 13.5px;
  line-height: 1.5;
  color: var(--el-color-danger);
}

.fba-existing {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: center;
  padding: 10px 12px;
  margin-top: 12px;
  font-size: 13.5px;
  cursor: pointer;
  background: color-mix(in srgb, var(--brand-600) 6%, transparent);
  border-radius: 8px;
}

.fba-error {
  padding: 10px 12px;
  margin-top: 10px;
  font-size: 13.5px;
  line-height: 1.65;
  color: var(--ink-body);
  white-space: pre-wrap;
  background: color-mix(in srgb, var(--danger) 9%, transparent);
  border-radius: 8px;

  &.is-muted {
    background: color-mix(in srgb, var(--ink-muted) 8%, transparent);
  }
}

.fba-details {
  margin-top: 12px;

  summary {
    font-size: 13.5px;
    color: var(--ink-body);
    cursor: pointer;
  }
}

.fba-tables {
  display: flex;
  flex-direction: column;
  gap: 18px;
  margin-top: 12px;
  overflow-x: auto;
}

.fba-table {
  width: 100%;
  font-size: 13.5px;
  border-collapse: collapse;

  th,
  td {
    padding: 7px 10px;
    text-align: left;
    border-bottom: 1px solid var(--line);
  }

  th {
    font-size: 13px;
    font-weight: 600;
    color: var(--ink-muted);
  }

  td {
    color: var(--ink-body);
  }

  .num {
    text-align: right;
  }

  /* ★ 箱号是编号不是数量:右对齐会把它推到列右边,表的左边空出一截,
     和上面 SKU 表左对齐的首列也对不齐。首列一律左对齐。 */
  .col-box {
    width: 52px;
    text-align: left;
  }
}

.mono {
  font-family: var(--font-mono);
}

.strong {
  font-weight: 600;
  color: var(--ink-strong);
}

.fba-feishu {
  padding: 12px;
  margin-top: 14px;
  border: 1px solid var(--line);
  border-radius: 8px;
}

.fba-feishu-head {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: baseline;
  margin-bottom: 10px;
  font-size: 13.5px;
  font-weight: 600;
  color: var(--ink-strong);
}

.fba-feishu-row {
  display: flex;
  flex-wrap: wrap;
  gap: 14px;
  align-items: center;
}

.fba-feishu-target {
  font-size: 13.5px;
  color: var(--ink-muted);

  b {
    margin-left: 6px;
    font-weight: 600;
    color: var(--ink-strong);
  }
}

.fba-feishu-text {
  padding: 10px 12px;
  margin: 10px 0 0;
  font-family: var(--font-sans);
  font-size: 13.5px;
  line-height: 1.7;
  color: var(--ink-body);
  white-space: pre-wrap;
  background: color-mix(in srgb, var(--ink-muted) 6%, transparent);
  border-radius: 6px;
}

.fba-log-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin: 18px 0 8px;

  h4 {
    margin: 0;
    font-size: 13.5px;
    font-weight: 600;
    color: var(--ink-strong);
  }
}

.fba-log {
  max-height: 260px;
  overflow-y: auto;
  border: 1px solid var(--line);
  border-radius: 8px;
}

.fba-log-empty {
  padding: 18px;
  margin: 0;
  font-size: 13.5px;
  color: var(--ink-muted);
  text-align: center;
}

.fba-log-line {
  display: grid;
  grid-template-columns: max-content minmax(0, 1fr);
  gap: 10px;
  padding: 7px 12px;
  font-size: 13.5px;
  line-height: 1.55;
  border-bottom: 1px solid var(--line);

  &:last-child {
    border-bottom: none;
  }

  &.is-done .fba-log-text {
    font-weight: 600;
    color: var(--success);
  }

  &.is-warn .fba-log-text {
    font-weight: 600;
    color: var(--warning);
  }

  &.is-error .fba-log-text {
    font-weight: 600;
    color: var(--danger-ink);
  }
}

.fba-log-time {
  min-width: 14ch;
  color: var(--ink-muted);
  white-space: nowrap;
}

.fba-log-text {
  overflow-wrap: anywhere;
  white-space: pre-wrap;
}
.fba-log-detail {
  white-space: normal;

  summary {
    cursor: pointer;
  }

  p {
    margin: 8px 0 0;
    font-weight: 400;
    color: var(--ink-body);
    white-space: pre-wrap;
  }
}

.fba-list {
  display: flex;
  flex-direction: column;
}

.fba-row {
  display: grid;
  grid-template-columns:
    minmax(140px, 1.2fr) minmax(120px, 1fr) minmax(120px, 1.4fr)
    auto;
  gap: 12px;
  align-items: center;
  width: 100%;
  padding: 10px;
  font: inherit;
  text-align: left;
  cursor: pointer;
  background: none;
  border: none;
  border-bottom: 1px solid var(--line);

  &:hover {
    background: color-mix(in srgb, var(--ink-muted) 5%, transparent);
  }

  &.is-active {
    box-shadow: inset 2px 0 0 var(--brand-600);
  }
}

.fba-row-main {
  display: flex;
  flex-direction: column;
  gap: 2px;
  font-size: 13.5px;
}

.fba-row-sub {
  font-size: 12.5px;
  color: var(--ink-muted);
}

.fba-row-mid,
.fba-row-step {
  font-size: 13.5px;
  color: var(--ink-body);
}

.fba-row-step {
  overflow: hidden;
  color: var(--ink-muted);
  text-overflow: ellipsis;
  white-space: nowrap;
}

.fba-badge {
  flex-shrink: 0;
  padding: 2px 9px;
  font-size: 12.5px;
  font-weight: 600;
  white-space: nowrap;
  border-radius: 999px;

  &.is-ok {
    color: var(--success);
    background: color-mix(in srgb, var(--success) 12%, transparent);
  }

  &.is-bad {
    color: var(--danger);
    background: color-mix(in srgb, var(--danger) 12%, transparent);
  }

  &.is-warn {
    color: var(--warning);
    background: color-mix(in srgb, var(--warning) 14%, transparent);
  }

  &.is-run {
    color: var(--brand-600);
    background: color-mix(in srgb, var(--brand-600) 12%, transparent);
  }

  &.is-muted {
    color: var(--ink-muted);
    background: color-mix(in srgb, var(--ink-muted) 10%, transparent);
  }
}

@media (width <= 768px) {
  .fba-row {
    grid-template-columns: 1fr auto;
  }

  .fba-row-mid,
  .fba-row-step {
    display: none;
  }
}
</style>
