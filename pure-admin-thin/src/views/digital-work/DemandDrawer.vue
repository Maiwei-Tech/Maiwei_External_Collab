<script setup lang="ts">
import { cyclePhases, duration } from "./cycleTimes";
import AssignmentDevelopers from "./AssignmentDevelopers.vue";
import { developmentPlan, checkedMembers } from "./developmentAssignment";
import MeetingLink from "./MeetingLink.vue";
import { computed, ref, watch, nextTick } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import type { UploadUserFile } from "element-plus";
import EmptyState from "@/components/portal/EmptyState.vue";
import FactList from "@/components/portal/FactList.vue";
import FactItem from "@/components/portal/FactItem.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import DeliveryEditor from "./DeliveryEditor.vue";
import DemandFields from "./DemandFields.vue";
import DeliveryEvidence from "./DeliveryEvidence.vue";
import RequesterAcceptance from "./RequesterAcceptance.vue";
import WorkflowTrail from "./WorkflowTrail.vue";
import {
  blankDelivery,
  deliveryPayload,
  deliveryValidation,
  isVerifiedScreenshot
} from "./deliveryEvidence";
import {
  readDeliveryDraft,
  writeDeliveryDraft,
  clearDeliveryDraft,
  deliveryDraftKey,
  hasDeliveryDraft,
  type DeliveryDraftContext
} from "./deliveryDraft";
import {
  getDemand,
  changeDemandRequester,
  transferDemandFeedback,
  actOnMemberTask,
  saveDemand,
  submitDemandWithFiles,
  uploadDemandFiles,
  downloadDemandFile,
  saveDemandDelivery,
  type DeliveryEvidence as DeliveryEvidenceInput,
  type DemandAttachment,
  moveDemand,
  completeDevelopment,
  getEntries,
  addEntry,
  assignDemand,
  startTesting,
  createFollowUp,
  type Demand,
  type DemandInput,
  type Entry,
  type Meta
} from "@/api/digital-work";
import {
  statuses,
  kinds,
  outcomes,
  formatTime,
  today,
  errorText
} from "./constants";

const props = defineProps<{
  open: boolean;
  id: number | null;
  meta: Meta;
  mode?: "task" | "detail";
  initialTab?: string;
}>();
const taskMode = computed(() => !!props.id && props.mode !== "detail");
const editorOpen = ref(false);
const editorTab = ref("detail");
function openEditor(kind = "detail") {
  editorTab.value = kind;
  editorOpen.value = true;
}
async function editorChanged() {
  await load();
  emit("changed");
}
function actionLabel(status: string): string {
  if (status === "assign") return "分配给开发人";
  if (status === "submitted" && row.value?.return_target !== "requester")
    return "退回负责人确认";
  if (status === "developing" && row.value?.return_target === "developer")
    return "开始返工";
  return actionLabels[status] || statuses[status] || "确认流转";
}
const noteLabel = computed(() =>
  transition.value.status === "developing"
    ? "对接结论 / 开发安排"
    : transition.value.status === "acceptance"
      ? "本次完成的内容"
      : "流转说明"
);
const emit = defineEmits<{ "update:open": [value: boolean]; changed: [] }>();
const visible = computed({
  get: () => props.open,
  set: v => emit("update:open", v)
});
const loading = ref(false),
  saving = ref(false),
  error = ref("");
const attemptedSave = ref(false);
const selectedFiles = ref<UploadUserFile[]>([]);
const canUploadFiles = computed(
  () =>
    !props.id ||
    (row.value &&
      !["done", "cancelled"].includes(row.value.status) &&
      (props.meta.is_admin ||
        row.value.can_log_time ||
        [
          row.value.requester_id,
          row.value.owner_id,
          row.value.coordinator_id,
          row.value.created_by
        ].includes(props.meta.user_id)))
);
const fileBytes = (size: number) =>
  size >= 1024 * 1024
    ? `${(size / 1024 / 1024).toFixed(1)} MB`
    : `${Math.max(1, Math.ceil(size / 1024))} KB`;
function pendingFiles() {
  return selectedFiles.value.flatMap(file => (file.raw ? [file.raw] : []));
}
async function uploadFiles() {
  if (!props.id || !selectedFiles.value.length) return;
  saving.value = true;
  try {
    await uploadDemandFiles(props.id, pendingFiles());
    selectedFiles.value = [];
    await load();
    emit("changed");
    ElMessage.success("附件已上传");
  } catch (e) {
    ElMessage.error(errorText(e));
  } finally {
    saving.value = false;
  }
}
async function downloadFile(file: DemandAttachment) {
  try {
    const blob = await downloadDemandFile(props.id!, file);
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = file.filename;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  } catch (e) {
    ElMessage.error(errorText(e));
  }
}
const issueContent = ref("");
const followUpId = ref<number | null>(null);
async function testing() {
  if (!row.value) return;
  saving.value = true;
  try {
    hydrate(
      await startTesting(row.value.id, {
        version: row.value.version,
        content: "需求人开始按验收标准测试"
      })
    );
    emit("changed");
  } catch (e) {
    ElMessage.error(errorText(e));
  } finally {
    saving.value = false;
  }
}
async function reportIssue() {
  if (!row.value || !issueContent.value.trim()) return;
  saving.value = true;
  try {
    const issue = await createFollowUp(row.value.id, {
      version: row.value.version,
      content: issueContent.value
    });
    followUpId.value = issue.id;
    issueContent.value = "";
    await load();
    emit("changed");
  } catch (e) {
    ElMessage.error(errorText(e));
  } finally {
    saving.value = false;
  }
}
watch(
  () => props.id,
  () => {
    issueContent.value = "";
    followUpId.value = null;
  }
);
const assignOpen = ref(false);
const assignment = ref({
  ...developmentPlan(),
  owner_id: null as number | null,
  due_date: "",
  estimated_hours: 0,
  note: ""
});
const actionLabels: Record<string, string> = {
  submitted: "补充后重新提交负责人",
  returned: "退回运营补充资料",
  developing: "对接完成，开始开发",
  acceptance: "开发完成，提交需求人验收",
  cancelled: "取消任务"
};
const row = ref<Demand | null>(null),
  tab = ref("detail"),
  entries = ref<Entry[]>([]),
  total = ref(0),
  page = ref(1);
const requesterOpen = ref(false);
const requesterChange = ref({ requester_id: null as number | null, note: "" });
const requesterCandidates = computed(() =>
  props.meta.people.filter(person => person.id !== row.value?.requester_id)
);
function beginRequesterChange() {
  requesterChange.value = { requester_id: null, note: "" };
  requesterOpen.value = true;
}
async function saveRequesterChange() {
  if (!row.value || !requesterChange.value.requester_id || saving.value) return;
  saving.value = true;
  try {
    hydrate(
      await changeDemandRequester(row.value.id, {
        version: row.value.version,
        requester_id: requesterChange.value.requester_id,
        note: requesterChange.value.note
      })
    );
    requesterOpen.value = false;
    await load();
    emit("changed");
    ElMessage.success("需求负责人已更正并留档");
  } catch (e) {
    ElMessage.error(errorText(e));
  } finally {
    saving.value = false;
  }
}
const sourceReferenceHours = computed(() => {
  const field = Object.entries(row.value?.source?.fields || {}).find(([key]) =>
    key.includes("时长")
  );
  if (!field || field[1] === null || field[1] === "") return null;
  const value = Number(field[1]);
  return Number.isFinite(value) && value > 0 ? value : null;
});
const actualHours = computed(() =>
  row.value?.total_minutes ? (row.value.total_minutes / 60).toFixed(1) : null
);
const blank = (): DemandInput => ({
  title: "",
  description: "",
  requester_id: props.meta.user_id,
  owner_id: null,
  priority: "normal",
  cycle: "once",
  cycle_note: "",
  frequency: 1,
  baseline_hours: 0,
  baseline_unknown: true,
  estimated_hours: 0,
  due_date: null,
  acceptance: "",
  sop_url: "",
  recording_url: ""
});
const form = ref(blank()),
  progress = ref(0);
