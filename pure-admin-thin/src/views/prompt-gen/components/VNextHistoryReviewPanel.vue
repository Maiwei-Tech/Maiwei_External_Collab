<script setup lang="ts">
import { computed, onBeforeUnmount, reactive, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import {
  decideVNextHistoryReview,
  deliverVNextHistory,
  drawDevRoleLabel,
  fetchVNextHistoryState,
  loadVNextDeliveryBlob,
  loadVNextHistoryImageBlob,
  submitVNextHistoryFeedback,
  type DrawDevHistoryRow,
  type VNextHistoryAsset,
  type VNextHistoryState
} from "@/api/prompt-gen";

const props = defineProps<{ historyId: number; canEdit: boolean }>();
const emit = defineEmits<{ updated: [row: DrawDevHistoryRow] }>();

type Preview = {
  versionId: string;
  url: string;
  loading: boolean;
  error: string;
};
const state = ref<VNextHistoryState | null>(null);
const loading = ref(false);
const error = ref("");
const selectedId = ref("");
const feedbackText = ref("");
const reviewReason = ref("");
const busyAction = ref("");
const previews = reactive<Record<string, Preview>>({});
let timer: ReturnType<typeof setTimeout> | null = null;
let sequence = 0;
const pendingKeys = new Map<string, { payload: string; key: string }>();

function requestKey(action: string, payload: object): string {
  const fingerprint = JSON.stringify(payload);
  const pending = pendingKeys.get(action);
  if (pending?.payload === fingerprint) return pending.key;
  const key =
    typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
      ? crypto.randomUUID()
      : `vnext-${Date.now()}-${Math.random().toString(16).slice(2)}`;
  pendingKeys.set(action, { payload: fingerprint, key });
  return key;
}

const selected = computed<VNextHistoryAsset | null>(
  () =>
    state.value?.assets.find(asset => asset.asset_id === selectedId.value) ||
    null
);
const pendingIssues = computed(
  () =>
    selected.value?.issues.filter(
      issue => !["resolved", "superseded", "waived"].includes(issue.status)
    ) || []
);

function statusLabel(value: string): string {
  return (
    (
      {
        READY_FOR_REVIEW: "可交付审核",
        PARTIAL_READY: "部分图片待处理",
        RUNNING: "正在生成与复核",
        PLANNING: "正在规划",
        WAITING_USER: "等待补充信息",
        DELIVERED: "正式交付完成",
        FAILED: "任务失败",
        PASSED: "质检通过",
        APPROVED: "人工通过",
        NEEDS_INPUT: "需要反馈",
        REJECTED: "人工驳回",
        STALE: "待重新生成",
        GENERATING: "生成中",
        REVIEWING: "复核中"
      } as Record<string, string>
    )[value] ||
    value ||
    "待处理"
  );
}

function messageOf(e: any): string {
  const detail = e?.response?.data?.detail ?? e?.response?.data;
  return typeof detail === "string"
    ? detail
    : detail?.message || e?.message || "操作失败，请重试";
}

function clearTimer() {
  if (timer) clearTimeout(timer);
  timer = null;
}

function revoke(role: string) {
  const preview = previews[role];
  if (preview?.url) URL.revokeObjectURL(preview.url);
  delete previews[role];
}

function loadPreview(asset: VNextHistoryAsset) {
  const role = asset.asset_id;
  const versionId = asset.version_id;
  if (previews[role]?.versionId === versionId) return;
  revoke(role);
  if (!versionId) return;
  previews[role] = { versionId, url: "", loading: true, error: "" };
  const historyId = props.historyId;
  loadVNextHistoryImageBlob(historyId, role, versionId)
    .then(blob => {
      const url = URL.createObjectURL(blob);
      if (
        historyId !== props.historyId ||
        previews[role]?.versionId !== versionId
      ) {
        URL.revokeObjectURL(url);
        return;
      }
      previews[role].url = url;
      previews[role].loading = false;
    })
    .catch(() => {
      if (previews[role]?.versionId === versionId) {
        previews[role].loading = false;
        previews[role].error = "预览加载失败";
      }
    });
}

async function loadState() {
  clearTimer();
  const current = ++sequence;
  const historyId = props.historyId;
  if (!state.value) loading.value = true;
  try {
    const response: any = await fetchVNextHistoryState(historyId);
    if (current !== sequence || historyId !== props.historyId) return;
    const next = (response?.data ?? response) as VNextHistoryState;
    state.value = next;
    error.value = "";
    const valid = new Set(next.assets.map(asset => asset.asset_id));
    for (const role of Object.keys(previews))
      if (!valid.has(role)) revoke(role);
    for (const asset of next.assets) loadPreview(asset);
    if (!valid.has(selectedId.value))
      selectedId.value = next.assets[0]?.asset_id || "";
    if (next.active) timer = setTimeout(() => void loadState(), 3000);
  } catch (e: any) {
    if (current === sequence) {
      error.value = messageOf(e);
      if (state.value?.active) timer = setTimeout(() => void loadState(), 5000);
    }
  } finally {
    if (current === sequence) loading.value = false;
  }
}

watch(
  () => props.historyId,
  () => {
    sequence += 1;
    clearTimer();
    for (const role of Object.keys(previews)) revoke(role);
    state.value = null;
    selectedId.value = "";
    feedbackText.value = "";
    reviewReason.value = "";
    pendingKeys.clear();
    void loadState();
  },
  { immediate: true }
);

onBeforeUnmount(() => {
  sequence += 1;
  clearTimer();
  for (const role of Object.keys(previews)) revoke(role);
});

function selectAsset(assetId: string) {
  if (selectedId.value === assetId) return;
  selectedId.value = assetId;
  feedbackText.value = "";
  reviewReason.value = "";
}

async function sendFeedback() {
  const asset = selected.value;
  const message = feedbackText.value.trim();
  if (
    !asset ||
    !message ||
    !props.canEdit ||
    busyAction.value ||
    state.value?.active
  )
    return;
  busyAction.value = "feedback";
  try {
    const payload = { asset_id: asset.asset_id, message };
    await submitVNextHistoryFeedback(props.historyId, {
      ...payload,
      request_key: requestKey("feedback", payload)
    });
    pendingKeys.delete("feedback");
    feedbackText.value = "";
    ElMessage.success("反馈已提交，正在续改这张图");
    await loadState();
  } catch (e: any) {
    ElMessage.error(messageOf(e));
  } finally {
    busyAction.value = "";
  }
}

async function decide(decision: "approve" | "reject") {
  const asset = selected.value;
  if (
    !asset?.version_id ||
    !props.canEdit ||
    busyAction.value ||
    state.value?.active
  )
    return;
  const reason =
    reviewReason.value.trim() ||
    (decision === "approve" ? "已人工检查当前版本，确认可以交付" : "");
  if (reason.length < 3) {
    ElMessage.warning("请先填写至少 3 个字的驳回原因");
    return;
  }
  busyAction.value = decision;
  try {
    const payload = {
      asset_id: asset.asset_id,
      version_id: asset.version_id,
      decision,
      reason
    };
    await decideVNextHistoryReview(props.historyId, {
      ...payload,
      request_key: requestKey("review", payload)
    });
    pendingKeys.delete("review");
    reviewReason.value = "";
    ElMessage.success(
      decision === "approve"
        ? "已确认当前版本"
        : "已驳回当前版本，请提交修改反馈"
    );
    await loadState();
  } catch (e: any) {
    ElMessage.error(messageOf(e));
    await loadState();
  } finally {
    busyAction.value = "";
  }
}

async function deliver() {
  if (
    !props.canEdit ||
    busyAction.value ||
    !state.value ||
    (!state.value.can_deliver && !state.value.delivered)
  )
    return;
  busyAction.value = "delivery";
  try {
    const response: any = await deliverVNextHistory(props.historyId);
    const row = (response?.data ?? response) as DrawDevHistoryRow;
    emit("updated", row);
    ElMessage.success(
      `正式交付已同步到历史：${row.images_ok}/${row.images_total} 张`
    );
    await loadState();
  } catch (e: any) {
    ElMessage.error(messageOf(e));
    await loadState();
  } finally {
    busyAction.value = "";
  }
}

async function downloadDelivery() {
  if (!state.value?.delivered || busyAction.value) return;
  busyAction.value = "download";
  try {
    const blob = await loadVNextDeliveryBlob(props.historyId);
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `draw-vnext-${props.historyId}.zip`;
    document.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 30000);
  } catch (e: any) {
    ElMessage.error(messageOf(e));
  } finally {
    busyAction.value = "";
  }
}
</script>

