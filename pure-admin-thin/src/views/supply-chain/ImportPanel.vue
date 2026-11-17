<script setup lang="ts">
import { computed, onBeforeUnmount, reactive, ref, watch } from "vue";
import {
  ElMessage,
  ElMessageBox,
  genFileId,
  type UploadFile,
  type UploadRawFile,
  type UploadUserFile
} from "element-plus";
import { Upload, Refresh, Delete } from "@element-plus/icons-vue";
import {
  confirmImport,
  getImport,
  cancelImport,
  retryArchive,
  retryImportNotification,
  getImports,
  getImportWorksheets,
  previewImport,
  type ImportWorksheet,
  type ImportHistory,
  type ImportReceipt,
  type ImportPreview,
  type ImportRow
} from "@/api/supply-chain";
import type { ImportPrecheck } from "@/api/supply-chain";
import ImportWorkbench from "./ImportWorkbench.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import AssetImage from "./AssetImage.vue";
import ArchiveStatus from "./ArchiveStatus.vue";
import ImportNotifications from "./ImportNotifications.vue";
import ImportRowEditor from "./ImportRowEditor.vue";
import TemplateDownload from "./TemplateDownload.vue";
import { archiveLabels } from "./archive";
import {
  displayValue,
  uploadTime,
  editableRequirements,
  requirementMode,
  requirementName,
  importRowAvailable,
  errorMessage,
  RequestGate,
  selectedImportRows,
  jingpuSelectedRows,
  sourceLabel,
  lingxingLabel,
  validateWorkbook
} from "./logic";

