<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from "vue";
import { useUserStoreHook } from "@/store/modules/user";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import {
  getResupplyLogistics,
  getResupplyLogisticsRequest,
  saveResupplyLogistics,
  type ResupplyLogisticsAction,
  type ResupplyLogisticsContext,
  type ResupplyLogisticsRequest,
  type ResupplyShipment,
  type ResupplyShipmentValues
} from "@/api/warehouse-exception";
import {
  blankLogisticsDraft,
  clearPendingLogistics,
  logisticsQuantity,
  logisticsUuid,
  persistPendingLogistics,
  readPendingLogistics,
  type PendingLogistics
} from "./resupplyLogistics";

const props = defineProps<{ resolutionId: number }>();
const emit = defineEmits<{ (e: "refresh"): void }>();
const user = useUserStoreHook();
const context = ref<ResupplyLogisticsContext | null>(null);
const loading = ref(false);
const message = ref("");
const error = ref("");
const storageError = ref(false);
const pending = ref<PendingLogistics | null>(null);
const phase = ref<"idle" | "saving" | "unknown" | "notfound" | "unsent">(
  "idle"
);
const editor = ref<number | null | undefined>(undefined);
const draft = ref(blankLogisticsDraft());
let generation = 0;
const active = computed(
  () => context.value?.rows.filter(row => !row.cancelled) || []
);
const cancelled = computed(
  () => context.value?.rows.filter(row => row.cancelled) || []
);
const frozen = computed(
  () => loading.value || !!pending.value || storageError.value
);
function unwrap<T>(response: T): T {
  return (response as any).data ?? response;
}
function failure(e: any, fallback: string) {
  return e?.response?.data?.detail || e?.message || fallback;
}
function restorePending() {
  const c = context.value;
  if (!c) return;
  try {
    pending.value = readPendingLogistics(
      sessionStorage,
      c.current_user.id,
      props.resolutionId
    );
    storageError.value = false;
    if (pending.value) {
      const b = pending.value.body;
      editor.value =
        b.action === "create"
          ? null
          : ["correct"].includes(b.action)
            ? b.shipment_id
            : undefined;
      draft.value = {
        tracking_no: b.tracking_no || "",
        note: b.note || "",
        quantity: b.quantity == null ? "" : String(b.quantity)
      };
      phase.value = "unknown";
      message.value = "保留了上次操作，请先核对结果，暂不另存一条。";
    }
  } catch (e) {
    storageError.value = true;
    error.value = failure(
      e,
      "暂时无法读取本机操作记录，请恢复浏览器存储后重试"
    );
  }
}
async function load() {
  const token = ++generation,
    id = props.resolutionId;
  const previousUser = context.value?.current_user.id;
  loading.value = true;
  error.value = "";
  try {
    const c = unwrap(await getResupplyLogistics(id));
    if (token !== generation) return;
    if (previousUser && previousUser !== c.current_user.id) {
      pending.value = null;
      editor.value = undefined;
      draft.value = blankLogisticsDraft();
      message.value = "已切换账号；原账号未决操作仍保留，请切回原账号核对。";
    }
    context.value = c;
    if (!pending.value) restorePending();
  } catch (e: any) {
    if (token !== generation) return;
    error.value = failure(e, "补发物流暂时读取失败，请重试");
    if ([401, 403].includes(e?.response?.status)) {
      context.value = null;
      pending.value = null;
      editor.value = undefined;
      draft.value = blankLogisticsDraft();
    }
  } finally {
    if (token === generation) loading.value = false;
  }
}
function start(row?: ResupplyShipment) {
  if (frozen.value || editor.value !== undefined || !context.value?.can_write)
    return;
  editor.value = row?.id ?? null;
  draft.value = row
    ? {
        tracking_no: row.tracking_no || "",
        note: row.note || "",
        quantity: row.quantity == null ? "" : String(row.quantity)
      }
    : blankLogisticsDraft();
  error.value = "";
  message.value = "";
}
function store(p: PendingLogistics | null, c = context.value) {
  if (!c) throw new Error("请先重新读取原意见");
  if (!p) {
    if (pending.value) clearPendingLogistics(sessionStorage, pending.value);
    return;
  }
  persistPendingLogistics(
    sessionStorage,
    c.current_user.id,
    props.resolutionId,
    p
  );
}
async function resolved(p: PendingLogistics, token: number) {
  try {
    clearPendingLogistics(sessionStorage, p);
  } catch {
    if (token === generation) {
      storageError.value = true;
      phase.value = "unknown";
      error.value = "结果已保存，但本机操作记录暂未清除；请恢复存储后再核对。";
    }
    return;
  }
  if (token !== generation) return;
  pending.value = null;
  editor.value = undefined;
  draft.value = blankLogisticsDraft();
  phase.value = "idle";
  message.value = "物流资料已保存；不代表已发货、已收货或质检通过。";
  await load();
  if (context.value?.resolution.id === p.resolution_id) emit("refresh");
}
async function send() {
  const p = pending.value;
  if (
    !p ||
    !context.value?.can_write ||
    phase.value === "saving" ||
    loading.value ||
    storageError.value
  )
    return;
  const token = generation;
  phase.value = "saving";
  error.value = "";
  try {
    await saveResupplyLogistics(p.resolution_id, p.body);
    await resolved(p, token);
  } catch (e: any) {
    if (token !== generation) return;
    const status = e?.response?.status;
    if (status && status < 500 && ![408, 409, 429].includes(status)) {
      try {
        store(null);
        pending.value = null;
        phase.value = "idle";
      } catch {
        storageError.value = true;
        phase.value = "unknown";
      }
      error.value = failure(e, "本次未保存，填写内容保留");
    } else {
      if (status === 409) {
        p.conflict = true;
        try {
          store(p);
        } catch {
          storageError.value = true;
        }
      }
      phase.value = "unknown";
      error.value = failure(e, "保存结果暂时不明确，原内容已保留");
      message.value = "先核对上次结果，暂不更改内容或另建一票。";
    }
  }
}
async function action(kind: ResupplyLogisticsAction, row?: ResupplyShipment) {
  const c = context.value;
  if (!c?.can_write || frozen.value) return;
  if (["cancel", "restore"].includes(kind) && editor.value !== undefined)
    return;
  error.value = "";
  let body: ResupplyLogisticsRequest;
  try {
    body = {
      request_id: logisticsUuid(),
      expected_revision: c.revision,
      action: kind
    };
    if (kind !== "create")
      body.shipment_id = row?.id ?? editor.value ?? undefined;
    if (["create", "correct"].includes(kind)) {
      body.tracking_no = draft.value.tracking_no.trim() || null;
      body.note = draft.value.note.trim() || null;
      body.quantity = logisticsQuantity(draft.value.quantity);
    }
  } catch (e) {
    error.value = failure(e, "请核对填写内容");
    return;
  }
  pending.value = {
    user_id: c.current_user.id,
    resolution_id: props.resolutionId,
    body,
    conflict: false
  };
  try {
    store(pending.value);
    storageError.value = false;
  } catch {
    storageError.value = true;
    phase.value = "unsent";
    error.value = "本机未能保留本次操作，尚未提交；请恢复浏览器存储后重试。";
    return;
  }
  await send();
}
async function lookup() {
  const p = pending.value;
  if (!p || loading.value || phase.value === "saving" || storageError.value)
    return;
  const token = generation;
  phase.value = "saving";
  error.value = "";
  try {
    const response = unwrap(
      await getResupplyLogisticsRequest(p.resolution_id, p.body.request_id)
    );
    if (token !== generation) return;
    if (response.found) await resolved(p, token);
    else {
      phase.value = "notfound";
      message.value = p.conflict
        ? "上次未查到已保存结果，请重新读取当前记录，填写内容仍保留。"
        : "尚未查到已保存结果，可按原内容重试；不要另建一票。";
    }
  } catch (e) {
    if (token === generation) {
      phase.value = "unknown";
      error.value = failure(e, "暂时无法核对，请保留原操作稍后再试");
    }
  }
}
async function reread() {
  const p = pending.value;
  if (!p?.conflict || phase.value !== "notfound") return;
  const token = generation;
  loading.value = true;
  error.value = "";
  try {
    const c = unwrap(await getResupplyLogistics(p.resolution_id));
    if (token !== generation) return;
    if (c.current_user.id !== p.user_id) {
      error.value = "账号已变化，请切回原账号核对上次操作。";
      return;
    }
    store(null, c);
    context.value = c;
    pending.value = null;
    phase.value = "idle";
    message.value = "已读取当前记录，填写内容仍保留；核对后再保存。";
  } catch (e) {
    if (token === generation)
      error.value = failure(e, "读取失败，原填写内容仍保留");
  } finally {
    if (token === generation) loading.value = false;
  }
}
async function retryStorage() {
  error.value = "";
  if (pending.value) {
    try {
      store(pending.value);
      storageError.value = false;
    } catch {
      error.value = "本机存储仍不可用，原操作保留，尚未重发。";
      return;
    }
    if (phase.value === "unsent") await send();
  } else restorePending();
}
function time(value?: string | null) {
  return value ? value.replace("T", " ").slice(0, 16) : "时间未记录";
}
function values(v: (ResupplyShipmentValues & { cancelled: boolean }) | null) {
  if (!v) return "原无此票记录";
  return `${v.tracking_no || "单号待提供"} · ${v.note || "说明未填"} · 本票安排补发${v.quantity == null ? "数量未记录" : `${v.quantity} 个采购单位`}${v.cancelled ? " · 已取消这票记录" : ""}`;
}
watch(
  () => [props.resolutionId, user.username],
  () => {
    generation++;
    context.value = null;
    pending.value = null;
    editor.value = undefined;
    draft.value = blankLogisticsDraft();
    phase.value = "idle";
    message.value = "";
    error.value = "";
    storageError.value = false;
    void load();
  },
  { immediate: true }
);
onBeforeUnmount(() => {
  generation++;
});
</script>