const transition = ref({ status: "", reason: "", acceptance: "" });
const deliveryDraft = ref<DeliveryEvidenceInput>(blankDelivery());
const deliveryEditorRef = ref<InstanceType<typeof DeliveryEditor>>();
const deliveryEditing = ref(false);
const deliveryUploading = ref(false);
const draftContext = ref<DeliveryDraftContext | null>(null);
const draftInitialized = ref(false);
const draftRestored = ref(false);
const draftSaved = ref(false);
const draftStorageError = ref(false);
const draftHint = computed(() =>
  draftStorageError.value
    ? "浏览器暂存不可用，请在关闭前完成提交。"
    : draftSaved.value
      ? `${draftRestored.value ? "已恢复" : "已暂存"}此标签页的交付草稿，刷新或重新打开可继续填写；未上传的截图需重新选择。`
      : ""
);
const approvalConfirmed = ref(false);
const confirmingAcceptance = ref(false);
const referenceOpen = ref<string[]>([]);
const contextOpen = ref<string[]>(["context"]);
const acceptanceMode = computed(
  () => !!row.value && ["acceptance", "done"].includes(row.value.status)
);
const deliveryReady = computed(() => {
  const delivery = row.value?.delivery;
  return (
    !!delivery &&
    delivery.evidence_complete !== false &&
    !deliveryValidation(delivery) &&
    delivery.screenshot_ids.every(id =>
      delivery.screenshots.some(
        file => file.id === id && isVerifiedScreenshot(file)
      )
    )
  );
});
function deliveryIsComplete() {
  if (deliveryEditorRef.value?.hasPendingFiles()) {
    ElMessage.warning("请先上传已选择的截图，再提交交付资料");
    return false;
  }
  const message = deliveryValidation(deliveryDraft.value);
  if (message) {
    ElMessage.warning(message);
    return false;
  }
  return true;
}
function editDelivery() {
  draftInitialized.value = false;
  initializeDeliveryDraft(row.value!);
  if (draftRestored.value) {
    deliveryEditing.value = true;
    return;
  }
  const current = row.value?.delivery;
  deliveryDraft.value = current
    ? {
        entry_url: current.entry_url,
        entry_note: current.entry_note,
        screenshot_ids: [...current.screenshot_ids],
        tests: current.tests.map(test => ({ ...test }))
      }
    : blankDelivery();
  deliveryEditing.value = true;
}
function initializeDeliveryDraft(value: Demand) {
  const eligible =
    value.owner_id === props.meta.user_id &&
    ["developing", "acceptance", "returned"].includes(value.status);
  const context = eligible
    ? {
        userId: props.meta.user_id,
        demandId: value.id,
        ownerId: value.owner_id!,
        deliveredAt: value.delivered_at
      }
    : null;
  if (
    draftInitialized.value &&
    ((!draftContext.value && !context) ||
      (context &&
        draftContext.value &&
        deliveryDraftKey(context) === deliveryDraftKey(draftContext.value)))
  )
    return;
  if (draftInitialized.value) {
    deliveryDraft.value = blankDelivery();
    transition.value.reason = "";
    transition.value.acceptance = "";
    deliveryEditing.value = false;
  }
  draftInitialized.value = true;
  draftContext.value = context;
  draftSaved.value = false;
  draftRestored.value = false;
  if (!context) return;
  try {
    const saved = readDeliveryDraft(sessionStorage, context);
    if (!saved) return;
    deliveryDraft.value = saved.delivery;
    transition.value.reason = saved.reason;
    transition.value.acceptance = saved.acceptance;
    draftRestored.value = true;
    draftSaved.value = true;
    if (value.status === "acceptance") deliveryEditing.value = true;
  } catch {
    draftStorageError.value = true;
  }
}
function clearCurrentDeliveryDraft() {
  if (draftContext.value) {
    try {
      clearDeliveryDraft(sessionStorage, draftContext.value);
    } catch {
      /* 正式提交不依赖浏览器草稿。 */
    }
  }
  draftContext.value = null;
  draftInitialized.value = false;
  draftSaved.value = false;
  draftRestored.value = false;
  deliveryDraft.value = blankDelivery();
  transition.value.reason = "";
  transition.value.acceptance = "";
}
watch(
  [
    deliveryDraft,
    () => transition.value.reason,
    () => transition.value.acceptance,
    loading,
    saving,
    deliveryEditing
  ],
  () => {
    if (
      !draftContext.value ||
      !props.open ||
      loading.value ||
      saving.value ||
      row.value?.owner_id !== props.meta.user_id ||
      !["developing", "acceptance", "returned"].includes(row.value.status) ||
      deliveryDraftKey(draftContext.value) !==
        deliveryDraftKey({
          userId: props.meta.user_id,
          demandId: row.value.id,
          ownerId: row.value.owner_id!,
          deliveredAt: row.value.delivered_at
        }) ||
      (row.value.status === "acceptance" && !deliveryEditing.value)
    )
      return;
    try {
      const draft = {
        delivery: deliveryDraft.value,
        reason: transition.value.reason,
        acceptance: transition.value.acceptance
      };
      const ok = writeDeliveryDraft(sessionStorage, draftContext.value, draft);
      draftStorageError.value = !ok;
      draftSaved.value = ok && hasDeliveryDraft(draft);
    } catch {
      draftStorageError.value = true;
    }
  },
  { deep: true }
);
async function deliveryFilesUploaded() {
  await load();
  emit("changed");
}
async function saveDelivery() {
  if (
    !row.value ||
    saving.value ||
    deliveryUploading.value ||
    !deliveryIsComplete()
  )
    return;
  saving.value = true;
  try {
    await saveDemandDelivery(row.value.id, {
      version: row.value.version,
      delivery: deliveryPayload(deliveryDraft.value)
    });
    clearCurrentDeliveryDraft();
    await load();
    deliveryEditing.value = false;
    emit("changed");
    ElMessage.success("交付资料已保存，需求人可在此查看并验收");
  } catch (e) {
    ElMessage.error(errorText(e));
  } finally {
    saving.value = false;
  }
}
const completion = ref({
  mode: "self" as "self" | "transfer",
  feedback_note: "",
  requester_id: null as number | null,
  transfer_note: "",
  link: ""
});
const ownRequestCompletion = computed(
  () =>
    transition.value.status === "acceptance" &&
    !!row.value?.can_close_own_request
);
const actualRequesters = computed(() =>
  props.meta.people.filter(person => person.id !== row.value?.requester_id)
);
const memberNote = ref("");
const ownMember = computed(() =>
  row.value?.developers?.find(m => m.user_id === props.meta.user_id)
);
async function completeMemberTask() {
  if (!row.value || !memberNote.value.trim() || saving.value) return;
  saving.value = true;
  try {
    hydrate(
      await actOnMemberTask(row.value.id, props.meta.user_id, {
        version: row.value.version,
        action: "complete",
        note: memberNote.value
      })
    );
    memberNote.value = "";
    emit("changed");
    ElMessage.success("分工已提交完成，已通知主负责人汇总");
    visible.value = false;
  } catch (e) {
    ElMessage.error(errorText(e));
  } finally {
    saving.value = false;
  }
}
async function reopenMemberTask(memberId: number) {
  if (!row.value || saving.value) return;
  try {
    const { value } = await ElMessageBox.prompt(
      "请说明该分工需要补充的内容",
      "退回协作分工",
      {
        inputType: "textarea",
        inputValidator: value => !!value?.trim() || "请填写退回说明"
      }
    );
    saving.value = true;
    hydrate(
      await actOnMemberTask(row.value.id, memberId, {
        version: row.value.version,
        action: "reopen",
        note: value
      })
    );
    emit("changed");
    ElMessage.success("已退回协作人员待办");
  } catch (e) {
    if (e !== "cancel" && e !== "close") ElMessage.error(errorText(e));
  } finally {
    saving.value = false;
  }
}
const transferOpen = ref(false);
const feedbackTransfer = ref({ requester_id: null as number | null, note: "" });
async function transferFeedback() {
  if (
    !row.value ||
    !feedbackTransfer.value.requester_id ||
    !feedbackTransfer.value.note.trim() ||
    saving.value
  )
    return;
  saving.value = true;
  try {
    hydrate(
      await transferDemandFeedback(row.value.id, {
        version: row.value.version,
        requester_id: feedbackTransfer.value.requester_id,
        note: feedbackTransfer.value.note
      })
    );
    transferOpen.value = false;
    emit("changed");
    ElMessage.success("验收已转交实际需求人，站内通知已发送");
    visible.value = false;
  } catch (e) {
    ElMessage.error(errorText(e));
  } finally {
    saving.value = false;
  }
}
const attemptedMove = ref(false);
const managementOpen = ref<string[]>([]);
const managementSection = ref<HTMLElement | null>(null);
async function showCancellation() {
  managementOpen.value = ["cancel"];
  await nextTick();
  managementSection.value?.scrollIntoView({
    behavior: "smooth",
    block: "center"
  });
}
const canDispatch = computed(
  () => row.value?.can_assign && row.value.status === "submitted"
);
const forwardStatuses = computed(() => [
  ...(canDispatch.value ? ["assign"] : []),
  ...(row.value?.next_statuses.filter(s => s !== "cancelled") ?? [])
]);
watch(
  () =>
    `${row.value?.id}:${row.value?.status}:${forwardStatuses.value.join(",")}`,
  () => {
    transition.value.status = canDispatch.value
      ? "assign"
      : ["developing", "acceptance", "submitted", "returned"].find(s =>
          forwardStatuses.value.includes(s)
        ) || "";
    attemptedMove.value = false;
  }
);
const entry = ref({
  content: "",
  link: "",
  minutes: 60,
  work_date: today(),
  rating: 0,
  outcome: "comment"
});
const editable = computed(() => !props.id || row.value?.can_edit);
const canEntry = computed(
  () =>
    tab.value === "communication" ||
    (tab.value === "time" && row.value?.can_log_time) ||
    (tab.value === "feedback" && row.value?.can_feedback)
);