const props = withDefaults(
  defineProps<{
    revision: number;
    mode?: "sourcing" | "direct";
    showTemplate?: boolean;
    directMode?: "standard" | "jingpu";
  }>(),
  { mode: "sourcing", showTemplate: true, directMode: "standard" }
);
const emit = defineEmits<{
  changed: [];
  open: [id: number];
  busy: [value: boolean];
}>();
const files = ref<UploadUserFile[]>([]);
const workbook = ref<File | null>(null);
const entryMode = computed(() => props.mode);
const worksheets = ref<ImportWorksheet[]>([]);
const selectedWorksheet = ref<number | null>(null);
const worksheetsLoading = ref(false);
const worksheetsError = ref("");
const worksheetsGate = new RequestGate();
const worksheetReady = computed(
  () =>
    !worksheetsLoading.value &&
    !worksheetsError.value &&
    worksheets.value.some(
      sheet => sheet.active && sheet.index === selectedWorksheet.value
    )
);
const activeWorksheetName = computed(
  () =>
    worksheets.value.find(sheet => sheet.index === selectedWorksheet.value)
      ?.name
);
const defaults = reactive({
  country: "",
  sale_price: undefined as number | undefined,
  shipping_mode: "",
  supplier_moq: undefined as number | undefined,
  product_measurements_confirmed: false
});
const preview = ref<ImportPreview | null>(null);
const jingpu = computed(() =>
  preview.value
    ? preview.value.receipt.direct_mode === "jingpu"
    : props.directMode === "jingpu"
);
const selection = ref<number[]>([]);
const page = ref(1);
const loading = ref(false);
const confirming = ref(false);
const error = ref("");
const receipt = ref<ImportReceipt | null>(null);
const recoveryId = ref<number | null>(null);
const uncertain = ref(false);
const editingRow = ref<ImportRow | null>(null);
const editingBusy = ref(false);
const editingDirty = ref(false);
const precheck = ref<ImportPrecheck | null>(null);
const canSubmitPrecheck = computed(
  () =>
    jingpu.value ||
    (!!precheck.value &&
      selectedRows.value.every(id =>
        precheck.value?.rows.some(
          row => row.row_number === id && row.status === "ready"
        )
      ))
);
const history = ref<ImportHistory[]>([]);
const historyPage = ref(1);
const historyTotal = ref(0);
const historyLoading = ref(false);
const historyError = ref("");
const previewGate = new RequestGate();
const historyGate = new RequestGate();
let alive = true;
const validRows = computed(
  () => preview.value?.rows.filter(importRowAvailable) || []
);
const selectedRows = computed(() =>
  (jingpu.value ? jingpuSelectedRows : selectedImportRows)(
    preview.value?.rows || [],
    selection.value
  )
);
const selectedReferenceCount = computed(
  () =>
    new Set(
      (preview.value?.rows || [])
        .filter(row => selectedRows.value.includes(row.row_number))
        .flatMap(row => (row.component_references || []).map(item => item.sku))
    ).size
);
const visibleRows = computed(
  () => preview.value?.rows.slice((page.value - 1) * 20, page.value * 20) || []
);
function invalidate() {
  precheck.value = null;
  editingRow.value = null;
  previewGate.cancel();
  preview.value = null;
  selection.value = [];
  receipt.value = null;
  recoveryId.value = null;
  uncertain.value = false;
  error.value = "";
  loading.value = false;
}
function removeWorkbook() {
  if (loading.value || confirming.value || editingBusy.value) return;
  workbook.value = null;
  files.value = [];
  invalidate();
}
function edited(result: ImportPreview) {
  adoptPreview(result);
  editingRow.value = null;
  ElMessage.success("资料已保存，请核对校验结果后确认录入");
  void loadHistory();
}
function selectWorkbook(raw: File) {
  if (loading.value || confirming.value) {
    ElMessage.warning("正在处理当前批次，请完成后再选择工作簿");
    return;
  }
  if (workbook.value) {
    ElMessage.warning("请先移除当前工作簿");
    return;
  }
  const problem = validateWorkbook(raw);
  if (problem) {
    error.value = problem;
    files.value = [];
    return;
  }
  invalidate();
  workbook.value = raw;
  const uid = (raw as UploadRawFile).uid ?? genFileId();
  files.value = [
    {
      name: raw.name,
      size: raw.size,
      uid,
      status: "ready",
      raw: Object.assign(raw, { uid })
    }
  ];
}
function choose(file: UploadFile) {
  if (file.raw) selectWorkbook(file.raw);
  else error.value = "文件读取失败";
}
defineExpose({ selectWorkbook });
async function loadWorksheets() {
  worksheetsGate.cancel();
  worksheets.value = [];
  selectedWorksheet.value = null;
  worksheetsError.value = "";
  worksheetsLoading.value = false;
  const file = workbook.value;
  if (!file || entryMode.value !== "direct") return;
  const request = worksheetsGate.begin();
  worksheetsLoading.value = true;
  try {
    const result = await getImportWorksheets(file, request.signal);
    if (
      !request.current() ||
      workbook.value !== file ||
      entryMode.value !== "direct"
    )
      return;
    if (!result.worksheets.length) {
      worksheetsError.value = "工作簿中没有可录入的工作表";
      return;
    }
    worksheets.value = result.worksheets;
    const activeSheets = result.worksheets.filter(sheet => sheet.active);
    if (activeSheets.length !== 1) {
      worksheetsError.value =
        "无法确定当前激活页，请在 Excel 中切换到产品页并保存后重新上传";
      return;
    }
    selectedWorksheet.value = activeSheets[0].index;
  } catch (e) {
    if (request.current()) worksheetsError.value = errorMessage(e);
  } finally {
    if (request.current()) worksheetsLoading.value = false;
  }
}
async function parse() {
  if (!workbook.value || loading.value || confirming.value) return;
  if (entryMode.value === "direct" && !worksheetReady.value) {
    error.value = worksheetsError.value || "正在读取当前激活工作表，请稍候";
    return;
  }
  if (
    entryMode.value === "direct" &&
    props.directMode !== "jingpu" &&
    !defaults.product_measurements_confirmed
  ) {
    error.value = "请确认原表长宽高为产品尺寸(cm)，实重为产品净重(kg)";
    return;
  }
  if (
    defaults.sale_price != null &&
    !(Number.isFinite(defaults.sale_price) && defaults.sale_price > 0)
  ) {
    error.value = "售价必须大于 0；未知时请留空";
    return;
  }
  const request = previewGate.begin();
  loading.value = true;
  error.value = "";
  receipt.value = null;
  preview.value = null;
  try {
    const result = await previewImport(
      workbook.value,
      {
        country: defaults.country.trim() || undefined,
        sale_price: defaults.sale_price ?? undefined,
        shipping_mode: defaults.shipping_mode.trim() || undefined,
        entry_mode: entryMode.value,
        ...(entryMode.value === "direct"
          ? { direct_mode: props.directMode }
          : {}),
        sheet_index:
          entryMode.value === "direct" &&
          typeof selectedWorksheet.value === "number"
            ? selectedWorksheet.value
            : undefined,
        supplier_moq:
          entryMode.value === "direct" ? defaults.supplier_moq : undefined,
        product_measurements_confirmed:
          entryMode.value === "direct" &&
          defaults.product_measurements_confirmed
      },
      request.signal
    );
    if (!request.current()) return;
    adoptPreview(result);
    void loadHistory();
  } catch (e) {
    if (request.current()) error.value = errorMessage(e);
  } finally {
    if (request.current()) loading.value = false;
  }
}
function adoptPreview(result: ImportPreview) {
  precheck.value = null;
  if ((result.receipt.entry_mode || "sourcing") !== entryMode.value) {
    throw new Error(
      entryMode.value === "direct"
        ? "该批次属于供应链寻源，请在开发需求与寻源中查看"
        : "该批次属于直接录入，请在本地录入产品中查看"
    );
  }
  preview.value = result;
  recoveryId.value = result.id;
  uncertain.value = false;
  receipt.value = result.status === "preview" ? null : result.receipt;
  selection.value = result.rows
    .filter(importRowAvailable)
    .map(row => row.row_number);
  page.value = 1;
}
async function restore(id: number) {
  if (
    loading.value ||
    confirming.value ||
    editingBusy.value ||
    editingDirty.value
  )
    return;
  const request = previewGate.begin();
  loading.value = true;
  error.value = "";
  preview.value = null;
  receipt.value = null;
  selection.value = [];
  recoveryId.value = id;
  try {
    const result = await getImport(id, request.signal);
    if (request.current()) adoptPreview(result);
  } catch (e) {
    if (request.current()) error.value = errorMessage(e);
  } finally {
    if (request.current()) loading.value = false;
  }
}
async function retryBatchArchive() {
  const id = receipt.value?.archive?.batch_id;
  if (
    !id ||
    !receipt.value?.archive?.can_retry ||
    loading.value ||
    confirming.value
  )
    return;
  confirming.value = true;
  try {
    const result = await retryArchive(id);
    if (!alive) return;
    if (preview.value?.id === id) adoptReceipt(result);
    void loadHistory();
  } catch (e) {
    if (alive) error.value = errorMessage(e);
  } finally {
    if (alive) confirming.value = false;
  }
}
function adoptReceipt(result: ImportReceipt) {
  receipt.value = result;
  if (preview.value) {
    const results = new Map(result.results.map(row => [row.row_number, row]));
    preview.value = {
      ...preview.value,
      status: result.status,
      receipt: result,
      rows: preview.value.rows.map(row => {
        const processed = results.get(row.row_number);
        return {
          ...row,
          result: processed?.status === "pending" ? null : processed
        };
      })
    };
  }
  selection.value = [];
}
async function cancelBatch(row: ImportHistory) {
  if (loading.value || confirming.value) return;
  confirming.value = true;
  try {
    await ElMessageBox.confirm(
      `取消批次 ${row.id} 的未导入行？已创建的任务不受影响。`,
      "取消剩余导入",
      {
        type: "warning",
        confirmButtonText: "确认取消",
        cancelButtonText: "返回"
      }
    );
    if (!alive) return;
    const result = await cancelImport(row.id);
    if (!alive) return;
    if (preview.value?.id === row.id) {
      adoptReceipt(result);
      workbook.value = null;
      files.value = [];
    }
    ElMessage.success("剩余导入已取消");
    void loadHistory();
  } catch (e) {
    if (alive && e !== "cancel" && e !== "close") {
      error.value = errorMessage(e);
      recoveryId.value = row.id;
      uncertain.value = true;
      void loadHistory();
    }
  } finally {
    if (alive) confirming.value = false;
  }
}
function toggleRow(row: ImportRow, checked: unknown) {
  selection.value = checked
    ? [...new Set([...selection.value, row.row_number])]
    : selection.value.filter(id => id !== row.row_number);
}
async function confirm() {
  if (
    !preview.value ||
    !selectedRows.value.length ||
    confirming.value ||
    loading.value ||
    editingDirty.value ||
    uncertain.value
  )
    return;
  const batch = preview.value;
  if (batch.receipt.entry_mode === "direct" && !canSubmitPrecheck.value) {
    error.value = "请先保存修改并预检所选资料，再确认录入";
    return;
  }
  const rowNumbers = [...selectedRows.value];
  confirming.value = true;
  error.value = "";
  try {
    if (batch.receipt?.entry_mode === "direct") {
      await ElMessageBox.confirm(
        jingpu.value
          ? `确认按表录入 ${selectedRows.value.length} 个新商品，并引用 ${selectedReferenceCount.value} 款已有子品？共用子品只建一次，组合按显示的组成录入。未提供的可选资料不补造，已有商品不覆盖。提交后由服务器处理，结果未知时只核验。`
          : `确认将选中的 ${selectedRows.value.length} 个新商品加入领星录入队列，并引用 ${selectedReferenceCount.value} 款已有子品？已有子品只引用，不重复创建或改写资料。不经过供应链寻源，不计采购绩效，不填写采购员；新商品仍需通过品类、风险和重复 SKU 校验。`,
        "确认运营直接录入",
        {
          confirmButtonText: "确认录入",
          cancelButtonText: "返回核对",
          type: "warning"
        }
      );
      if (!alive || preview.value !== batch) return;
    }
    const result = await confirmImport(
      batch.id,
      rowNumbers,
      batch.receipt.entry_mode === "direct"
        ? precheck.value?.fingerprint
        : undefined
    );
    if (!alive) return;
    adoptReceipt(result);
    emit("changed");
    ElMessage.success(
      `本批累计创建 ${result.created} 个任务，剩余 ${result.pending} 行`
    );
    void loadHistory();
  } catch (e) {
    if (alive) {
      if (e === "cancel" || e === "close") return;
      error.value = errorMessage(e);
      const status = (e as { response?: { status?: number } })?.response
        ?.status;
      if (status === 409 || status === 422) {
        precheck.value = null;
        return;
      }
      // Reconcile an uncertain write by reading its durable receipt, never by uploading again.
      uncertain.value = true;
      selection.value = [];
      try {
        const latest = await getImport(recoveryId.value!);
        if (alive) {
          adoptPreview(latest);
          selection.value = [];
          emit("changed");
          error.value = `${errorMessage(e)} 已重新核对批次结果。`;
        }
      } catch {
        // Keep the explicit read-only recovery action available when reconciliation fails.
      }
      void loadHistory();
    }
  } finally {
    if (alive) confirming.value = false;
  }
}
async function retryNotice(eventId: number) {
  if (!preview.value || confirming.value || loading.value) return;
  const batchId = preview.value.id;
  confirming.value = true;
  try {
    const result = await retryImportNotification(batchId, eventId);
    if (!alive || preview.value?.id !== batchId) return;
    adoptReceipt(result);
    const notice = result.notifications?.find(item => item.id === eventId);
    if (notice?.status === "sent") ElMessage.success(notice.message);
    else ElMessage.warning(notice?.message || "请刷新核对通知状态");
    void loadHistory();
  } catch (e) {
    if (alive) {
      ElMessage.warning(`${errorMessage(e)} 请刷新通知状态，勿重复上传。`);
      try {
        const latest = await getImport(batchId);
        if (alive && preview.value?.id === batchId) adoptPreview(latest);
      } catch {
        // Only read back after an uncertain send; never retry the write automatically.
      }
    }
  } finally {
    if (alive) confirming.value = false;
  }
}
async function loadHistory() {
  const request = historyGate.begin();
  historyLoading.value = true;
  historyError.value = "";
  history.value = [];
  try {
    const result = await getImports(
      historyPage.value,
      20,
      request.signal,
      entryMode.value,
      entryMode.value === "direct" ? props.directMode : undefined
    );
    if (request.current()) {
      history.value = result.items;
      historyTotal.value = result.total;
    }
  } catch (e) {
    if (request.current()) historyError.value = errorMessage(e);
  } finally {
    if (request.current()) historyLoading.value = false;
  }
}
watch(() => Object.values(defaults), invalidate);
watch([workbook, entryMode], loadWorksheets);
watch(() => props.revision, loadHistory, { immediate: true });
watch(historyPage, loadHistory);
watch(
  [loading, confirming, editingBusy, editingDirty],
  values => emit("busy", values.some(Boolean)),
  { immediate: true }
);
onBeforeUnmount(() => {
  alive = false;
  previewGate.cancel();
  historyGate.cancel();
  worksheetsGate.cancel();
});
</script>

