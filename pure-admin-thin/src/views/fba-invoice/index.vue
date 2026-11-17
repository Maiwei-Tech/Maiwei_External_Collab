<script setup lang="ts">
/**
 * 服务商发票工作台。
 *
 *   审批编号(选填) + 发货计划表 → 检查 → 选服务商 → 生成(后台跑) → 下载 / 贴回审批
 *
 * ★ 「检查」不是可有可无的一步。发票要从**海关编码汇总表**里按 SKU 取品名 / HS 编码 / 材质 /
 *   申报价和产品图,一个部门一张表;表里没有的 SKU 会在发票上留白,运营得自己补。
 *   先把「这票有几行要手补」说清楚,总比生成完再一行行找强。
 * ★ 部门是从飞书审批那一行读出来的(`shipping_process.department`),不是让人挑的 ——
 *   挑错了就取错表。只有认不出来时才让人指定,所以「发货部门」平时是只读的一格。
 * ★ 生成走后台任务:读几百 MB 的海关表 + 抠图压图,单票一两分钟。页面靠轮询看状态,
 *   队列里有活才轮询,没有就停。
 * ★ 做完会自动贴回同一张飞书审批;贴失败不影响「发票已生成」这个事实,页面上能手动重发。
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
import { ElMessage } from "element-plus";
import { useRoute } from "vue-router";
import { useUserStoreHook } from "@/store/modules/user";
import PageHeader from "@/components/portal/PageHeader.vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import MaterialsPanel from "./MaterialsPanel.vue";
import SourcesDrawer from "./SourcesDrawer.vue";
import SyncDrawer from "./SyncDrawer.vue";
import {
  createInvoice,
  downloadInvoice,
  getInvoice,
  listInvoices,
  listInvoiceHistory,
  listVendors,
  lookupFbaCodes,
  previewInvoice,
  retryInvoice,
  sendInvoiceComment,
  type InvoicePreview,
  type InvoiceRun,
  type InvoiceVendor
} from "@/api/fba-invoice";

defineOptions({ name: "FbaInvoice" });

const STATUS_LABEL: Record<string, string> = {
  QUEUED: "排队中",
  RUNNING: "生成中",
  DONE: "已完成",
  FAILED: "已失败",
  WAITING_DATA: "等待补资料"
};
const route = useRoute();
const isAdmin = computed(() => useUserStoreHook().roles?.includes("admin"));
const sourcesDrawer = ref<InstanceType<typeof SourcesDrawer>>();
const syncDrawer = ref<InstanceType<typeof SyncDrawer>>();
const focusedInvoice = ref<InvoiceRun | null>(null);
const focusError = ref("");
async function loadFocusedInvoice() {
  const id = Number(route.query.invoice);
  if (!Number.isSafeInteger(id) || id <= 0) {
    focusedInvoice.value = null;
    focusError.value = "";
    return;
  }
  try {
    focusedInvoice.value = await getInvoice(id);
    focusError.value = "";
  } catch (e) {
    focusedInvoice.value = null;
    focusError.value = errText(e);
  }
}
watch(() => route.query.invoice, loadFocusedInvoice);

const file = ref<File | null>(null);
const dragging = ref(false);
const vendors = ref<InvoiceVendor[]>([]);
const preview = ref<InvoicePreview | null>(null);
const invoices = ref<InvoiceRun[]>([]);
/** 记录列表里展开的那一行。详情就长在这一行下面 —— 不在别的卡片里另开一块。 */
const expandedId = ref<number | null>(null);
/** 这次会话里刚点「生成」排进去的那条,第 2 步只留一句话指过去。 */
const justSubmittedId = ref<number | null>(null);
const allowFinished = ref(false);

const loading = reactive({
  preview: false,
  submit: false,
  list: false,
  retry: false,
  comment: false,
  download: false
});

const form = reactive({
  serialNumber: "",
  vendor: "",
  fbaCode: "",
  /** 审批里认不出、或压根没填审批号时,要人填 */
  department: "",
  /** 同上;没审批时按店铺名后缀推,推不出来才要人填 */
  country: ""
});

const DEPARTMENTS = [
  "演示人员005",
  "演示人员046",
  "演示人员015",
  "演示业务组02",
  "演示业务组01",
  "演示业务组03",
  "演示业务组04",
  "演示业务组05",
  "学习小组",
  "数字化"
];
const COUNTRIES = ["英国", "德国", "澳洲", "法国", "加拿大"];

let poller: number | null = null;

/** 审批带出来的货件号(新的在前)。多于一个时页面上给按钮切换。 */
const fbaCodes = ref<string[]>([]);
/** 上一次自动填进去的值 —— 只有输入框里还是它时才允许再次自动覆盖,运营手改过的不动。 */
let autoFilledFbaCode = "";

function applyFbaCodes(codes: string[]) {
  fbaCodes.value = codes;
  const current = form.fbaCode.trim();
  if (codes.length && (!current || current === autoFilledFbaCode)) {
    form.fbaCode = codes[0];
    autoFilledFbaCode = codes[0];
  }
}

/** 填了审批编号就自动带出货件号(用户要求),不用等到「读取并检查」。防抖 400ms,只认 6–20 位数字。 */
let fbaLookupTimer: number | null = null;
watch(
  () => form.serialNumber,
  serial => {
    if (fbaLookupTimer !== null) window.clearTimeout(fbaLookupTimer);
    const trimmed = serial.trim();
    if (!/^\d{6,20}$/.test(trimmed)) {
      applyFbaCodes([]);
      return;
    }
    fbaLookupTimer = window.setTimeout(async () => {
      try {
        const result = await lookupFbaCodes(trimmed);
        if (form.serialNumber.trim() === trimmed)
          applyFbaCodes(result.fbaCodes);
      } catch {
        // 查不到 / 不是自己的审批:这里不报错,「读取并检查」那一步会给出正式提示
      }
    }, 400);
  }
);