function hydrate(value: Demand) {
  if (
    !row.value ||
    row.value.id !== value.id ||
    row.value.status !== value.status
  )
    contextOpen.value = ["acceptance", "done"].includes(value.status)
      ? []
      : ["context"];
  if (
    row.value &&
    (row.value.requester_id !== value.requester_id ||
      row.value.delivered_at !== value.delivered_at ||
      row.value.delivery?.id !== value.delivery?.id)
  )
    approvalConfirmed.value = false;
  if (!value.flow_history && row.value?.id === value.id)
    value.flow_history = row.value.flow_history;
  if (!value.source && row.value?.id === value.id)
    value.source = row.value.source;
  if (value.total_minutes == null && row.value?.id === value.id)
    value.total_minutes = row.value.total_minutes;
  row.value = value;
  const data = blank();
  for (const key of Object.keys(data))
    if ((value as any)[key] !== undefined)
      (data as any)[key] = (value as any)[key];
  data.baseline_unknown = !(value.baseline_hours > 0);
  form.value = data;
  progress.value = value.progress;
}
let loadSequence = 0;
async function load() {
  if (!props.id) return;
  const id = props.id;
  const userId = props.meta.user_id;
  const sequence = ++loadSequence;
  loading.value = true;
  error.value = "";
  try {
    const value = await getDemand(id);
    if (
      !props.open ||
      props.id !== id ||
      props.meta.user_id !== userId ||
      sequence !== loadSequence
    )
      return;
    hydrate(value);
    initializeDeliveryDraft(value);
    await loadEntries();
  } catch (e) {
    if (
      props.open &&
      props.id === id &&
      props.meta.user_id === userId &&
      sequence === loadSequence
    )
      error.value = errorText(e);
  } finally {
    if (sequence === loadSequence) loading.value = false;
  }
}
async function loadEntries() {
  if (!props.id || tab.value === "detail") return;
  const id = props.id,
    kind = tab.value,
    currentPage = page.value;
  const result = await getEntries({
    demand_id: props.id,
    kind: tab.value,
    page: page.value
  });
  if (
    !props.open ||
    props.id !== id ||
    tab.value !== kind ||
    page.value !== currentPage
  )
    return;
  entries.value = result.items;
  total.value = result.total;
}
async function changeTab() {
  page.value = 1;
  entries.value = [];
  entry.value.content = "";
  entry.value.link = "";
  entry.value.outcome = "comment";
  entry.value.rating = 0;
  approvalConfirmed.value = false;
  try {
    await loadEntries();
  } catch (e) {
    ElMessage.error(errorText(e));
  }
}
async function changePage() {
  try {
    await loadEntries();
  } catch (e) {
    ElMessage.error(errorText(e));
  }
}
async function save() {
  if (props.id && selectedFiles.value.length) {
    ElMessage.warning("请先点击上传附件，再保存需求详情");
    return;
  }
  attemptedSave.value = true;
  if (!form.value.title.trim() || !form.value.description.trim()) {
    ElMessage.warning("请填写需求名称和说明");
    return;
  }
  if (
    !props.id &&
    !form.value.baseline_unknown &&
    !(form.value.baseline_hours > 0)
  ) {
    referenceOpen.value = ["reference"];
    ElMessage.warning("请填写原流程单次耗时，或勾选暂不量化");
    return;
  }
  saving.value = true;
  try {
    const data = props.id
      ? { ...form.value, version: row.value!.version, progress: progress.value }
      : form.value;
    const value =
      !props.id && selectedFiles.value.length
        ? await submitDemandWithFiles(data, pendingFiles())
        : await saveDemand(data, props.id ?? undefined);
    hydrate(value);
    if (props.id) await load();
    emit("changed");
    ElMessage.success(props.id ? "需求已保存" : "需求已提交，等待负责人分配");
    if (!props.id) visible.value = false;
  } catch (e) {
    ElMessage.error(errorText(e));
  } finally {
    saving.value = false;
  }
}
async function move() {
  if (saving.value || deliveryUploading.value) return;
  attemptedMove.value = true;
  if (!transition.value.status || !transition.value.reason.trim()) {
    return;
  }
  if (
    transition.value.status === "acceptance" &&
    !row.value?.acceptance?.trim() &&
    !transition.value.acceptance.trim()
  ) {
    return;
  }
  if (transition.value.status === "acceptance" && !deliveryIsComplete()) return;
  saving.value = true;
  try {
    const delivering = transition.value.status === "acceptance";
    hydrate(
      await moveDemand(props.id!, {
        status: transition.value.status,
        reason: transition.value.reason,
        version: row.value!.version,
        ...(transition.value.status === "acceptance"
          ? {
              delivery: deliveryPayload(deliveryDraft.value),
              acceptance:
                row.value!.acceptance?.trim() ||
                transition.value.acceptance.trim()
            }
          : {})
      })
    );
    if (delivering) clearCurrentDeliveryDraft();
    transition.value = { status: "", reason: "", acceptance: "" };
    attemptedMove.value = false;
    await load();
    emit("changed");
    ElMessage.success("任务已流转");
    visible.value = false;
  } catch (e) {
    ElMessage.error(`流转失败：${errorText(e)}`);
  } finally {
    saving.value = false;
  }
}
async function finishOwnRequest() {
  if (
    !row.value ||
    saving.value ||
    deliveryUploading.value ||
    confirmingAcceptance.value
  )
    return;
  attemptedMove.value = true;
  const acceptance =
    row.value.acceptance?.trim() || transition.value.acceptance.trim();
  if (!transition.value.reason.trim() || !acceptance) return;
  if (!deliveryIsComplete()) return;
  if (completion.value.mode === "self" && !approvalConfirmed.value) {
    ElMessage.warning("请确认已查看交付截图并认可交付结果");
    return;
  }
  if (
    completion.value.mode === "self" &&
    !completion.value.feedback_note.trim()
  )
    return;
  if (completion.value.mode === "self" && !(await confirmAcceptance())) return;
  if (
    completion.value.mode === "transfer" &&
    (!completion.value.requester_id || !completion.value.transfer_note.trim())
  )
    return;
  saving.value = true;
  try {
    hydrate(
      await completeDevelopment(row.value.id, {
        version: row.value.version,
        mode: completion.value.mode,
        delivery_note: transition.value.reason,
        acceptance,
        feedback_note: completion.value.feedback_note,
        requester_id: completion.value.requester_id,
        transfer_note: completion.value.transfer_note,
        link: completion.value.link,
        delivery: deliveryPayload(deliveryDraft.value),
        requester_confirmed: approvalConfirmed.value
      })
    );
    clearCurrentDeliveryDraft();
    emit("changed");
    ElMessage.success(
      completion.value.mode === "self"
        ? "本人验收完成，需求已归档"
        : "开发已完成，验收已转交实际需求人"
    );
    visible.value = false;
  } catch (e) {
    ElMessage.error(`提交失败：${errorText(e)}`);
  } finally {
    saving.value = false;
  }
}
function beginAssign() {
  assignment.value = {
    ...developmentPlan(row.value),
    owner_id: row.value?.owner_id ?? null,
    due_date: row.value?.due_date ?? "",
    estimated_hours: row.value?.estimated_hours ?? 0,
    note: ""
  };
  assignOpen.value = true;
}
function submitNextNode() {
  if (transition.value.status === "assign" && canDispatch.value) {
    beginAssign();
    return;
  }
  if (ownRequestCompletion.value) {
    void finishOwnRequest();
    return;
  }
  void move();
}
async function assignTask() {
  if (!assignment.value.owner_id) {
    ElMessage.warning("请选择开发人");
    return;
  }
  saving.value = true;
  try {
    const result = await assignDemand(props.id!, {
      ...assignment.value,
      developers: checkedMembers(assignment.value, assignment.value.owner_id),
      due_date: assignment.value.due_date || null,
      owner_id: assignment.value.owner_id,
      version: row.value!.version
    });
    assignOpen.value = false;
    await load();
    emit("changed");
    if (result.notification && !result.notification.ok) {
      ElMessage.warning(result.notification.message);
    } else {
      ElMessage.success(
        result.notification?.message || "已分配，任务已交到开发人待办"
      );
    }
  } catch (e) {
    ElMessage.error(errorText(e));
  } finally {
    saving.value = false;
  }
}
async function confirmAcceptance(): Promise<boolean> {
  if (!row.value) return false;
  const snapshot = {
    id: row.value.id,
    version: row.value.version,
    userId: props.meta.user_id,
    requesterId: row.value.requester_id
  };
  confirmingAcceptance.value = true;
  try {
    await ElMessageBox.confirm(
      `你将确认 DW-${row.value.id}「${row.value.title}」已达到验收标准，并完成归档。请确认这是你要通过的需求；需要修改请返回后选择退回开发。`,
      `确认验收 · DW-${row.value.id}`,
      {
        confirmButtonText: "确认认可并归档",
        cancelButtonText: "返回继续核对",
        confirmButtonClass: "studio-primary",
        cancelButtonClass: "studio-ghost",
        closeOnClickModal: false
      }
    );
    if (
      !props.open ||
      props.meta.user_id !== snapshot.userId ||
      row.value?.id !== snapshot.id ||
      row.value?.version !== snapshot.version ||
      row.value?.requester_id !== snapshot.requesterId
    ) {
      ElMessage.warning("需求或登录身份已变化，请重新核对本轮交付资料后验收");
      return false;
    }
    return true;
  } catch {
    return false;
  } finally {
    confirmingAcceptance.value = false;
  }
}
async function record(outcome = "comment") {
  if (saving.value || confirmingAcceptance.value) return;
  if (!entry.value.content.trim()) {
    ElMessage.warning("请填写记录内容");
    return;
  }
  if (
    tab.value === "feedback" &&
    outcome === "accepted" &&
    (!deliveryReady.value || !approvalConfirmed.value)
  ) {
    ElMessage.warning(
      deliveryReady.value
        ? "请先核对交付截图并勾选认可交付结果"
        : "开发人尚未补齐本轮交付截图，请先反馈或退回补充"
    );
    return;
  }
  if (
    tab.value === "feedback" &&
    outcome === "accepted" &&
    !(await confirmAcceptance())
  )
    return;
  saving.value = true;
  try {
    const data: Record<string, unknown> = {
      kind: tab.value,
      content: entry.value.content,
      link: entry.value.link
    };
    if (tab.value === "time")
      Object.assign(data, {
        minutes: entry.value.minutes,
        work_date: entry.value.work_date
      });
    if (tab.value === "feedback")
      Object.assign(data, {
        rating: entry.value.rating || undefined,
        outcome,
        version: row.value!.version,
        requester_confirmed: approvalConfirmed.value
      });
    await addEntry(props.id!, data);
    entry.value.content = "";
    entry.value.link = "";
    entry.value.outcome = "comment";
    approvalConfirmed.value = false;
    page.value = 1;
    await load();
    emit("changed");
    ElMessage.success(
      outcome === "accepted"
        ? "验收通过，需求已完成并归档"
        : outcome === "rework"
          ? "已退回开发人返工"
          : "记录已留档，任务节点未变更"
    );
    if (tab.value === "feedback" && outcome !== "comment")
      visible.value = false;
  } catch (e) {
    ElMessage.error(errorText(e));
  } finally {
    saving.value = false;
  }
}
watch(
  () => [props.open, props.id, props.meta.user_id],
  () => {
    ++loadSequence;
    if (!props.open) return;
    row.value = null;
    draftContext.value = null;
    draftInitialized.value = false;
    draftRestored.value = false;
    draftSaved.value = false;
    draftStorageError.value = false;
    deliveryDraft.value = blankDelivery();
    deliveryEditing.value = false;
    deliveryUploading.value = false;
    approvalConfirmed.value = false;
    referenceOpen.value = [];
    entry.value.content = "";
    entry.value.link = "";
    entry.value.rating = 0;
    managementOpen.value = [];
    attemptedSave.value = false;
    selectedFiles.value = [];
    form.value = blank();
    progress.value = 0;
    editorOpen.value = false;
    memberNote.value = "";
    transferOpen.value = false;
    feedbackTransfer.value = { requester_id: null, note: "" };
    requesterOpen.value = false;
    requesterChange.value = { requester_id: null, note: "" };
    tab.value = props.initialTab || "detail";
    error.value = "";
    transition.value = { status: "", reason: "", acceptance: "" };
    completion.value = {
      mode: "self",
      feedback_note: "",
      requester_id: null,
      transfer_note: "",
      link: ""
    };
    attemptedMove.value = false;
    page.value = 1;
    entries.value = [];
    void load().then(() => {
      if (
        taskMode.value &&
        row.value?.can_feedback &&
        row.value.status === "acceptance"
      ) {
        tab.value = "feedback";
        void loadEntries();
      }
    });
  },
  { immediate: true }
);
</script>