<template>
  <section class="review-panel">
    <header class="review-header">
      <div>
        <h3>vNext 续改与审核</h3>
        <p>
          选择图片查看当前版本。修改意见会在后台续改，完成后可同步正式交付。
        </p>
      </div>
      <button
        type="button"
        class="review-quiet"
        :disabled="loading"
        @click="loadState"
      >
        刷新状态
      </button>
    </header>

    <p v-if="loading && !state" class="review-note">正在读取审核状态…</p>
    <p v-if="error" class="review-error">{{ error }}</p>
    <template v-if="state">
      <div class="review-summary">
        <b>{{ statusLabel(state.status) }}</b>
        <span
          >{{
            state.assets.filter(asset =>
              ["PASSED", "APPROVED"].includes(asset.status)
            ).length
          }}/{{ state.assets.length }} 张已通过</span
        >
        <span v-if="state.active">后台处理中，完成后自动刷新</span>
        <span v-if="state.feedback?.status === 'FAILED'" class="review-error"
          >反馈处理失败：{{ state.feedback.error_code || "请重试" }}</span
        >
      </div>
      <p v-if="state.question" class="review-note">
        待补充信息：{{ state.question }}
      </p>

      <div class="review-grid">
        <button
          v-for="asset in state.assets"
          :key="asset.asset_id"
          type="button"
          class="review-card"
          :class="{ selected: selectedId === asset.asset_id }"
          @click="selectAsset(asset.asset_id)"
        >
          <span class="review-image">
            <img
              v-if="previews[asset.asset_id]?.url"
              :src="previews[asset.asset_id].url"
              :alt="asset.title"
            />
            <span v-else>{{
              previews[asset.asset_id]?.error ||
              (asset.version_id ? "载入中…" : "尚无图片")
            }}</span>
          </span>
          <span class="review-card-line">
            <strong>{{ drawDevRoleLabel(asset.asset_id) }}</strong>
            <small>{{ statusLabel(asset.status) }}</small>
          </span>
          <span class="review-card-version"
            >版本 {{ asset.version_number || "—" }}</span
          >
        </button>
      </div>

      <div v-if="selected" class="review-inspector">
        <div class="review-inspector-head">
          <div>
            <h4>{{ selected.title || drawDevRoleLabel(selected.asset_id) }}</h4>
            <p>
              {{ statusLabel(selected.status) }} · 当前版本
              {{ selected.version_number || "—" }}
            </p>
          </div>
        </div>
        <div class="review-inspector-image">
          <img
            v-if="previews[selected.asset_id]?.url"
            :src="previews[selected.asset_id].url"
            :alt="selected.title"
          />
          <span v-else>{{
            previews[selected.asset_id]?.error || "当前版本图片加载中…"
          }}</span>
        </div>
        <div v-if="selected.issues.length" class="review-issues">
          <div
            v-for="(issue, index) in selected.issues"
            :key="`${selected.version_id}-${index}`"
            class="review-issue"
          >
            <span :class="{ open: pendingIssues.includes(issue) }"
              >{{ issue.severity }} · {{ issue.issue_code }} ·
              {{ issue.status }}</span
            >
            <p>{{ issue.evidence }}</p>
          </div>
        </div>
        <p v-else class="review-note">当前版本没有质检问题。</p>

        <template v-if="canEdit && !state.delivered">
          <label class="review-label" for="vnext-feedback">修改意见</label>
          <textarea
            id="vnext-feedback"
            v-model="feedbackText"
            rows="3"
            maxlength="8000"
            :disabled="state.active || !!busyAction"
            placeholder="例如：主图去掉多余文字，保留原产品配色"
          />
          <button
            type="button"
            class="review-quiet"
            :disabled="!feedbackText.trim() || state.active || !!busyAction"
            @click="sendFeedback"
          >
            提交这张图的修改反馈
          </button>

          <template v-if="selected.version_id">
            <label class="review-label" for="vnext-reason">审核备注</label>
            <textarea
              id="vnext-reason"
              v-model="reviewReason"
              rows="2"
              maxlength="1000"
              :disabled="state.active || !!busyAction"
              placeholder="驳回时请写明原因；通过时可留空"
            />
            <div class="review-actions">
              <button
                type="button"
                class="review-quiet"
                :disabled="state.active || !!busyAction"
                @click="decide('reject')"
              >
                驳回当前版本
              </button>
              <button
                type="button"
                class="review-primary"
                :disabled="
                  state.active || !!busyAction || selected.status === 'APPROVED'
                "
                @click="decide('approve')"
              >
                确认当前版本
              </button>
            </div>
          </template>
        </template>
      </div>

      <div class="review-delivery">
        <span v-if="state.synced"
          >正式交付已同步到下方历史图片，可再次校验同步。</span
        >
        <span v-else-if="state.delivered"
          >正式交付已生成，可以同步到历史。</span
        >
        <span v-else-if="state.can_deliver"
          >全部图片已通过，可以完成正式交付。</span
        >
        <span v-else>待图片通过审核后，可完成正式交付并同步历史。</span>
        <button
          v-if="state.delivered"
          type="button"
          class="review-quiet"
          :disabled="!!busyAction"
          @click="downloadDelivery"
        >
          下载正式交付包
        </button>
        <button
          v-if="canEdit"
          type="button"
          class="review-primary"
          :disabled="(!state.can_deliver && !state.delivered) || !!busyAction"
          @click="deliver"
        >
          {{ state.synced ? "重新校验同步" : "完成交付并同步历史" }}
        </button>
      </div>
    </template>
  </section>