// 审批编号选填 —— 不填就只出文件、不贴飞书。
const canPreview = computed(() => !!file.value && !loading.preview);
const canSubmit = computed(
  () =>
    !!file.value &&
    !!preview.value &&
    !!form.vendor &&
    !!departmentText.value &&
    !!countryText.value &&
    !loading.submit
);

/** 排队里还有活才轮询 —— 没活就别每 5 秒打一次后端。 */
const liveInvoices = computed(() =>
  invoices.value.filter(
    i =>
      ["QUEUED", "RUNNING", "WAITING_DATA"].includes(i.status) ||
      ["QUEUED", "RUNNING", "WAITING_DATA"].includes(
        i.automationJob?.status ?? ""
      )
  )
);
const historyItems = ref<InvoiceRun[]>([]);
const historyPage = ref(1);
const historyPageSize = ref(10);
const historyTotal = ref(0);
const historySearch = ref("");
const historyKeyword = ref("");
let historyRequest = 0;
function searchHistory() {
  historyKeyword.value = historySearch.value.trim();
  historyPage.value = 1;
  void refreshList();
}
function changeHistorySize() {
  historyPage.value = 1;
  void refreshList();
}

const departmentText = computed(
  () => preview.value?.department || form.department || ""
);
const countryText = computed(
  () => preview.value?.country || form.country || ""
);
/** 这一票会不会贴回飞书 —— 只看审批号填没填。 */
const willPost = computed(() => !!preview.value?.approval);

/** 有几行要人工补。0 才算真的做完了 —— 这是运营最关心的一个数。 */
function gapsOf(inv: InvoiceRun): string {
  const gaps: string[] = [];
  if (inv.missingHs) gaps.push(`${inv.missingHs} 行缺海关编码`);
  if (inv.missingImages) gaps.push(`${inv.missingImages} 行缺产品图`);
  return gaps.join(" · ");
}

function statusTone(inv: InvoiceRun): string {
  // 没贴回审批比缺几个格子更要紧 —— 货代那边什么都没收到。
  if (inv.status === "DONE")
    return inv.commentFailed || gapsOf(inv) ? "warn" : "ok";
  if (inv.status === "FAILED") return "bad";
  if (inv.status === "WAITING_DATA") return "warn";
  return "run";
}
function statusText(inv: InvoiceRun): string {
  if (inv.status === "DONE" && inv.commentFailed) return "已生成·未贴回";
  return STATUS_LABEL[inv.status] ?? inv.status;
}

/** 后端 400/403/404 的 `detail` 才是给人看的那句话;axios 自己的 message 只有一句「status code 400」。 */
function errText(e: any): string {
  return (
    e?.response?.data?.detail || e?.detail || e?.message || "操作失败，请重试"
  );
}

function vendorOf(key: string): InvoiceVendor | undefined {
  return vendors.value.find(v => v.key === key);
}

function setFile(f: File | null) {
  file.value = f;
  // 换了文件,上一份检查结果就作废了 —— 留着会让人拿旧结论去生成新文件。
  preview.value = null;
}

function pickFile(event: Event) {
  const input = event.target as HTMLInputElement;
  setFile(input.files?.[0] ?? null);
  input.value = "";
}

function onDrop(event: DragEvent) {
  dragging.value = false;
  const dropped = event.dataTransfer?.files?.[0];
  if (dropped) setFile(dropped);
}

function clearFile() {
  setFile(null);
}

async function loadVendors() {
  try {
    vendors.value = (await listVendors()).items;
  } catch (error: any) {
    ElMessage.error(errText(error) || "读取服务商清单失败");
  }
}

async function refreshList() {
  const request = ++historyRequest;
  loading.list = true;
  try {
    const [data, history] = await Promise.all([
      listInvoices(20),
      listInvoiceHistory({
        page: historyPage.value,
        pageSize: historyPageSize.value,
        keyword: historyKeyword.value
      })
    ]);
    if (request !== historyRequest) return;
    historyItems.value = history.items;
    historyTotal.value = history.total;
    historyPage.value = history.page;
    invoices.value = data.items;
  } catch (error: any) {
    ElMessage.error(errText(error) || "读取发票记录失败");
  } finally {
    if (request === historyRequest) loading.list = false;
  }
}

/** 页面上手选的部门 / 国家什么时候该发给后端。
 *
 * ★ 没填审批号 → 部门 / 国家只有页面这一个来源,**一定发**。
 * ★ 填了审批号 → 以审批为准,页面上的值不发;只有审批里认不出(上一次检查返回 null、第 2 步冒出下拉)才发。
 *   之前的写法是「检查结果里有部门就不发」—— 可检查接口会把手选的部门原样回显,于是没填审批号那条路
 *   永远不发部门,点「生成」就 400「认不出发货部门」。 */
function manualParams() {
  const serial = form.serialNumber.trim();
  return {
    department:
      !serial || (preview.value && !preview.value.department)
        ? form.department
        : "",
    country:
      !serial || (preview.value && !preview.value.country) ? form.country : ""
  };
}

async function doPreview() {
  if (!file.value) return;
  loading.preview = true;
  try {
    const result = await previewInvoice({
      file: file.value,
      serialNumber: form.serialNumber.trim(),
      ...manualParams()
    });
    preview.value = result;
    // 猜到服务商就替运营填上,猜不到留空让他自己选(猜错的代价是做错一整张表)。
    if (result.guessedVendor && !form.vendor)
      form.vendor = result.guessedVendor;
    applyFbaCodes(result.fbaCodes);
  } catch (error: any) {
    preview.value = null;
    ElMessage.error(errText(error) || "检查失败");
  } finally {
    loading.preview = false;
  }
}