<template>
  <el-drawer
    v-model="visible"
    :title="
      id ? `${taskMode ? '处理任务' : '需求资料'} · DW-${id}` : '提交需求'
    "
    append-to-body
    size="min(820px, 100vw)"
    class="studio-drawer"
    :close-on-click-modal="
      !saving && !deliveryUploading && !confirmingAcceptance
    "
    :close-on-press-escape="
      !saving && !deliveryUploading && !confirmingAcceptance
    "
    :show-close="!saving && !deliveryUploading && !confirmingAcceptance"
  >
    <div
      v-loading="loading"
      class="demand-content"
      :class="{ 'is-task': taskMode }"
      :inert="saving || loading || confirmingAcceptance"
    >
      <el-alert
        v-if="error"
        :title="error"
        type="error"
        :closable="false"
        show-icon
      />
      <el-button v-if="error" @click="load">重新加载</el-button>
      <template v-else-if="!id || row">
        <div v-if="row" class="drawer-overview">
          <div class="task-title-row">
            <h3>{{ row.title }}</h3>
            <StatusBadge
              v-if="taskMode"
              :tone="
                row.status === 'done'
                  ? 'success'
                  : row.status === 'returned'
                    ? 'warning'
                    : 'neutral'
              "
              >{{ row.personal_task_stage || row.task_stage }}</StatusBadge
            >
          </div>
          <FactList :class="{ 'task-facts': taskMode }">
            <FactItem label="需求负责人">
              <div class="requester-summary">
                <strong>{{ row.requester_name }}</strong>
                <el-button
                  v-if="row.can_change_requester"
                  class="studio-ghost"
                  size="small"
                  @click="beginRequesterChange"
                  >更正需求人</el-button
                >
              </div>
            </FactItem>
            <template v-if="taskMode">
              <FactItem label="开发负责人">{{ row.owner_name }}</FactItem>
              <FactItem label="计划完成">{{
                row.due_date || "未排期"
              }}</FactItem>
              <FactItem label="当前处理人">{{
                row.current_handler_name || "—"
              }}</FactItem>
            </template>
          </FactList>
        </div>
        <div
          v-if="row && taskMode && !acceptanceMode"
          class="summary task-shortcuts"
        >
          <el-button @click="openEditor()"
            >需求资料{{ editable ? " / 编辑" : "" }}</el-button
          >
          <el-button @click="openEditor('communication')">沟通记录</el-button>
          <MeetingLink
            :demand="row"
            :user-id="meta.user_id"
            :manager="meta.workspace_role === 'manager'"
          />
        </div>
        <section
          v-if="
            row?.status === 'returned' &&
            row.requester_feedback?.outcome === 'rework'
          "
          class="rework-record"
          aria-label="本轮退回意见"
        >
          <strong>需求人退回意见</strong>
          <span
            >{{ row.requester_feedback.author_name }} ·
            {{ formatTime(row.requester_feedback.created_at) }}</span
          >
          <p>{{ row.requester_feedback.content }}</p>
        </section>
        <section
          v-if="row && (acceptanceMode || row.delivery)"
          class="delivery-section"
          aria-label="开发成果与验收资料"
        >
          <div class="requirement-heading">
            <h3>开发成果与验收资料</h3>
            <el-button
              v-if="
                row.status === 'acceptance' &&
                row.owner_id === meta.user_id &&
                !deliveryEditing
              "
              class="studio-ghost"
              @click="editDelivery"
              >{{ deliveryReady ? "补充交付资料" : "补齐交付资料" }}</el-button
            >
          </div>
          <p v-if="row.acceptance" class="acceptance-criteria">
            <strong>验收标准：</strong>{{ row.acceptance }}
          </p>
          <div v-if="row.delivery_note" class="delivery-note">
            <strong>开发完成说明</strong>
            <span
              >{{ row.delivery_note.author_name }} ·
              {{ formatTime(row.delivery_note.created_at) }}</span
            >
            <p>{{ row.delivery_note.content }}</p>
          </div>
          <DeliveryEvidence :demand-id="row.id" :delivery="row.delivery" />
          <template v-if="deliveryEditing">
            <p v-if="draftHint" class="draft-hint" role="status">
              {{ draftHint }}
            </p>
            <DeliveryEditor
              ref="deliveryEditorRef"
              v-model="deliveryDraft"
              :demand-id="row.id"
              :attachments="row.attachments || []"
              :disabled="saving"
              @uploaded="deliveryFilesUploaded"
              @uploading="deliveryUploading = $event"
            />
            <div class="summary">
              <el-button
                class="studio-primary"
                :loading="saving"
                :disabled="deliveryUploading"
                @click="saveDelivery"
                >保存交付资料</el-button
              >
              <el-button
                class="studio-ghost"
                :disabled="saving || deliveryUploading"
                @click="deliveryEditing = false"
                >取消补充</el-button
              >
            </div>
          </template>
          <div
            v-if="row.status === 'done' && row.requester_approval"
            class="approval-record"
          >
            <strong
              >{{ row.requester_approval.author_name }}已认可并验收通过</strong
            >
            <span>{{ formatTime(row.requester_approval.created_at) }}</span>
            <p>{{ row.requester_approval.content }}</p>
          </div>
        </section>
        <RequesterAcceptance
          v-if="
            row?.can_feedback &&
            row.status === 'acceptance' &&
            (taskMode || tab === 'feedback')
          "
          v-model:content="entry.content"
          v-model:confirmed="approvalConfirmed"
          v-model:rating="entry.rating"
          v-model:link="entry.link"
          :requester="row.requester_name"
          :ready="deliveryReady"
          :busy="saving || deliveryUploading || confirmingAcceptance"
          @submit="record"
        />
        <section
          v-if="taskMode && row?.can_complete_member_task"
          class="transition"
        >
          <h3>我的协作分工</h3>
          <p>{{ ownMember?.responsibility }}</p>
          <el-form label-position="top" @submit.prevent="completeMemberTask">
            <el-form-item label="交付内容 / 结果说明" required>
              <el-input
                v-model="memberNote"
                type="textarea"
                :rows="3"
                maxlength="2000"
                placeholder="填写完成的业务内容、交付位置和检查结果"
              />
            </el-form-item>
            <el-button
              type="primary"
              native-type="submit"
              :loading="saving"
              :disabled="!memberNote.trim()"
              >提交分工完成</el-button
            >
          </el-form>
          <p>提交后交主负责人汇总，整体需求尚未验收。</p>
        </section>
        <p
          v-if="
            taskMode &&
            row?.status === 'planned' &&
            row.owner_id === meta.user_id
          "
        >
          当前要做：确认需求范围、验收标准和排期，填写下方对接结论后开始开发。
          会议纪要、样例及附件可通过“需求资料”保存，无需在流转时重复填写。
        </p>
        <p v-if="taskMode && row?.status === 'acceptance'">
          本轮测试开始：{{
            row.testing_started_at
              ? formatTime(row.testing_started_at)
              : "尚未记录"
          }}
          <el-button
            v-if="
              row.can_feedback &&
              row.status === 'acceptance' &&
              !row.testing_started_at
            "
            :loading="saving"
            @click="testing"
            >开始测试</el-button
          >
        </p>
        <el-collapse v-if="taskMode && row?.can_transfer_feedback">
          <el-collapse-item title="转交实际需求人验收" name="transfer">
            <el-button @click="transferOpen = true">转交需求人反馈</el-button>
          </el-collapse-item>
        </el-collapse>
        <el-collapse
          v-if="taskMode && row?.can_feedback && row.status === 'done'"
        >
          <el-collapse-item
            title="验收后发现问题 · 创建关联跟进需求"
            name="issue"
          >
            <p>
              原验收结果保留；新问题交给受理负责人分配，可在“我提交的需求”持续跟踪。
            </p>
            <el-input
              v-model="issueContent"
              type="textarea"
              :rows="4"
              maxlength="10000"
              placeholder="填写复现步骤、预期结果、实际结果和影响范围"
            />
            <el-button
              :loading="saving"
              :disabled="!issueContent.trim()"
              @click="reportIssue"
              >提交问题并进入需求池</el-button
            >
            <p v-if="followUpId">
              已建立 DW-{{
                followUpId
              }}，等待负责人分配。原需求交接记录中已保留关联编号。
            </p>
          </el-collapse-item>
        </el-collapse>
        <p v-else-if="!row">
          新需求提交后将进入
          {{ meta.coordinator_name }} 的待分配，由负责人确定开发人和计划。
        </p>
        <section v-if="taskMode && forwardStatuses.length" class="transition">
          <h3>当前办理</h3>
          <p v-if="transition.status === 'assign'">
            下一步交给开发人。点击下方按钮确认开发人和计划，确认分配后进入开发人的待开始开发节点。
          </p>
          <p v-else>
            填写本次交接说明后提交，系统自动记录节点及接收人。需求资料在独立窗口保存。
          </p>
          <el-form label-position="top" @submit.prevent="submitNextNode">
            <el-form-item
              label="本次操作"
              required
              :error="
                attemptedMove && !transition.status ? '请选择下一节点' : ''
              "
            >
              <el-select
                v-model="transition.status"
                placeholder="请选择下一节点（必填）"
                aria-label="本次操作"
                aria-required="true"
                ><el-option
                  v-for="s in forwardStatuses"
                  :key="s"
                  :label="
                    s === 'assign'
                      ? '分配给开发人（待开始开发）'
                      : s === 'submitted' &&
                          !(
                            row?.status === 'returned' &&
                            row?.return_target === 'requester'
                          )
                        ? '退回负责人确认（取消 / 重新安排）'
                        : s === 'developing' &&
                            row?.status === 'returned' &&
                            row?.return_target === 'developer'
                          ? '开始返工'
                          : actionLabels[s] || statuses[s]
                  "
                  :value="s"
              /></el-select>
            </el-form-item>
            <el-form-item
              v-if="
                transition.status === 'acceptance' && !row?.acceptance?.trim()
              "
              label="验收标准"
              required
              :error="
                attemptedMove && !transition.acceptance.trim()
                  ? '请填写达到什么要求才算验收通过'
                  : ''
              "
            >
              <el-input
                v-model="transition.acceptance"
                type="textarea"
                :rows="3"
                maxlength="10000"
                placeholder="填写可核对的结果，例如功能范围、数据口径和通过条件"
                aria-label="验收标准"
                aria-required="true"
              />
              <p class="field-help">
                本次提交会同时保存验收标准，无需再打开需求资料。
              </p>
            </el-form-item>
            <el-form-item
              v-if="transition.status !== 'assign'"
              :label="noteLabel"
              required
              :error="
                attemptedMove && !transition.reason.trim()
                  ? '请填写变更原因或交付说明'
                  : ''
              "
            >
              <el-input
                v-model="transition.reason"
                type="textarea"
                :rows="2"
                :placeholder="`请填写${noteLabel}`"
                :aria-label="noteLabel"
                aria-required="true"
                maxlength="2000"
              />
            </el-form-item>
            <p
              v-if="transition.status === 'acceptance' && draftHint"
              class="draft-hint"
              role="status"
            >
              {{ draftHint }}
            </p>
            <DeliveryEditor
              v-if="transition.status === 'acceptance' && row"
              ref="deliveryEditorRef"
              v-model="deliveryDraft"
              :demand-id="row.id"
              :attachments="row.attachments || []"
              :disabled="saving"
              @uploaded="deliveryFilesUploaded"
              @uploading="deliveryUploading = $event"
            />
            <div v-if="ownRequestCompletion" class="own-request-completion">
              <div class="completion-heading">
                <strong>你同时是需求人和开发人</strong>
                <span>本次仍会分别记录开发交付和需求反馈两个节点。</span>
              </div>
              <el-form-item label="验收方式" required>
                <el-radio-group v-model="completion.mode">
                  <el-radio-button value="self">本人使用并验收</el-radio-button>
                  <el-radio-button value="transfer"
                    >转交实际需求人</el-radio-button
                  >
                </el-radio-group>
              </el-form-item>
              <template v-if="completion.mode === 'self'">
                <el-form-item
                  label="验收意见"
                  required
                  :error="
                    attemptedMove && !completion.feedback_note.trim()
                      ? '请填写验收意见'
                      : ''
                  "
                >
                  <el-input
                    v-model="completion.feedback_note"
                    type="textarea"
                    :rows="3"
                    maxlength="10000"
                    placeholder="说明交付结果是否符合需求和验收标准"
                  />
                </el-form-item>
                <el-checkbox v-model="approvalConfirmed" class="approval-check"
                  >我已查看交付截图，并认可本轮交付结果符合验收标准</el-checkbox
                >
                <p class="field-help">
                  提交后直接归档；本人验收不填写满意度，也不计入团队平均反馈时长。
                </p>
              </template>
              <template v-else>
                <el-form-item
                  label="实际需求人"
                  required
                  :error="
                    attemptedMove && !completion.requester_id
                      ? '请选择实际需求人'
                      : ''
                  "
                >
                  <el-select
                    v-model="completion.requester_id"
                    filterable
                    placeholder="选择由谁测试和反馈"
                  >
                    <el-option
                      v-for="person in actualRequesters"
                      :key="person.id"
                      :label="person.name"
                      :value="person.id"
                    />
                  </el-select>
                </el-form-item>
                <el-form-item
                  label="转交说明"
                  required
                  :error="
                    attemptedMove && !completion.transfer_note.trim()
                      ? '请说明代提交情况和验收重点'
                      : ''
                  "
                >
                  <el-input
                    v-model="completion.transfer_note"
                    type="textarea"
                    :rows="3"
                    maxlength="2000"
                    placeholder="说明实际需求背景、验收内容和需要关注的问题"
                  />
                </el-form-item>
              </template>
            </div>
            <el-button
              class="studio-primary"
              :loading="saving"
              :disabled="deliveryUploading"
              native-type="submit"
              >{{
                transition.status === "assign"
                  ? "选择开发人并分配"
                  : ownRequestCompletion && completion.mode === "self"
                    ? "开发完成并本人验收"
                    : ownRequestCompletion
                      ? "开发完成并转交验收"
                      : actionLabel(transition.status)
              }}</el-button
            >
          </el-form>
        </section>
        <p
          v-if="
            taskMode &&
            row &&
            !forwardStatuses.length &&
            !row.can_feedback &&
            row.current_handler_id
          "
        >
          当前由 {{ row.current_handler_name }} 处理：{{ row.task_action }}。
        </p>
        <el-collapse
          v-if="row && taskMode"
          v-model="contextOpen"
          class="reference-sections"
        >
          <el-collapse-item title="需求内容、人员与过程记录" name="context">
            <section
              v-if="row && taskMode"
              class="task-requirement"
              aria-label="需求内容"
            >
              <div class="requirement-heading">
                <strong>需求内容</strong>
                <el-button link type="primary" @click="openEditor('detail')"
                  >需求资料 / 编辑</el-button
                >
              </div>
              <p>{{ row.description || "暂未填写需求说明" }}</p>
              <strong>验收标准</strong>
              <p>{{ row.acceptance || "暂未填写验收标准" }}</p>
              <div v-if="row.sop_url || row.recording_url" class="links">
                <a
                  v-if="row.sop_url"
                  :href="row.sop_url"
                  target="_blank"
                  rel="noopener noreferrer"
                  >打开 SOP 文档</a
                >
                <a
                  v-if="row.recording_url"
                  :href="row.recording_url"
                  target="_blank"
                  rel="noopener noreferrer"
                  >打开录屏</a
                >
              </div>
              <div v-if="row.attachments?.length">
                <strong>需求附件</strong>
                <div v-for="file in row.attachments" :key="file.id">
                  <el-button link type="primary" @click="downloadFile(file)">{{
                    file.filename
                  }}</el-button>
                  <span class="muted">{{ fileBytes(file.size) }}</span>
                </div>
              </div>
            </section>
            <WorkflowTrail v-if="row && taskMode" :demand="row" />
            <section v-if="row && taskMode" class="effort-summary">
              <div>
                <span>预计开发工时</span>
                <strong>{{
                  row.estimated_hours > 0
                    ? `${row.estimated_hours} 小时`
                    : "未补录"
                }}</strong>
              </div>
              <div>
                <span>实际登记工时</span>
                <strong>{{
                  actualHours ? `${actualHours} 小时` : "未登记"
                }}</strong>
              </div>
              <div v-if="sourceReferenceHours">
                <span>历史来源参考时长</span>
                <strong>{{ sourceReferenceHours }} 小时</strong>
                <small>仅作参考，不计入实际工时</small>
              </div>
              <el-button
                v-if="row.can_log_time && !actualHours"
                link
                type="primary"
                @click="openEditor('time')"
                >补录实际工时</el-button
              >
            </section>
            <el-collapse v-if="row?.cycle_times" class="management-actions">
              <el-collapse-item
                title="各阶段耗时 / 开发周期"
                name="cycle-times"
              >
                <p>
                  自然经过时间，含夜间与周末；返工按轮累计，不等于实际工时。
                </p>
                <p v-if="!row.cycle_times.complete">
                  历史节点不完整，以下仅展示已记录区间。
                </p>
                <el-descriptions :column="2" border>
                  <el-descriptions-item
                    v-for="(label, key) in cyclePhases"
                    :key="key"
                    :label="label"
                    >{{
                      !row.cycle_times.complete && !row.cycle_times.seconds[key]
                        ? "—"
                        : duration(row.cycle_times.seconds[key])
                    }}</el-descriptions-item
                  >
                  <el-descriptions-item label="总周期 / 已经过">{{
                    duration(row.cycle_times.total_seconds)
                  }}</el-descriptions-item>
                  <el-descriptions-item
                    v-if="row.cycle_times.current_phase"
                    label="当前阶段已等待"
                    >{{
                      duration(row.cycle_times.current_seconds)
                    }}</el-descriptions-item
                  >
                </el-descriptions>
              </el-collapse-item>
            </el-collapse>
            <el-collapse
              v-if="row?.developers?.length"
              class="management-actions"
            >
              <el-collapse-item
                :title="`${row.development_mode === 'multiple' ? '多人开发' : '单人开发'} · 查看业务分工`"
                name="development"
              >
                <p v-for="member in row.developers" :key="member.user_id">
                  <strong
                    >{{ member.name
                    }}{{
                      member.user_id === row.owner_id
                        ? "（主负责人）"
                        : "（协作）"
                    }}</strong
                  >：{{ member.responsibility || "未填写分工说明" }}
                  <template v-if="member.user_id !== row.owner_id">
                    <span>
                      ·
                      {{
                        member.completed_at ? "已提交完成" : "待完成分工"
                      }}</span
                    >
                    <span v-if="member.completed_at">
                      · {{ formatTime(member.completed_at) }} ·
                      {{ member.completion_note }}</span
                    >
                    <el-button
                      v-if="member.completed_at && row.can_reopen_member_task"
                      link
                      @click="reopenMemberTask(member.user_id)"
                      >退回补充</el-button
                    >
                  </template>
                </p>
              </el-collapse-item>
            </el-collapse>
          </el-collapse-item>
        </el-collapse>
        <el-collapse v-if="taskMode && row" class="management-actions">
          <el-collapse-item title="其他操作 · 工时、进度与分工" name="tools">
            <div class="summary">
              <el-button @click="load">刷新任务</el-button>
              <el-button v-if="row.can_log_time" @click="openEditor('time')"
                >记录工时</el-button
              >
              <el-button v-if="editable" @click="openEditor()"
                >更新进度</el-button
              >
              <el-button v-if="row.can_assign" @click="beginAssign"
                >调整分工 / 排期</el-button
              >
              <el-button
                v-if="row.next_statuses.includes('cancelled')"
                @click="showCancellation"
                >取消任务</el-button
              >
            </div>
          </el-collapse-item>
        </el-collapse>
        <div v-if="taskMode" ref="managementSection">
          <el-collapse
            v-if="row?.next_statuses.includes('cancelled')"
            v-model="managementOpen"
            class="management-actions"
          >
            <el-collapse-item title="管理操作 · 取消任务" name="cancel">
              <el-form label-position="top">
                <el-form-item
                  label="取消原因"
                  required
                  :error="
                    attemptedMove &&
                    transition.status === 'cancelled' &&
                    !transition.reason.trim()
                      ? '请填写取消原因'
                      : ''
                  "
                >
                  <el-input
                    v-model="transition.reason"
                    type="textarea"
                    maxlength="2000"
                    placeholder="请说明不再继续此需求的原因"
                  />
                </el-form-item>
                <el-button
                  type="danger"
                  plain
                  :loading="saving"
                  @click="
                    transition.status = 'cancelled';
                    move();
                  "
                  >取消任务</el-button
                >
              </el-form>
            </el-collapse-item>
          </el-collapse>
        </div>
        <el-tabs v-if="!taskMode" v-model="tab" @tab-change="changeTab">
          <el-tab-pane label="需求详情" name="detail" />
          <template v-if="id"
            ><el-tab-pane
              v-for="(label, key) in kinds"
              :key="key"
              :label="label"
              :name="key"
          /></template>
        </el-tabs>
        <template v-if="!taskMode && tab === 'detail'">
          <el-collapse v-if="row?.source" class="source-record">
            <el-collapse-item
              :title="`历史来源 · ${row.source.code} · 查看原始记录与交接事项`"
              name="source"
            >
              <p>以下为迁入时的原始资料；当前责任人和进度以本页表单为准。</p>
              <ul>
                <li v-for="item in row.source.warnings" :key="item">
                  {{ item }}
                </li>
              </ul>
              <el-descriptions :column="1" border>
                <el-descriptions-item
                  v-for="(value, key) in row.source.fields"
                  :key="key"
                  :label="String(key)"
                  >{{ value ?? "原表未填写" }}</el-descriptions-item
                >
              </el-descriptions>
              <el-link
                href="https://example.invalid/demo-document"
                target="_blank"
                rel="noopener noreferrer"
                >查看原飞书表及附件</el-link
              >
            </el-collapse-item>
          </el-collapse>
          <el-form :model="form" label-position="top" :disabled="!editable">
            <DemandFields
              v-model="form"
              v-model:progress="progress"
              v-model:references="referenceOpen"
              :meta="meta"
              :row="row"
              :attempted-save="attemptedSave"
              :require-acceptance="transition.status === 'acceptance'"
            />
          </el-form>
          <div class="links">
            <a
              v-if="form.sop_url.trim() && form.sop_url.trim() !== '无'"
              :href="form.sop_url"
              target="_blank"
              rel="noopener noreferrer"
              >打开 SOP 文档</a
            ><a
              v-if="
                form.recording_url.trim() && form.recording_url.trim() !== '无'
              "
              :href="form.recording_url"
              target="_blank"
              rel="noopener noreferrer"
              >打开录屏</a
            >
          </div>
          <div class="full">
            <h3>需求附件</h3>
            <div v-for="file in row?.attachments || []" :key="file.id">
              <el-button link @click="downloadFile(file)">{{
                file.filename
              }}</el-button>
              <span class="muted">{{ fileBytes(file.size) }}</span>
            </div>
            <template v-if="canUploadFiles">
              <el-upload
                v-model:file-list="selectedFiles"
                :auto-upload="false"
                multiple
                :limit="10"
                :disabled="saving"
                accept=".pdf,.doc,.docx,.xls,.xlsx,.ppt,.pptx,.txt,.csv,.png,.jpg,.jpeg,.gif,.webp,.zip,.7z,.rar"
                :on-exceed="() => ElMessage.warning('每条需求最多 10 个附件')"
              >
                <el-button>选择附件</el-button>
                <template #tip
                  ><p class="muted">
                    支持文档、表格、图片和压缩包；最多 10 个，单个 10MB、合计
                    30MB。{{
                      id ? "选择后点击上传附件。" : "点击提交需求时一并上传。"
                    }}
                  </p></template
                >
              </el-upload>
              <el-button
                v-if="id && selectedFiles.length"
                :loading="saving"
                @click="uploadFiles"
                >上传附件</el-button
              >
            </template>
          </div>
          <el-button
            v-if="editable"
            type="primary"
            :loading="saving"
            @click="save"
            >{{ id ? "保存需求" : "提交需求" }}</el-button
          >
        </template>
        <template
          v-else-if="
            !taskMode || (row?.can_feedback && row.status === 'acceptance')
          "
        >
          <el-form
            v-if="
              canEntry && !(tab === 'feedback' && row?.status === 'acceptance')
            "
            label-position="top"
            class="entry-form"
          >
            <el-form-item
              :label="
                tab === 'communication'
                  ? '沟通结论、参与人及下一步'
                  : tab === 'time'
                    ? '本次完成的工作'
                    : '使用效果、问题或验收意见'
              "
              required
              ><el-input
                v-model="entry.content"
                type="textarea"
                :rows="3"
                maxlength="10000"
            /></el-form-item>
            <div v-if="tab === 'time'" class="fields">
              <el-form-item label="工作日期"
                ><el-date-picker
                  v-model="entry.work_date"
                  value-format="YYYY-MM-DD"
                  :disabled-date="d => d > new Date()" /></el-form-item
              ><el-form-item label="实际投入分钟数"
                ><el-input-number v-model="entry.minutes" :min="1" :max="1440"
              /></el-form-item>
            </div>
            <div v-if="tab === 'feedback'">
              <el-form-item label="满意度（选填）"
                ><el-rate v-model="entry.rating"
              /></el-form-item>
              <p v-if="row?.status === 'acceptance'">
                满意度仅用于评价。测试符合要求请选择「验收通过并完成」，发现问题请选择「退回开发返工」。
              </p>
            </div>
            <el-form-item label="录音 / 会议纪要 / 相关文档链接"
              ><el-input
                v-model="entry.link"
                maxlength="2000"
                placeholder="粘贴飞书妙记、会议录音或文档的 HTTPS 链接"
            /></el-form-item>
            <div class="summary">
              <template
                v-if="tab === 'feedback' && row?.status === 'acceptance'"
              >
                <el-button
                  type="primary"
                  :loading="saving"
                  @click="record('accepted')"
                  >验收通过并完成</el-button
                >
                <el-button :loading="saving" @click="record('rework')"
                  >退回开发返工</el-button
                >
              </template>
              <el-button
                :type="tab === 'feedback' ? 'default' : 'primary'"
                :loading="saving"
                @click="record()"
                >{{
                  tab === "feedback" ? "仅保存补充反馈（不流转）" : "保存记录"
                }}</el-button
              >
            </div>
            <p>记录保存后保留原文；需更正时追加一条说明。</p>
          </el-form>
          <EmptyState
            v-if="!taskMode && !entries.length"
            title="暂无记录"
            description="此需求的过程记录会保留在这里。"
          />
          <article
            v-for="e in taskMode ? [] : entries"
            :key="e.id"
            class="entry"
          >
            <div class="summary">
              <strong>{{ e.author_name }}</strong
              ><span>{{ formatTime(e.created_at) }}</span
              ><span v-if="e.minutes"
                >{{ e.work_date }} · {{ e.minutes }} 分钟</span
              ><span v-if="e.outcome">{{ outcomes[e.outcome] }}</span>
              <span v-if="e.rating">{{ e.rating }} / 5</span>
            </div>
            <p>{{ e.content }}</p>
            <a
              v-if="e.link"
              :href="e.link"
              target="_blank"
              rel="noopener noreferrer"
              >查看关联资料</a
            >
          </article>
          <el-pagination
            v-if="!taskMode && total > 20"
            v-model:current-page="page"
            :total="total"
            :page-size="20"
            layout="prev, pager, next"
            @current-change="changePage"
          />
        </template>
      </template>
    </div>
    <template v-if="mode === 'detail'" #footer>
      <el-button :disabled="saving" @click="visible = false"
        >返回任务</el-button
      >
    </template>
    <el-dialog
      v-model="transferOpen"
      title="转交需求人反馈"
      width="min(560px, 95vw)"
      append-to-body
      :close-on-click-modal="false"
      :show-close="!saving"
      :close-on-press-escape="!saving"
    >
      <p>
        验收待办将交给所选人员，由其测试并确认结果。原提交人和历史记录保留。
      </p>
      <el-form
        label-position="top"
        :disabled="saving"
        @submit.prevent="transferFeedback"
      >
        <el-form-item label="实际需求人" required>
          <el-select
            v-model="feedbackTransfer.requester_id"
            filterable
            placeholder="选择实际需求人"
          >
            <el-option
              v-for="person in meta.people.filter(
                p => p.id !== row?.requester_id
              )"
              :key="person.id"
              :label="person.name"
              :value="person.id"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="转交说明" required>
          <el-input
            v-model="feedbackTransfer.note"
            type="textarea"
            :rows="3"
            maxlength="2000"
            placeholder="说明代提交情况、验收内容及需要关注的问题"
          />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button :disabled="saving" @click="transferOpen = false"
          >取消</el-button
        >
        <el-button
          type="primary"
          :loading="saving"
          :disabled="
            !feedbackTransfer.requester_id || !feedbackTransfer.note.trim()
          "
          @click="transferFeedback"
          >确认转交</el-button
        >
      </template>
    </el-dialog>
    <el-dialog
      v-model="requesterOpen"
      title="更正需求负责人"
      width="min(520px, 94vw)"
      append-to-body
      :close-on-click-modal="!saving"
    >
      <el-form label-position="top">
        <el-form-item label="当前需求负责人">
          <strong>{{ row?.requester_name || "待确认" }}</strong>
        </el-form-item>
        <el-form-item label="更正为" required>
          <el-select
            v-model="requesterChange.requester_id"
            filterable
            placeholder="选择实际需求负责人"
          >
            <el-option
              v-for="person in requesterCandidates"
              :key="person.id"
              :label="person.name"
              :value="person.id"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="更正说明（选填）">
          <el-input
            v-model="requesterChange.note"
            type="textarea"
            :rows="3"
            maxlength="2000"
            placeholder="例如：开发人代提交，现更正为实际使用和验收人员"
          />
        </el-form-item>
        <p class="field-help">
          更正后会保留变更记录；待验收需求将交给新的需求负责人处理。
        </p>
      </el-form>
      <template #footer>
        <el-button :disabled="saving" @click="requesterOpen = false"
          >取消</el-button
        >
        <el-button
          class="studio-primary"
          :loading="saving"
          :disabled="!requesterChange.requester_id"
          @click="saveRequesterChange"
        >
          确认更正
        </el-button>
      </template>
    </el-dialog>
    <el-dialog
      v-model="assignOpen"
      title="分配开发任务"
      width="min(640px, 95vw)"
      append-to-body
      :close-on-click-modal="false"
    >
      <el-form label-position="top">
        <AssignmentDevelopers
          v-model:owner-id="assignment.owner_id"
          v-model:development-mode="assignment.development_mode"
          v-model:developers="assignment.developers"
          :meta="meta"
        />
        <el-form-item label="计划完成日期（选填）"
          ><el-date-picker
            v-model="assignment.due_date"
            value-format="YYYY-MM-DD"
        /></el-form-item>
        <el-form-item label="预计开发工时（小时）"
          ><el-input-number v-model="assignment.estimated_hours" :min="0"
        /></el-form-item>
        <el-form-item label="交接说明（选填）：范围、对接人、交付要求"
          ><el-input
            v-model="assignment.note"
            type="textarea"
            :rows="4"
            maxlength="5000"
        /></el-form-item>
      </el-form>
      <template #footer
        ><el-button :disabled="saving" @click="assignOpen = false"
          >取消</el-button
        ><el-button type="primary" :loading="saving" @click="assignTask"
          >确认分配</el-button
        ></template
      >
    </el-dialog>
  </el-drawer>
  <DemandDrawer
    v-if="taskMode && editorOpen"
    :id="id"
    v-model:open="editorOpen"
    :meta="meta"
    mode="detail"
    :initial-tab="editorTab"
    @changed="editorChanged"
  />