</template>

<style scoped lang="scss">
.review-panel {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: 16px;
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
  background: var(--surface-panel);
}
.review-header {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 12px;
  border-bottom: 1px solid var(--line);
  padding-bottom: 12px;
}
h3,
h4,
p {
  margin: 0;
}
h3 {
  color: var(--ink-strong);
  font-size: 16px;
  font-weight: 600;
}
h4 {
  color: var(--ink-strong);
  font-size: 15px;
  font-weight: 600;
}
.review-header p,
.review-inspector-head p {
  margin-top: 5px;
  color: var(--ink-muted);
  font-size: 14px;
  line-height: 1.45;
}
.review-note,
.review-error {
  color: var(--ink-muted);
  font-size: 14px;
  line-height: 1.5;
}
.review-error {
  color: var(--danger);
}
.review-summary {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 16px;
  align-items: center;
  font-size: 14px;
  color: var(--ink-body);
}
.review-summary b {
  color: var(--ink-strong);
}
.review-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px;
}
.review-card {
  min-width: 0;
  padding: 0;
  text-align: left;
  background: var(--surface-base);
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  overflow: hidden;
  cursor: pointer;
  color: var(--ink-body);
}
.review-card.selected {
  border-color: var(--brand-600);
  box-shadow: inset 0 0 0 1px var(--brand-600);
}
.review-image {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 100%;
  aspect-ratio: 1;
  background: var(--surface-sunken);
  color: var(--ink-muted);
  font-size: 14px;
}
.review-image img {
  width: 100%;
  height: 100%;
  object-fit: contain;
}
.review-card-line {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 3px 8px;
  padding: 7px 8px 0;
  font-size: 13.5px;
}
.review-card-line strong {
  font-weight: 600;
  color: var(--ink-strong);
}
.review-card-line small {
  font-size: 13px;
  color: var(--ink-muted);
}
.review-card-version {
  display: block;
  padding: 3px 8px 8px;
  font-size: 13px;
  color: var(--ink-muted);
}
.review-inspector {
  display: flex;
  flex-direction: column;
  gap: 9px;
  padding-top: 12px;
  border-top: 1px solid var(--line);
}
.review-inspector-image {
  display: flex;
  align-items: center;
  justify-content: center;
  min-height: 240px;
  max-height: 520px;
  background: var(--surface-sunken);
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  color: var(--ink-muted);
  font-size: 14px;
  overflow: hidden;
}
.review-inspector-image img {
  width: 100%;
  height: 100%;
  max-height: 520px;
  object-fit: contain;
}
.review-issues {
  border-top: 1px solid var(--line);
}
.review-issue {
  padding: 8px 0;
  border-bottom: 1px solid var(--line);
  font-size: 14px;
  line-height: 1.45;
  color: var(--ink-body);
}
.review-issue span {
  color: var(--ink-muted);
}
.review-issue span.open {
  color: var(--warning);
}
.review-issue p {
  margin-top: 3px;
  overflow-wrap: anywhere;
}
.review-label {
  color: var(--ink-strong);
  font-size: 14px;
  font-weight: 600;
}
textarea {
  width: 100%;
  min-height: 68px;
  resize: vertical;
  padding: 8px 10px;
  box-sizing: border-box;
  border: 1px solid var(--line-strong);
  border-radius: var(--radius-sm);
  background: var(--surface-base);
  color: var(--ink-strong);
  font: 14px/1.5 var(--font-sans);
}
.review-actions,
.review-delivery {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  flex-wrap: wrap;
  gap: 8px;
}
.review-delivery {
  justify-content: space-between;
  padding-top: 12px;
  border-top: 1px solid var(--line);
  color: var(--ink-body);
  font-size: 14px;
}
.review-primary,
.review-quiet {
  min-height: 34px;
  padding: 6px 12px;
  border-radius: var(--radius-sm);
  font: 500 13.5px var(--font-sans);
  cursor: pointer;
}
.review-primary {
  border: 1px solid var(--brand-600);
  background: var(--brand-600);
  color: white;
}
.review-quiet {
  border: 1px solid var(--line-strong);
  background: var(--surface-base);
  color: var(--ink-body);
}
button:disabled {
  cursor: not-allowed;
  opacity: 0.5;
}
@media (max-width: 680px) {
  .review-panel {
    padding: 12px;
  }
  .review-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .review-header {
    flex-wrap: wrap;
  }
}
</style>
