<script setup lang="ts">
import "./clearance-ui.scss";
import { readReviewView, writeReviewView } from "./review-view-state";
import PlanChoice from "./PlanChoice.vue";
import ProductCorrection from "./ProductCorrection.vue";
import ProductIdentity from "./ProductIdentity.vue";
import PurchasePlans from "./PurchasePlans.vue";
import {
  computed,
  ref,
  onMounted,
  onBeforeUnmount,
  onActivated,
  onDeactivated,
  watch
} from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { http } from "@/utils/http";
import { emitter } from "@/utils/mitt";
import SectionCard from "@/components/portal/SectionCard.vue";
import UploadTemplateLink from "./UploadTemplateLink.vue";
import { moneyFields, moneyText } from "./money";
import SegmentedControl from "@/components/portal/SegmentedControl.vue";
import {
  clearanceWorkflow,
  reviewAction,
  uploadReview,
  uploadPurchasePlans,
  reviewPreview,
  editReviewRow,
  resolveAssignment,
  clearanceAssignees,
  selectMissingRecipient,
  taskAction,
  saveOwnerPlan,
  clearanceError,
  type ReviewFile,
  type WorkflowState,
  type ClearanceRow
} from "@/api/procurement-clearance";
const props = defineProps<{
  id: string;
  stage: number;
  readonly?: boolean;
  refreshToken?: string;
}>();
const emit = defineEmits<{
  changed: [value: WorkflowState];
  working: [value: boolean];
  download: [key: string, name: string];
}>();
const data = ref<WorkflowState>();
const correctingProduct = ref("");
async function editProduct(row: ClearanceRow) {
  if (!file.value || props.readonly) return;
  busy.value = true;
  error.value = "";
  try {
    const result = await http.request<{ id: string }>(
      "post",
      `/api/procurement-clearance/conversions/${props.id}/review/${file.value.key}/product`,
      { data: { version: file.value.version, rowId: row.rowId } }
    );
    await refresh();
    correctingProduct.value = result.id;
  } catch (e) {
    error.value = clearanceError(e);
  } finally {
    busy.value = false;
  }
}
async function completeException(row: ClearanceRow) {
  if (busy.value || props.readonly) return;
  if (!row.ledgerId || row.ledgerVersion == null) {
    error.value = "商品关联信息缺失，请刷新后重试";
    return;
  }
  busy.value = true;
  error.value = "";
  try {
    await http.request(
      "post",
      `/api/procurement-clearance/product-exceptions/${row.ledgerId}/resolve`,
      {
        data: { version: row.ledgerVersion }
      }
    );
    ElMessage.success("已完成异常处理");
    emitter.emit("clearanceChanged");
    await refresh();
  } catch (e) {
    error.value = clearanceError(e);
  } finally {
    busy.value = false;
  }
}
const inlinePlans = ref<Record<string, { text: string; saved: string }>>({});
const canEditPlans = computed(
  () =>
    !props.readonly &&
    !!file.value &&
    ((props.stage === 2 && file.value.status !== "assigned") ||
      (props.stage === 3 && file.value.status === "assigned"))
);
async function saveInlinePlan(row: ClearanceRow) {
  if (!file.value || !canEditPlans.value || busy.value) return;
  const draft = inlinePlans.value[String(row.rowId)];
  if (!draft || draft.text === draft.saved) return;
  busy.value = true;
  error.value = "";
  try {
    const value =
      props.stage === 3
        ? await saveOwnerPlan(
            props.id,
            file.value,
            String(row.rowId),
            draft.text,
            ""
          )
        : await editReviewRow(props.id, file.value, {
            rowId: String(row.rowId),
            group: String(row.组别 || ""),
            price: row.单价 == null ? null : Number(row.单价),
            plan: draft.text
          });
    draft.saved = draft.text;
    receive(value);
    emitter.emit("clearanceChanged");
    ElMessage.success(draft.text ? "方案已保存" : "方案已清空");
    await preview();
  } catch (e) {
    error.value = clearanceError(e);
  } finally {
    busy.value = false;
  }
}
const productExceptionCount = computed(
  () =>
    data.value?.files.reduce((n, f) => n + (f.openProductExceptions || 0), 0) ||
    0
);
const busy = ref(false);
watch(busy, value => emit("working", value));
const error = ref("");
const planImportNote = ref("");
const purchasePlanInput = ref<HTMLInputElement>();
const missingAssignments = computed(
  () =>
    data.value?.files.reduce(
      (n, f) =>
        n +
        f.groups
          .filter(group => !!group.error)
          .reduce((sum, group) => sum + group.rows, 0),
      0
    ) || 0
);
async function importPlans(event: Event) {
  const input = event.target as HTMLInputElement;
  const file = input.files?.[0];
  if (!file) return;
  busy.value = true;
  error.value = "";
  try {
    const result = await uploadPurchasePlans(props.id, file);
    planImportNote.value = `${result.name}：读取${result.rows}行，已补充${result.matchedRows}条库存明细。请重新核对；仍未匹配的明细需人工确认。`;
    receive(await clearanceWorkflow(props.id));
    emitter.emit("clearanceChanged");
  } catch (e) {
    error.value = clearanceError(e);
  } finally {
    input.value = "";
    busy.value = false;
  }
}
async function rematchOwners() {
  busy.value = true;
  error.value = "";
  planImportNote.value =
    "正在完整读取历史采购计划并重新匹配，可能需要数分钟；失败时保留原批次。";
  try {
    const result = await http.request<{ matchedRows: number }>(
      "post",
      `/api/procurement-clearance/conversions/${props.id}/rematch-owners`,
      { timeout: 900000 }
    );
    planImportNote.value = `已完成 ${result.matchedRows} 条负责人重新匹配，请重新核对。`;
    receive(await clearanceWorkflow(props.id));
    emitter.emit("clearanceChanged");
  } catch (e) {
    planImportNote.value = "";
    error.value = clearanceError(e);
  } finally {
    busy.value = false;
  }
}
async function completeByProcurement(id: string) {
  if (!file.value) return;
  try {
    await ElMessageBox.confirm(
      "确认该任务的全部运营方案已核对完成？此操作记录为采购确认完成，不进入审核流程。",
      "采购确认完成",
      { confirmButtonText: "确认完成", cancelButtonText: "继续核对" }
    );
  } catch {
    return;
  }
  busy.value = true;
  error.value = "";
  try {
    await taskAction(id, "owner-complete", { version: file.value.version });
    emitter.emit("clearanceChanged");
    await refresh();
  } catch (e) {
    error.value = clearanceError(e);
  } finally {
    busy.value = false;
  }
}
const resolving = ref(false);
const feedbackId = ref("");
const resolveAction = ref("reassign");
const resolveTarget = ref<number>();
const resolveNote = ref("");
const people = ref<{ id: number; name: string }[]>([]);
const peopleLoading = ref(false);
const missingOpen = ref(false);
const missingTarget = ref<number>();
const missingScope = ref("");
const missingRowId = ref("");
const missingSku = ref("");
const missingFileKey = ref("");
const analysisFiles = [
  { key: "multi", name: "多平台" },
  { key: "australia", name: "澳洲" },
  { key: "amazon", name: "亚马逊" },
  { key: "dist", name: "铺货" }
];
function downloadInventoryFile(kind: "review" | "analysis", key: string) {
  if (busy.value) return;
  if (key === "all") {
    emit(
      "download",
      `${kind}_all`,
      kind === "review" ? "采购清仓运营方案.zip" : "全部正库存分析.zip"
    );
    return;
  }
  const target = analysisFiles.find(f => f.key === key);
  if (target)
    emit(
      "download",
      `${kind}_${kind === "review" && key === "dist" ? "distribution" : key}`,
      kind === "review"
        ? `${target.name}库存分析.xlsx`
        : `${target.name}库存分析（全部正库存）.xlsx`
    );
}
const unresolvedScopes = computed(
  () =>
    data.value?.files.flatMap(f =>
      f.groups
        .filter(g => !!g.error)
        .flatMap(g =>
          (g.items || []).map(item => ({
            ...g,
            ...item,
            fileKey: f.key,
            fileName: f.name
          }))
        )
    ) || []
);
function openMissingRecipients() {
  missingRowId.value = "";
  missingSku.value = "";
  missingScope.value = "";
  missingFileKey.value = "";
  missingTarget.value = undefined;
  missingOpen.value = true;
  void searchPeople();
}
defineExpose({ openMissingRecipients });
async function saveMissingRecipient() {
  const targetFile = data.value?.files.find(
    f => f.key === missingFileKey.value
  );
  if (
    !targetFile ||
    !missingTarget.value ||
    !missingScope.value ||
    !missingRowId.value
  )
    return;
  busy.value = true;
  error.value = "";
  try {
    receive(
      await selectMissingRecipient(
        props.id,
        targetFile,
        missingScope.value,
        missingTarget.value,
        missingRowId.value
      )
    );
    missingRowId.value = "";
    missingSku.value = "";
    missingScope.value = "";
    missingFileKey.value = "";
    missingTarget.value = undefined;
    emitter.emit("clearanceChanged");
    await preview();
  } catch (e) {
    error.value = clearanceError(e);
  } finally {
    busy.value = false;
  }
}
let peopleSequence = 0;
async function searchPeople(q = "") {
  const version = ++peopleSequence;
  peopleLoading.value = true;
  try {
    const value = await clearanceAssignees(q);
    if (version === peopleSequence) people.value = value.items;
  } catch (e) {
    error.value = clearanceError(e);
  } finally {
    if (version === peopleSequence) peopleLoading.value = false;
  }
}
function openResolution(id: string) {
  feedbackId.value = id;
  resolveAction.value = "reassign";
  resolveTarget.value = undefined;
  resolveNote.value = "";
  resolving.value = true;
  error.value = "";
  void searchPeople();
}
async function saveResolution() {
  if (!file.value) return;
  busy.value = true;
  error.value = "";
  try {
    receive(
      await resolveAssignment(
        props.id,
        file.value,
        feedbackId.value,
        resolveAction.value,
        resolveTarget.value,
        resolveNote.value
      )
    );
    resolving.value = false;
    emitter.emit("clearanceChanged");
    await preview();
  } catch (e) {
    error.value = clearanceError(e);
  } finally {
    busy.value = false;
  }
}
const initialView = readReviewView(props.id);
const selected = ref(initialView.file);
const page = ref(initialView.page);
const exceptionsOnly = ref(false);
const exceptionTotal = ref(0);
function toggleExceptions() {
  exceptionsOnly.value = !exceptionsOnly.value;
  page.value = 1;
  void refresh();
}
const previewExpanded = ref(false);
const total = ref(0);
const rows = ref<ClearanceRow[]>([]);
const file = computed(() =>
  data.value?.files.find(f => f.key === selected.value)
);
const options = computed(
  () =>
    data.value?.files.map(f => ({
      value: f.key,
      label: f.name.replace("库存分析.xlsx", ""),
      count: f.rows
    })) ?? []
);
const titles = [
  "SKU",
  "品名",
  "组别",
  "可用量",
  "可用锁定量",
  "在仓库存",
  "待到货量",
  "期望待到货量",
  "在途库存",
  "总库存",
  "单价",
  "在仓金额",
  "在途金额",
  "总金额",
  "0-30天库龄",
  "31-60天库龄",
  "61-90天库龄",
  "91-119天库龄",
  "121-150天库龄",
  "151-180天库龄",
  "181天以上库龄",
  "120天以上库存",
  "120天以上库存金额总",
  "运营方案"
];
const status: Record<string, string> = {
  review: "待核对",
  supplement: "待上传补充版",
  confirmed: "已核对",
  assigned: "运营填写中",
  finalized: "处置文件已生成 · 已锁定"
};
let active = true;
let timer: ReturnType<typeof setInterval>;
let sequence = 0;
let refreshVersion = 0;
let backgroundRefreshing = false;
const editorOpen = () =>
  resolving.value ||
  missingOpen.value ||
  !!correctingProduct.value ||
  Object.values(inlinePlans.value).some(d => d.text !== d.saved);