</template>

<style scoped lang="scss">
.baseline-field {
  display: flex;
  gap: 10px;
  align-items: center;
}

.delivery-section {
  padding: 16px 0;
  border-bottom: 1px solid var(--line);
}

.acceptance-criteria {
  color: var(--ink-body);
}

.draft-hint {
  color: var(--ink-muted);
}

.rework-record,
.delivery-note {
  display: grid;
  gap: 8px;
  padding: 16px;
  margin: 16px 0;
  background: var(--surface-sunken);
  border: 1px solid var(--line);
  border-radius: var(--radius-card);

  span {
    color: var(--ink-muted);
  }

  p {
    margin: 0;
    overflow-wrap: anywhere;
    white-space: pre-wrap;
  }
}

.rework-record strong {
  color: var(--warning-ink);
}

.approval-record {
  display: grid;
  gap: 8px;
  padding: 16px 0;
  margin-top: 16px;
  border-top: 1px solid var(--line);

  strong {
    color: var(--success-ink);
  }

  span {
    color: var(--ink-muted);
  }
}

.reference-sections {
  margin: 16px 0;
}

.approval-check {
  height: auto;

  :deep(.el-checkbox__label) {
    font-size: var(--text-base);
    white-space: normal;
  }
}

.demand-content {
  font: var(--text-base) var(--font-sans);
  color: var(--ink-body);
}

