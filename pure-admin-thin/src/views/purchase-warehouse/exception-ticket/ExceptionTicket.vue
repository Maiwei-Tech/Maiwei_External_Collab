<script setup lang="ts">
/**
 * 决策票据(右栏)—— 当前这一张异常单的全部:头 / 证据 / 决定 / 结论与执行 / 守恒底栏。
 *
 * 常驻不是抽屉:决定是这页的主角,不该藏在第三屏(设计 2026-09-17 §4.1)。
 * 票据自己调接口、做完发 refresh 让容器刷队列;唯一往容器上抛的动作是打标签 ——
 * window.open 要在点击手势里同步开,那段 fetch+blob 的实现和 contract 守卫都在容器里。
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { usePublicImageDisplay } from "@/composables/usePublicImageDisplay";
import { useRouter } from "vue-router";
import { ElMessage, ElMessageBox } from "element-plus";
import EmptyState from "@/components/portal/EmptyState.vue";
import {
  addResolution,
  changeOwner,
  getWarehouseOpinion,
  getExceptionWorkRequest,
  newExceptionRequestId,
  requestClose,
  resendReturnCard,
  reviewException,
  updateResolution,
  type ExceptionDetail,
  type OwnerRole,
  type Resolution,
  type ResolutionPayload,
  type ResolutionUpdatePayload,
  type WarehouseOpinionContext
} from "@/api/warehouse-exception";
import DecisionPanel from "./DecisionPanel.vue";
import ResupplyLogistics from "./ResupplyLogistics.vue";
import OwnerPicker from "./OwnerPicker.vue";

defineOptions({ name: "ExceptionTicket" });

const props = defineProps<{
  detail: ExceptionDetail | null;
  loading: boolean;
  /** all = 仓库操作台 / admin;mine = 决策人 */
  scope: "all" | "mine";
  isAdmin: boolean;
}>();
const emit = defineEmits<{
  (e: "refresh"): void;
  /** 负责人换成了别人 —— mine 视图下这单会从队列里消失,容器据此清选中 */
  (e: "owner-changed"): void;
  (e: "print-label", copies: number): void;
}>();