<template>
  <section
    class="resupply-logistics"
    aria-label="补发物流"
    :aria-busy="loading"
  >
    <div class="rl-heading">
      <h5>补发物流</h5>
      <el-button
        v-if="context?.can_write"
        class="studio-ghost"
        :disabled="frozen || editor !== undefined"
        data-action="new"
        @click="start()"
        >新增一票</el-button
      >
    </div>
    <p class="rl-note">
      单号、说明和数量均可留空。这里只记录物流资料，不表示已发货、已到货或质检通过。
    </p>
    <p v-if="context?.resolution.exception_status === '已关闭'" class="rl-note">
      原异常已关闭，本次只补物流事实，不重开原单。
    </p>
    <p v-if="error" class="rl-error" role="alert">{{ error }}</p>
    <p v-if="message" class="rl-note" role="status">{{ message }}</p>
    <el-button
      v-if="!context && !loading"
      class="studio-ghost"
      data-action="reload"
      @click="load"
      >重新读取</el-button
    >
    <el-button
      v-if="storageError"
      class="studio-ghost"
      data-action="storage"
      @click="retryStorage"
      >重新检测并保留操作</el-button
    >
    <div v-if="pending && !storageError" class="rl-actions">
      <el-button
        class="studio-ghost"
        :disabled="phase === 'saving' || loading"
        data-action="lookup"
        @click="lookup"
        >核对上次结果</el-button
      >
      <el-button
        v-if="phase === 'notfound' && !pending.conflict"
        class="studio-primary"
        data-action="retry"
        @click="send"
        >按原内容重试</el-button
      >
      <el-button
        v-if="phase === 'notfound' && pending.conflict"
        class="studio-ghost"
        data-action="reread"
        @click="reread"
        >重新读取，保留填写</el-button
      >
    </div>
    <template v-if="context">
      <p v-if="!context.can_write" class="rl-note">
        {{
          context.read_only_reason ||
          "当前仅可查看物流资料，由异常负责人或管理员补录。"
        }}
      </p>
      <p v-if="context.managed" class="rl-note">
        以下为本条补发物流资料；先到货的实物仍保留原收货记录。本次保存不自动补挂或推进原货品。
      </p>
      <details v-if="context.legacy_reference.value" class="rl-history">
        <summary>旧记录参考</summary>
        <p>{{ context.legacy_reference.label }}</p>
        <p>{{ context.legacy_reference.value }}</p>
      </details>
      <p v-for="warning in context.warnings" :key="warning" class="rl-error">
        {{ warning }}
      </p>
      <div
        v-for="row in active"
        :key="row.id"
        class="rl-row"
        :data-shipment-id="row.id"
      >
        <b>{{ row.tracking_no || "单号待提供" }}</b>
        <p>补发说明：{{ row.note || "未填写" }}</p>
        <p>
          本票安排补发：{{
            row.quantity == null ? "数量未记录" : `${row.quantity} 个采购单位`
          }}
        </p>
        <p class="rl-note">
          记录人 {{ row.updated_by.name || "未记录" }} ·
          {{ time(row.updated_at) }}
        </p>
        <div v-if="context.can_write" class="rl-actions">
          <el-button
            class="studio-ghost"
            :disabled="frozen || editor !== undefined"
            data-action="correct"
            @click="start(row)"
            >更正</el-button
          ><el-button
            class="studio-ghost"
            :disabled="frozen || editor !== undefined"
            data-action="cancel"
            @click="action('cancel', row)"
            >取消这票记录</el-button
          >
        </div>
      </div>
      <p v-if="!context.rows.length && !loading" class="rl-note">
        尚未补录独立物流资料；没有单号可稍后再填。
      </p>
      <fieldset
        v-if="editor !== undefined"
        :disabled="frozen || !context.can_write"
        class="rl-form"
      >
        <legend>{{ editor === null ? "新增一票" : "更正这票物流" }}</legend>
        <label
          >真实快递单号（选填）<el-input
            v-model="draft.tracking_no"
            data-field="tracking"
            placeholder="有真实号码再填；补发安排请写在说明里"
        /></label>
        <label
          >补发说明（选填）<el-input
            v-model="draft.note"
            data-field="note"
            placeholder="例如：供应商说下次采购补发"
        /></label>
        <label
          >本票安排补发（选填）<el-input
            v-model="draft.quantity"
            data-field="quantity"
            inputmode="numeric"
            placeholder="原采购单位的正整数；未知留空"
        /></label>
        <p class="rl-note">
          这是本票计划量，不能当作实收或已检数量。多票记录不增加原异常数量。
        </p>
        <div class="rl-actions">
          <el-button
            class="studio-primary"
            :disabled="frozen || !context.can_write"
            data-action="save"
            @click="action(editor === null ? 'create' : 'correct')"
            >保存物流资料</el-button
          ><el-button
            class="studio-ghost"
            :disabled="frozen"
            data-action="close"
            @click="editor = undefined"
            >取消编辑</el-button
          >
        </div>
      </fieldset>
      <details v-if="cancelled.length" class="rl-history">
        <summary>已取消的物流记录（{{ cancelled.length }}）</summary>
        <div v-for="row in cancelled" :key="row.id" class="rl-row">
          <StatusBadge tone="neutral">已取消这票记录</StatusBadge>
          <p>
            {{ row.tracking_no || "单号待提供" }} · {{ row.note || "说明未填" }}
          </p>
          <p>
            本票安排补发：{{
              row.quantity == null ? "数量未记录" : `${row.quantity} 个采购单位`
            }}
          </p>
          <el-button
            v-if="context.can_write"
            class="studio-ghost"
            :disabled="frozen || editor !== undefined"
            data-action="restore"
            @click="action('restore', row)"
            >恢复原记录</el-button
          >
        </div>
      </details>
      <p v-if="cancelled.length" class="rl-note">
        取消仅停用这票物流资料，原收货、质检和库存记录保留。
      </p>
      <details v-if="context.history.length" class="rl-history">
        <summary>查看物流更正记录</summary>
        <ol>
          <li v-for="event in context.history" :key="event.id">
            <b>{{
              {
                create: "补录物流",
                correct: "更正物流",
                cancel: "取消这票记录",
                restore: "恢复原记录"
              }[event.action]
            }}</b>
            <p>{{ values(event.before) }} → {{ values(event.after) }}</p>
            <p class="rl-note">
              记录人 {{ event.actor.name || "未记录" }} · {{ time(event.at) }}
            </p>
          </li>
        </ol>
      </details>
      <p v-if="context.truncated" class="rl-error">
        本次物流记录未全部读出，请联系负责人核对，不能按当前行数判断全部安排。
      </p>
    </template>
  </section>