.demand-content:not(.is-task) {
  --text-base: var(--text-md);
  --el-font-size-base: var(--text-md);
}

.drawer-overview {
  padding-bottom: 16px;
  border-bottom: 1px solid var(--line);
}

.task-title-row {
  display: flex;
  flex-wrap: wrap;
  gap: 12px 16px;
  align-items: flex-start;
  justify-content: space-between;
  margin-bottom: 16px;
}

.drawer-overview .task-facts {
  grid-template-columns: max-content minmax(0, 1fr) max-content minmax(0, 1fr);
  gap: 12px 16px;
}

.drawer-overview .requester-summary {
  gap: 8px 12px;
  margin: 0;
  font-size: var(--text-base);
  strong {
    font-weight: 500;
  }
}

.is-task {
  min-width: 0;
  line-height: 1.7;
  .task-title-row > h3 {
    flex: 1 1 240px;
    font-size: var(--text-lg);
    font-weight: 600;
    line-height: 1.5;
    overflow-wrap: anywhere;
  }
  .task-shortcuts {
    gap: 8px;
    padding: 12px 0;
    margin: 0;
    :deep(.el-button) {
      margin-left: 0;
      color: var(--ink-muted);
      font-size: var(--text-reading);
    }
  }
  .transition {
    gap: 12px;
    padding: 20px;
    margin: 16px 0 20px;
    background: var(--surface-sunken);
    border-block: 1px solid var(--line);
    > p {
      margin: 0;
      color: var(--ink-muted);
      font-size: var(--text-reading);
    }
    .el-form {
      min-width: 0;
      margin-top: 4px;
    }
    :deep(.el-form-item) {
      margin-bottom: 16px;
    }
  }
  .reference-sections {
    margin: 20px 0 0;
    :deep(.el-collapse-item__header) {
      min-height: 48px;
      font-size: var(--text-base);
      font-weight: 600;
      color: var(--ink-strong);
    }
    :deep(.el-collapse-item__content) {
      padding-bottom: 8px;
      font-size: var(--text-base);
    }
  }
  .task-requirement {
    padding: 16px 0;
    font-size: var(--text-base);
    color: var(--ink-body);
    > strong,
    .requirement-heading > strong {
      font-weight: 600;
      color: var(--ink-strong);
    }
    p {
      margin: 8px 0 16px;
    }
  }
  .management-actions {
    margin-top: 12px;
  }
  :deep(.pf-label),
  :deep(.pf-value),
  :deep(.el-collapse-item__header),
  :deep(.el-collapse-item__content) {
    font-size: var(--text-base);
  }
  :deep(.el-button:not(.is-link):not(.is-text)) {
    min-height: 36px;
  }
}