const router = useRouter();
type DecisionEdit = {
  rid: number;
  initial: Resolution;
  context: WarehouseOpinionContext;
  scopeQuantity?: number | null;
  phase: "edit" | "saving" | "uncertain" | "reviewed";
  pending: ResolutionUpdatePayload | null;
  message: string;
};
const decisionEdit = ref<DecisionEdit | null>(null);
const decisionLoading = ref<number | null>(null);
let decisionToken = 0;
function resetDecisionEdit() {
  decisionToken++;
  decisionEdit.value = null;
  decisionLoading.value = null;
}
function decisionEditScope(context: WarehouseOpinionContext) {
  const h = context.handoff;
  if (h.result_status === "partial" || (h.completed_quantity ?? 0) > 0)
    return h.remaining_quantity;
  return h.decision.scope_is_remaining ? h.decision.scope_quantity : undefined;
}
async function openDecisionEdit(r: Resolution) {
  if (
    !props.detail?.can_decide ||
    decisionEdit.value?.phase === "saving" ||
    decisionEdit.value?.phase === "uncertain"
  )
    return;
  const token = ++decisionToken,
    exceptionId = props.detail.exception.id;
  decisionLoading.value = r.id;
  try {
    const response = await getWarehouseOpinion(r.id);
    if (
      token !== decisionToken ||
      props.detail?.exception.id !== exceptionId ||
      !props.detail?.can_decide
    )
      return;
    const body = ((response as any).data ??
      response) as WarehouseOpinionContext;
    decisionEdit.value = {
      rid: r.id,
      initial: body.resolution,
      context: body,
      scopeQuantity: decisionEditScope(body),
      phase: "edit",
      pending: null,
      message: "原分配数量只读；只调整尚未办完的部分，原现场事实保留。"
    };
  } catch (error: any) {
    if (token === decisionToken)
      ElMessage.error(
        error?.response?.data?.detail || "读取当前处理意见失败，请稍后重试"
      );
  } finally {
    if (token === decisionToken) decisionLoading.value = null;
  }
}
function sameDecision(current: Resolution, body: ResolutionUpdatePayload) {
  return Object.entries(body).every(
    ([key, value]) =>
      key === "expected_decision_revision" ||
      key === "expected_revision" ||
      String((current as unknown as Record<string, unknown>)[key] ?? "") ===
        String(value ?? "")
  );
}
async function checkDecisionEdit() {
  const edit = decisionEdit.value;
  if (!edit?.pending || decisionLoading.value !== null) return;
  const token = decisionToken;
  decisionLoading.value = edit.rid;
  try {
    const response = await getWarehouseOpinion(edit.rid);
    if (token !== decisionToken || decisionEdit.value !== edit) return;
    const current = ((response as any).data ??
      response) as WarehouseOpinionContext;
    if (sameDecision(current.resolution, edit.pending)) {
      decisionEdit.value = null;
      ElMessage.success("已核对当前意见与本次填写一致，原现场事实保留");
      emit("refresh");
    } else {
      edit.context = current;
      edit.scopeQuantity = decisionEditScope(current);
      edit.phase = "reviewed";
      edit.message = `当前采购意见：${resSummary(current.resolution)}。填写内容仍保留，请核对后再继续修改。`;
    }
  } catch (error: any) {
    if (token === decisionToken)
      edit.message =
        (error?.response?.data?.detail || "当前意见暂时读取失败") +
        "；原填写内容保留，请先核对，暂不重发。";
  } finally {
    if (token === decisionToken) decisionLoading.value = null;
  }
}
function continueDecisionEdit() {
  const edit = decisionEdit.value;
  if (edit?.phase !== "reviewed") return;
  edit.pending = null;
  edit.phase = "edit";
  edit.message =
    "已读取当前意见，请核对保留的填写内容后再保存。原现场事实保留。";
}
async function saveDecisionEdit(payload: ResolutionPayload) {
  const edit = decisionEdit.value;
  if (!edit || edit.phase !== "edit" || !props.detail?.can_decide) return;
  const { quantity: _quantity, ...fields } = payload;
  edit.pending = {
    ...fields,
    expected_decision_revision: edit.context.handoff.decision_revision,
    expected_revision: edit.context.handoff.revision
  };
  edit.phase = "saving";
  edit.message = "正在保存本条修改，请勿重复操作。";
  const token = decisionToken;
  try {
    await updateResolution(edit.rid, edit.pending);
    if (token !== decisionToken || decisionEdit.value !== edit) return;
    edit.phase = "uncertain";
    edit.message = "修改已保存，正在核对当前意见。";
    await checkDecisionEdit();
  } catch (error: any) {
    if (token !== decisionToken || decisionEdit.value !== edit) return;
    const status = error?.response?.status;
    if (status && status < 500 && ![408, 409, 429].includes(status)) {
      edit.phase = status === 403 ? "uncertain" : "edit";
      if (status !== 403) edit.pending = null;
      edit.message =
        (error?.response?.data?.detail || "修改未保存") + "；原填写内容保留。";
    } else {
      edit.phase = "uncertain";
      edit.message =
        (error?.response?.data?.detail || "保存回执暂时不明确") +
        "；原填写内容保留，请先核对当前意见，暂不重发。";
    }
  }
}
const warehouseResolution = ref<number | null>(null);
const warehouseFrame = ref<HTMLIFrameElement | null>(null);
const scopeFrame = ref<HTMLIFrameElement | null>(null);
const scopeHeight = ref(240);
function scopeUpdated(event: MessageEvent) {
  if (
    event.origin !== window.location.origin ||
    event.source !== scopeFrame.value?.contentWindow ||
    event.data?.exception_id !== props.detail?.exception.id
  )
    return;
  if (event.data.type === "warehouse-exception-work-updated") emit("refresh");
  if (
    event.data.type === "warehouse-exception-work-height" &&
    Number.isFinite(event.data.height)
  ) {
    scopeHeight.value = Math.max(180, Math.min(6000, event.data.height));
  }
}
function warehouseFrameRef(resolutionId: number) {
  let attached: HTMLIFrameElement | null = null;
  return (element: unknown) => {
    if (element instanceof HTMLIFrameElement) {
      attached = element;
      if (resolutionId === warehouseResolution.value)
        warehouseFrame.value = element;
    } else if (warehouseFrame.value === attached) {
      warehouseFrame.value = null;
    }
  };
}
function warehouseReplyHref(id: number) {
  return `/purchase-warehouse-app/exception-qc.html?resolution=${id}&embedded=1`;
}
function warehouseUpdated(event: MessageEvent) {
  if (
    event.origin !== window.location.origin ||
    event.source !== warehouseFrame.value?.contentWindow ||
    event.data?.type !== "warehouse-opinion-updated" ||
    event.data?.resolution_id !== warehouseResolution.value
  )
    return;
  emit("refresh");
}
watch(
  () => props.detail?.exception.id,
  () => {
    warehouseResolution.value = null;
    resetDecisionEdit();
  }
);
watch(
  () => props.detail?.can_decide,
  allowed => {
    if (!allowed) resetDecisionEdit();
  }
);
onMounted(() => {
  window.addEventListener("message", warehouseUpdated);
  window.addEventListener("message", scopeUpdated);
});
onBeforeUnmount(() => {
  window.removeEventListener("message", warehouseUpdated);
  window.removeEventListener("message", scopeUpdated);
});

const exc = computed(() => props.detail?.exception ?? null);
const localProductImage = usePublicImageDisplay(() => [
  ...(props.detail?.exception?.photos || []),
  ...(props.detail?.resolutions || []).flatMap(
    item => item.return_receipt_json || []
  )
]);
const remaining = computed(() => props.detail?.remaining_quantity ?? 0);
const allSettled = computed(() =>
  (props.detail?.resolutions ?? []).every(r => r.status === "已了结")
);
const openCount = computed(
  () =>
    (props.detail?.resolutions ?? []).filter(r => r.status !== "已了结").length
);
const canRequestClose = computed(
  () =>
    !!props.detail &&
    props.detail.can_decide &&
    remaining.value === 0 &&
    (props.detail.resolutions?.length ?? 0) > 0 &&
    allSettled.value &&
    props.detail.exception.status === "处理中"
);
/** 决定面板只在「还有没定的件数 && 我能定 && 单还开着」时出现 */
const canDecideNow = computed(
  () =>
    !!props.detail &&
    props.detail.can_decide &&
    remaining.value > 0 &&
    ["待决策", "处理中"].includes(props.detail.exception.status)
);