<template>
  <section>
    <div v-if="showTemplate" class="sc-toolbar">
      <TemplateDownload :mode="entryMode" />
    </div>
    <el-form
      label-position="top"
      :disabled="loading || confirming"
      class="sc-section"
    >
      <div class="sc-form-grid">
        <el-form-item label="需求工作簿 (.xlsx)" required class="sc-wide">
          <el-upload
            v-model:file-list="files"
            class="sc-workbook-upload"
            drag
            :auto-upload="false"
            :disabled="loading || confirming"
            accept=".xlsx"
            :limit="1"
            :on-change="choose"
            :on-remove="removeWorkbook"
            :on-exceed="() => ElMessage.warning('请先移除当前工作簿')"
          >
            <el-icon class="sc-workbook-upload-icon"><Upload /></el-icon>
            <span>选择工作簿 (.xlsx)</span>
            <template #tip
              ><p class="sc-muted">
                {{
                  entryMode === "direct"
                    ? jingpu
                      ? ".xlsx，最多 500 行、20MB；按列名读取，列顺序不限，至少提供 SKU 和品名。"
                      : ".xlsx，最多 500 行、20MB；精铺与铺货模板均可使用。"
                    : ".xlsx，最多 500 行、20MB；新版铺货模板 v2，兼容原十列需求表。"
                }}
              </p></template
            >
          </el-upload>
          <el-button
            v-if="workbook"
            class="studio-ghost"
            :icon="Delete"
            :disabled="loading || confirming"
            @click="removeWorkbook"
            >移除工作簿</el-button
          >
        </el-form-item>
        <el-form-item
          v-if="entryMode === 'direct' && workbook"
          label="本次录入工作表"
          class="sc-wide"
        >
          <span v-if="worksheetsLoading" class="sc-muted" role="status"
            >正在读取工作表…</span
          >
          <span v-else-if="worksheetReady"
            >{{ activeWorksheetName }}（当前激活页）</span
          >
          <el-alert
            v-if="worksheetsError"
            :title="worksheetsError"
            type="error"
            :closable="false"
          >
            <el-button text @click="loadWorksheets">重新读取工作表</el-button>
          </el-alert>
        </el-form-item>
        <el-form-item v-if="!jingpu" label="批次国家（选填）"
          ><el-input v-model="defaults.country" maxlength="40"
        /></el-form-item>
        <el-form-item v-if="!jingpu" label="批次售价（选填，站点币种）"
          ><el-input-number
            v-model="defaults.sale_price"
            :min="0.01"
            :max="1000000"
            :precision="2"
            :controls="false"
        /></el-form-item>
        <el-form-item v-if="!jingpu" label="运输方式（选填）"
          ><el-select
            v-model="defaults.shipping_mode"
            clearable
            filterable
            allow-create
            default-first-option
            ><el-option label="海运" value="海运" /><el-option
              label="空运"
              value="空运" /><el-option label="铁路" value="铁路" /><el-option
              label="快递"
              value="快递" /></el-select
        ></el-form-item>
        <template v-if="entryMode === 'direct' && !jingpu">
          <el-form-item label="供应商起订量（选填，未填默认 1）">
            <el-input-number
              v-model="defaults.supplier_moq"
              :min="1"
              :max="10000000"
              :precision="0"
            />
          </el-form-item>
          <el-form-item class="sc-wide" label="原表测量口径" required>
            <el-checkbox
              v-model="defaults.product_measurements_confirmed"
              class="sc-measurement-confirm"
            >
              长宽高为产品尺寸（cm），实重为产品净重（kg），不含包装
            </el-checkbox>
          </el-form-item>
        </template>
      </div>
      <el-button
        type="primary"
        :disabled="!workbook || (entryMode === 'direct' && !worksheetReady)"
        :loading="loading"
        @click="parse"
        >{{ jingpu ? "读取产品表" : "解析并预览" }}</el-button
      >
    </el-form>
    <el-alert
      v-if="error"
      :title="error"
      :type="uncertain ? 'warning' : 'error'"
      :closable="false"
    >
      <el-button
        v-if="recoveryId"
        :disabled="loading || confirming"
        text
        @click="restore(recoveryId)"
        >重新核对批次</el-button
      >
    </el-alert>
    <el-alert
      v-if="receipt"
      :title="
        receipt.entry_mode === 'direct'
          ? `本批累计确认 ${receipt.created} 个直接录入任务（非领星完成回执），引用已有子品 ${receipt.referenced || 0} 款，跳过 ${receipt.skipped} 行，待导入 ${receipt.pending} 行`
          : `本批累计创建 ${receipt.created} 个任务，跳过 ${receipt.skipped} 行，剩余待导入 ${receipt.pending} 行`
      "
      type="success"
      :closable="false"
    >
      <template #default
        ><el-button
          v-if="receipt.task_ids.length"
          text
          @click="emit('open', receipt.task_ids[0])"
          >查看首个新任务</el-button
        ></template
      >
    </el-alert>
    <div v-if="receipt?.uploaded_at" class="sc-actions">
      <span>上传时间 {{ uploadTime(receipt.uploaded_at) }}</span>
      <span v-if="receipt.confirmed_at"
        >确认导入 {{ uploadTime(receipt.confirmed_at) }}</span
      >
    </div>
    <ImportNotifications
      :notices="receipt?.notifications || []"
      :disabled="loading || confirming"
      @retry="retryNotice"
      @refresh="preview && restore(preview.id)"
    />
    <ArchiveStatus
      v-if="receipt?.archive"
      :archive="receipt.archive"
      :disabled="loading || confirming"
      @refresh="restore(receipt.archive.batch_id)"
      @retry="retryBatchArchive"
    />
    <div
      v-loading="loading || confirming"
      :inert="loading || confirming"
      class="sc-section"
    >
      <template v-if="preview">
        <h3>
          批次 {{ preview.id }} · {{ preview.filename }} ·
          {{
            preview.receipt.entry_mode === "direct"
              ? jingpu
                ? "精铺直接录入领星"
                : "运营直接录入"
              : "供应链寻源"
          }}
        </h3>
        <div class="sc-toolbar">
          <span
            >共 {{ preview.rows.length }} 行 · 可导入 {{ validRows.length }} 行
            · 引用已有子品 {{ preview.counts.referenced || 0 }} 款 · 已选新建
            {{ selectedRows.length }} 行</span
          >
          <div class="sc-actions">
            <el-checkbox
              :disabled="uncertain || !validRows.length"
              :model-value="
                validRows.length > 0 && selectedRows.length === validRows.length
              "
              :indeterminate="
                selectedRows.length > 0 &&
                selectedRows.length < validRows.length
              "
              @change="
                selection = $event ? validRows.map(row => row.row_number) : []
              "
              >全部有效行</el-checkbox
            ><el-button
              type="primary"
              :disabled="
                !selectedRows.length ||
                uncertain ||
                editingBusy ||
                editingDirty ||
                (entryMode === 'direct' && !canSubmitPrecheck)
              "
              :loading="confirming"
              @click="confirm"
              >{{
                preview.receipt.entry_mode === "direct"
                  ? "确认直接录入"
                  : "确认导入"
              }}
              {{ selectedRows.length }} 行</el-button
            >
          </div>
        </div>
        <ImportWorkbench
          v-if="entryMode === 'direct'"
          :batch="preview"
          :selection="selectedRows"
          :disabled="uncertain || confirming || loading"
          @toggle="toggleRow"
          @saved="edited"
          @open="emit('open', $event)"
          @prechecked="precheck = $event"
          @invalidated="precheck = null"
          @uncertain="uncertain = true"
          @refresh="restore(preview.id)"
          @busy="editingBusy = $event"
          @dirty="editingDirty = $event"
        />
        <el-table v-else :data="visibleRows" row-key="row_number">
          <el-table-column width="48"
            ><template #default="{ row }"
              ><el-checkbox
                :model-value="selection.includes(row.row_number)"
                :disabled="!importRowAvailable(row) || uncertain"
                :aria-label="`选择${row.sheet_name || ''}第${row.excel_row_number || row.row_number}行`"
                @change="toggleRow(row, $event)" /></template
          ></el-table-column>
          <el-table-column label="工作表 / 行" min-width="140">
            <template #default="{ row }"
              >{{ row.sheet_name || "工作表" }} /
              {{ row.excel_row_number ?? row.row_number }}</template
            >
          </el-table-column>
          <el-table-column label="审核流程" min-width="130">
            <template #default="{ row }">{{
              row.workflow_version === 3
                ? "运营确认直录"
                : row.workflow_version === 2
                  ? "原运营终审"
                  : "主管审核"
            }}</template>
          </el-table-column>
          <el-table-column label="产品" min-width="280"
            ><template #default="{ row }"
              ><div class="sc-product-row">
                <AssetImage
                  :asset-id="row.image_asset_id"
                  :alt="row.product_name"
                />
                <div>
                  {{ row.product_name }}
                  <div class="sc-mono">{{ row.sku }}</div>
                  <p v-if="row.workflow_version === 3" class="sc-muted">
                    选品时间：{{
                      row.requirements.selection_date == null ||
                      row.requirements.selection_date === ""
                        ? "未填，按领星创建日"
                        : displayValue(row.requirements.selection_date)
                    }}
                  </p>
                </div>
              </div></template
            ></el-table-column
          >
          <el-table-column label="领星状态" min-width="160"
            ><template #default="{ row }"
              ><el-tag
                :type="
                  row.source_data?.lingxing_status === 'uploaded'
                    ? 'success'
                    : 'info'
                "
                >{{ lingxingLabel(row.source_data?.lingxing_status) }}</el-tag
              >
              <p v-if="row.registration" class="sc-muted">
                {{
                  {
                    queued: "待领星校验",
                    running: "正在录入",
                    blocked: "录入被拦截",
                    failed: "录入失败",
                    conflict: "存在冲突",
                    verification_required: "待核对领星结果",
                    completed: "录入任务已完成"
                  }[row.registration.status] || row.registration.status
                }}{{
                  row.registration.message
                    ? `：${row.registration.message}`
                    : ""
                }}
              </p>
            </template></el-table-column
          >
          <el-table-column label="现有资料" min-width="160"
            ><template #default="{ row }">{{
              sourceLabel(row.source_data?.match_state)
            }}</template></el-table-column
          >
          <el-table-column label="处理结果" min-width="230"
            ><template #default="{ row }"
              ><el-button
                v-if="row.result?.task_id"
                link
                type="primary"
                @click="emit('open', row.result.task_id)"
                >查看领星录入 / 补充资料 #{{ row.result.task_id }}</el-button
              >
              <span v-else-if="row.result" class="sc-muted">{{
                row.result.reason || "已跳过"
              }}</span>
              <span v-else-if="row.duplicate" class="sc-muted"
                >SKU 已存在或批次内重复，不覆盖原任务</span
              >
              <p v-for="(problem, i) in row.errors" :key="i" class="sc-danger">
                {{ problem }}
              </p>
              <p
                v-for="(note, i) in row.warnings || []"
                :key="`note-${i}`"
                class="sc-muted"
              >
                {{ note }}
              </p>
              <span v-if="importRowAvailable(row)">可导入</span></template
            ></el-table-column
          >
          <el-table-column label="操作" width="120" fixed="right">
            <template #default="{ row }">
              <el-button
                v-if="
                  row.can_edit &&
                  !row.result &&
                  ['preview', 'partial'].includes(preview.status)
                "
                text
                :disabled="uncertain"
                @click="editingRow = row"
                >在线补充</el-button
              >
            </template>
          </el-table-column>
          <el-table-column type="expand"
            ><template #default="{ row }"
              ><div v-if="row.image_asset_ids?.length > 1" class="sc-actions">
                <AssetImage
                  v-for="id in row.image_asset_ids"
                  :key="id"
                  :asset-id="id"
                  :alt="row.product_name"
                />
              </div>
              <dl class="sc-facts">
                <template
                  v-for="(value, key) in editableRequirements(
                    row.requirements,
                    requirementMode(
                      row.workflow_version,
                      preview.receipt.entry_mode
                    )
                  )"
                  :key="key"
                  ><dt>{{ requirementName(String(key)) }}</dt>
                  <dd>{{ displayValue(value) }}</dd></template
                >
              </dl></template
            ></el-table-column
          >
        </el-table>
        <el-pagination
          v-if="entryMode !== 'direct'"
          v-model:current-page="page"
          :page-size="20"
          :total="preview.rows.length"
          layout="total, prev, pager, next"
          class="sc-pagination"
        />
      </template>
      <EmptyState
        v-else
        :title="loading ? '正在解析工作簿' : '尚未生成导入预览'"
      />
    </div>
    <div class="sc-section">
      <div class="sc-toolbar">
        <h3>我的导入历史</h3>
        <el-tooltip content="刷新历史"
          ><el-button
            :icon="Refresh"
            :loading="historyLoading"
            aria-label="刷新导入历史"
            @click="loadHistory"
        /></el-tooltip>
      </div>
      <el-alert
        v-if="historyError"
        :title="historyError"
        type="error"
        :closable="false"
      />
      <el-table v-loading="historyLoading" :data="history">
        <el-table-column prop="id" label="批次" width="90" />
        <el-table-column label="文件" min-width="200"
          ><template #default="{ row }">{{
            row.filename || "未提供文件名"
          }}</template></el-table-column
        >
        <el-table-column label="上传时间" min-width="180">
          <template #default="{ row }">{{
            uploadTime(row.created_at)
          }}</template>
        </el-table-column>
        <el-table-column label="分配提醒" min-width="220">
          <template #default="{ row }">
            <span v-if="row.receipt?.notifications?.length">{{
              row.receipt.notifications.map(item => item.message).join("；")
            }}</span>
            <span v-else>{{
              row.receipt?.entry_mode === "direct"
                ? "直接录入，无需寻源分配"
                : "暂无发送记录"
            }}</span>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="130"
          ><template #default="{ row }">{{
            {
              preview: "待确认",
              previewed: "待确认",
              confirmed: "已确认",
              partial: "部分已导入",
              cancelled: "已取消剩余",
              failed: "失败"
            }[row.status] ||
            row.status ||
            "未提供"
          }}</template></el-table-column
        >
        <el-table-column
          prop="row_count"
          label="行数"
          width="90"
          align="right"
        />
        <el-table-column label="确认时间" min-width="180">
          <template #default="{ row }">{{
            uploadTime(row.confirmed_at)
          }}</template>
        </el-table-column>
        <el-table-column label="共享盘归档" min-width="140">
          <template #default="{ row }">{{
            archiveLabels[row.receipt.archive?.status] || "未安排归档"
          }}</template>
        </el-table-column>
        <el-table-column label="累计结果" min-width="230">
          <template #default="{ row }"
            >创建 {{ row.receipt.created }} · 跳过 {{ row.receipt.skipped }} ·
            待导入 {{ row.receipt.pending }}</template
          >
        </el-table-column>
        <el-table-column label="操作" min-width="220" fixed="right">
          <template #default="{ row }">
            <el-button
              link
              type="primary"
              :disabled="loading || confirming || editingBusy || editingDirty"
              @click="restore(row.id)"
              >{{
                ["preview", "partial"].includes(row.status)
                  ? "继续处理"
                  : "查看结果"
              }}</el-button
            >
            <el-button
              v-if="['preview', 'partial'].includes(row.status)"
              link
              type="danger"
              :disabled="loading || confirming"
              @click="cancelBatch(row)"
              >取消剩余</el-button
            >
          </template>
        </el-table-column>
        <template #empty
          ><EmptyState
            :title="
              historyLoading
                ? '加载历史中'
                : historyError
                  ? '导入历史暂不可用'
                  : '暂无导入记录'
            "
        /></template>
      </el-table>
      <el-pagination
        v-model:current-page="historyPage"
        :disabled="historyLoading"
        :page-size="20"
        :total="historyTotal"
        layout="total, prev, pager, next"
        class="sc-pagination"
      />
    </div>
    <el-dialog
      :model-value="!!editingRow"
      title="在线补充录入资料"
      class="sc-dialog"
      width="min(760px, calc(100vw - 24px))"
      append-to-body
      :close-on-click-modal="false"
      :close-on-press-escape="!editingBusy"
      :show-close="!editingBusy"
      @update:model-value="!editingBusy && (editingRow = null)"
    >
      <ImportRowEditor
        v-if="editingRow && preview"
        :key="`${preview.id}-${editingRow.row_number}-${editingRow.edit_version}`"
        :batch-id="preview.id"
        :row="editingRow"
        @busy="editingBusy = $event"
        @saved="edited"
        @cancel="editingRow = null"
      />
    </el-dialog>
  </section>
</template>

<style scoped>
.sc-measurement-confirm {
  height: auto;
  align-items: flex-start;
}
.sc-measurement-confirm :deep(.el-checkbox__label) {
  white-space: normal;
  overflow-wrap: anywhere;
  line-height: var(--leading-relaxed, 1.6);
}
</style>
