<script setup lang="ts">
import { nextTick, onBeforeUnmount, ref, watch } from "vue";
import { ElMessage, type InputInstance } from "element-plus";
import { useResizeObserver } from "@vueuse/core";
import { useClipboard } from "@/composables/useClipboard";
import {
  latestPreviewScript,
  latestTaskScript,
  previewNegotiationScript,
  taskNegotiationScript,
  type ScriptContext,
  type NegotiationScript
} from "@/api/purchase-collaboration";
const props = defineProps<{
  context: ScriptContext;
  task?: { id: string; version: number };
  readonly?: boolean;
  closed?: boolean;
  previewParams?: Record<string, any>;
}>();
const emit = defineEmits<{
  draft: [value: NegotiationScript | null];
  busy: [value: boolean];
}>();
const result = ref<NegotiationScript>();
const section = ref<HTMLElement>();
const scriptInput = ref<InputInstance>();
let lastWidth = 0;
useResizeObserver(section, entries => {
  const width = entries[0]?.contentRect.width;
  if (!width || width === lastWidth) return;
  lastWidth = width;
  nextTick(() => scriptInput.value?.resizeTextarea());
});
const { copy: copyText } = useClipboard();
const busy = ref(false),
  reading = ref(false),
  error = ref("");
let epoch = 0;
const newRequestId = () =>
  typeof crypto.randomUUID === "function"
    ? crypto.randomUUID()
    : `${Date.now().toString(36)}_${Math.random().toString(36).slice(2)}_${Math.random().toString(36).slice(2)}`;
let requestId = newRequestId();
function failure(e: any) {
  return typeof e?.response?.data?.detail === "string"
    ? e.response.data.detail
    : "话术读取或生成失败，请稍后重试；已有内容保留";
}
watch(
  () => JSON.stringify([props.context, props.task?.id, props.previewParams]),
  async () => {
    const token = ++epoch;
    result.value = undefined;
    error.value = "";
    busy.value = false;
    emit("busy", false);
    emit("draft", null);
    requestId = newRequestId();
    if (props.readonly && !props.task) return;
    reading.value = true;
    emit("busy", true);
    try {
      const data = props.task
        ? await latestTaskScript(props.task.id, props.previewParams)
        : await latestPreviewScript({
            ...props.context,
            request_id: requestId
          });
      if (token !== epoch) return;
      result.value = data.item || undefined;
      emit("draft", data.item);
    } catch (e) {
      if (token === epoch) error.value = failure(e);
    } finally {
      if (token === epoch) {
        reading.value = false;
        emit("busy", false);
      }
    }
  },
  { immediate: true }
);
async function generate() {
  if (props.readonly || props.closed || busy.value || reading.value) return;
  const token = epoch;
  busy.value = true;
  emit("busy", true);
  error.value = "";
  try {
    const data = props.task
      ? await taskNegotiationScript(props.task.id, {
          version: props.task.version,
          request_id: requestId
        })
      : await previewNegotiationScript({
          ...props.context,
          request_id: requestId
        });
    if (token !== epoch) return;
    requestId = newRequestId();
    if (data.status !== "ready") {
      error.value = data.message || "本次话术生成未成功，已有内容保留，可重试";
      return;
    }
    result.value = data;
    emit("draft", data);
  } catch (e) {
    if (token === epoch) error.value = failure(e);
  } finally {
    if (token === epoch) {
      busy.value = false;
      emit("busy", false);
    }
  }
}
async function copy() {
  const value = result.value?.text || "";
  const message = "议价话术已复制，请核对后自行发送给供应商";
  if (window.isSecureContext && navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(value);
      ElMessage.success(message);
      return;
    } catch {
      /* Use the existing portal fallback for LAN HTTP/background tabs. */
    }
  }
  copyText(value, message, "复制失败，可选中话术文字手动复制");
}
onBeforeUnmount(() => {
  epoch++;
  emit("busy", false);
});
</script>
<template>
  <section ref="section" class="smart-script" aria-label="智能议价话术">
    <div class="script-heading">
      <strong>智能议价话术</strong>
      <el-button
        class="studio-primary"
        :loading="busy"
        :disabled="readonly || closed || reading"
        @click="generate"
      >
        {{
          busy ? "DeepSeek生成中…" : result ? "重新生成话术" : "智能生成话术"
        }}
      </el-button>
    </div>
    <p v-if="reading" class="muted" role="status">正在读取已保存的话术…</p>
    <p v-else-if="!result" class="muted">
      结合本商品及当前供方的历史量价、本次拟询价条件生成，不会自动发送。
    </p>
    <el-alert
      v-if="error"
      :title="error"
      type="warning"
      :closable="false"
      show-icon
    />
    <template v-if="result?.text">
      <el-input
        ref="scriptInput"
        :model-value="result.text"
        type="textarea"
        :autosize="{ minRows: 4, maxRows: 10 }"
        readonly
        resize="none"
        aria-label="生成的议价话术"
      />
      <div class="script-footer">
        <span class="muted"
          >{{ result.model }} ·
          {{ result.generated_at?.replace("T", " ").slice(0, 16) }}</span
        >
        <el-button class="studio-ghost negotiation-action" @click="copy"
          >复制话术</el-button
        >
      </div>
      <p class="muted">
        生成时依据：{{ result.basis?.start }} 至 {{ result.basis?.end }} ·
        当前供方历史采购。
        {{
          task
            ? "生成版已随本轮议价保存，可下次继续查看。"
            : "仅本人可见的生成草稿；确认发起后随本轮议价保存。"
        }}请核对价格、单位和适用条件后使用。
      </p>
    </template>
    <p v-if="readonly" class="muted">当前为只读视角，可查看已有话术。</p>
    <p v-else-if="closed" class="muted">本轮议价已结束，保留历史话术。</p>
  </section>
</template>
<style scoped>
.smart-script {
  border-top: 1px solid var(--line);
  margin-top: 16px;
  padding-top: 16px;
  font-size: var(--text-reading);
}
.script-heading,
.script-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}
.smart-script :deep(.el-textarea) {
  margin-top: 12px;
}
.muted {
  color: var(--ink-muted);
  margin: 8px 0;
  line-height: 1.6;
  overflow-wrap: anywhere;
}
</style>