// ---------- 展示辅助 ----------
function fmtTime(t: string | null | undefined) {
  return t ? t.replace("T", " ").slice(5, 16) : "—";
}
function statusTone(s: string) {
  if (s === "已关闭") return "done";
  if (s === "待关闭复核") return "review";
  if (s === "待决策") return "todo";
  return "doing";
}
function resTone(s: string) {
  return s === "已了结" ? "done" : s === "进行中" ? "doing" : "todo";
}
function roleLabel(role: OwnerRole | null) {
  return role === "ops"
    ? "运营"
    : role === "purchase"
      ? "采购"
      : role === "qc"
        ? "质检"
        : "";
}
function ownerLabel(e: {
  owner_role: OwnerRole | null;
  owner_name: string | null;
}) {
  return (
    [roleLabel(e.owner_role), e.owner_name].filter(Boolean).join(" · ") ||
    "未指派"
  );
}
/** 结论用人话:「退货（上门取件）· 补货 · 退回供应商」,替掉 ↩ / ⟳ / — 那排符号 chip */
function resSummary(r: Resolution) {
  const ret = r.return_decision
    ? `退货${r.return_method ? `（${r.return_method}）` : ""}`
    : "不退";
  const sup = r.resupply_decision ? "补货" : "不补";
  return [ret, sup, r.goods_disposition || "去向未定"].join(" · ");
}
function moneyNote(r: Resolution) {
  const parts: string[] = [];
  if (r.refund_amount != null) parts.push(`退款 ¥${r.refund_amount}`);
  if (r.deduction_amount != null) parts.push(`扣款 ¥${r.deduction_amount}`);
  return parts.join(" · ");
}
/** 上门取件还没拿到码 —— 还没到发卡条件,由补码入口自己说话,通知行不重复出现。 */
function needsPickupCode(r: Resolution) {
  return r.return_method === "上门取件" && !r.pickup_code;
}
/** 卡发给了谁。老记录没存姓名,退回「N 位退货员」;一张都没发出去回空串。 */
function notifiedNames(r: Resolution) {
  const sent = r.return_card_json?.sent ?? [];
  if (!sent.length) return "";
  const names = sent.map(s => (s.name || "").trim()).filter(Boolean);
  return names.length ? names.join("、") : `${sent.length} 位退货员`;
}
function pushedAtOf(r: Resolution) {
  const at = r.return_card_json?.pushed_at;
  return at ? fmtTime(at) : "";
}
/** 退货员那张手机处理页的地址 —— 给 href 不 window.open:能右键复制、中键开新标签。 */
function returnTaskHref(r: Resolution) {
  return router.resolve({
    path: "/warehouse-exception/return-task",
    query: { resolution: String(r.id) }
  }).href;
}
function pastPickupCutoff() {
  return new Date().getHours() >= 12;
}

// ---------- 决定 ----------
const submitting = ref(false);
type PendingDecision = {
  exceptionId: number;
  userId: number;
  body: ResolutionPayload & { request_id: string };
};
const pendingDecision = ref<PendingDecision | null>(null);
const decisionMessage = ref("");
const decisionKey = (p: { exceptionId: number; userId: number }) =>
  `warehouse-new-opinion:${p.exceptionId}:user:${p.userId}`;