async function submit() {
  if (!file.value) return;
  loading.submit = true;
  try {
    const result = await createInvoice({
      file: file.value,
      serialNumber: form.serialNumber.trim(),
      vendor: form.vendor,
      fbaCode: form.fbaCode.trim(),
      ...manualParams()
    });
    justSubmittedId.value = result.invoice.id;
    ElMessage.success(result.note);
    await refreshList();
    expandRow(result.invoice.id);
  } catch (error: any) {
    ElMessage.error(errText(error) || "提交失败");
  } finally {
    loading.submit = false;
  }
}

async function doRetry(inv: InvoiceRun) {
  loading.retry = true;
  try {
    const result = await retryInvoice(inv.id);
    ElMessage.success(result.note);
    await refreshList();
    await loadFocusedInvoice();
    expandRow(result.invoice.id);
  } catch (error: any) {
    ElMessage.error(errText(error) || "重试失败");
  } finally {
    loading.retry = false;
  }
}

async function doDownload(inv: InvoiceRun) {
  loading.download = true;
  try {
    const blob = await downloadInvoice(inv.id);
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = inv.fileName || `发票-${inv.id}.xlsx`;
    link.click();
    URL.revokeObjectURL(url);
  } catch (error: any) {
    ElMessage.error(errText(error) || "下载失败");
  } finally {
    loading.download = false;
  }
}

async function doComment(inv: InvoiceRun) {
  loading.comment = true;
  try {
    const result = await sendInvoiceComment(inv.id, allowFinished.value);
    // posted=false 是「贴过了没重复发」,不是失败 —— 别用 error 吓人。
    if (result.posted) ElMessage.success(result.note);
    else ElMessage.info(result.note);
  } catch (error: any) {
    ElMessage.error(errText(error) || "发送失败");
  } finally {
    loading.comment = false;
  }
}

const justSubmitted = computed(() =>
  justSubmittedId.value === null
    ? null
    : (invoices.value.find(i => i.id === justSubmittedId.value) ?? null)
);

/** 展开某一行并滚到它跟前 —— 刚生成 / 刚重做的那票要让人一眼看到落在哪。 */
function expandRow(id: number) {
  expandedId.value = id;
  void nextTick(() => {
    document
      .getElementById(`inv-row-${id}`)
      ?.scrollIntoView({ block: "nearest", behavior: "smooth" });
  });
}

/** 点一行:展开;再点一次:收起。 */
function toggleRow(inv: InvoiceRun) {
  expandedId.value = expandedId.value === inv.id ? null : inv.id;
}

/** 没填审批号时,部门 / 国家是运营在页面上选的;选完自动重新检查,让「海关表里能对上」那两个数是真的。
 *  ★ 只在「已经读过文件、而且上一次检查没能查海关表」时才重跑 —— 别在填了审批号的正常流程里多打一次后端。 */
watch(
  () => [form.department, form.country],
  () => {
    if (!file.value || !preview.value || loading.preview) return;
    if (preview.value.customs.checked) return;
    void doPreview();
  }
);

/** ★ 滚的不是 window:pure-admin 的滚动容器是 layout 里的 `.el-scrollbar__wrap`,
 *   而且要带上祖先(左侧菜单自己也是个 el-scrollbar,裸选会命中它)。
 *   两个候选对应 layout 的 FixedHeader 两条分支。 */
function scrollPageToTop() {
  void nextTick(() => {
    const box =
      document.querySelector(".app-main .el-scrollbar__wrap") ??
      document.querySelector(".main-container .el-scrollbar__wrap");
    box?.scrollTo({ top: 0, behavior: "auto" });
  });
}

/** KeepAlive 开着,再次进页面走的是 `onActivated` 不是 `onMounted`。 */
onActivated(scrollPageToTop);

onMounted(async () => {
  scrollPageToTop();
  await Promise.all([loadVendors(), refreshList(), loadFocusedInvoice()]);
  poller = window.setInterval(() => {
    if (liveInvoices.value.length > 0) void refreshList();
    if (
      focusedInvoice.value &&
      (["WAITING_DATA", "QUEUED", "RUNNING"].includes(
        focusedInvoice.value.status
      ) ||
        ["WAITING_DATA", "QUEUED", "RUNNING"].includes(
          focusedInvoice.value.automationJob?.status ?? ""
        ))
    )
      void loadFocusedInvoice();
  }, 5000);
});
onBeforeUnmount(() => {
  if (poller !== null) window.clearInterval(poller);
});
</script>