function receive(value: WorkflowState) {
  if (JSON.stringify(data.value) === JSON.stringify(value)) return;
  data.value = value;
  emit("changed", value);
}
async function preview() {
  const version = ++sequence;
  const key = selected.value;
  const currentPage = page.value;
  const exceptionFilter = exceptionsOnly.value;
  const value = await reviewPreview(
    props.id,
    key,
    currentPage,
    exceptionFilter
  );
  if (
    active &&
    version === sequence &&
    key === selected.value &&
    currentPage === page.value &&
    exceptionFilter === exceptionsOnly.value
  ) {
    const lastPage = Math.max(1, Math.ceil(value.total / 20));
    if (page.value > lastPage) {
      page.value = lastPage;
      await preview();
      return;
    }
    exceptionTotal.value = value.exceptions || 0;
    for (const row of value.items) {
      const previous = inlinePlans.value[String(row.rowId)];
      if (!previous || previous.text === previous.saved) {
        const text = String(row.运营方案 || "");
        inlinePlans.value[String(row.rowId)] = { text, saved: text };
      }
    }
    if (JSON.stringify(rows.value) !== JSON.stringify(value.items))
      rows.value = value.items;
    total.value = value.total;
  }
}
async function refresh(initial = false, background = false) {
  if (
    background &&
    (!active ||
      document.visibilityState === "hidden" ||
      busy.value ||
      editorOpen() ||
      backgroundRefreshing)
  )
    return;
  if (background) backgroundRefreshing = true;
  const version = ++refreshVersion;
  if (!background) busy.value = true;
  error.value = "";
  try {
    const value = await clearanceWorkflow(props.id, initial && !props.readonly);
    if (
      active &&
      version === refreshVersion &&
      (!background || !editorOpen())
    ) {
      receive(value);
      await preview();
    }
  } catch (e) {
    if (active && version === refreshVersion) error.value = clearanceError(e);
  } finally {
    if (background) backgroundRefreshing = false;
    else if (active && version === refreshVersion) busy.value = false;
  }
}
watch(
  selected,
  () => {
    page.value = 1;
    sequence++;
    void refresh();
  },
  { flush: "sync" }
);
watch(
  [selected, page],
  () => writeReviewView(props.id, { file: selected.value, page: page.value }),
  { flush: "sync" }
);
watch(
  () => [props.stage, props.refreshToken],
  () => void refresh()
);
async function action(kind: string) {
  if (!file.value) return;
  busy.value = true;
  error.value = "";
  try {
    receive(await reviewAction(props.id, file.value, kind));
    emitter.emit("clearanceChanged");
    await preview();
  } catch (e) {
    error.value = clearanceError(e);
  } finally {
    busy.value = false;
  }
}
async function upload(event: Event) {
  const input = event.target as HTMLInputElement;
  const value = input.files?.[0];
  if (!value || !file.value) return;
  busy.value = true;
  error.value = "";
  try {
    receive(await uploadReview(props.id, file.value, value));
    await preview();
  } catch (e) {
    error.value = clearanceError(e);
  } finally {
    input.value = "";
    busy.value = false;
  }
}
async function reopen(id: string) {
  let note: string;
  try {
    const result = await ElMessageBox.prompt(
      "请填写需要修改的内容，退回后填写人可以继续更正。",
      "退回运营方案",
      {
        confirmButtonText: "退回修改",
        cancelButtonText: "取消",
        inputType: "textarea",
        inputValidator: value =>
          (!!value?.trim() && value.length <= 1000) || "请填写1至1000字退回原因"
      }
    );
    note = result.value;
  } catch {
    return;
  }
  busy.value = true;
  try {
    await taskAction(id, "reopen", { version: file.value!.version, note });
    emitter.emit("clearanceChanged");
    await refresh();
  } catch (e) {
    error.value = clearanceError(e);
  } finally {
    busy.value = false;
  }
}
onMounted(() => {
  void refresh(true);
  timer = setInterval(() => {
    if (props.stage === 3 && !busy.value && !editorOpen())
      void refresh(false, true);
  }, 15000);
});
onActivated(() => {
  active = true;
});
onDeactivated(() => {
  active = false;
  sequence++;
  refreshVersion++;
  busy.value = false;
});
onBeforeUnmount(() => {
  active = false;
  sequence++;
  clearInterval(timer);
  emit("working", false);
});
</script>