watch(
  () => [props.detail?.exception.id, props.detail?.current_user?.user_id],
  () => {
    const exceptionId = props.detail?.exception.id,
      userId = props.detail?.current_user?.user_id;
    pendingDecision.value = null;
    if (!exceptionId || !userId) return;
    try {
      pendingDecision.value = JSON.parse(
        sessionStorage.getItem(decisionKey({ exceptionId, userId })) || "null"
      );
      if (pendingDecision.value)
        decisionMessage.value =
          "上次处理意见的保存结果待核对，原内容保留，不会自动重发。";
    } catch {
      decisionMessage.value =
        "浏览器未能读取上次草稿，请先核对本单已记录意见，避免重复提交。";
    }
  },
  { immediate: true }
);
function rememberDecision(p: PendingDecision) {
  try {
    sessionStorage.setItem(decisionKey(p), JSON.stringify(p));
    return true;
  } catch {
    decisionMessage.value =
      "浏览器暂时无法保留本次内容，尚未发送。请保持本页后重试。";
    return false;
  }
}
function forgetDecision(p: PendingDecision) {
  try {
    sessionStorage.removeItem(decisionKey(p));
  } catch {
    /* 原凭据仍可核对，不能自动另发。 */
  }
  if (pendingDecision.value?.body.request_id === p.body.request_id)
    pendingDecision.value = null;
}
async function onDecide(payload: ResolutionPayload) {
  if (!exc.value || submitting.value || pendingDecision.value) return;
  const userId = props.detail?.current_user?.user_id;
  if (!userId)
    return ElMessage.error("当前账号尚未核实，请重新读取原异常后再保存");
  const pending = {
    exceptionId: exc.value.id,
    userId,
    body: { ...payload, request_id: newExceptionRequestId() }
  };
  pendingDecision.value = pending;
  await submitDecision(pending);
}
async function submitDecision(pending: PendingDecision) {
  if (submitting.value || !rememberDecision(pending)) return;
  submitting.value = true;
  try {
    const res = await addResolution(pending.exceptionId, pending.body);
    const body = ((res as any).data ?? res) as { roster_empty?: boolean };
    forgetDecision(pending);
    if (props.detail?.exception.id !== pending.exceptionId) return;
    decisionMessage.value = "";
    ElMessage.success("已记录这批货的决定");
    if (body?.roster_empty)
      ElMessage.warning(
        "还没设置退货员，去云仓管理页加人，否则没人收到退货通知"
      );
    emit("refresh");
  } catch (e: any) {
    const status = e?.response?.status;
    if (status && status < 500 && ![408, 409, 429].includes(status))
      forgetDecision(pending);
    if (props.detail?.exception.id === pending.exceptionId) {
      decisionMessage.value =
        (e?.response?.data?.detail || e?.message || "保存回执暂不明确") +
        (pendingDecision.value
          ? "；原凭据和内容保留，请先核对上次结果。"
          : "；原填写内容保留。");
      ElMessage.error(decisionMessage.value);
    }
  } finally {
    submitting.value = false;
  }
}
async function checkDecisionReceipt() {
  const pending = pendingDecision.value;
  if (!pending || submitting.value) return;
  submitting.value = true;
  try {
    const response = await getExceptionWorkRequest(pending.body.request_id);
    const body = (response as any).data ?? response;
    if (body.found && body.receipt?.resolution_id) {
      forgetDecision(pending);
      decisionMessage.value = "已查到原处理意见，已保留原记录，没有重复提交。";
      emit("refresh");
    } else
      decisionMessage.value =
        "暂未读到原回执，可以按原内容重试；同一请求不会重复记录。";
  } catch (e: any) {
    decisionMessage.value =
      e?.response?.data?.detail || "上次结果暂时无法核对，请保留原内容。";
  } finally {
    submitting.value = false;
  }
}

// ---------- 执行:退货码晚补 / 重发卡片 ----------
const lateCodeInput = ref<Record<number, string>>({});
const lateCodeSaving = ref<Record<number, boolean>>({});
async function saveLateCode(r: Resolution) {
  const code = (lateCodeInput.value[r.id] || "").trim();
  if (!code) return ElMessage.warning("请填写退货码");
  // 🔴 晚补同受 12:00 闸 —— 这条走的就是「从无到有」,过点后端会 400。先拦一道说清「明天再来」。
  if (pastPickupCutoff())
    return ElMessage.warning("已过 12:00，今天不能再提交退货码；明天上午再填");
  lateCodeSaving.value[r.id] = true;
  try {
    const res = await updateResolution(r.id, { pickup_code: code });
    const body = ((res as any).data ?? res) as { pickup_date?: string | null };
    delete lateCodeInput.value[r.id];
    ElMessage.success(
      body?.pickup_date ? `已记下，取件日 ${body.pickup_date}` : "已记下"
    );
    emit("refresh");
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || "保存失败");
  } finally {
    lateCodeSaving.value[r.id] = false;
  }
}

const resending = ref<Record<number, boolean>>({});
async function onResend(r: Resolution) {
  resending.value[r.id] = true;
  try {
    const res = await resendReturnCard(r.id);
    const body = ((res as any).data ?? res) as { handlers?: number };
    ElMessage.success(`已重新发给 ${body?.handlers ?? 0} 位退货员`);
    // 发卡走后台任务,落库晚于响应 —— 等一下再刷,让这一行当场变成「已通知」
    setTimeout(() => emit("refresh"), 2000);
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || "重发失败");
  } finally {
    resending.value[r.id] = false;
  }
}

// ---------- 改指派 ----------
const ownerOpen = ref(false);
const ownerSaving = ref(false);
async function onChangeOwner(p: {
  owner_role: OwnerRole;
  owner_user_id: number;
  owner_name: string;
}) {
  if (!exc.value) return;
  ownerSaving.value = true;
  try {
    await changeOwner(exc.value.id, p);
    ownerOpen.value = false;
    ElMessage.success(`已改指派给 ${p.owner_name}，并通知了对方`);
    emit("owner-changed");
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || "改指派失败");
  } finally {
    ownerSaving.value = false;
  }
}

// ---------- 关闭与复核 ----------
async function onRequestClose() {
  if (!exc.value) return;
  try {
    await requestClose(exc.value.id);
    ElMessage.success("已提交结案复核，由管理员核验");
    emit("refresh");
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || "提交结案复核失败");
  }
}
async function onReview(action: "approve" | "reject") {
  if (!exc.value) return;
  let reason: string | undefined;
  if (action === "reject") {
    try {
      const { value } = await ElMessageBox.prompt(
        "需要继续处理的原因",
        "退回处理",
        {
          inputValidator: v => (v && v.trim() ? true : "必须填写驳回原因"),
          confirmButtonText: "驳回",
          cancelButtonText: "取消"
        }
      );
      reason = value;
    } catch {
      return; // 用户取消
    }
  }
  try {
    await reviewException(exc.value.id, { action, reason });
    ElMessage.success(action === "approve" ? "已关闭" : "已驳回");
    emit("refresh");
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || "复核失败");
  }
}