<template>
  <div class="inv-page">
    <PageHeader
      title="服务商发票"
      subtitle="按发货计划表生成服务商发票；填了审批号的话，做完自动贴回那张飞书审批"
      ><el-button
        v-if="isAdmin"
        class="studio-ghost"
        @click="sourcesDrawer?.show()"
        >资料来源配置</el-button
      ><el-button
        v-if="isAdmin"
        class="studio-ghost"
        @click="syncDrawer?.show()"
        >资料双向同步</el-button
      ></PageHeader
    >
    <SourcesDrawer v-if="isAdmin" ref="sourcesDrawer" />
    <SyncDrawer v-if="isAdmin" ref="syncDrawer" />
    <SectionCard
      v-if="focusedInvoice || focusError"
      title="卡片关联发票"
      :subtitle="
        focusedInvoice
          ? `${focusedInvoice.shopName} · ${statusText(focusedInvoice)}`
          : ''
      "
    >
      <p v-if="focusError" class="inv-error">{{ focusError }}</p>
      <template v-if="focusedInvoice">
        <MaterialsPanel
          :invoice-id="focusedInvoice.id"
          :updated-at="focusedInvoice.updatedAt"
          @resumed="loadFocusedInvoice"
        />
        <p v-if="focusedInvoice.errorMessage" class="inv-error">
          {{ focusedInvoice.errorMessage }}
        </p>
        <p v-if="focusedInvoice.automationJob?.errorMessage" class="inv-error">
          自动任务：{{ focusedInvoice.automationJob.errorMessage }}
        </p>
        <el-button
          v-if="focusedInvoice.status === 'DONE'"
          class="studio-primary"
          :loading="loading.download"
          @click="doDownload(focusedInvoice)"
          >下载发票</el-button
        >
      </template>
    </SectionCard>

    <!-- ========== 1 · 读取并检查 ========== -->
    <section class="inv-card">
      <div class="inv-card-head">
        <h3>1 · 读取并检查</h3>
        <span class="inv-hint">
          检查只读表、不生成文件；审批编号选填，不填就只出文件、不贴飞书
        </span>
      </div>

      <div class="inv-intake">
        <div class="inv-field inv-field-serial">
          <span class="inv-label">飞书审批编号<em>选填</em></span>
          <el-input
            v-model="form.serialNumber"
            class="inv-control"
            placeholder="例如 202609090027；不填就只出文件"
            clearable
          />
          <span class="inv-sub">
            填了：做完自动贴回这张审批。不填：只生成文件，在下面的记录里下载，不碰飞书。
          </span>
        </div>

        <!-- 没填审批号就没有部门来源,检查前得先选 —— 否则「海关表里能对上」查不了 -->
        <div v-if="!form.serialNumber.trim()" class="inv-field inv-field-dept">
          <span class="inv-label"
            >发货部门<em class="req">不填审批号时必填</em></span
          >
          <el-select
            v-model="form.department"
            class="inv-control"
            placeholder="请选择"
          >
            <el-option
              v-for="d in DEPARTMENTS"
              :key="d"
              :label="d"
              :value="d"
            />
          </el-select>
          <span class="inv-sub"
            >决定用哪张海关编码汇总表，选错了整张表都取错</span
          >
        </div>

        <div class="inv-field inv-field-file">
          <span class="inv-label">
            发货计划 Excel<em>.xls / .xlsx</em>
            <em class="alarm">和 FBA 补货入库用的是同一份文件</em>
          </span>
          <div
            :class="['inv-drop', { 'is-over': dragging, 'has-file': !!file }]"
            @dragover.prevent="dragging = true"
            @dragleave.prevent="dragging = false"
            @drop.prevent="onDrop"
          >
            <IconifyIconOffline
              class="inv-drop-icon"
              :icon="file ? 'ph/file' : 'ri/upload-2-line'"
            />
            <span v-if="file" class="inv-file mono" :title="file.name">
              {{ file.name }}
            </span>
            <span v-else class="inv-file-hint">拖到这里，或</span>
            <label v-if="!file" class="inv-pick">
              <input
                type="file"
                accept=".xlsx,.xls"
                hidden
                @change="pickFile"
              />
              选择文件
            </label>
            <button v-else class="inv-clear" title="清除" @click="clearFile">
              <IconifyIconOffline icon="ph/x" />
            </button>
          </div>
          <span class="inv-sub">单个文件不超过 10MB</span>
        </div>

        <div class="inv-field inv-field-btn">
          <span class="inv-label">&nbsp;</span>
          <el-button
            type="primary"
            :disabled="!canPreview"
            :loading="loading.preview"
            @click="doPreview"
          >
            读取并检查
          </el-button>
        </div>
      </div>

      <div v-if="!preview" class="inv-slot">尚未读取文件</div>
      <template v-else>
        <dl class="inv-summary">
          <div>
            <dt>店铺</dt>
            <dd class="mono strong">{{ preview.plan.shopName }}</dd>
          </div>
          <div>
            <dt>服务商单号</dt>
            <dd class="mono">{{ preview.plan.serviceOrder }}</dd>
          </div>
          <div>
            <dt>实际发货</dt>
            <dd class="mono strong">
              {{ preview.plan.totalActualQuantity }} 件
            </dd>
          </div>
          <div>
            <dt>箱数</dt>
            <dd class="mono">{{ preview.plan.boxCount }} 箱</dd>
          </div>
          <div>
            <dt>SKU</dt>
            <dd class="mono">{{ preview.plan.skuCount }} 个</dd>
          </div>
          <div>
            <dt>发货部门</dt>
            <dd>{{ departmentText || "认不出" }}</dd>
          </div>
          <div>
            <dt>目的国</dt>
            <dd>{{ countryText || "认不出" }}</dd>
          </div>
          <div>
            <dt>做完</dt>
            <dd>{{ willPost ? "贴回审批" : "只出文件" }}</dd>
          </div>
          <div class="wide">
            <dt>物流渠道</dt>
            <dd>{{ preview.plan.logisticsChannel }}</dd>
          </div>
        </dl>

        <!-- 「这票要人工补几行」是这一步的正事,单独摆出来,别混进上面那排小字里 -->
        <div class="inv-gauge">
          <div class="inv-gauge-cell">
            <span class="inv-gauge-label">发货计划里的 SKU</span>
            <span class="inv-gauge-num mono">{{ preview.customs.total }}</span>
          </div>
          <div
            :class="[
              'inv-gauge-cell',
              !preview.customs.checked
                ? ''
                : preview.customs.withHs < preview.customs.total
                  ? 'is-warn'
                  : 'is-ok'
            ]"
          >
            <span class="inv-gauge-label">海关编码表里能对上</span>
            <span class="inv-gauge-num mono">{{
              preview.customs.checked ? preview.customs.withHs : "—"
            }}</span>
          </div>
          <div
            :class="[
              'inv-gauge-cell',
              !preview.customs.checked
                ? ''
                : preview.customs.withImage < preview.customs.total
                  ? 'is-warn'
                  : 'is-ok'
            ]"
          >
            <span class="inv-gauge-label">其中带产品图</span>
            <span class="inv-gauge-num mono">{{
              preview.customs.checked ? preview.customs.withImage : "—"
            }}</span>
          </div>
        </div>
        <span v-if="!preview.customs.checked" class="inv-sub">
          还没查海关表——先把{{ departmentText ? "" : "发货部门"
          }}{{ !departmentText && !countryText ? "和" : ""
          }}{{ countryText ? "" : "目的国" }}选上，选完会自动重新检查。
        </span>

        <!-- 具体缺的是哪几个 SKU:运营拿着这个去补海关表,不用打开发票一行行找 -->
        <div v-if="preview.customs.missingHs.length" class="inv-missing is-hs">
          <span class="inv-missing-label"
            >缺海关编码 {{ preview.customs.missingHs.length }} 个</span
          >
          <span class="inv-missing-list mono">{{
            preview.customs.missingHs.join("、")
          }}</span>
        </div>
        <div v-if="preview.customs.missingImage.length" class="inv-missing">
          <span class="inv-missing-label"
            >缺产品图 {{ preview.customs.missingImage.length }} 个</span
          >
          <span class="inv-missing-list mono">{{
            preview.customs.missingImage.join("、")
          }}</span>
        </div>
        <span v-if="preview.customs.checked" class="inv-sub">
          对不上的 SKU 会在发票上留空，生成完要运营自己补。缺得多的话，先去把
          <b>{{ departmentText || "对应部门" }}</b>
          的海关编码汇总表补齐再做，比事后补格子省事。
        </span>

        <div v-if="preview.note" class="inv-warn-box">
          <div class="inv-warn-row">
            <IconifyIconOffline icon="ph/warning" /><span>{{
              preview.note
            }}</span>
          </div>
        </div>
        <div v-if="preview.plan.warnings.length" class="inv-warn-box">
          <div
            v-for="(w, i) in preview.plan.warnings"
            :key="i"
            class="inv-warn-row"
          >
            <IconifyIconOffline icon="ph/warning" /><span>{{ w }}</span>
          </div>
        </div>
        <div v-if="!preview.approval" class="inv-note">
          <IconifyIconOffline icon="ph/info" />
          <span>没填审批编号，这一票只生成文件，不会往飞书贴任何东西。</span>
        </div>
        <div v-else-if="!preview.approval.isLive" class="inv-note">
          <IconifyIconOffline icon="ph/info" />
          <span
            >这张审批已经结束了。发票照样能做，贴回审批时要另外确认一次。</span
          >
        </div>
      </template>
    </section>

    <!-- ========== 2 · 选服务商并生成 ========== -->
    <section class="inv-card">
      <div class="inv-card-head">
        <h3>2 · 选服务商并生成</h3>
        <span class="inv-hint">
          生成在后台跑，单票一两分钟；{{
            !preview
              ? "填了审批号的话做完自动贴回审批"
              : willPost
                ? "做完自动贴回审批"
                : "这票没填审批号，做完在下面的记录里下载"
          }}
        </span>
      </div>

      <div v-if="!preview" class="inv-slot">请先读取并检查发货计划表</div>
      <template v-else>
        <div class="inv-vendors" role="radiogroup">
          <button
            v-for="v in vendors"
            :key="v.key"
            type="button"
            role="radio"
            :aria-checked="form.vendor === v.key"
            :disabled="!v.templateOk"
            :title="v.note || ''"
            :class="['inv-vendor', { 'is-on': form.vendor === v.key }]"
            @click="form.vendor = v.key"
          >
            <span class="inv-dot" />
            <span class="inv-vendor-body">
              <span class="inv-vendor-name">{{ v.display }}</span>
              <span class="inv-vendor-sub">
                <template v-if="!v.templateOk">模板读不到</template>
                <template v-else-if="v.hasImages">带产品图</template>
                <template v-else>不带图</template>
              </span>
            </span>
          </button>
        </div>

        <!-- 八稳的 D1 是下拉:计划表里的渠道名不在下拉里,生成后就得手选。选到八稳时提前说 -->
        <div
          v-if="
            form.vendor === 'bawen' && preview.channel?.bawen.listed === false
          "
          class="inv-warn-box"
        >
          <div class="inv-warn-row">
            <IconifyIconOffline icon="ph/warning" />
            <span>
              渠道名「{{
                preview.channel.bawen.value
              }}」不在八稳模板的下拉列表里。发票 D1
              会照原样写并加批注，生成后要在 D1
              从下拉里手选一个（普货/带电、卡派/快递派）。
              计划表里把渠道名改成下拉里的写法，以后就不用手选。
            </span>
          </div>
        </div>

        <div class="inv-extra">
          <div class="inv-field">
            <span class="inv-label">FBA 货件号<em>选填</em></span>
            <el-input
              v-model="form.fbaCode"
              class="inv-control"
              placeholder="例如 FBA18ABCDEFG"
              clearable
            />
            <span v-if="fbaCodes.length > 1" class="inv-sub">
              这张审批有 {{ fbaCodes.length }} 个货件号：
              <el-button
                v-for="code in fbaCodes"
                :key="code"
                text
                size="small"
                :type="form.fbaCode === code ? 'primary' : ''"
                @click="form.fbaCode = code"
              >
                {{ code }}
              </el-button>
            </span>
            <span v-else-if="fbaCodes.length === 1" class="inv-sub">
              从审批带出的货件号；不对的话可以改
            </span>
            <span v-else class="inv-sub"
              >填了就能带出收货仓地址和 refID；不填这几格留空</span
            >
          </div>

          <div v-if="preview.approval && !preview.department" class="inv-field">
            <span class="inv-label">发货部门<em class="req">必填</em></span>
            <el-select
              v-model="form.department"
              class="inv-control"
              placeholder="请选择"
            >
              <el-option
                v-for="d in DEPARTMENTS"
                :key="d"
                :label="d"
                :value="d"
              />
            </el-select>
            <span class="inv-sub">
              审批里认不出部门。部门决定用哪张海关编码汇总表，选错了整张表都取错。
            </span>
          </div>

          <div v-if="!preview.country" class="inv-field">
            <span class="inv-label">目的国<em class="req">必填</em></span>
            <el-select
              v-model="form.country"
              class="inv-control"
              placeholder="请选择"
            >
              <el-option
                v-for="c in COUNTRIES"
                :key="c"
                :label="c"
                :value="c"
              />
            </el-select>
            <span class="inv-sub">
              店铺名后缀认不出目的国（正常是 DEMO-E795-UK
              这种）。它决定读海关表的哪个 sheet 和用什么币种。
            </span>
          </div>
        </div>

        <div class="inv-confirm-row">
          <span class="inv-hint">
            <template v-if="form.vendor">
              将用「{{ vendorOf(form.vendor)?.display }}」的模板生成，
              <template v-if="willPost">
                做完贴回审批
                <b class="mono">{{ form.serialNumber.trim() }}</b>
              </template>
              <template v-else>只出文件、不贴飞书</template>
            </template>
            <template v-else>请先选一家服务商</template>
          </span>
          <el-button
            type="primary"
            :disabled="!canSubmit"
            :loading="loading.submit"
            @click="submit"
          >
            生成发票
          </el-button>
        </div>
      </template>

      <div v-if="!justSubmitted" class="inv-slot">尚未生成</div>
      <div v-else class="inv-note">
        <IconifyIconOffline icon="ph/info" />
        <span>
          已提交 <b class="mono">{{ justSubmitted.shopName }}</b> ·
          {{
            justSubmitted.vendorDisplay
          }}，进度、下载、重做都在下面的记录里（已经展开那一行）。
        </span>
      </div>
    </section>

    <!-- ========== 3 · 记录 ========== -->
    <section class="inv-card">
      <div class="inv-card-head">
        <h3>发票记录</h3>
        <span class="inv-hint"
          >管理员能看到所有人的；其他人看到自己的，管理员替你做的也在这里。点一行可以下载或重做</span
        >
        <!-- 刷新只管这个列表(有任务在跑时本来就 5 秒自动刷),所以放在这里,不放页头 -->
        <el-button
          text
          size="small"
          :loading="loading.list"
          class="inv-mini inv-refresh"
          @click="refreshList"
        >
          <IconifyIconOffline icon="ph/arrow-clockwise" />
          <span>刷新列表</span>
        </el-button>
      </div>
      <el-form inline @submit.prevent="searchHistory">
        <el-form-item label="审批号 / 店铺">
          <el-input
            v-model="historySearch"
            clearable
            maxlength="100"
            placeholder="输入审批编号或店铺"
            @clear="searchHistory"
          />
        </el-form-item>
        <el-form-item>
          <el-button type="primary" native-type="submit" :loading="loading.list"
            >搜索</el-button
          >
        </el-form-item>
      </el-form>
      <EmptyState
        v-if="!historyItems.length && !loading.list"
        icon="ph/tray"
        title="没有符合条件的记录"
        description="可修改搜索条件或清空搜索，查看历史记录。"
      />
      <div v-else class="inv-list">
        <div
          v-for="inv in historyItems"
          :id="`inv-row-${inv.id}`"
          :key="inv.id"
          class="inv-item"
        >
          <button
            :class="['inv-row', { 'is-active': expandedId === inv.id }]"
            @click="toggleRow(inv)"
          >
            <span class="inv-row-main">
              <span class="mono strong">{{ inv.shopName }}</span>
              <span class="inv-row-sub mono">{{ inv.serialNumber }}</span>
            </span>
            <span class="inv-row-mid">
              {{ inv.vendorDisplay }}
              <template v-if="inv.runId"> · 来自补货入库</template>
              <template v-if="!inv.hasApproval"> · 只出文件</template>
              <template v-if="inv.createdByAdmin"> · 管理员代建</template>
            </span>
            <span class="inv-row-step">
              {{
                inv.step ||
                (inv.commentFailed ? "没贴回审批，点进去重发" : "") ||
                gapsOf(inv) ||
                inv.updatedAt
              }}
            </span>
            <span :class="['inv-badge', `is-${statusTone(inv)}`]">
              {{ statusText(inv) }}
            </span>
          </button>
          <!-- 详情就长在这一行下面:点哪行看哪行,不跳到别的卡片去 -->
          <div v-if="expandedId === inv.id" class="inv-run is-nested">
            <div class="inv-run-head">
              <span :class="['inv-badge', `is-${statusTone(inv)}`]">
                {{ statusText(inv) }}
              </span>
              <span class="mono">{{ inv.shopName }}</span>
              <span class="sep">·</span>
              <span>{{ inv.vendorDisplay }}</span>
              <span class="sep">·</span>
              <span class="mono">{{ inv.serialNumber }}</span>
              <template v-if="inv.attemptCount > 1">
                <span class="sep">·</span
                ><span>第 {{ inv.attemptCount }} 次</span>
              </template>
              <template v-if="inv.createdByAdmin">
                <span class="sep">·</span>
                <span :title="`代建人 ${inv.createdByAdmin}`">管理员代建</span>
              </template>
            </div>

            <div v-if="inv.step" class="inv-step">
              <span v-if="inv.status === 'RUNNING'" class="inv-spinner" />
              <span>{{ inv.step }}</span>
            </div>

            <div v-if="inv.automationJob?.locked" class="inv-note">
              <template v-if="inv.status === 'WAITING_DATA'"
                >补齐下方在线资料后，可直接重新检查并恢复本票发票。</template
              >
              <template v-else-if="inv.automationJob.canTakeover">
                自动任务已失败，可点击“重做”接管发票，沿用原货件；原自动任务将停止重试。
              </template>
              <template v-else
                >这份发票仍由自动服务占用，请管理员到「FBA
                自动服务任务」核实或恢复。</template
              >
              任务号：{{ inv.automationJob.jobId }}
            </div>
            <div v-if="inv.errorMessage" class="inv-error">
              {{ inv.errorMessage }}
            </div>
            <div v-if="inv.automationJob?.errorMessage" class="inv-error">
              自动任务：{{ inv.automationJob.errorMessage }}
            </div>
            <MaterialsPanel
              :invoice-id="inv.id"
              :updated-at="inv.updatedAt"
              @resumed="refreshList"
            />

            <template v-if="inv.status === 'DONE'">
              <div v-if="gapsOf(inv)" class="inv-warn-box">
                <div class="inv-warn-row">
                  <IconifyIconOffline icon="ph/warning" />
                  <span>{{ gapsOf(inv) }}，这些格子要打开表自己补。</span>
                </div>
              </div>
              <div v-else class="inv-note">
                <IconifyIconOffline icon="ph/check-circle" />
                <span>已按现有资料生成，请核对发票内容并补齐缺项。</span>
              </div>
              <div class="inv-file-row">
                <IconifyIconOffline class="inv-drop-icon" icon="ph/file" />
                <span class="inv-file mono" :title="inv.fileName || ''">
                  {{ inv.fileName }}
                </span>
                <span v-if="inv.fileBytes" class="inv-sub inline">
                  {{ Math.round(inv.fileBytes / 1024) }} KB
                </span>
              </div>
            </template>

            <div class="inv-actions">
              <el-checkbox
                v-model="allowFinished"
                :disabled="!inv.hasApproval"
                label="审批已结束也发"
              />
              <el-button
                :disabled="
                  inv.status !== 'DONE' ||
                  !inv.hasApproval ||
                  !!inv.automationJob?.locked
                "
                :title="inv.hasApproval ? '' : '这份发票没绑审批编号，只能下载'"
                :loading="loading.comment"
                @click="doComment(inv)"
              >
                重发到审批
              </el-button>
              <el-button
                :disabled="
                  inv.status === 'QUEUED' ||
                  inv.status === 'RUNNING' ||
                  (!!inv.automationJob?.locked &&
                    !inv.automationJob.canTakeover &&
                    inv.status !== 'WAITING_DATA')
                "
                :loading="loading.retry"
                @click="doRetry(inv)"
              >
                {{ inv.status === "WAITING_DATA" ? "重新检查资料" : "重做" }}
              </el-button>
              <el-button
                type="primary"
                :disabled="inv.status !== 'DONE'"
                :loading="loading.download"
                @click="doDownload(inv)"
              >
                下载发票
              </el-button>
            </div>
          </div>
        </div>
      </div>
      <el-pagination
        v-model:current-page="historyPage"
        v-model:page-size="historyPageSize"
        :total="historyTotal"
        :page-sizes="[10, 20, 50]"
        layout="total, sizes, prev, pager, next"
        @current-change="refreshList"
        @size-change="changeHistorySize"
      />
    </section>
  </div>
