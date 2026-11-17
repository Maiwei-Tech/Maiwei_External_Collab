<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { Delete, Download, Plus, Refresh } from "@element-plus/icons-vue";
import {
  assignTask,
  deleteAsset,
  getAsset,
  getTask,
  reasonAction,
  returnWithImages,
  resubmitTask,
  retryWriteback,
  retryRegistration,
  requestReferenceReview,
  directRegisterProduct,
  skipRegistrationRisk,
  confirmRegistrationAbsent,
  correctRegistration,
  retryArchive,
  reviewTask,
  saveCandidate,
  saveRequirements,
  startTask,
  submitTask,
  uploadAssets,
  type Asset,
  type Candidate,
  type Meta,
  type Requirements,
  type RegistrationCorrectionData,
  type TaskDetail
} from "@/api/supply-chain";
import EmptyState from "@/components/portal/EmptyState.vue";
import AssetImage from "./AssetImage.vue";
import ReturnDialog from "./ReturnDialog.vue";
import ReturnAttachments from "./ReturnAttachments.vue";
import CandidateForm from "./CandidateForm.vue";
import CancelledProductEditor from "./CancelledProductEditor.vue";
import FreightForwarderSelect from "./FreightForwarderSelect.vue";
import SourcingResult from "./SourcingResult.vue";
import TaskReference from "./TaskReference.vue";
import RegistrationStatus from "./RegistrationStatus.vue";
import RegistrationExport from "./RegistrationExport.vue";
import RegistrationCorrection from "./RegistrationCorrection.vue";
import ArchiveStatus from "./ArchiveStatus.vue";
import FulfillmentGuide from "./FulfillmentGuide.vue";
import {
  candidateInput,
  uploadTime,
  dimensionFields,
  returnNotice,
  cancellationNotice,
  displayValue,
  errorMessage,
  failureReasons,
  localToday,
  RequestGate,
  requirementLabels,
  requirementMode,
  editableRequirements,
  requirementName,
  safeExternalUrl,
  sourceLabel,
  lingxingLabel,
  taskStatusLabel,
  statusTone,
  taskActions,
  profitText,
  freightBasisText,
  commissionBasisText,
  validateSubmission,
  writebackLabels
} from "./logic";
import { useProtectedBlob } from "./useProtectedBlob";

const props = defineProps<{
  modelValue: boolean;
  taskId: number | null;
  meta: Meta;
  previewUserId?: number;
  artworkStyle?: boolean;
}>();
const emit = defineEmits<{
  "update:modelValue": [value: boolean];
  changed: [];
  "open-task": [id: number];
}>();
const detail = ref<TaskDetail | null>(null);
let relatedTaskId: number | null = null;
async function openProcurementTask(id: number) {
  if (disabled.value || !(await discardConfirmed())) return;
  relatedTaskId = id;
  emit("open-task", id);
}
const currentSource = computed(() => detail.value?.current_source_data ?? null);
const displaySource = computed(() =>
  detail.value?.current_source_data !== undefined
    ? currentSource.value
    : detail.value?.source_data
);
const returnReason = computed(() =>
  detail.value ? returnNotice(detail.value) : null
);
const cancellation = computed(() =>
  detail.value ? cancellationNotice(detail.value) : null
);
const loading = ref(false);
const busy = ref(false);
const uploading = ref(false);
const error = ref("");
const blocked = ref(false);
const tab = ref("requirements");
const gate = new RequestGate();
let generation = 0;
let alive = true;
const readOnly = computed(
  () => props.previewUserId !== undefined || detail.value?.read_only === true
);
const actions = computed(() =>
  taskActions(detail.value || {}, props.meta, readOnly.value)
);
const cancelledProductOpen = ref(false);
const cancelledProductDirty = ref(false);
const cancelledProductBusy = ref(false);
const canEditCancelledProduct = computed(
  () =>
    props.modelValue &&
    !readOnly.value &&
    props.meta.can_manage &&
    detail.value?.status === "cancelled" &&
    detail.value.can_edit_cancelled_product === true
);
const disabled = computed(
  () =>
    loading.value ||
    busy.value ||
    uploading.value ||
    cancelledProductBusy.value ||
    blocked.value
);
const productName = ref("");
const requirements = ref<Requirements>({});
const requirementsBaseline = ref("");
const requirementsError = ref("");
const requirementCategoryOptions = computed(() => {
  const options = detail.value?.requirement_category_options || [];
  const current = requirements.value["所属品类"];
  return typeof current === "string" && current && !options.includes(current)
    ? [current, ...options]
    : options;
});
const requirementsDirty = computed(
  () =>
    JSON.stringify([productName.value, requirements.value]) !==
    requirementsBaseline.value
);
const candidate = ref<Candidate>({ currency: "CNY", evidence_asset_ids: [] });
const candidateBaseline = ref("");
const candidateDirty = computed(
  () => JSON.stringify(candidate.value) !== candidateBaseline.value
);
const candidateForm = ref<InstanceType<typeof CandidateForm>>();
const selectedCandidate = ref<number | null>(null);
const outcome = ref<"found" | "not_found">("found");
const reasonCode = ref("");
const submissionReason = ref("");
const submissionError = ref("");
const reviewDecision = ref<
  "" | "approve" | "return" | "reject" | "close_failed"
>("");
const returnTarget = ref<"" | "operator" | "buyer">("");
const reviewReason = ref("");
const assigneeId = ref<number>();
const dueDate = ref<string | null>(null);
const assignmentReason = ref("");
const evidenceAssets = computed(
  () => detail.value?.assets.filter(asset => asset.kind === "evidence") || []
);
const registrationCorrectionOpen = ref(false);
const registrationCorrectionDirty = ref(false);
const anyDirty = computed(
  () =>
    requirementsDirty.value ||
    candidateDirty.value ||
    registrationCorrectionDirty.value ||
    cancelledProductDirty.value
);
const eventPage = ref(1);
const events = computed(() => [...(detail.value?.events || [])].reverse());
const eventLabels: Record<string, string> = {
  import: "导入需求",
  import_notification: "上传分配提醒",
  direct_registration: "运营确认直接录入",
  assign: "分配任务",
  start: "开始寻源",
  requirements: "修改需求",
  resubmit: "重新提交需求",
  candidate: "保存供应商方案",
  cancelled_product_edit: "修改已取消产品资料",
  attachments: "补充凭证",
  delete_draft_attachment: "删除未使用的凭证",
  submit: "提交审核",
  review_notification: "飞书运营审核提醒",
  transfer_review: "转交寻源审核",
  forward_reference: "转发产品参考",
  approve: "审核通过",
  registration_pending: "加入领星录入队列",
  registration_retry: "重新核验领星录入",
  registration_risk_waiver: "原运营人工跳过风险筛查",
  registration_direct_authorized: "直接录入领星（已留档）",
  registration_result: "领星录入处理结果",
  registration_correction: "运营修改资料并重传领星",
  return: "退回采购修改",
  reject: "否决产品",
  close_failed: "确认寻源失败",
  return_to_operator: "退回开发补充",
  withdraw_requirements: "开发撤回修改",
  withdraw_submission: "采购撤回修改",
  cancel: "取消任务",
  revoke: "撤销审核",
  revoke_reject: "撤销否决",
  writeback: "回写商品资料"
};
const sourceFields = [
  { key: "product_name", label: "关联商品名称" },
  { key: "developer", label: "产品开发人" },
  { key: "supplier_name", label: "原供应商" },
  { key: "purchase_notes", label: "原采购备注" },
  { key: "competitor_asin", label: "竞品 ASIN" },
  { key: "unit_price", label: "原商品单价（源记录）" },
  { key: "unit_price_with_tax", label: "原含税单价（源记录）" },
  { key: "purchase_cost", label: "原采购成本（源记录）" },
  ...dimensionFields.filter(field => field.group === "package")
];
const fileOpen = ref(false);
const returnOpen = ref(false);
const returnTask = ref<{ id: number; version: number } | null>(null);
const fileAsset = ref<Asset | null>(null);
const {
  url: fileUrl,
  loading: fileLoading,
  error: fileError,
  load: loadBlob,
  clear: clearBlob
} = useProtectedBlob();
const pdf = computed(() => fileAsset.value?.mime === "application/pdf");