// ---------- 打标签(仓库操作台才有) ----------
const labelCopies = ref(1);
</script>

<template>
  <section v-loading="loading" class="xt" aria-label="异常单票据">
    <template v-if="detail && exc">
      <header class="xt-head">
        <div class="l1">
          <span class="sku">{{ exc.sku || "—" }}</span>
          <span class="name">{{ exc.product_name || "" }}</span>
          <span class="badge" :class="statusTone(exc.status)">{{
            exc.status
          }}</span>
        </div>
        <div class="l2">
          <span class="big"
            >{{ exc.exception_type || "异常" }} ·
            {{ exc.quantity_exception }} 件</span
          >
          <span
            >采购单 <b class="mono">{{ exc.order_sn || "—" }}</b></span
          >
          <span
            >{{ detail.source_label || exc.source_label || exc.source_type }} ·
            <b>{{ detail.reporter_name || "—" }}</b>
            {{ fmtTime(exc.reported_at) }} 报</span
          >
          <button
            type="button"
            class="owner"
            :disabled="!detail.can_decide"
            :title="detail.can_decide ? '改指派' : '只有负责人或管理员能改指派'"
            @click="ownerOpen = true"
          >
            <span class="av">{{ (exc.owner_name || "?").slice(0, 1) }}</span>
            {{ ownerLabel(exc) }}
            <span v-if="detail.can_decide" class="chg">改指派</span>
          </button>
          <span v-if="scope === 'all'" class="label-act">
            <el-input-number
              v-model="labelCopies"
              :min="1"
              :max="20"
              :precision="0"
              size="small"
              controls-position="right"
            />
            <el-button size="small" @click="emit('print-label', labelCopies)"
              >打标签</el-button
            >
          </span>
        </div>
        <p v-if="exc.close_reject_reason" class="reject">
          关闭申请被驳回：{{ exc.close_reject_reason }}
        </p>
      </header>

      <div class="xt-body">
        <section class="xt-sec">
          <h4>证据</h4>
          <div v-if="exc.photos?.length" class="photos">
            <el-image
              v-for="(p, i) in exc.photos"
              :key="p"
              :src="localProductImage(p, true)"
              :preview-src-list="exc.photos.map(url => localProductImage(url))"
              :initial-index="i"
              preview-teleported
              hide-on-click-modal
              fit="cover"
            />
          </div>
          <p v-if="exc.exception_detail" class="say">
            {{ exc.exception_detail }}
          </p>
          <p
            v-if="!exc.photos?.length && !exc.exception_detail"
            class="say muted"
          >
            报的人没有留照片和说明
          </p>
        </section>

        <section class="xt-sec">
          <h4>原异常与实物处理范围</h4>
          <iframe
            :key="exc.id"
            ref="scopeFrame"
            title="原异常处理范围与更正记录"
            :src="`/purchase-warehouse-app/exception-scope.html?exception=${exc.id}&embedded=1`"
            :style="{ width: '100%', height: `${scopeHeight}px`, border: '0' }"
          />
        </section>

        <DecisionPanel
          v-if="canDecideNow"
          :key="exc.id"
          :remaining="remaining"
          :submitting="submitting || Boolean(pendingDecision)"
          :sources="detail.processing_sources"
          @submit="onDecide"
        />
        <div
          v-if="pendingDecision || decisionMessage"
          class="xt-wait"
          role="status"
        >
          <p>{{ decisionMessage || "正在记录本条处理意见，请稍候。" }}</p>
          <template v-if="pendingDecision">
            <el-button :disabled="submitting" @click="checkDecisionReceipt"
              >核对上次保存结果</el-button
            >
            <el-button
              :disabled="submitting"
              @click="submitDecision(pendingDecision)"
              >按原内容重试</el-button
            >
          </template>
        </div>
        <p
          v-if="!canDecideNow && remaining > 0 && exc.status !== '已关闭'"
          class="xt-wait"
        >
          还剩 <b>{{ remaining }}</b> 件没定 —— 等
          <b>{{ ownerLabel(exc) }}</b> 决定
        </p>

        <section v-if="detail.resolutions.length" class="xt-sec">
          <h4>结论与执行</h4>
          <div v-for="r in detail.resolutions" :key="r.id" class="res">
            <div class="rt">
              <span class="rq mono">{{ r.quantity }} 件</span>
              <span class="rd">{{ resSummary(r) }}</span>
              <span v-if="moneyNote(r)" class="rm">{{ moneyNote(r) }}</span>
              <span class="badge ml-auto" :class="resTone(r.status)">{{
                r.status
              }}</span>
            </div>
            <p v-if="r.warehouse_instruction" class="say">
              现场办理说明：{{ r.warehouse_instruction }}
            </p>
            <ul class="steps">
              <li class="done">
                <b>记录决定</b> · {{ fmtTime(r.created_at) }}
                <span v-if="r.pickup_code"
                  >· 退货码 <span class="mono">{{ r.pickup_code }}</span></span
                >
                <span v-if="r.pickup_date"
                  >· 取件日 <span class="mono">{{ r.pickup_date }}</span></span
                >
                <span v-if="r.return_ship_to"
                  >· 寄到 {{ r.return_ship_to }}</span
                >
              </li>

              <template v-if="r.return_decision">
                <li v-if="r.warehouse_manual_completion?.return" class="done">
                  退货事项已人工补记在领星处理；网站不重复退货，原办理记录保留。
                </li>
                <li v-else-if="r.return_done" class="done">
                  退货已办结 · <b>{{ r.return_handled_by_name || "—" }}</b>
                  {{ fmtTime(r.return_handled_at) }}
                  <span v-if="r.return_tracking_no"
                    >· 单号
                    <span class="mono">{{ r.return_tracking_no }}</span></span
                  >
                  <span v-if="r.return_receipt_json?.length" class="receipts">
                    <el-image
                      v-for="(u, i) in r.return_receipt_json"
                      :key="u"
                      :src="localProductImage(u, true)"
                      :preview-src-list="
                        r.return_receipt_json.map(url => localProductImage(url))
                      "
                      :initial-index="i"
                      preview-teleported
                      hide-on-click-modal
                      fit="cover"
                    />
                  </span>
                </li>
                <!-- 上门取件但码还没批下来 —— 平台批码有时差,回来补。没有这个入口,
                     发卡条件永远凑不齐,异常单也永远关不掉。 -->
                <li v-else-if="needsPickupCode(r)" class="now">
                  上门取件，等退货码（批下来回来填，填了才会通知退货员）
                  <span v-if="detail.can_decide" class="inline-form">
                    <el-input
                      v-model="lateCodeInput[r.id]"
                      placeholder="退货码"
                      size="small"
                    />
                    <el-button
                      size="small"
                      type="primary"
                      :loading="lateCodeSaving[r.id]"
                      @click="saveLateCode(r)"
                      >保存</el-button
                    >
                  </span>
                </li>
                <!-- 通知状态:退货那一勾在飞书卡 / 手机处理页上,不在本页。不写这一行,决策人只看得到
                     「待执行」,分不清是在等退货员还是卡根本没发出去。 -->
                <li v-else class="now" :class="{ warn: !notifiedNames(r) }">
                  <template v-if="notifiedNames(r)">
                    已通知退货员 <b>{{ notifiedNames(r) }}</b>
                    <template v-if="pushedAtOf(r)">
                      · {{ pushedAtOf(r) }}</template
                    >
                    ，等他们在飞书上点「已交接」
                  </template>
                  <template v-else-if="detail.return_roster_empty">
                    退货员名录是空的，卡发不出去 —— 去「云仓管理 ›
                    退货员名录」加人再重发
                  </template>
                  <template v-else
                    >还没通知到退货员，这条退货不会有人来办</template
                  >
                  <span class="acts">
                    <el-button
                      v-if="detail.can_decide"
                      size="small"
                      :loading="resending[r.id]"
                      :disabled="detail.return_roster_empty"
                      @click="onResend(r)"
                      >重发卡片</el-button
                    >
                    <el-button
                      size="small"
                      tag="a"
                      :href="returnTaskHref(r)"
                      target="_blank"
                      rel="noopener"
                      >去处理页</el-button
                    >
                  </span>
                </li>
              </template>

              <li
                v-if="r.resupply_decision"
                :class="
                  r.resupply_done || r.warehouse_manual_completion?.resupply
                    ? 'done'
                    : 'now'
                "
              >
                <template v-if="r.warehouse_manual_completion?.resupply"
                  >补发货已人工补记质检通过；不重复领星库存操作</template
                >
                <template v-else-if="r.resupply_done"
                  >系统原标记：补发已完成（依据未核验）</template
                >
                <template v-else>
                  补发件尚未记录质检通过；物流资料见下方，到货和质检分别记录。
                  已直接在领星完成的，从下方质检处理处按实际事项补记。
                </template>
              </li>
            </ul>
            <ResupplyLogistics
              v-if="
                r.resupply_decision ||
                r.resupply_tracking_no ||
                (r.resupply_logistics_revision ?? 0) > 0 ||
                r.resupply_logistics_managed
              "
              :key="r.id"
              :resolution-id="r.id"
              @refresh="emit('refresh')"
            />
            <div
              v-if="
                detail.can_decide && ['待决策', '处理中'].includes(exc.status)
              "
              class="warehouse-reply"
            >
              <el-button
                :loading="decisionLoading === r.id"
                :disabled="
                  decisionEdit?.phase === 'saving' ||
                  decisionEdit?.phase === 'uncertain'
                "
                @click="openDecisionEdit(r)"
                >修改处理意见</el-button
              >
              <template v-if="decisionEdit?.rid === r.id">
                <DecisionPanel
                  :key="r.id"
                  :initial="decisionEdit.initial"
                  :remaining="r.quantity"
                  :scope-quantity="decisionEdit.scopeQuantity"
                  :submitting="decisionEdit.phase === 'saving'"
                  :disabled="
                    decisionEdit.phase !== 'edit' || decisionLoading !== null
                  "
                  @submit="saveDecisionEdit"
                />
                <p class="xt-wait" role="status">{{ decisionEdit.message }}</p>
                <div class="acts">
                  <el-button
                    v-if="decisionEdit.pending"
                    :loading="decisionLoading === r.id"
                    :disabled="decisionEdit.phase === 'saving'"
                    @click="checkDecisionEdit"
                    >核对当前意见</el-button
                  >
                  <el-button
                    v-if="decisionEdit.phase === 'reviewed'"
                    @click="continueDecisionEdit"
                    >保留填写，继续修改</el-button
                  >
                  <el-button
                    v-if="['edit', 'reviewed'].includes(decisionEdit.phase)"
                    @click="resetDecisionEdit"
                    >关闭编辑</el-button
                  >
                </div>
              </template>
            </div>
            <div class="warehouse-reply">
              <el-button
                @click="
                  warehouseResolution =
                    warehouseResolution === r.id ? null : r.id
                "
                >{{
                  warehouseResolution === r.id
                    ? "收起质检处理"
                    : "质检回复／实际处理"
                }}</el-button
              >
              <iframe
                v-if="warehouseResolution === r.id"
                :ref="warehouseFrameRef(r.id)"
                class="warehouse-reply-frame"
                :src="warehouseReplyHref(r.id)"
                title="本条采购意见的质检回复与实际处理"
              />
            </div>
          </div>
        </section>
      </div>

      <footer class="xt-foot" :class="{ ok: remaining === 0 && allSettled }">
        <span v-if="exc.status === '已关闭'"
          >异常已结案 · 质检历史记录保留</span
        >
        <span v-else-if="remaining > 0"
          >已分配
          <b
            >{{ detail.allocated_quantity }} /
            {{ exc.handling_quantity ?? exc.quantity_exception }}</b
          >
          · 还剩 <b>{{ remaining }}</b> 件</span
        >
        <span v-else-if="!allSettled"
          >已分配
          <b
            >{{ exc.handling_quantity ?? exc.quantity_exception }} /
            {{ exc.handling_quantity ?? exc.quantity_exception }}</b
          >
          · {{ openCount }} 条还在执行，全部了结后可提交结案复核</span
        >
        <span v-else>明细全部了结 · 管理员复核后结案，结果通知异常负责人</span>
        <span class="grow" />
        <el-button v-if="canRequestClose" type="primary" @click="onRequestClose"
          >提交结案复核</el-button
        >
        <template v-if="isAdmin && exc.status === '待关闭复核'">
          <el-button @click="onReview('reject')">退回处理</el-button>
          <el-button type="primary" @click="onReview('approve')"
            >确认结案</el-button
          >
        </template>
      </footer>

      <OwnerPicker
        v-model="ownerOpen"
        :role="exc.owner_role"
        :owner-id="exc.owner_user_id"
        :owner-name="exc.owner_name"
        :saving="ownerSaving"
        @save="onChangeOwner"
      />
    </template>

    <EmptyState
      v-else-if="!loading"
      icon="ph/warning"
      title="从左边选一张异常单"
      :description="
        scope === 'mine'
          ? '这里只有指派给你的单；飞书通知里的「点此处理」会直接打开那一张'
          : '选中后在这里看证据、做决定、跟执行'
      "
    />
  </section>