</template>

<style scoped>
.resupply-logistics {
  margin: 16px 0;
  padding: 16px 0;
  border-top: 1px solid var(--line);
  font-size: var(--text-base);
  line-height: 1.65;
  overflow-wrap: anywhere;
  min-width: 0;
}
.rl-heading {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}
.rl-heading h5 {
  margin: 0;
  font-size: var(--text-base);
  color: var(--ink-strong);
}
.rl-note {
  color: var(--ink-muted);
}
.rl-error {
  color: var(--warning-ink);
}
.rl-actions {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}
.resupply-logistics :deep(.el-button) {
  min-height: 44px;
  margin: 0;
  font-size: var(--text-base);
}
.rl-row {
  padding: 12px 0;
  border-bottom: 1px solid var(--line);
}
.rl-row p,
.rl-history p {
  margin: 4px 0;
}
.rl-form {
  margin: 16px 0;
  padding: 12px 0;
  border: 0;
  border-top: 1px solid var(--line);
  min-width: 0;
}
.rl-form legend {
  color: var(--ink-strong);
  font-weight: 600;
}
.rl-form label {
  display: block;
  margin: 12px 0;
  font-size: var(--text-base);
}
.rl-form :deep(.el-input) {
  margin-top: 6px;
  font-size: var(--text-base);
  width: 100%;
  min-width: 0;
}
.rl-form :deep(.el-input__wrapper) {
  min-height: 44px;
}
.rl-history {
  padding: 8px 0;
}
.rl-history summary {
  min-height: 44px;
  display: flex;
  align-items: center;
  cursor: pointer;
}
.rl-history ol {
  list-style: none;
  margin: 0;
  padding: 0;
}
.rl-history li {
  padding: 12px 0;
  border-bottom: 1px solid var(--line);
}
@media (max-width: 640px) {
  .rl-actions {
    align-items: stretch;
  }
  .rl-actions :deep(.el-button) {
    max-width: 100%;
    white-space: normal;
  }
  .rl-heading {
    align-items: flex-start;
  }
}
</style>