<template>
  <div v-if="stage === 2 && !readonly" class="mb-4">
    <el-button
      class="studio-primary"
      :loading="busy"
      :disabled="busy"
      @click="rematchOwners"
      >补齐历史并重新匹配负责人</el-button
    >
    <span class="muted"
      >仅核对阶段可用；已分配待办或已发起审批的批次保持原版本。</span
    >
  </div>
  <SectionCard
    :title="stage === 2 ? '核对四类结果文件' : '运营方案填写进度'"
    :subtitle="
      readonly
        ? '历史信息仅供查看及下载，当前批次不会回退或修改。'
        : stage === 2
          ? '逐个检查结果。可在线修改组别、单价和运营方案，也可上传补充版；全部核对后再进入运营填写。'
          : '采购查看各组填写和提交情况，结果与原始文件分别保留。'
    "
  >
    <el-alert
      v-if="productExceptionCount"
      type="warning"
      :closable="false"
      :title="`本批次有 ${productExceptionCount} 条商品异常待采购处理，请核对下方异常原因，需要时编辑商品信息，处理完直接点击“完成异常处理”。`"
    />
    <ProductCorrection
      :identity="correctingProduct"
      @close="correctingProduct = ''"
      @saved="refresh"
    />
    <el-alert
      v-if="busy && !data"
      title="正在读取已保存的核对文件，请稍候；本次不会重新获取领星库存。"
      type="info"
      :closable="false"
    />
    <div v-if="stage === 2 && !readonly" class="purchase-plan-import">
      <el-alert
        v-if="missingAssignments"
        type="warning"
        :closable="false"
        :title="`有${missingAssignments}条明细尚未关联有效填写人，请查看“处理未匹配填写人”中的具体原因。采购计划创建人为空，但已按仓库或前缀规则匹配负责人的明细，无需补填。`"
      />
      <p>
        使用已保存的领星完整采购计划快照，明细中可查看取数时间、创建人及计划编号。历史记录缺失时，先补齐历史并重新匹配负责人。
        采购计划补充表（选传）：按列名识别SKU、品名、创建人和创建时间，不区分仓库，按最新创建时间匹配；建议保留计划状态和批次备注。仅补充缺失信息，不覆盖已填写方案。
      </p>
      <el-button
        class="studio-primary"
        :disabled="busy"
        @click="purchasePlanInput?.click()"
        >上传采购计划补充表</el-button
      >
      <UploadTemplateLink kind="purchase-plans" name="采购计划补充表模板" />
      <el-button
        v-if="unresolvedScopes.length"
        class="studio-ghost"
        :disabled="busy"
        @click="openMissingRecipients"
        >处理未匹配填写人</el-button
      >
      <input
        ref="purchasePlanInput"
        type="file"
        accept=".xlsx"
        :disabled="busy"
        aria-label="上传采购计划补充表"
        style="display: none"
        @change="importPlans"
      />
      <el-alert
        v-if="planImportNote"
        :title="planImportNote"
        type="info"
        :closable="false"
      />
    </div>
    <div class="file-toolbar">
      <SegmentedControl
        v-model="selected"
        :options="options"
        aria-label="选择结果文件"
      />
      <div class="inline-actions">
        <el-button class="studio-ghost" :disabled="busy" @click="refresh()"
          >刷新</el-button
        >
        <el-dropdown
          trigger="click"
          :disabled="busy"
          @command="key => downloadInventoryFile('review', key)"
        >
          <el-button class="studio-ghost" :disabled="busy"
            >下载清仓文件 ▾</el-button
          >
          <template #dropdown
            ><el-dropdown-menu>
              <el-dropdown-item command="all"
                >全部清仓文件（ZIP）</el-dropdown-item
              >
              <el-dropdown-item
                v-for="target in analysisFiles"
                :key="target.key"
                :command="target.key"
                >{{ target.name }}清仓文件</el-dropdown-item
              >
            </el-dropdown-menu></template
          >
        </el-dropdown>
        <el-dropdown
          trigger="click"
          :disabled="busy"
          @command="key => downloadInventoryFile('analysis', key)"
        >
          <el-button class="studio-ghost" :disabled="busy"
            >下载总库存文件 ▾</el-button
          >
          <template #dropdown
            ><el-dropdown-menu>
              <el-dropdown-item command="all"
                >全部总库存文件（ZIP）</el-dropdown-item
              >
              <el-dropdown-item
                v-for="target in analysisFiles"
                :key="target.key"
                :command="target.key"
                >{{ target.name }}总库存文件</el-dropdown-item
              >
            </el-dropdown-menu></template
          >
        </el-dropdown>
      </div>
    </div>
    <p class="muted">
      当前核对、运营方案及审批只处理超120天库存大于0的明细；全部正库存分析仅供下载查看，不要求补齐组别或负责人。
    </p>
    <p class="muted">
      分配规则：澳洲由演示人员036、Temu由演示人员041、Shein由演示人员029填写；精品仓按前缀归组及完整历史负责人规则，演示业务组07按最新创建人及部门负责人规则。采购创建人仅作为来源依据。
    </p>
    <el-alert v-if="error" :title="error" type="error" :closable="false" />
    <template v-if="file">
      <div class="file-heading">
        <div>
          <h3>{{ file.name }}</h3>
          <p>
            {{ file.rows }} 条明细 ·
            {{ file.rows ? status[file.status] : "本月无待处理库存，无需确认" }}
          </p>
          <p v-if="file.uploadName">补充版：{{ file.uploadName }}</p>
        </div>
      </div>
      <el-alert
        v-if="stage === 2 && file.groups.some(g => !!g.error)"
        title="部分明细尚未匹配填写人。请点击“处理未匹配填写人”选择账号；修改组别不会改变填写人。"
        type="warning"
        :closable="false"
      />
      <div v-if="file.feedback?.length" class="assignment-feedback">
        <h3>
          分配反馈（{{ file.feedback.filter(f => f.status === "open").length }}
          条待处理）
        </h3>
        <el-table
          :data="file.feedback"
          class="clearance-data-table studio-table"
        >
          <el-table-column prop="reporter" label="反馈人" width="110" />
          <el-table-column label="反馈明细" min-width="180"
            ><template #default="{ row }">{{
              row.skus.join("、")
            }}</template></el-table-column
          >
          <el-table-column prop="reason" label="原因" min-width="220" />
          <el-table-column prop="suggestion" label="建议填写人" width="140" />
          <el-table-column label="处理结果" min-width="200"
            ><template #default="{ row }"
              >{{
                row.status === "open"
                  ? "待采购处理"
                  : row.status === "reassigned"
                    ? `已调整给${row.targetName}`
                    : "保留原分配"
              }}
              {{ row.resolution }}</template
            ></el-table-column
          >
          <el-table-column label="操作" width="130" fixed="right"
            ><template #default="{ row }"
              ><el-button
                v-if="row.status === 'open'"
                class="studio-primary"
                :disabled="busy || readonly || file.status !== 'assigned'"
                @click="openResolution(row.id)"
                >处理反馈</el-button
              ></template
            ></el-table-column
          >
        </el-table>
      </div>
      <div
        v-if="
          !readonly && stage === 2 && file.rows && file.status !== 'assigned'
        "
        class="file-actions"
      >
        <el-button
          v-if="file.status === 'review'"
          class="studio-primary"
          :disabled="busy"
          @click="action('confirm')"
          >已核对，确认该文件</el-button
        >
        <el-button
          v-if="['review', 'confirmed'].includes(file.status)"
          class="studio-ghost"
          :disabled="busy"
          @click="action('supplement')"
          >需要补充，上传人工完善版</el-button
        >
        <el-button
          v-if="file.status === 'supplement'"
          class="studio-ghost"
          :disabled="busy"
          @click="action('cancel-supplement')"
          >取消补充，返回核对</el-button
        >
        <label v-if="file.status === 'supplement'"
          >上传补充版（.xlsx）<input
            type="file"
            accept=".xlsx"
            :disabled="busy"
            @change="upload"
        /></label>
        <span class="muted">确认文件仅保存核对结果，此处不发送提醒。</span>
      </div>
      <p v-if="file.status === 'supplement'" class="muted">
        在上方“下载清仓文件”中选择对应分类下载后，补充组别、单价或运营方案。保留原SKU、品名、创建人、库存、工作表及全部列标题，金额由系统重算。
      </p>
      <details v-if="file.groups.length" class="clearance-disclosure">
        <summary>
          <span
            >{{ stage === 2 ? "分配范围与填写人核对" : "各填写人填写进度"
            }}<span class="disclosure-count"
              >{{ file.groups.length }} 个分配范围</span
            ></span
          >
          <span class="disclosure-action"
            ><span class="when-closed">展开查看</span
            ><span class="when-open">收起</span
            ><span aria-hidden="true" class="disclosure-chevron">⌄</span></span
          >
        </summary>
        <el-table
          v-if="stage === 2"
          :data="file.groups"
          class="clearance-data-table studio-table"
        >
          <el-table-column label="分配范围" min-width="200"
            ><template #default="{ row }">{{
              row.group || "待确认"
            }}</template></el-table-column
          >

          <el-table-column prop="rows" label="明细数" width="100" />
          <el-table-column label="负责人 / 待补充内容" min-width="230"
            ><template #default="{ row }">{{
              row.error || row.name
            }}</template></el-table-column
          >
        </el-table>
        <el-table
          v-else
          :data="file.tasks"
          class="clearance-data-table studio-table"
        >
          <el-table-column prop="group" label="分配范围" width="130" />
          <el-table-column label="填写负责人 / 组别" min-width="180">
            <template #default="{ row }">
              <div>{{ row.name }}</div>
              <div>{{ row.groups?.join("、") || "组别待核对" }}</div>
            </template>
          </el-table-column>
          <el-table-column label="填写进度" width="130"
            ><template #default="{ row }"
              >{{ row.filled }} / {{ row.total }}</template
            ></el-table-column
          >
          <el-table-column label="状态" width="140"
            ><template #default="{ row }">{{
              row.status === "submitted" ? "已提交" : "待填写 / 草稿"
            }}</template></el-table-column
          >
          <el-table-column label="操作" width="180"
            ><template #default="{ row }">
              <el-button
                v-if="!readonly && row.status === 'submitted'"
                class="studio-danger"
                :disabled="busy"
                @click="reopen(row.id)"
                >退回修改</el-button
              >
              <el-button
                v-else-if="!readonly"
                class="studio-primary"
                :disabled="busy || !row.total || !!row.openFeedbackCount"
                @click="completeByProcurement(row.id)"
                >采购确认完成</el-button
              >
            </template></el-table-column
          >
        </el-table>
      </details>
      <div :class="{ 'preview-focus': previewExpanded }">
        <div class="table-heading">
          <h3>明细预览</h3>
          <el-button
            :class="exceptionsOnly ? 'studio-primary' : 'studio-ghost'"
            :aria-pressed="exceptionsOnly"
            :disabled="busy"
            @click="toggleExceptions"
          >
            {{ exceptionsOnly ? "显示全部" : `只看异常（${exceptionTotal}）` }}
          </el-button>
          <el-button
            class="studio-ghost"
            :aria-pressed="previewExpanded"
            @click="previewExpanded = !previewExpanded"
            >{{ previewExpanded ? "退出大屏查看" : "大屏查看方案" }}</el-button
          >
          <span class="muted"
            >{{ total }} 条 · 运营方案优先展示，展开行可查看采购计划依据</span
          >
        </div>
        <p v-if="stage === 3 && !readonly" class="muted">
          采购可直接在运营方案列填写或清空方案，左侧“修改商品信息”统一修改商品和单价；核对后，可在上方任务进度中“采购确认完成”。填写有误也可退回并说明原因。
        </p>
        <el-table
          :data="rows"
          row-key="rowId"
          class="clearance-data-table studio-table"
          :inert="busy || undefined"
          :max-height="previewExpanded ? 'calc(100dvh - 190px)' : '720px'"
          :empty-text="
            exceptionsOnly ? '该文件暂无待处理异常' : '该文件暂无待处理库存'
          "
        >
          <el-table-column
            v-if="
              !readonly &&
              ((stage === 2 && file.status !== 'assigned') ||
                (stage === 3 && file.status === 'assigned'))
            "
            label="操作"
            width="156"
            class-name="preview-actions"
            fixed="left"
            ><template #default="{ row }">
              <el-button
                class="studio-primary"
                :disabled="busy || readonly"
                @click="editProduct(row)"
                >修改商品信息</el-button
              >
            </template></el-table-column
          >
          >
          <el-table-column type="expand" width="44">
            <template #default="{ row }">
              <div class="preview-evidence">
                <div>工作表：{{ row.sheet }}</div>
                <div>
                  采购计划：{{ row.planSource || "历史记录" }} ·
                  {{ row.planSn || "未匹配计划" }}
                </div>
                <div>采购计划创建人：{{ row.planCreator || "—" }}</div>
                <div>
                  创建时间：{{ row.planCreatedAt || "—" }} · 取数时间：{{
                    row.planQueriedAt || "—"
                  }}
                </div>
                <div v-if="row.groupBasis">
                  {{ row.groupBasis }}：{{
                    Array.isArray(row.groupPeople)
                      ? row.groupPeople.join("、")
                      : "待确认"
                  }}
                </div>
                <div v-if="row.planLookupError">{{ row.planLookupError }}</div>
              </div>
            </template>
          </el-table-column>
          <el-table-column prop="SKU" label="SKU" width="135" />
          <el-table-column label="商品" min-width="250"
            ><template #default="{ row }"
              ><ProductIdentity
                :sku="row.SKU"
                :name="row['品名']"
                :image-url="row.imageUrl" /><PurchasePlans
                :context="{ runId: id, fileKey: selected, rowId: row.rowId }"
                :label="`查看${row.SKU}采购计划`" /></template
          ></el-table-column>
          <el-table-column label="运营方案" min-width="360">
            <template #default="{ row }">
              <template v-if="canEditPlans && inlinePlans[row.rowId]">
                <PlanChoice
                  v-model="inlinePlans[row.rowId].text"
                  :saved-value="inlinePlans[row.rowId].saved"
                  :disabled="busy"
                  :label="`${row.SKU} 运营方案`"
                  :product-context="{
                    runId: id,
                    fileKey: selected,
                    rowId: row.rowId
                  }"
                  @transferred="
                    delete inlinePlans[row.rowId];
                    refresh();
                  "
                />
                <el-button
                  v-if="
                    inlinePlans[row.rowId].text !== inlinePlans[row.rowId].saved
                  "
                  class="studio-primary"
                  :disabled="busy"
                  @click="saveInlinePlan(row)"
                  >保存方案</el-button
                >
              </template>
              <div v-else class="preview-plan">
                {{ row["运营方案"] || "未填写（默认延长）" }}
              </div>
              <template v-if="row.planException">
                <el-tag
                  :type="
                    row.planException.status === 'open' ? 'warning' : 'success'
                  "
                >
                  {{
                    row.planException.status === "open"
                      ? "异常待处理"
                      : "异常已处理"
                  }}
                </el-tag>
                <el-button
                  v-if="!readonly && row.planException.status === 'open'"
                  class="studio-primary"
                  :disabled="busy"
                  @click="completeException(row)"
                  >完成异常处理</el-button
                >
              </template>
            </template>
          </el-table-column>
          <el-table-column label="分配负责人 / 组别" min-width="150"
            ><template #default="{ row }">
              <div>
                {{
                  Array.isArray(row.resolvedOwners)
                    ? row.resolvedOwners.join("、") || "负责人待核对"
                    : row.displayCreator || "负责人待核对"
                }}
              </div>
              <div>{{ row["组别"] || "组别待核对" }}</div>
            </template></el-table-column
          >
          <el-table-column
            v-for="title in titles.filter(
              t => !['SKU', '品名', '组别', '运营方案'].includes(t)
            )"
            :key="title"
            :prop="title"
            :label="title"
            :min-width="title === '品名' || title === '运营方案' ? 280 : 150"
            show-overflow-tooltip
            ><template #default="{ row }">{{
              moneyFields.has(title)
                ? moneyText(row[title])
                : title === "组别"
                  ? row[title] || "待采购填写"
                  : (row[title] ?? "—")
            }}</template></el-table-column
          >
        </el-table>
        <el-pagination
          v-model:current-page="page"
          :page-size="20"
          :total="total"
          :disabled="busy"
          layout="total, prev, pager, next"
          @current-change="preview()"
        />
      </div>
      <details v-if="file.events.length" class="clearance-disclosure">
        <summary>
          <span>处理记录（{{ file.events.length }}）</span
          ><span class="disclosure-action"
            ><span class="when-closed">展开查看</span
            ><span class="when-open">收起</span
            ><span aria-hidden="true" class="disclosure-chevron">⌄</span></span
          >
        </summary>
        <p
          v-for="(event, index) in [...file.events].reverse().slice(0, 20)"
          :key="index"
          class="muted"
        >
          {{ new Date(event.at).toLocaleString("zh-CN") }} · {{ event.action }}
        </p>
      </details>
      <details v-if="file.planChanges?.length" class="clearance-disclosure">
        <summary>
          <span>采购代填与更正记录（{{ file.planChanges.length }}）</span
          ><span class="disclosure-action"
            ><span class="when-closed">展开查看</span
            ><span class="when-open">收起</span
            ><span aria-hidden="true" class="disclosure-chevron">⌄</span></span
          >
        </summary>
        <el-table
          :data="[...file.planChanges].reverse()"
          class="clearance-data-table studio-table"
          ><el-table-column
            prop="sku"
            label="SKU"
            width="160" /><el-table-column
            prop="before"
            label="原方案"
            min-width="180"
            show-overflow-tooltip /><el-table-column
            prop="after"
            label="更正后方案"
            min-width="180"
            show-overflow-tooltip /><el-table-column
            prop="name"
            label="修改人"
            width="110" /><el-table-column
            prop="note"
            label="修改原因"
            min-width="200"
        /></el-table>
      </details>
    </template>

    <el-dialog
      v-model="missingOpen"
      class="clearance-dialog"
      title="处理未匹配填写人"
      width="min(1100px, 94vw)"
      append-to-body
      :close-on-click-modal="false"
      :show-close="!busy"
      :close-on-press-escape="!busy"
    >
      <p>
        逐条选择库存明细，再选择填写人并保存。只修改当前这一条；其他明细可指定不同人员，进入下一步后才生成站内待办。
      </p>
      <el-alert v-if="error" :title="error" type="error" :closable="false" />
      <el-table
        :data="unresolvedScopes"
        class="clearance-data-table studio-table"
        max-height="260"
      >
        <el-table-column prop="fileName" label="文件" min-width="150" />
        <el-table-column prop="group" label="待处理范围" min-width="180" />
        <el-table-column prop="sku" label="SKU" min-width="140" />
        <el-table-column
          prop="product"
          label="品名"
          min-width="180"
          show-overflow-tooltip
        />
        <el-table-column prop="warehouse" label="仓库" min-width="140" />
        <el-table-column prop="error" label="原因" min-width="200" />
        <el-table-column label="操作" width="130"
          ><template #default="{ row }">
            <el-button
              class="studio-primary"
              :disabled="busy"
              @click="
                missingScope = row.group;
                missingRowId = row.rowId;
                missingSku = row.sku;
                missingFileKey = row.fileKey;
                missingTarget = undefined;
              "
              >选择此明细</el-button
            >
          </template></el-table-column
        >
      </el-table>
      <p v-if="!unresolvedScopes.length">
        所有明细均已匹配填写人。关闭后，请核对确认各文件，再进入下一步。
      </p>
      <el-form v-if="missingScope" label-position="top" :disabled="busy">
        <el-form-item label="当前明细"
          ><span>{{ missingSku }} · {{ missingScope }}</span></el-form-item
        >
        <el-form-item label="填写人（必选）"
          ><el-select
            v-model="missingTarget"
            filterable
            remote
            :remote-method="searchPeople"
            :loading="peopleLoading"
            placeholder="输入姓名选择门户账号"
          >
            <el-option
              v-for="person in people"
              :key="person.id"
              :value="person.id"
              :label="`${person.name}（${person.id}）`"
            /> </el-select
        ></el-form-item>
        <el-button
          class="studio-primary"
          :loading="busy"
          :disabled="!missingTarget"
          @click="saveMissingRecipient"
          >保存此条填写人</el-button
        >
      </el-form>
      <template #footer
        ><el-button
          class="studio-ghost"
          :disabled="busy"
          @click="missingOpen = false"
          >关闭，返回核对</el-button
        ></template
      >
    </el-dialog>
    <el-dialog
      v-model="resolving"
      class="clearance-dialog"
      title="处理分配反馈"
      width="min(560px, 92vw)"
      append-to-body
      :close-on-click-modal="false"
      :show-close="!busy"
      :close-on-press-escape="!busy"
    >
      <el-alert v-if="error" :title="error" type="error" :closable="false" />
      <el-form label-position="top" :disabled="busy">
        <el-form-item label="处理方式"
          ><el-radio-group v-model="resolveAction"
            ><el-radio value="reassign">调整填写人</el-radio
            ><el-radio value="keep">保留原分配</el-radio></el-radio-group
          ></el-form-item
        >
        <el-form-item v-if="resolveAction === 'reassign'" label="正确填写人"
          ><el-select
            v-model="resolveTarget"
            filterable
            remote
            :remote-method="searchPeople"
            :loading="peopleLoading"
            placeholder="输入姓名查找账号"
            ><el-option
              v-for="person in people"
              :key="person.id"
              :value="person.id"
              :label="`${person.name}（${person.id}）`" /></el-select
        ></el-form-item>
        <el-form-item label="处理说明（必填）"
          ><el-input
            v-model="resolveNote"
            type="textarea"
            :rows="3"
            maxlength="1000"
            show-word-limit
        /></el-form-item>
      </el-form>
      <p>只调整反馈中涉及的明细，已填写方案保留，其他明细不变。</p>
      <template #footer
        ><el-button :disabled="busy" @click="resolving = false">取消</el-button
        ><el-button
          class="studio-primary"
          :loading="busy"
          :disabled="
            !resolveNote.trim() ||
            (resolveAction === 'reassign' && !resolveTarget)
          "
          @click="saveResolution"
          >确认处理</el-button
        ></template
      >
    </el-dialog>
  </SectionCard>