</template>

<style scoped lang="scss">
.warehouse-reply {
  margin-top: 12px;
}
.warehouse-reply-frame {
  display: block;
  width: 100%;
  height: min(640px, 75vh);
  margin-top: 12px;
  border: 0;
  background: var(--surface-base);
}
.xt {
  display: flex;
  flex-direction: column;
  min-height: 480px;
  overflow: hidden;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: 16px;
}
.mono {
  font-family: var(--font-mono);
}
.muted {
  color: var(--ink-faint);
}
.ml-auto {
  margin-left: auto;
}

/* ---- 头 ---- */
.xt-head {
  padding: 16px 18px 14px;
  border-bottom: 1px solid var(--line);
  .l1 {
    display: flex;
    flex-wrap: wrap;
    gap: 10px;
    align-items: baseline;
  }
  .sku {
    font-size: 20px;
    font-weight: 700;
    color: var(--ink-strong);
    letter-spacing: -0.01em;
  }
  .name {
    flex: 1;
    min-width: 0;
    font-size: 14px;
    color: var(--ink-muted);
  }
  .l2 {
    display: flex;
    flex-wrap: wrap;
    gap: 6px 14px;
    align-items: center;
    margin-top: 8px;
    font-size: 13.5px;
    color: var(--ink-muted);
    b {
      font-weight: 600;
      color: var(--ink-strong);
    }
    .big {
      font-size: 15px;
      font-weight: 600;
      color: var(--ink-strong);
    }
  }
  .reject {
    padding: 10px 12px;
    margin: 12px 0 0;
    color: var(--danger);
    background: color-mix(in srgb, var(--danger) 8%, transparent);
    border-radius: 10px;
  }
}
.owner {
  display: inline-flex;
  gap: 6px;
  align-items: center;
  padding: 2px 8px 2px 4px;
  font: inherit;
  font-size: 13px;
  color: var(--ink-body);
  cursor: pointer;
  background: var(--surface-panel);
  border: 1px solid var(--line-strong);
  border-radius: 8px;
  .av {
    display: grid;
    place-items: center;
    width: 20px;
    height: 20px;
    font-size: 11px;
    font-weight: 700;
    color: var(--brand-700);
    background: var(--brand-100);
    border-radius: 50%;
  }
  .chg {
    margin-left: 4px;
    font-weight: 600;
    color: var(--brand-600);
  }
  &:disabled {
    cursor: default;
  }
  &:not(:disabled):hover {
    border-color: var(--brand-600);
  }
}
.label-act {
  display: inline-flex;
  gap: 6px;
  align-items: center;
  margin-left: auto;
  .el-input-number {
    width: 90px;
  }
}