function setCandidate(value?: Candidate) {
  candidate.value = candidateInput(
    value || { currency: "CNY", evidence_asset_ids: [] }
  );
  candidateBaseline.value = JSON.stringify(candidate.value);
}
function adopt(value: TaskDetail, preferredCandidateId?: number | null) {
  const previousLingxing =
    detail.value?.id === value.id ? detail.value.lingxing_status : undefined;
  const previousSource =
    detail.value?.id === value.id
      ? detail.value.current_source_data
      : undefined;
  detail.value =
    value.current_source_data === undefined && previousSource !== undefined
      ? { ...value, current_source_data: previousSource }
      : value;
  if (value.lingxing_status === undefined && previousLingxing !== undefined)
    detail.value = { ...detail.value, lingxing_status: previousLingxing };
  productName.value = value.product_name;
  requirements.value = {
    ...editableRequirements(
      {},
      requirementMode(value.workflow_version, value.registration?.entry_mode)
    ),
    ...Object.fromEntries(requirementLabels.map(key => [key, ""])),
    头程货代: "",
    "头程单价（元/kg）": null,
    "佣金比例%": null,
    ...(value.requirement_category_options?.length ? { 所属品类: "" } : {}),
    ...editableRequirements(
      structuredClone(value.requirements),
      requirementMode(value.workflow_version, value.registration?.entry_mode)
    )
  };
  requirementsBaseline.value = JSON.stringify([
    productName.value,
    requirements.value
  ]);
  requirementsError.value = "";
  const current =
    preferredCandidateId ?? candidate.value.id ?? value.selected_candidate_id;
  setCandidate(
    value.candidates.find(item => item.id === current) || value.candidates[0]
  );
  selectedCandidate.value =
    value.selected_candidate_id ?? candidate.value.id ?? null;
  outcome.value = value.outcome || "found";
  reasonCode.value = value.reason_code || "";
  submissionReason.value = value.reason || "";
  reviewDecision.value = "";
  returnTarget.value = "";
  reviewReason.value = "";
  assigneeId.value = value.assignee_id || undefined;
  dueDate.value = value.due_date;
  submissionError.value = "";
  blocked.value = false;
  registrationCorrectionOpen.value = false;
  registrationCorrectionDirty.value = false;
  cancelledProductOpen.value = false;
  cancelledProductDirty.value = false;
  cancelledProductBusy.value = false;
}
async function load(resetTab = false) {
  if (!props.modelValue || !props.taskId) return;
  returnOpen.value = false;
  const request = gate.begin();
  const currentGeneration = ++generation;
  const id = props.taskId;
  loading.value = true;
  detail.value = null;
  error.value = "";
  try {
    const value = await getTask(id, request.signal, props.previewUserId);
    if (!request.current() || currentGeneration !== generation) return;
    adopt(value);
    if (resetTab)
      tab.value =
        relatedTaskId === id || actions.value.source || actions.value.review
          ? "candidates"
          : "requirements";
    relatedTaskId = null;
  } catch (e) {
    if (request.current()) error.value = errorMessage(e);
  } finally {
    if (request.current()) loading.value = false;
  }
}
async function discardConfirmed() {
  if (!anyDirty.value) return true;
  try {
    await ElMessageBox.confirm(
      "存在未保存的需求、候选或录入资料，确认放弃这些修改？",
      "未保存的修改",
      {
        type: "warning",
        confirmButtonText: "放弃修改",
        cancelButtonText: "继续编辑"
      }
    );
    return true;
  } catch {
    return false;
  }
}
async function reload() {
  const token = generation;
  if (
    !busy.value &&
    !uploading.value &&
    !cancelledProductBusy.value &&
    (await discardConfirmed()) &&
    token === generation &&
    props.modelValue
  )
    await load();
}
async function close(done?: () => void) {
  const token = generation;
  if (
    busy.value ||
    uploading.value ||
    cancelledProductBusy.value ||
    !(await discardConfirmed()) ||
    token !== generation
  )
    return;
  emit("update:modelValue", false);
  done?.();
}
async function openCancelledProduct() {
  if (disabled.value || !canEditCancelledProduct.value) return;
  const token = generation;
  if (
    !(await discardConfirmed()) ||
    token !== generation ||
    !canEditCancelledProduct.value ||
    disabled.value
  )
    return;
  cancelledProductOpen.value = true;
  tab.value = "candidates";
}
async function cancelCancelledProduct() {
  if (cancelledProductBusy.value) return;
  const token = generation;
  if (!(await discardConfirmed()) || token !== generation) return;
  cancelledProductOpen.value = false;
  cancelledProductDirty.value = false;
}
function savedCancelledProduct(value: TaskDetail) {
  if (
    !canEditCancelledProduct.value ||
    value.id !== props.taskId ||
    value.id !== detail.value?.id
  )
    return;
  adopt(value, value.selected_candidate_id ?? value.candidates[0]?.id);
  ElMessage.success("修改已保存，任务仍保持已取消");
  emit("changed");
}
function invalidateCancelledProduct(message: string) {
  blocked.value = true;
  error.value = message;
}
async function runWrite(
  operation: (task: TaskDetail) => Promise<TaskDetail>,
  message: string | ((result: TaskDetail) => string),
  preferredCandidateId?: number | null
) {
  if (
    !detail.value ||
    disabled.value ||
    props.previewUserId !== undefined ||
    detail.value.read_only
  )
    return;
  const task = detail.value;
  const token = generation;
  busy.value = true;
  error.value = "";
  try {
    const result = await operation(task);
    if (!alive || token !== generation || !props.modelValue) return;
    adopt(result, preferredCandidateId);
    ElMessage.success(
      typeof message === "function" ? message(result) : message
    );
    emit("changed");
    return result;
  } catch (e) {
    if (alive && token === generation) {
      error.value = errorMessage(e);
      ElMessage.error(error.value);
      const status = (e as { response?: { status?: number } })?.response
        ?.status;
      blocked.value =
        !status ||
        status === 409 ||
        status === 403 ||
        status === 404 ||
        status >= 500;
    }
  } finally {
    if (alive && token === generation) busy.value = false;
  }
}
async function chooseCandidate(id: number | null) {
  if (disabled.value || !(await discardCandidate())) return;
  setCandidate(detail.value?.candidates.find(item => item.id === id));
  candidateForm.value?.clearFiles();
}
async function discardCandidate() {
  if (!candidateDirty.value) return true;
  try {
    await ElMessageBox.confirm("当前候选尚未保存，确认放弃修改？", "切换候选", {
      confirmButtonText: "放弃修改",
      cancelButtonText: "继续编辑"
    });
    return true;
  } catch {
    return false;
  }
}
async function persistRequirements() {
  if (!productName.value.trim()) {
    requirementsError.value = "请填写产品名称";
    return;
  }
  if (JSON.stringify(requirements.value).length > 20000) {
    requirementsError.value = "需求说明总长度不能超过20000字";
    return;
  }
  const payload = {
    product_name: productName.value.trim(),
    requirements: JSON.parse(JSON.stringify(requirements.value)) as Requirements
  };
  await runWrite(
    task => saveRequirements(task.id, { version: task.version, ...payload }),
    result =>
      result.status === "pending_review"
        ? "需求已保存，请在当前页面审核；旧飞书审核卡已失效"
        : "需求已保存，当前流程进度已保留"
  );
}
async function persistCandidate() {
  const input = candidateInput(candidate.value);
  const previousIds = new Set(detail.value?.candidates.map(item => item.id));
  const result = await runWrite(
    task => saveCandidate(task.id, { version: task.version, candidate: input }),
    "候选草稿已保存",
    input.id
  );
  if (result && !input.id) {
    const added = result.candidates.find(item => !previousIds.has(item.id));
    if (added) {
      setCandidate(added);
      selectedCandidate.value = added.id;
    }
  }
}
async function attach(files: File[]) {
  if (
    !detail.value ||
    disabled.value ||
    props.previewUserId !== undefined ||
    detail.value.read_only
  )
    return;
  const task = detail.value;
  const token = generation;
  const draft = candidateInput(candidate.value);
  const baseline = candidateBaseline.value;
  const selection = selectedCandidate.value;
  uploading.value = true;
  error.value = "";
  try {
    const result = await uploadAssets(task.id, files, task.version);
    if (!alive || token !== generation || !props.modelValue) return;
    candidateForm.value?.clearFiles();
    const request = gate.begin();
    const latest = await getTask(task.id, request.signal);
    if (
      !alive ||
      token !== generation ||
      !request.current() ||
      !props.modelValue
    )
      return;
    if (latest.version !== result.version) {
      detail.value = latest;
      blocked.value = true;
      error.value =
        "凭证已上传，但任务有其他变更。请重新加载并核对，候选草稿尚未保存。";
      return;
    }
    adopt(latest, draft.id);
    candidate.value = {
      ...draft,
      evidence_asset_ids: [
        ...new Set([
          ...(draft.evidence_asset_ids || []),
          ...result.assets.map(asset => asset.id)
        ])
      ]
    };
    candidateBaseline.value = baseline;
    selectedCandidate.value = selection;
    emit("changed");
    ElMessage.success("凭证已上传，请保存候选以关联凭证");
  } catch (e) {
    if (alive && token === generation) {
      error.value = errorMessage(e);
      blocked.value = true;
    }
  } finally {
    if (alive && token === generation) uploading.value = false;
  }
}
async function removeAsset(asset: Asset) {
  if (
    !asset.can_delete ||
    disabled.value ||
    requirementsDirty.value ||
    !detail.value ||
    props.previewUserId !== undefined ||
    detail.value.read_only
  )
    return;
  const task = detail.value;
  const token = generation;
  try {
    await ElMessageBox.confirm(
      `确认删除未使用的凭证“${asset.filename}”？删除后无法恢复。`,
      "删除凭证",
      { type: "warning", confirmButtonText: "删除", cancelButtonText: "取消" }
    );
  } catch {
    return;
  }
  if (token !== generation || task !== detail.value) return;
  const draft = candidateInput(candidate.value);
  const baseline = candidateBaseline.value;
  const selection = selectedCandidate.value;
  const result = await runWrite(
    current => deleteAsset(current.id, asset.id, current.version),
    "未使用的凭证已删除"
  );
  if (!result) return;
  candidate.value = {
    ...draft,
    evidence_asset_ids: (draft.evidence_asset_ids || []).filter(
      id => id !== asset.id
    ),
    photo_asset_ids: (draft.photo_asset_ids || []).filter(id => id !== asset.id)
  };
  candidateBaseline.value = baseline;
  selectedCandidate.value = selection;
  if (fileAsset.value?.id === asset.id) {
    fileOpen.value = false;
    clearBlob();
  }
}
async function submit() {
  if (anyDirty.value) {
    submissionError.value = "请先保存需求和候选修改后再提交";
    return;
  }
  const chosen =
    detail.value?.candidates.find(
      item => item.id === selectedCandidate.value
    ) || null;
  submissionError.value = validateSubmission(
    outcome.value,
    chosen,
    reasonCode.value,
    submissionReason.value,
    detail.value?.workflow_version === 2
  );
  if (submissionError.value) {
    if (chosen?.id === candidate.value.id)
      candidateForm.value?.validateComplete();
    return;
  }
  const result = await runWrite(
    task =>
      submitTask(task.id, {
        version: task.version,
        outcome: outcome.value,
        ...(outcome.value === "found"
          ? { candidate_id: selectedCandidate.value }
          : {
              reason_code: reasonCode.value,
              reason: submissionReason.value.trim()
            })
      }),
    detail.value?.workflow_version === 2
      ? `结果已提交运营 ${detail.value.reviewer_name || detail.value.requester_name || ""} 审核`
      : "结果已提交主管审核"
  );
  if (
    result?.review_notification &&
    result.review_notification.status !== "sent"
  )
    ElMessage.warning(result.review_notification.message);
}
async function assign() {
  if (!props.meta.staff.some(person => person.id === assigneeId.value))
    return void ElMessage.warning("请选择有效的供应链员工");
  const deadline = dueDate.value || null;
  const changedDeadline = deadline !== (detail.value?.due_date || null);
  if (changedDeadline && deadline && deadline < localToday())
    return void ElMessage.warning("交付日期不能早于今天");
  await runWrite(
    task =>
      assignTask(task.id, {
        version: task.version,
        assignee_id: assigneeId.value,
        ...(changedDeadline ? { due_date: deadline } : {}),
        reason: assignmentReason.value.trim()
      }),
    "任务已分配"
  );
}
async function review() {
  if (
    disabled.value ||
    anyDirty.value ||
    !detail.value ||
    !actions.value.review
  )
    return;
  const reviewedTask = detail.value;
  const token = generation;
  if (!reviewDecision.value) return void ElMessage.warning("请选择审核决定");
  if (reviewDecision.value === "return" && !returnTarget.value)
    return void ElMessage.warning("请选择由开发还是采购修改");
  const decision =
    reviewDecision.value === "return" && returnTarget.value === "operator"
      ? "return_to_operator"
      : reviewDecision.value;
  const reason = reviewReason.value.trim();
  if (reviewDecision.value !== "approve" && !reviewReason.value.trim())
    return void ElMessage.warning("请填写审核原因");
  const prompt =
    reviewDecision.value === "approve"
      ? reviewedTask.workflow_version === 2
        ? "确认采购寻源结果符合原始需求？通过后计入采购绩效，系统将进行风险检查、上传商品图并自动录入领星产品管理。录入失败不扣减采购绩效。"
        : "确认此 SKU 寻源符合原始需求？通过后计入员工有效绩效并尝试回写商品资料。"
      : decision === "return_to_operator"
        ? reviewedTask.workflow_version === 2
          ? "退回原开发补充需求，原任务、图片和采购资料保留；补充后重新提交采购核对。确认？"
          : "退回原开发补充需求，原任务和资料保留；补充后重新提交分配。确认？"
        : decision === "return"
          ? "退回原采购修改寻源资料，原任务和凭证保留；修改后可再次提交审核。确认？"
          : reviewDecision.value === "close_failed"
            ? "确认寻源失败并结束任务？此项不计有效完成数。"
            : "确认否决这个产品并结束任务？不录入领星、不计采购绩效。仅资料不全请使用退回修改。";
  try {
    await ElMessageBox.confirm(prompt, "确认审核", {
      confirmButtonText: "确认",
      cancelButtonText: "取消",
      type: "warning"
    });
  } catch {
    return;
  }
  if (token !== generation || reviewedTask !== detail.value) return;
  await runWrite(
    task =>
      reviewTask(task.id, {
        version: task.version,
        decision,
        reason
      }),
    decision === "return_to_operator"
      ? "已转至原开发的待我修改，原任务和资料保留"
      : decision === "return"
        ? "已转至原采购的待我修改，补充后重新审核"
        : decision === "reject"
          ? "产品已否决，可在已否决状态中查看原因和历史"
          : decision === "approve"
            ? "已通过，可在已通过状态中查看录入进度"
            : "任务已结束，可在已确认失败状态中查看"
  );
}
function openReturn() {
  if (
    disabled.value ||
    anyDirty.value ||
    !actions.value.returnToOperator ||
    !detail.value
  )
    return;
  returnTask.value = { id: detail.value.id, version: detail.value.version };
  error.value = "";
  returnOpen.value = true;
}
async function submitReturn(value: { reason: string; files: File[] }) {
  if (
    !returnOpen.value ||
    !actions.value.returnToOperator ||
    anyDirty.value ||
    !detail.value ||
    disabled.value
  )
    return;
  if (
    returnTask.value?.id !== detail.value.id ||
    returnTask.value?.version !== detail.value.version
  ) {
    error.value = "任务已更新，请刷新详情后再操作";
    blocked.value = true;
    return;
  }
  const token = generation;
  const result = await runWrite(
    task => returnWithImages(task.id, task.version, value.reason, value.files),
    "已退回开发补充，说明和附图已保存"
  );
  if (result && token === generation) returnOpen.value = false;
}
async function withReason(action: "cancel" | "revoke" | "withdraw") {
  if (
    disabled.value ||
    (anyDirty.value && action !== "cancel") ||
    !detail.value
  )
    return;
  if (action === "cancel" && !actions.value.cancel) return;
  if (
    action === "withdraw" &&
    !actions.value.withdrawRequirements &&
    !actions.value.withdrawSubmission
  )
    return;
  const titles = {
    cancel: "取消任务",
    revoke:
      detail.value?.workflow_version === 3
        ? "撤回直录修改"
        : detail.value?.status === "rejected"
          ? "撤销否决"
          : "撤销审核",
    withdraw: actions.value.withdrawRequirements
      ? "撤回并暂停寻源"
      : "撤回寻源提交"
  };
  const task = detail.value;
  const token = generation;
  try {
    const result = await ElMessageBox.prompt(
      action === "revoke"
        ? task.workflow_version === 3
          ? "撤回尚未执行的直录任务，保留原图片和历史记录。修改资料后由本人重新确认录入；已向外部提交的任务不能撤回。请填写原因。"
          : task.status === "rejected"
            ? "撤销否决后恢复原任务到待采购修改，保留历史记录。若需开发补资料，可再退回开发补充。请填写原因。"
            : "撤销将使当前绩效失效并重新开放寻源；历史审核保留，已回写的外部资料不会自动还原。请填写原因。"
        : action === "cancel"
          ? `取消后结束本次寻源，原开发可直接看到取消原因。不需要填写供应商、报价或尺寸。${anyDirty.value ? "当前未保存的表单修改不会提交，已保存的资料仍保留。" : "已保存的资料和操作记录仍保留。"}请填写具体原因。`
          : action === "withdraw"
            ? "撤回后暂停当前处理，原任务和资料保留；修改后需重新提交。请填写原因。"
            : "请填写原因，操作将记入任务记录。",
      titles[action],
      {
        inputType: "textarea",
        inputValidator: value =>
          (!!value?.trim() && value.length <= 2000) || "请填写1至2000字原因",
        confirmButtonText: action === "cancel" ? "确认取消任务" : "确认",
        cancelButtonText: action === "cancel" ? "继续寻源" : "取消"
      }
    );
    if (token !== generation || task !== detail.value) return;
    await runWrite(
      current =>
        reasonAction(current.id, action, {
          version: current.version,
          reason: result.value.trim()
        }),
      action === "withdraw"
        ? "已撤回，任务保留在待我修改中，补充后重新提交"
        : action === "cancel"
          ? "任务已取消，原开发可在产品卡片和详情查看取消原因"
          : `${titles[action]}已完成`
    );
  } catch {
    /* User cancelled the prompt. */
  }
}
async function writeback() {
  if (disabled.value || anyDirty.value || !detail.value) return;
  const approvedTask = detail.value;
  const token = generation;
  try {
    await ElMessageBox.confirm(
      "仅重试已审核方案的受控资料回写，不重新计绩效。源数据有冲突时不会强制覆盖。",
      "重试回写",
      {
        confirmButtonText: "重试回写",
        cancelButtonText: "取消",
        type: "warning"
      }
    );
  } catch {
    return;
  }
  if (token !== generation || approvedTask !== detail.value) return;
  await runWrite(
    task => retryWriteback(task.id, task.version),
    "回写请求已完成，请核对回写状态"
  );
}
async function registrationClearIntent() {
  if (
    disabled.value ||
    anyDirty.value ||
    !detail.value?.registration?.can_clear_intent ||
    readOnly.value
  )
    return;
  const current = detail.value;
  const token = generation;
  try {
    const result = await ElMessageBox.prompt(
      `请确认：你已在领星后台按 SKU ${current.sku} 查过，确实没有这条记录。解除后系统会重新录入；` +
        `若领星其实已经存在，重录仍会走读回核验、不会建第二份。请写明你核对的方式。`,
      "解除「已发送」标记",
      {
        inputType: "textarea",
        inputValidator: value =>
          (!!value?.trim() && value.length <= 2000) ||
          "请填写1至2000字核对说明",
        confirmButtonText: "确认解除",
        cancelButtonText: "取消",
        type: "warning"
      }
    );
    if (token !== generation || current !== detail.value || readOnly.value)
      return;
    await runWrite(
      task =>
        confirmRegistrationAbsent(task.id, task.version, result.value.trim()),
      "已解除标记并重新排队录入"
    );
  } catch {
    /* User cancelled the prompt. */
  }
}
async function registrationRetry() {
  if (
    disabled.value ||
    anyDirty.value ||
    !detail.value?.registration?.can_retry ||
    readOnly.value
  )
    return;
  const current = detail.value;
  const token = generation;
  try {
    await ElMessageBox.confirm(
      "按当前录入资料继续上传领星。已有外部请求会先核验，不重复创建或重复计绩效；资料有误可先使用“修改资料并重传”。",
      "确认领星录入",
      {
        confirmButtonText: "确认继续",
        cancelButtonText: "取消",
        type: "warning"
      }
    );
  } catch {
    return;
  }
  if (token !== generation || current !== detail.value || readOnly.value)
    return;
  await runWrite(
    task => retryRegistration(task.id, task.version),
    "已进入录入队列，请核对处理状态"
  );
}
async function registrationReferenceReview() {
  if (
    anyDirty.value ||
    readOnly.value ||
    !detail.value?.registration?.reference_review?.can_request
  )
    return;
  await runWrite(async task => {
    await requestReferenceReview(task.id, task.version, task.registration!.id);
    return getTask(task.id);
  }, "已提交所属组长复核，批准后继续原录入任务");
}
async function registrationSkipRisk() {
  if (
    disabled.value ||
    anyDirty.value ||
    readOnly.value ||
    !detail.value?.registration?.can_skip_risk
  )
    return;
  const current = detail.value;
  const token = generation;
  const version = current.version;
  const jobId = current.registration.id;
  let reason: string;
  try {
    const result = await ElMessageBox.prompt(
      `确认跳过 ${current.sku} 当前资料版本的AI风险筛查并加入领星录入队列？这不代表商品已取得合规证明。原风险提示会保留，SKU、图片归属、品类和防重复等校验仍执行。请填写人工确认原因。`,
      "人工确认跳过风险检查",
      {
        inputType: "textarea",
        inputValidator: value =>
          (!!value?.trim() && value.trim().length <= 2000) ||
          "请填写1至2000字原因",
        confirmButtonText: "确认跳过并录入",
        cancelButtonText: "取消",
        type: "warning"
      }
    );
    reason = result.value.trim();
  } catch {
    return;
  }
  if (
    token !== generation ||
    current !== detail.value ||
    current.version !== version ||
    current.registration?.id !== jobId ||
    !current.registration?.can_skip_risk ||
    disabled.value ||
    anyDirty.value ||
    readOnly.value ||
    !reason ||
    reason.length > 2000
  )
    return;
  await runWrite(
    task =>
      skipRegistrationRisk(task.id, {
        version,
        job_id: jobId,
        reason,
        acknowledged: true
      }),
    "人工确认已记录并进入领星录入队列，请核对最终结果"
  );
}
async function registrationDirect() {
  if (
    disabled.value ||
    anyDirty.value ||
    readOnly.value ||
    !detail.value?.registration?.can_direct_register
  )
    return;
  const current = detail.value;
  const token = generation;
  const version = current.version;
  const jobId = current.registration.id;
  let reason: string;
  try {
    const result = await ElMessageBox.prompt(
      `直接录入 ${current.sku}「${current.product_name}」：跳过品类白名单、AI风险及同类图搜毛利筛查，取消等待期并由服务器优先执行。领星必填资料、图片归属、组合关系、防重复和回执核验仍保留。请填写原因，操作者、资料、跳过项目及处理结果都会留档。`,
      "直接录入领星",
      {
        inputType: "textarea",
        inputValidator: value =>
          (!!value?.trim() && value.trim().length <= 2000) ||
          "请填写1至2000字原因",
        confirmButtonText: "记录原因并直接录入",
        cancelButtonText: "取消",
        type: "warning"
      }
    );
    reason = result.value.trim();
  } catch {
    return;
  }
  if (
    token !== generation ||
    current !== detail.value ||
    current.version !== version ||
    current.registration?.id !== jobId ||
    !current.registration?.can_direct_register ||
    disabled.value ||
    anyDirty.value ||
    readOnly.value
  )
    return;
  await runWrite(
    task =>
      directRegisterProduct(task.id, {
        version,
        job_id: jobId,
        reason,
        acknowledged: true
      }),
    "直接录入已留档并优先排队，请核对最终录入结果"
  );
}
function openRegistrationCorrection() {
  if (
    disabled.value ||
    anyDirty.value ||
    readOnly.value ||
    !detail.value?.registration?.can_correct
  )
    return;
  registrationCorrectionOpen.value = true;
}
async function cancelRegistrationCorrection() {
  if (disabled.value || !(await discardConfirmed())) return;
  registrationCorrectionOpen.value = false;
  registrationCorrectionDirty.value = false;
}
async function submitRegistrationCorrection(
  taskId: number,
  data: RegistrationCorrectionData
) {
  if (
    disabled.value ||
    readOnly.value ||
    requirementsDirty.value ||
    candidateDirty.value ||
    !registrationCorrectionOpen.value ||
    !detail.value?.registration?.can_correct ||
    detail.value.id !== taskId ||
    detail.value.version !== data.version
  )
    return;
  await runWrite(
    task => correctRegistration(task.id, data),
    "资料已保存并加入领星录入队列，请核对处理状态"
  );
}
async function retryTaskArchive() {
  if (
    !detail.value?.archive?.can_retry ||
    readOnly.value ||
    cancelledProductDirty.value
  )
    return;
  await runWrite(async task => {
    await retryArchive(task.archive.batch_id);
    return getTask(task.id);
  }, "已重新排队归档");
}
function showFile(asset: Asset) {
  fileAsset.value = asset;
  fileOpen.value = true;
  void loadFile();
}
function loadFile() {
  if (fileAsset.value)
    return loadBlob(
      signal => getAsset(fileAsset.value.id, signal),
      fileAsset.value.mime === "application/pdf" ? "pdf" : "image"
    );
}
watch(fileOpen, value => {
  if (!value) clearBlob();
});
watch(
  () => [props.modelValue, props.taskId, props.previewUserId],
  () => {
    generation++;
    gate.cancel();
    detail.value = null;
    busy.value = false;
    uploading.value = false;
    fileOpen.value = false;
    returnOpen.value = false;
    returnTask.value = null;
    registrationCorrectionOpen.value = false;
    registrationCorrectionDirty.value = false;
    cancelledProductOpen.value = false;
    cancelledProductDirty.value = false;
    cancelledProductBusy.value = false;
    clearBlob();
    requirementsBaseline.value = JSON.stringify([
      productName.value,
      requirements.value
    ]);
    candidateBaseline.value = JSON.stringify(candidate.value);
    eventPage.value = 1;
    if (props.modelValue && props.taskId) {
      candidate.value = { currency: "CNY", evidence_asset_ids: [] };
      void load(true);
    }
  },
  { immediate: true }
);
watch(
  canEditCancelledProduct,
  allowed => {
    if (!allowed) {
      cancelledProductOpen.value = false;
      cancelledProductDirty.value = false;
      cancelledProductBusy.value = false;
    }
  },
  { flush: "sync" }
);
onBeforeUnmount(() => {
  alive = false;
  generation++;
  gate.cancel();
});
</script>