.fields {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0 16px;
}

.summary,
.links {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  align-items: center;
  margin-bottom: 12px;
}

.task-requirement {
  padding: 16px 0;
  font-size: var(--text-md);
  color: var(--ink-strong);
  border-bottom: 1px solid var(--line);
}

.requirement-heading {
  display: flex;
  gap: 12px;
  align-items: center;
  justify-content: space-between;
}

.summary {
  color: var(--ink-muted);
}

.requester-summary {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 12px;
  align-items: center;
  margin-bottom: 12px;
  font-size: var(--text-base);
  color: var(--ink-muted);
}

.requester-summary strong {
  color: var(--ink-strong);
}

.effort-summary {
  display: flex;
  flex-wrap: wrap;
  gap: 12px 28px;
  align-items: center;
  padding: 14px 0;
  font-size: var(--text-base);
  color: var(--ink-muted);
  border-bottom: 1px solid var(--line);
}

.effort-summary > div {
  display: grid;
  gap: 4px;
}

.effort-summary strong {
  color: var(--ink-strong);
}

.effort-summary small {
  font-size: var(--text-reading);
  color: var(--ink-muted);
}

.source-record {
  margin-bottom: 16px;

  :deep(.el-collapse-item__header),
  :deep(.el-collapse-item__content),
  :deep(.el-descriptions__cell) {
    font-size: var(--text-base);
  }

  :deep(.el-descriptions__cell) {
    overflow-wrap: anywhere;
    white-space: pre-wrap;
  }

  ul {
    padding-left: 20px;
    line-height: 1.7;
  }
}