/* ---- 体 ---- */
.xt-body {
  flex: 1;
  padding: 0 18px 18px;
}
.xt-sec {
  margin-top: 18px;
  h4 {
    margin: 0 0 10px;
    font-size: 13px;
    font-weight: 600;
    color: var(--ink-faint);
    letter-spacing: 0.04em;
  }
}
.photos {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(128px, 1fr));
  gap: 8px;
  :deep(.el-image) {
    aspect-ratio: 1;
    overflow: hidden;
    cursor: zoom-in;
    border: 1px solid var(--line);
    border-radius: 10px;
  }
  :deep(.el-image__inner) {
    width: 100%;
    height: 100%;
  }
}
.say {
  padding: 10px 12px;
  margin: 10px 0 0;
  font-size: 14px;
  line-height: 1.6;
  color: var(--ink-body);
  background: var(--surface-sunken);
  border-radius: 10px;
}
.xt-wait {
  padding: 12px 14px;
  margin: 18px 0 0;
  font-size: 14px;
  color: var(--ink-body);
  background: var(--surface-sunken);
  border-radius: 12px;
  b {
    font-weight: 600;
    color: var(--ink-strong);
  }
}

/* ---- 结论与执行:一条明细一张卡(重复对象),下面是执行时间线 ---- */
.res {
  padding: 12px 14px;
  margin-top: 8px;
  border: 1px solid var(--line);
  border-radius: 12px;
  .rt {
    display: flex;
    flex-wrap: wrap;
    gap: 10px;
    align-items: baseline;
  }
  .rq {
    font-size: 15px;
    font-weight: 700;
    color: var(--ink-strong);
  }
  .rd {
    font-size: 14.5px;
    font-weight: 600;
    color: var(--ink-strong);
  }
  .rm {
    font-size: 13.5px;
    color: var(--ink-muted);
  }
}
.steps {
  padding: 0;
  margin: 10px 0 0 6px;
  list-style: none;
  border-left: 2px solid var(--line);
  li {
    position: relative;
    padding: 3px 0 3px 16px;
    font-size: 13.5px;
    line-height: 1.7;
    color: var(--ink-body);
    b {
      font-weight: 600;
      color: var(--ink-strong);
    }
    &::before {
      position: absolute;
      top: 10px;
      left: -6px;
      width: 10px;
      height: 10px;
      content: "";
      background: var(--surface-panel);
      border: 2px solid var(--line-strong);
      border-radius: 50%;
    }
    &.done::before {
      background: var(--success);
      border-color: var(--success);
    }
    &.now::before {
      background: var(--warning);
      border-color: var(--warning);
    }
    &.warn {
      color: var(--warning);
    }
  }
  .acts,
  .inline-form {
    display: inline-flex;
    gap: 6px;
    align-items: center;
    margin-left: 8px;
    vertical-align: middle;
  }
  .inline-form .el-input {
    width: 140px;
  }
  .receipts {
    display: inline-flex;
    gap: 6px;
    margin-left: 8px;
    vertical-align: middle;
    :deep(.el-image) {
      width: 44px;
      height: 44px;
      overflow: hidden;
      border: 1px solid var(--line);
      border-radius: 8px;
    }
  }
}
.badge {
  display: inline-block;
  padding: 1px 8px;
  font-size: 12.5px;
  font-weight: 600;
  line-height: 1.6;
  color: var(--ink-body);
  white-space: nowrap;
  border: 1px solid var(--line-strong);
  border-radius: 7px;
  &.todo {
    color: var(--warning);
    background: color-mix(in srgb, var(--warning) 10%, transparent);
    border-color: color-mix(in srgb, var(--warning) 45%, transparent);
  }
  &.doing {
    color: var(--brand-600);
    border-color: color-mix(in srgb, var(--brand-600) 40%, transparent);
  }
  &.review {
    color: var(--ink-strong);
  }
  &.done {
    color: var(--success);
    border-color: color-mix(in srgb, var(--success) 40%, transparent);
  }
}

/* ---- 底栏:只说守恒和下一步 ---- */
.xt-foot {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 12px;
  align-items: center;
  padding: 12px 18px;
  margin-top: auto;
  font-size: 13.5px;
  color: var(--ink-muted);
  background: var(--surface-sunken);
  border-top: 1px solid var(--line);
  b {
    font-weight: 600;
    color: var(--ink-strong);
  }
  .grow {
    flex: 1;
  }
  &.ok {
    color: var(--success);
    b {
      color: var(--success);
    }
  }
}
</style>