</template>

<style scoped lang="scss">
.inv-page {
  display: flex;
  flex-direction: column;
  gap: 16px;
  padding-bottom: 32px;
}

.inv-refresh {
  margin-left: auto;
}

.inv-mini {
  display: inline-flex;
  gap: 6px;
  align-items: center;
  font-size: 13px;
}

.inv-card {
  padding: 16px;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: 10px;
}

.inv-card-head {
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

.inv-hint {
  font-size: 13px;
  color: var(--ink-muted);
}

.inv-sub {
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

.inv-intake {
  display: flex;
  flex-wrap: wrap;
  gap: 16px 20px;
  align-items: flex-start;
}

.inv-field {
  display: flex;
  flex: 0 1 auto;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
}

.inv-field-serial .inv-control {
  width: 300px;
}

.inv-field-dept .inv-control {
  width: 160px;
}

.inv-field-file .inv-drop {
  min-width: 380px;
}

.inv-label {
  margin: 0;
  font-size: 13.5px;
  font-weight: 600;
  color: var(--ink-body);
  white-space: nowrap;

  em {
    margin-left: 6px;
    font-style: normal;
    font-weight: 400;
    color: var(--ink-muted);

    &.req {
      color: var(--danger);
    }

    &.alarm {
      font-weight: 600;
      color: var(--warning);
    }
  }
}

.inv-control {
  width: 100%;
}

.inv-field .inv-sub {
  max-width: 100%;
}

.inv-drop {
  display: flex;
  flex-wrap: nowrap;
  gap: 8px;
  align-items: center;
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

.inv-drop-icon {
  flex-shrink: 0;
  font-size: 15px;
  color: var(--ink-muted);
}

.inv-file {
  flex: 1 1 auto;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  color: var(--ink-strong);
  white-space: nowrap;
}

.inv-file-hint {
  flex-shrink: 0;
  color: var(--ink-muted);
}

.inv-clear {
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

.inv-pick {
  color: var(--brand-600);
  cursor: pointer;

  &:hover {
    text-decoration: underline;
  }
}

.inv-slot {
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
}

.inv-summary {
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

/* 连体 hairline 决策条(STYLE.md §4.3):三格并排扫读「够不够齐」,
   只用 color-mix 低浓度语义底 + 左侧 3px 量规,不做卡片墙。 */
.inv-gauge {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  margin-top: 14px;
  overflow: hidden;
  border: 1px solid var(--line);
  border-radius: 8px;
}

.inv-gauge-cell {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 10px 14px;
  border-right: 1px solid var(--line);
  box-shadow: inset 3px 0 0 var(--line-strong);

  &:last-child {
    border-right: none;
  }

  &.is-ok {
    background: color-mix(in srgb, var(--success) 7%, transparent);
    box-shadow: inset 3px 0 0 var(--success);
  }

  &.is-warn {
    background: color-mix(in srgb, var(--warning) 8%, transparent);
    box-shadow: inset 3px 0 0 var(--warning);
  }
}

/* 缺失清单:紧贴量规,一行标签 + 一段可换行的 mono SKU 串。用 warning 浅底和量规里的 is-warn 同源。 */
.inv-missing {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 12px;
  align-items: baseline;
  padding: 8px 12px;
  margin-top: 8px;
  font-size: 13.5px;
  line-height: 1.6;
  background: color-mix(in srgb, var(--warning) 8%, transparent);
  border-radius: 8px;
}

.inv-missing-label {
  flex-shrink: 0;
  font-weight: 600;
  color: var(--ink-body);
}

.inv-missing-list {
  min-width: 0;
  color: var(--ink-strong);
  overflow-wrap: anywhere;
}

.inv-gauge-label {
  font-size: 13px;
  color: var(--ink-muted);
}

.inv-gauge-num {
  font-size: 19px;
  font-weight: 600;
  color: var(--ink-strong);
}

@media (width <= 720px) {
  .inv-gauge {
    grid-template-columns: 1fr;
  }

  .inv-gauge-cell {
    border-right: none;
    border-bottom: 1px solid var(--line);

    &:last-child {
      border-bottom: none;
    }
  }
}

.inv-warn-box {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin-top: 12px;
}

.inv-note,
.inv-warn-row {
  display: flex;
  gap: 8px;
  align-items: flex-start;
  padding: 8px 12px;
  margin-top: 12px;
  font-size: 13.5px;
  line-height: 1.65;
  color: var(--ink-body);
  border-radius: 8px;
}

.inv-warn-row {
  margin-top: 0;
  background: color-mix(in srgb, var(--warning) 10%, transparent);
}

.inv-note {
  background: color-mix(in srgb, var(--ink-muted) 7%, transparent);
}

.inv-error {
  padding: 10px 12px;
  margin-top: 10px;
  font-size: 13.5px;
  line-height: 1.65;
  color: var(--ink-body);
  white-space: pre-wrap;
  background: color-mix(in srgb, var(--danger) 9%, transparent);
  border-radius: 8px;
}

/* 服务商用 hairline 行列表,不做卡片墙(STYLE.md §4.2)。自己画圆点,
   不用 el-radio —— 它的 label 槽会把副行缩到圆点右边、和主行对不齐。 */
.inv-vendors {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(200px, 1fr));
  gap: 0 16px;
}

.inv-vendor {
  display: flex;
  gap: 10px;
  align-items: center;
  padding: 9px 8px;
  font: inherit;
  text-align: left;
  cursor: pointer;
  background: none;
  border: none;
  border-bottom: 1px solid var(--line);

  &:hover:not(:disabled) {
    background: color-mix(in srgb, var(--ink-muted) 5%, transparent);
  }

  &:disabled {
    cursor: not-allowed;
    opacity: 0.5;
  }

  &.is-on {
    box-shadow: inset 2px 0 0 var(--brand-600);
  }
}

.inv-dot {
  flex-shrink: 0;
  width: 12px;
  height: 12px;
  border: 1px solid var(--line-strong);
  border-radius: 50%;

  .inv-vendor.is-on & {
    border: 4px solid var(--brand-600);
  }
}

.inv-vendor-body {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.inv-vendor-name {
  font-size: 13.5px;
  color: var(--ink-strong);
}

.inv-vendor-sub {
  font-size: 12.5px;
  color: var(--ink-muted);
}

.inv-extra {
  display: flex;
  flex-wrap: wrap;
  gap: 16px 20px;
  align-items: flex-start;
  margin-top: 16px;

  .inv-control {
    width: 240px;
  }
}

.inv-confirm-row {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  align-items: center;
  justify-content: space-between;
  padding-top: 14px;
  margin-top: 16px;
  border-top: 1px solid var(--line);
}

.inv-run {
  padding: 12px;
  margin-top: 14px;
  border: 1px solid var(--line);
  border-radius: 8px;

  /* 嵌在记录行下面:贴着行、左侧沿用行的 brand 竖条,一眼看出是它的子级 */
  &.is-nested {
    margin: 0 0 6px;
    border-top: none;
    border-radius: 0 0 8px 8px;
    box-shadow: inset 2px 0 0 var(--brand-600);
  }
}

.inv-item {
  display: flex;
  flex-direction: column;
}

.inv-run-head {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
  font-size: 13.5px;
  color: var(--ink-body);

  .sep {
    color: var(--ink-muted);
  }
}

.inv-step {
  display: flex;
  gap: 8px;
  align-items: center;
  margin-top: 10px;
  font-size: 13.5px;
  color: var(--ink-muted);
}

.inv-spinner {
  width: 12px;
  height: 12px;
  border: 2px solid color-mix(in srgb, var(--brand-600) 30%, transparent);
  border-top-color: var(--brand-600);
  border-radius: 50%;
  animation: inv-spin 0.9s linear infinite;
}

@keyframes inv-spin {
  to {
    transform: rotate(360deg);
  }
}

.inv-file-row {
  display: flex;
  gap: 8px;
  align-items: center;
  margin-top: 10px;
  font-size: 13.5px;
}

.inv-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: center;
  justify-content: flex-end;
  margin-top: 14px;
}

.inv-list {
  display: flex;
  flex-direction: column;
}

.inv-row {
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

.inv-row-main {
  display: flex;
  flex-direction: column;
  gap: 2px;
  font-size: 13.5px;
}

.inv-row-sub {
  font-size: 12.5px;
  color: var(--ink-muted);
}

.inv-row-mid {
  font-size: 13.5px;
  color: var(--ink-body);
}

.inv-row-step {
  overflow: hidden;
  text-overflow: ellipsis;
  font-size: 13.5px;
  color: var(--ink-muted);
  white-space: nowrap;
}

.inv-badge {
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
}

.mono {
  font-family: var(--font-mono);
}

.strong {
  font-weight: 600;
  color: var(--ink-strong);
}

@media (width <= 760px) {
  .inv-field-serial .inv-control,
  .inv-field-file .inv-drop,
  .inv-extra .inv-control {
    width: 100%;
    min-width: 0;
  }

  .inv-field {
    flex: 1 1 100%;
  }

  .inv-row {
    grid-template-columns: 1fr auto;
  }

  .inv-row-mid,
  .inv-row-step {
    display: none;
  }
}
</style>