.transition,
.entry {
  padding: 20px 0;
  margin-top: 20px;
  border-top: 1px solid var(--line);
}

.transition {
  display: grid;
  gap: 12px;
}

.own-request-completion {
  padding: 16px;
  background: var(--surface-sunken);
  border-top: 1px solid var(--line);
}

.completion-heading {
  display: grid;
  gap: 4px;
  margin-bottom: 16px;
  color: var(--ink-muted);
}

.completion-heading strong {
  color: var(--ink-strong);
}

h3 {
  margin: 0;
  font-size: var(--text-md);
  color: var(--ink-strong);
}

p {
  margin: 8px 0;
  line-height: 1.7;
  overflow-wrap: anywhere;
  white-space: pre-wrap;
}

.field-help {
  margin: 6px 0 0;
  font-size: var(--text-base);
  color: var(--ink-muted);
}

a {
  color: var(--brand-600);
}

:deep(.el-select),
:deep(.el-date-editor),
:deep(.el-input-number) {
  width: 100%;
}

:deep(.el-form-item__label),
:deep(.el-input__inner),
:deep(.el-textarea__inner) {
  font-size: var(--text-base);
}

@media (width <= 560px) {
  .drawer-overview .task-facts {
    grid-template-columns: max-content minmax(0, 1fr);
  }
  .is-task .transition {
    padding: 16px;
  }
  .fields {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