<template>
  <el-drawer
    :model-value="modelValue"
    class="sc-drawer"
    :class="{ 'sc-artwork-dialog': artworkStyle }"
    :append-to-body="artworkStyle"
    size="min(920px, 100vw)"
    :before-close="close"
    :close-on-click-modal="!busy && !uploading && !cancelledProductBusy"
    :close-on-press-escape="!busy && !uploading && !cancelledProductBusy"
    destroy-on-close
  >
    <template #header
      ><div>
        <div class="sc-context-title">
          <strong>{{ detail?.product_name || "任务详情" }}</strong>
          <el-tag v-if="readOnly" type="info" effect="plain">只读查看</el-tag>
        </div>
        <div v-if="detail" class="sc-mono">
          {{ detail.sku }} · v{{ detail.version }}
        </div>
      </div></template
    >
    <div v-loading="loading" class="sc-loading">
      <el-alert v-if="error" :title="error" type="error" :closable="false"
        ><template #default
          ><el-button
            :disabled="busy || uploading || cancelledProductBusy"
            text
            @click="reload"
            >重新加载并核对</el-button
          ></template
        ></el-alert
      >
      <template v-if="detail">
        <div class="sc-product-overview">
          <AssetImage
            :asset-id="detail.image_asset_id"
            :fallback-src="displaySource?.main_image_url"
            :alt="detail.product_name"
          />
          <div class="sc-product-overview-info">
            <div class="sc-actions">
              <el-tag :type="statusTone(detail.status)">{{
                taskStatusLabel(detail)
              }}</el-tag
              ><el-tag
                :type="
                  detail.lingxing_status === 'uploaded' ? 'success' : 'info'
                "
                >{{ lingxingLabel(detail.lingxing_status) }}</el-tag
              >
            </div>
            <strong>{{ detail.product_name }}</strong>
            <span class="sc-mono">{{ detail.sku }}</span>
            <span class="sc-muted"
              >运营：{{ detail.requester_name }} · 寻源：{{
                detail.assignee_name || "待分配"
              }}</span
            >
            <span class="sc-muted"
              >交付：{{ detail.due_date || "未设定" }}</span
            >
            <span class="sc-muted"
              >上传：{{ uploadTime(detail.uploaded_at) }}</span
            >
            <span class="sc-muted"
              >导入：{{ uploadTime(detail.created_at) }}</span
            >
          </div>
          <el-tooltip content="刷新详情"
            ><el-button
              :icon="Refresh"
              :disabled="busy || uploading || cancelledProductBusy"
              aria-label="刷新详情"
              @click="reload"
          /></el-tooltip>
        </div>
        <TaskReference
          :key="detail.id"
          :task="detail"
          :staff="meta.staff"
          :read-only="readOnly"
        />
        <el-alert
          v-if="
            detail.workflow_version === 2 && detail.status === 'pending_review'
          "
          :title="`待运营 ${detail.reviewer_name || detail.requester_name || '原需求运营'} 审核`"
          :description="
            detail.review_notification?.message || '尚无飞书提醒发送记录'
          "
          :type="
            detail.review_notification?.status === 'sent'
              ? 'success'
              : 'warning'
          "
          :closable="false"
          show-icon
        />
        <el-alert
          v-if="detail.status === 'needs_info'"
          :title="
            detail.workflow_version === 3
              ? '直接录入已撤回，原图片与记录保留，修改资料后重新确认录入。'
              : detail.workflow_version === 2
                ? '待原开发补充需求。原任务和资料已保留，保存后重新提交采购核对；原采购不可用时再分配。'
                : '待原开发补充需求。原任务和资料已保留，保存后重新提交分配。'
          "
          type="warning"
          :closable="false"
        />
        <el-alert
          v-if="detail.status === 'returned'"
          title="待采购核对需求并修改寻源资料，保存后可再次提交审核。"
          type="warning"
          :closable="false"
        />
        <el-alert
          v-if="detail.status === 'rejected'"
          title="该产品已否决，原任务和资料仍保留。若需恢复，请由供应链主管在本任务点击撤销否决；需补开发资料时再退回开发补充。"
          type="warning"
          :closable="false"
        />
        <section
          v-if="cancellation"
          class="sc-return-reason"
          aria-label="取消原因"
        >
          <strong>取消原因</strong>
          <p>{{ cancellation.reason || "未记录取消原因" }}</p>
          <span class="sc-muted"
            >取消人：{{ cancellation.actor_name || "历史用户" }} ·
            {{
              cancellation.created_at
                ? cancellation.created_at.replace("T", " ")
                : "时间未记录"
            }}</span
          >
        </section>
        <div
          v-if="canEditCancelledProduct && !cancelledProductOpen"
          class="sc-actions"
        >
          <el-button :disabled="disabled" @click="openCancelledProduct">
            编辑并测算利润
          </el-button>
        </div>
        <section
          v-if="returnReason"
          class="sc-return-reason"
          aria-label="最近处理原因"
        >
          <strong>{{
            detail.status === "rejected" ? "否决原因" : "修改原因"
          }}</strong>
          <p>
            {{
              returnReason.note ||
              (returnReason.action === "resubmit"
                ? "开发已补充需求，请核对后重新提交审核"
                : "未填写原因")
            }}
          </p>
          <ReturnAttachments :event="returnReason" :assets="detail.assets" />
          <span class="sc-muted"
            >{{ returnReason.actor_name || "历史用户" }} ·
            {{ returnReason.created_at.replace("T", " ") }}</span
          >
        </section>
        <el-alert
          v-if="
            detail.writeback_status &&
            !['not_requested', 'not_ready'].includes(detail.writeback_status)
          "
          :title="`${writebackLabels[detail.writeback_status] || detail.writeback_status}${detail.writeback_message ? '：' + detail.writeback_message : ''}`"
          :type="detail.writeback_status === 'success' ? 'success' : 'warning'"
          :closable="false"
        />
        <ArchiveStatus
          v-if="detail.archive"
          :archive="detail.archive"
          :disabled="disabled || cancelledProductDirty"
          :read-only="readOnly"
          @refresh="cancelledProductOpen ? reload() : load()"
          @retry="retryTaskArchive"
        />
        <RegistrationStatus
          v-if="detail.registration"
          :job="detail.registration"
          :disabled="disabled || anyDirty"
          :read-only="readOnly"
          @retry="registrationRetry"
          @reference-review="registrationReferenceReview"
          @skip-risk="registrationSkipRisk"
          @direct-register="registrationDirect"
          @correct="openRegistrationCorrection"
          @clear-intent="registrationClearIntent"
          @refresh="cancelledProductOpen ? reload() : load()"
        >
          <template #completed-actions>
            <RegistrationExport
              :key="`${detail.id}:${detail.registration.id}`"
              :task-id="detail.id"
              :preview-user-id="previewUserId"
              :disabled="disabled"
            />
          </template>
        </RegistrationStatus>
        <RegistrationCorrection
          v-if="
            registrationCorrectionOpen &&
            detail.registration?.correction &&
            !readOnly
          "
          :key="`${detail.id}:${detail.version}`"
          :task="detail"
          :disabled="disabled || requirementsDirty || candidateDirty"
          :saving="busy"
          @dirty="registrationCorrectionDirty = $event"
          @submit="submitRegistrationCorrection"
          @cancel="cancelRegistrationCorrection"
        />
        <el-tabs v-model="tab">
          <el-tab-pane label="需求与产品" name="requirements">
            <section
              v-if="
                detail.assets.filter(asset => asset.kind === 'product').length >
                1
              "
              class="sc-section"
            >
              <h3>产品图片</h3>
              <div class="sc-actions">
                <AssetImage
                  v-for="asset in detail.assets.filter(
                    asset => asset.kind === 'product'
                  )"
                  :key="asset.id"
                  :asset-id="asset.id"
                  :alt="detail.product_name"
                />
              </div>
            </section>
            <section class="sc-section">
              <h3>产品需求</h3>
              <p v-if="actions.edit" class="sc-muted">
                {{
                  detail.status === "approved"
                    ? "可直接修改待录入资料，保存后保留审核结果。等待期内的任务仍按原定时间开始录入。"
                    : detail.status === "pending_review"
                      ? "可直接修改并保存，无需撤回。保存后请在本页审核，旧飞书审核卡将失效。"
                      : "可直接修改并保存，无需撤回；当前寻源进度与已有资料会保留。"
                }}
              </p>
              <p
                v-else-if="!readOnly && detail.requirements_edit_block_reason"
                class="sc-muted"
              >
                {{ detail.requirements_edit_block_reason }}
              </p>
              <el-form
                v-if="actions.edit"
                label-position="top"
                :disabled="
                  disabled || candidateDirty || registrationCorrectionDirty
                "
              >
                <el-form-item
                  label="产品名称"
                  required
                  :error="requirementsError"
                  ><el-input v-model="productName" maxlength="300"
                /></el-form-item>
                <div class="sc-form-grid">
                  <el-form-item
                    v-for="(_, key) in requirements"
                    :key="key"
                    :label="
                      ['寻源要求', '采购注意事项'].includes(String(key))
                        ? `${key}（选填）`
                        : requirementName(String(key))
                    "
                    class="sc-wide"
                  >
                    <FreightForwarderSelect
                      v-if="key === '头程货代'"
                      v-model="requirements[key]"
                    />
                    <el-input
                      v-else-if="
                        ['头程单价（元/kg）', '佣金比例%'].includes(String(key))
                      "
                      :model-value="
                        requirements[key] == null
                          ? ''
                          : String(requirements[key])
                      "
                      inputmode="decimal"
                      :placeholder="
                        key === '佣金比例%'
                          ? '留空用站点默认：英国/欧洲15%，澳洲13%'
                          : '留空用近30天空运均价，无数据取上月'
                      "
                      @update:model-value="requirements[key] = $event"
                    />
                    <el-select
                      v-else-if="
                        key === '所属品类' &&
                        detail.requirement_category_options?.length
                      "
                      v-model="requirements[key]"
                      filterable
                    >
                      <el-option
                        v-for="option in requirementCategoryOptions"
                        :key="option"
                        :label="option"
                        :value="option"
                      />
                    </el-select>
                    <span
                      v-else-if="
                        ['产品sku', '产品图片', '产品名称'].includes(
                          String(key)
                        ) ||
                        (detail.workflow_version === 3 &&
                          detail.registration?.supplier_identity_locked &&
                          ['供应商名称', '供应商链接1'].includes(
                            String(key)
                          )) ||
                        (typeof requirements[key] === 'object' &&
                          requirements[key] !== null)
                      "
                      >{{ displayValue(requirements[key]) }}</span
                    >
                    <el-input
                      v-else
                      :model-value="
                        requirements[key] == null
                          ? ''
                          : String(requirements[key])
                      "
                      type="textarea"
                      :rows="2"
                      :maxlength="
                        ['寻源要求', '采购注意事项'].includes(String(key))
                          ? 20000
                          : 5000
                      "
                      @update:model-value="requirements[key] = $event"
                    />
                  </el-form-item>
                </div>
                <div class="sc-actions">
                  <el-button
                    :loading="busy"
                    :disabled="!requirementsDirty"
                    @click="persistRequirements"
                    >保存需求</el-button
                  ><el-button
                    v-if="actions.resubmit"
                    type="primary"
                    :disabled="requirementsDirty"
                    :loading="busy"
                    @click="
                      runWrite(
                        task => resubmitTask(task.id, task.version),
                        result =>
                          result.workflow_version === 3
                            ? '已重新确认直接录入，请以领星录入状态为准'
                            : result.status === 'returned'
                              ? '需求已提交原采购核对，可在我的开品需求中继续查看'
                              : '需求已重新提交分配，可在我的开品需求中继续查看'
                      )
                    "
                    >重新提交需求</el-button
                  >
                </div>
              </el-form>
              <dl v-else class="sc-facts">
                <template
                  v-for="(value, key) in editableRequirements(
                    detail.requirements,
                    requirementMode(
                      detail.workflow_version,
                      detail.registration?.entry_mode
                    )
                  )"
                  :key="key"
                  ><dt>{{ requirementName(String(key)) }}</dt>
                  <dd>{{ displayValue(value) }}</dd></template
                >
              </dl>
            </section>
            <section class="sc-section">
              <h3>
                {{
                  detail.current_source_data !== undefined
                    ? "当前关联商品资料"
                    : "导入时商品资料"
                }}
              </h3>
              <p>
                <el-tag
                  :type="
                    detail.lingxing_status === 'uploaded' ? 'success' : 'info'
                  "
                  >{{ lingxingLabel(detail.lingxing_status) }}</el-tag
                >
              </p>
              <p>{{ sourceLabel(displaySource?.match_state) }}</p>
              <dl class="sc-facts">
                <template v-for="field in sourceFields" :key="field.key"
                  ><dt>{{ field.label }}</dt>
                  <dd>
                    {{ displayValue(displaySource?.[field.key]) }}
                  </dd></template
                >
                <template
                  v-for="field in [
                    { key: 'purchase_url', label: '原采购链接' },
                    { key: 'supplier_url', label: '原供应商链接' }
                  ]"
                  :key="field.key"
                  ><dt>{{ field.label }}</dt>
                  <dd>
                    <a
                      v-if="safeExternalUrl(displaySource?.[field.key])"
                      :href="safeExternalUrl(displaySource[field.key])"
                      target="_blank"
                      rel="noopener noreferrer"
                      class="sc-link"
                      >查看来源</a
                    ><span v-else>未提供有效链接</span>
                  </dd></template
                >
                <dt>亚马逊参考</dt>
                <dd>
                  <template v-if="Array.isArray(displaySource?.amazon_refs)"
                    ><p v-for="(url, i) in displaySource.amazon_refs" :key="i">
                      <a
                        v-if="safeExternalUrl(String(url))"
                        :href="safeExternalUrl(String(url))"
                        target="_blank"
                        rel="noopener noreferrer"
                        class="sc-link"
                        >参考产品 {{ i + 1 }}</a
                      ><span v-else>{{ displayValue(url) }}</span>
                    </p></template
                  ><span v-else>{{
                    displayValue(displaySource?.amazon_refs)
                  }}</span>
                </dd>
              </dl>
            </section>
            <section v-if="actions.assign" class="sc-section">
              <h3>任务分配</h3>
              <el-alert
                v-if="!meta.staff.length"
                title="暂无可分配人员，请先配置供应链菜单权限"
                type="warning"
                :closable="false"
              />
              <el-form
                v-else
                label-position="top"
                :disabled="disabled || anyDirty"
                ><div class="sc-form-grid">
                  <el-form-item label="寻源员工" required
                    ><el-select v-model="assigneeId" filterable
                      ><el-option
                        v-for="person in meta.staff"
                        :key="person.id"
                        :label="person.name"
                        :value="person.id" /></el-select></el-form-item
                  ><el-form-item label="交付日期（选填）"
                    ><el-date-picker
                      v-model="dueDate"
                      type="date"
                      value-format="YYYY-MM-DD"
                      :disabled-date="
                        date => date < new Date(new Date().setHours(0, 0, 0, 0))
                      " /></el-form-item
                  ><el-form-item label="分配备注（选填）" class="sc-wide"
                    ><el-input
                      v-model="assignmentReason"
                      maxlength="2000"
                      type="textarea"
                      :rows="2"
                  /></el-form-item>
                </div>
                <div class="sc-actions">
                  <el-button type="primary" :loading="busy" @click="assign"
                    >确认分配</el-button
                  >
                </div></el-form
              >
            </section>
          </el-tab-pane>
          <el-tab-pane label="尾程与规格" name="fulfillment">
            <FulfillmentGuide
              :key="detail.id"
              :requirements="requirements"
              :candidate="candidate"
              :source="displaySource"
              :source-is-current="detail.current_source_data !== undefined"
            />
          </el-tab-pane>
          <el-tab-pane label="候选与审核" name="candidates">
            <section
              v-if="
                detail.procurement_children?.length ||
                detail.procurement_parent_id
              "
              class="sc-section"
            >
              <h3>整套与采购子品</h3>
              <p class="sc-muted">
                供应商分别录入采购子品，整套成本汇总计算；只计原整套需求一次寻源绩效。
              </p>
              <el-button
                v-if="detail.procurement_parent_id"
                text
                @click="openProcurementTask(detail.procurement_parent_id)"
                >查看整套父品</el-button
              >
              <div
                v-for="child in detail.procurement_children || []"
                :key="child.id"
                class="sc-evidence"
              >
                <el-button text @click="openProcurementTask(child.id)"
                  >{{ child.sku }} · {{ child.product_name }}</el-button
                >
                <p class="sc-muted">{{ child.registration_message }}</p>
              </div>
            </section>
            <CancelledProductEditor
              v-if="cancelledProductOpen && canEditCancelledProduct"
              :key="`${detail.id}:${detail.version}`"
              :task="detail"
              :disabled="disabled"
              :read-only="readOnly"
              @dirty="cancelledProductDirty = $event"
              @busy="cancelledProductBusy = $event"
              @saved="savedCancelledProduct"
              @invalid="invalidateCancelledProduct"
              @cancel="cancelCancelledProduct"
            />
            <!-- 利润供产品决策参考；资料不全可退回修改。
                 口径与铺货产品表的公式一致，采购填完商品单价和物流费后才算得出。 -->
            <div
              v-if="detail.profit && !cancelledProductOpen"
              class="sc-section"
            >
              <h3>预计利润（按铺货产品表口径）</h3>
              <el-alert
                :title="profitText(detail.profit)"
                :description="detail.profit.basis_note"
                :type="
                  detail.profit.profit === null
                    ? 'info'
                    : detail.profit.profit > 0
                      ? 'success'
                      : 'error'
                "
                :closable="false"
                show-icon
              />
              <p class="sc-muted">
                {{ freightBasisText(detail.requirements, detail.profit) }}
              </p>
              <p class="sc-muted">{{ commissionBasisText(detail.profit) }}</p>
              <dl v-if="detail.profit.total_cost !== null" class="sc-profit">
                <dt>总成本(¥)</dt>
                <dd>{{ detail.profit.total_cost }}</dd>
                <dt>头程(¥)</dt>
                <dd>{{ detail.profit.first_leg_cny }}</dd>
                <dt>计费重(kg)</dt>
                <dd>{{ detail.profit.chargeable_kg }}</dd>
                <dt>汇率</dt>
                <dd>{{ detail.profit.rate }}</dd>
                <dt>投资回报率</dt>
                <dd>
                  {{
                    detail.profit.roi === null
                      ? "--"
                      : `${(detail.profit.roi * 100).toFixed(1)}%`
                  }}
                </dd>
                <template
                  v-for="(value, label) in detail.profit.deductions || {}"
                  :key="label"
                >
                  <dt>
                    {{ label
                    }}<span
                      v-if="detail.profit.deduction_sources?.[label] === '推算'"
                      class="sc-profit-hint"
                      >（按表格公式推算）</span
                    >
                  </dt>
                  <dd>{{ value }}</dd>
                </template>
              </dl>
            </div>
            <div v-if="detail.outcome" class="sc-section">
              <h3>最近提交结果</h3>
              <p>
                {{
                  detail.outcome === "found"
                    ? "已找到供应商"
                    : "未找到符合要求的供应商"
                }}<span v-if="detail.selected_candidate_id">
                  ·
                  {{
                    detail.candidates.find(
                      item => item.id === detail.selected_candidate_id
                    )?.supplier_name
                  }}</span
                >
              </p>
              <p v-if="detail.reason_code || detail.reason">
                {{
                  failureReasons.find(item => item.value === detail.reason_code)
                    ?.label || detail.reason_code
                }}
                · {{ detail.reason }}
              </p>
            </div>
            <div v-if="!cancelledProductOpen" class="sc-section">
              <div class="sc-toolbar">
                <h3>供应商候选（{{ detail.candidates.length }}）</h3>
                <el-button
                  v-if="actions.source"
                  :icon="Plus"
                  :disabled="
                    disabled ||
                    requirementsDirty ||
                    detail.candidates.length >= 20
                  "
                  @click="chooseCandidate(null)"
                  >新增候选</el-button
                >
              </div>
              <el-select
                v-if="detail.candidates.length"
                :model-value="candidate.id"
                placeholder="新候选"
                :disabled="disabled || requirementsDirty"
                class="sc-candidate-list"
                @update:model-value="chooseCandidate($event)"
                ><el-option
                  v-for="item in detail.candidates"
                  :key="item.id"
                  :value="item.id"
                  :label="`${item.components?.length ? '多供应商组合（' + item.components.length + '个子品）' : item.supplier_name || '未命名供应商'} · ${item.price ?? '未报价'} ${item.currency || ''}${item.id === detail.selected_candidate_id ? ' · 已选方案' : ''}`"
              /></el-select>
              <el-alert
                v-if="candidate.currency && candidate.currency !== 'CNY'"
                title="非 CNY 报价不会自动换汇，资料回写会标记冲突。请先核对币种与金额。"
                type="warning"
                :closable="false"
              />
              <CandidateForm
                v-if="actions.source"
                :key="candidate.id || 'new'"
                ref="candidateForm"
                v-model="candidate"
                :assets="evidenceAssets"
                :disabled="disabled || requirementsDirty"
                :saving="busy"
                :uploading="uploading"
                :split-cost="detail.workflow_version === 2"
                :parent-sku="detail.sku"
                :procurement-component="Boolean(detail.procurement_parent_id)"
                @save="persistCandidate"
                @upload="attach"
                @remove="removeAsset"
              />
              <SourcingResult
                v-else-if="candidate.id"
                :candidate="candidate"
                :requirements="detail.requirements"
                :entry-mode="
                  requirementMode(
                    detail.workflow_version,
                    detail.registration?.entry_mode
                  )
                "
                :assets="evidenceAssets"
                @open-asset="showFile"
              />
              <EmptyState v-else title="暂无供应商候选" />
            </div>
            <section v-if="actions.source" class="sc-section">
              <h3>提交寻源结果</h3>
              <el-form label-position="top" :disabled="disabled">
                <el-form-item label="寻源结果" required
                  ><el-radio-group v-model="outcome"
                    ><el-radio-button value="found">已找到</el-radio-button
                    ><el-radio-button value="not_found"
                      >未找到</el-radio-button
                    ></el-radio-group
                  ></el-form-item
                >
                <el-form-item
                  v-if="outcome === 'found'"
                  label="提交审核的候选"
                  required
                  ><el-select
                    v-model="selectedCandidate"
                    placeholder="选择已保存的候选"
                    ><el-option
                      v-for="item in detail.candidates"
                      :key="item.id"
                      :value="item.id"
                      :label="
                        item.supplier_name || `候选 ${item.id}`
                      " /></el-select
                ></el-form-item>
                <template v-else
                  ><el-form-item label="失败分类" required
                    ><el-select v-model="reasonCode"
                      ><el-option
                        v-for="item in failureReasons"
                        :key="item.value"
                        :value="item.value"
                        :label="item.label" /></el-select></el-form-item
                  ><el-form-item label="寻源经过与失败原因" required
                    ><el-input
                      v-model="submissionReason"
                      maxlength="2000"
                      show-word-limit
                      type="textarea"
                      :rows="4" /></el-form-item
                ></template>
                <p v-if="anyDirty" class="sc-muted">有未保存的修改</p>
                <el-alert
                  v-if="submissionError"
                  :title="submissionError"
                  type="error"
                  :closable="false"
                />
                <div class="sc-actions">
                  <el-button
                    v-if="actions.start"
                    :disabled="anyDirty"
                    @click="
                      runWrite(
                        task => startTask(task.id, task.version),
                        '已开始寻源'
                      )
                    "
                    >开始寻源</el-button
                  ><el-button
                    type="primary"
                    :loading="busy"
                    :disabled="anyDirty"
                    @click="submit"
                    >提交审核</el-button
                  >
                </div>
              </el-form>
            </section>
            <section v-if="actions.review" class="sc-section">
              <h3>
                {{ detail.workflow_version === 2 ? "运营审核" : "主管审核" }}
              </h3>
              <el-alert
                v-if="detail.workflow_version === 2"
                title="资料不全选退回修改，产品不再继续才选否决产品。通过后满 1 小时开始风险检查和领星录入，期间可由主管撤销审核。"
                type="warning"
                :closable="false"
              />
              <el-form label-position="top" :disabled="disabled || anyDirty"
                ><el-form-item label="审核决定" required
                  ><el-radio-group v-model="reviewDecision"
                    ><el-radio-button
                      v-if="detail.outcome === 'found'"
                      value="approve"
                      >通过</el-radio-button
                    ><el-radio-button value="return">退回修改</el-radio-button
                    ><el-radio-button
                      v-if="detail.outcome === 'found'"
                      value="reject"
                      >否决产品</el-radio-button
                    ><el-radio-button
                      v-if="detail.outcome === 'not_found'"
                      value="close_failed"
                      >确认失败</el-radio-button
                    ></el-radio-group
                  ></el-form-item
                >
                <el-form-item
                  v-if="reviewDecision === 'return'"
                  label="由谁修改"
                  required
                >
                  <el-radio-group v-model="returnTarget">
                    <el-radio-button value="operator"
                      >开发补需求</el-radio-button
                    >
                    <el-radio-button value="buyer"
                      >采购改寻源资料</el-radio-button
                    >
                  </el-radio-group> </el-form-item
                ><el-form-item
                  :label="
                    reviewDecision === 'approve'
                      ? '审核备注（选填）'
                      : reviewDecision === 'reject'
                        ? '否决原因（必填，会写进飞书卡片）'
                        : '审核原因'
                  "
                  :required="reviewDecision !== 'approve'"
                  ><el-input
                    v-model="reviewReason"
                    maxlength="2000"
                    type="textarea"
                    :rows="3"
                /></el-form-item>
                <div class="sc-actions">
                  <el-button type="primary" :loading="busy" @click="review"
                    >确认审核决定</el-button
                  >
                </div></el-form
              >
            </section>
          </el-tab-pane>
          <el-tab-pane label="凭证与记录" name="history">
            <section class="sc-section">
              <h3>全部凭证</h3>
              <div
                v-for="asset in evidenceAssets"
                :key="asset.id"
                class="sc-evidence"
              >
                <AssetImage
                  v-if="asset.mime.startsWith('image/')"
                  :asset-id="asset.id"
                  :alt="asset.filename"
                /><el-button text @click="showFile(asset)">{{
                  asset.filename
                }}</el-button
                ><span class="sc-muted"
                  >{{ (asset.size / 1024).toFixed(1) }} KB</span
                >
                <el-tooltip
                  v-if="!readOnly && asset.can_delete"
                  content="删除未使用的凭证"
                  ><el-button
                    :icon="Delete"
                    type="danger"
                    text
                    :disabled="disabled || requirementsDirty"
                    :aria-label="`删除凭证 ${asset.filename}`"
                    @click="removeAsset(asset)"
                /></el-tooltip>
              </div>
              <EmptyState v-if="!evidenceAssets.length" title="暂无凭证" />
            </section>
            <section class="sc-section">
              <h3>操作与审核记录</h3>
              <article
                v-for="event in events.slice(
                  (eventPage - 1) * 20,
                  eventPage * 20
                )"
                :key="event.id"
                class="sc-event"
              >
                <div class="sc-toolbar">
                  <strong>{{
                    eventLabels[event.action] || event.action
                  }}</strong
                  ><span>{{ event.actor_name }} · {{ event.created_at }}</span>
                </div>
                <p v-if="event.note">{{ event.note }}</p>
                <ReturnAttachments :event="event" :assets="detail.assets" />
                <details v-if="event.snapshot">
                  <summary>变更快照</summary>
                  <pre class="sc-audit-snapshot">{{
                    JSON.stringify(event.snapshot, null, 2)
                  }}</pre>
                </details>
              </article>
              <EmptyState
                v-if="!events.length"
                title="暂无操作记录"
              /><el-pagination
                v-model:current-page="eventPage"
                :page-size="20"
                :total="events.length"
                layout="total, prev, pager, next"
                class="sc-pagination"
              />
            </section>
          </el-tab-pane>
        </el-tabs>
      </template>
      <EmptyState v-else-if="!loading && !error" title="未选择任务" />
    </div>
    <template #footer
      ><div class="sc-footer">
        <div v-if="detail" class="sc-actions">
          <el-button
            v-if="actions.returnToOperator"
            :disabled="disabled || anyDirty"
            @click="openReturn"
            >退回开发补充</el-button
          ><el-button
            v-if="actions.withdrawRequirements || actions.withdrawSubmission"
            :disabled="disabled || anyDirty"
            @click="withReason('withdraw')"
            >{{
              actions.withdrawRequirements ? "撤回并暂停寻源" : "撤回寻源提交"
            }}</el-button
          ><el-button
            v-if="actions.writeback"
            :disabled="disabled || anyDirty"
            @click="writeback"
            >重试回写</el-button
          ><el-button
            v-if="actions.revoke"
            type="danger"
            plain
            :disabled="disabled || anyDirty"
            @click="withReason('revoke')"
            >{{
              detail.workflow_version === 3
                ? "撤回直录修改"
                : detail.status === "rejected"
                  ? "撤销否决"
                  : "撤销审核"
            }}</el-button
          ><el-button
            v-if="actions.cancel"
            type="danger"
            text
            :disabled="disabled"
            @click="withReason('cancel')"
            >取消任务</el-button
          >
        </div>
        <div class="sc-actions">
          <el-button
            v-if="actions.edit && (tab === 'requirements' || requirementsDirty)"
            type="primary"
            :loading="busy"
            :disabled="
              disabled ||
              !requirementsDirty ||
              candidateDirty ||
              registrationCorrectionDirty
            "
            @click="persistRequirements"
            >保存需求</el-button
          >
          <el-button :disabled="busy || uploading" @click="close()"
            >关闭</el-button
          >
        </div>
      </div></template
    >
  </el-drawer>
  <ReturnDialog
    v-model="returnOpen"
    :sku="detail?.sku"
    :busy="busy"
    :blocked="blocked || readOnly"
    :error="error"
    :artwork-style="artworkStyle"
    @submit="submitReturn"
  />
  <el-dialog
    v-model="fileOpen"
    :title="fileAsset?.filename || '凭证'"
    width="min(900px, 96vw)"
    class="sc-dialog"
    :class="{ 'sc-artwork-dialog': artworkStyle }"
    append-to-body
    destroy-on-close
  >
    <div v-loading="fileLoading" class="sc-loading">
      <el-alert
        v-if="fileError"
        :title="fileError"
        type="error"
        :closable="false"
        ><template #default
          ><el-button text @click="loadFile">重试</el-button></template
        ></el-alert
      ><template v-if="fileUrl"
        ><object
          v-if="pdf"
          :data="fileUrl"
          type="application/pdf"
          class="sc-evidence-pdf"
          aria-label="PDF凭证" /><img
          v-else
          :src="fileUrl"
          :alt="fileAsset?.filename"
          class="sc-evidence-image"
      /></template>
    </div>
    <template #footer
      ><a
        v-if="fileUrl"
        :href="fileUrl"
        :download="fileAsset?.filename"
        class="sc-download"
        ><el-icon><Download /></el-icon>下载凭证</a
      ></template
    >
  </el-dialog>
</template>

<style scoped>
.sc-audit-snapshot {
  max-width: 100%;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  font-family: var(--font-mono);
  font-size: var(--text-base);
}
.sc-evidence-image {
  display: block;
  max-width: 100%;
  max-height: 65vh;
  margin-inline: auto;
  object-fit: contain;
}
.sc-evidence-pdf {
  width: 100%;
  height: 65vh;
  border: 1px solid var(--line);
}
</style>