</template>

<style scoped>
:deep(.preview-actions .cell) {
  display: grid;
  gap: 6px;
}
:deep(.preview-actions .el-button) {
  width: 100%;
  min-height: 36px;
  margin: 0;
}
.preview-focus {
  position: fixed;
  inset: 12px;
  z-index: 2100;
  padding: 16px;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-panel);
  overflow: auto;
}

.preview-evidence {
  padding: 16px;
  color: var(--ink-muted);
  overflow-wrap: anywhere;
}
.preview-plan {
  white-space: normal;
  overflow-wrap: anywhere;
  font-weight: 500;
}

.file-toolbar,
.file-heading,
.table-heading {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: center;
  gap: 16px;
}
.file-toolbar {
  padding-bottom: 20px;
  border-bottom: 1px solid var(--line);
}
.assignment-feedback {
  margin-block: 20px;
}
.file-heading {
  padding-block: 20px;
}
.file-actions,
.inline-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  align-items: center;
}
.file-actions {
  margin-block: 16px;
}
h3 {
  margin: 0;
  font-size: var(--text-md);
  color: var(--ink-strong);
}
p {
  margin: 8px 0 0;
  font-size: var(--text-reading);
}
.muted {
  color: var(--ink-muted);
  font-size: var(--text-reading);
}
.table-heading {
  margin-block: 24px 12px;
}
details {
  margin-block: 16px;
}
</style>
