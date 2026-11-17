<script setup lang="ts">
import { onBeforeUnmount, ref, watch } from "vue";
import { Delete, Plus } from "@element-plus/icons-vue";
import type { UploadFile, UploadInstance } from "element-plus";
import { returnImageError } from "./return-images";

const props = defineProps<{
  modelValue: boolean;
  sku?: string;
  busy: boolean;
  blocked: boolean;
  error: string;
  artworkStyle?: boolean;
}>();
const emit = defineEmits<{
  "update:modelValue": [value: boolean];
  submit: [value: { reason: string; files: File[] }];
}>();
const reason = ref("");
const validation = ref("");
const images = ref<{ id: number; file: File; url: string }[]>([]);
const picker = ref<UploadInstance>();
const input = ref<{ focus: () => void }>();
let nextId = 0;

function clear() {
  images.value.forEach(image => URL.revokeObjectURL(image.url));
  images.value = [];
  reason.value = "";
  validation.value = "";
}
watch(() => props.modelValue, clear);
onBeforeUnmount(clear);
function add(files: File[]) {
  if (props.busy || props.blocked) return;
  validation.value = returnImageError(files, images.value.length);
  if (validation.value) return;
  images.value.push(
    ...files.map(file => ({
      id: ++nextId,
      file,
      url: URL.createObjectURL(file)
    }))
  );
}
function select(file: UploadFile) {
  if (file.raw) add([file.raw]);
  if (file.url) URL.revokeObjectURL(file.url);
  picker.value?.clearFiles();
}
function paste(event: ClipboardEvent) {
  const files = Array.from(event.clipboardData?.files || []);
  if (!files.length) return;
  event.preventDefault();
  add(files);
}
function remove(id: number) {
  if (props.busy || props.blocked) return;
  const image = images.value.find(item => item.id === id);
  if (image) URL.revokeObjectURL(image.url);
  images.value = images.value.filter(item => item.id !== id);
  validation.value = "";
}
function close() {
  if (!props.busy) emit("update:modelValue", false);
}
function submit() {
  if (props.busy || props.blocked) return;
  if (
    (!reason.value.trim() && !images.value.length) ||
    reason.value.length > 2000
  ) {
    validation.value = "请填写退回说明或添加截图，说明最多 2000 字";
    return;
  }
  validation.value = "";
  emit("submit", {
    reason: reason.value.trim(),
    files: images.value.map(image => image.file)
  });
}
</script>

<template>
  <el-dialog
    :model-value="modelValue"
    title="退回开发补充需求"
    width="min(560px, calc(100vw - 32px))"
    class="sc-dialog"
    :class="{ 'sc-artwork-dialog': artworkStyle }"
    append-to-body
    destroy-on-close
    :close-on-click-modal="false"
    :close-on-press-escape="!busy"
    :show-close="!busy"
    @update:model-value="close"
    @opened="input?.focus()"
  >
    <div class="return-form" @paste="paste">
      <span class="return-sku">{{ sku }}</span>
      <el-input
        ref="input"
        v-model="reason"
        aria-label="退回说明"
        type="textarea"
        placeholder="退回说明"
        :rows="4"
        :maxlength="2000"
        show-word-limit
        :disabled="busy || blocked"
      />
      <div class="return-toolbar">
        <span>附图 {{ images.length }} / 6 · 每张 ≤ 5MB</span>
      </div>
      <div class="return-images" aria-label="待提交附图">
        <div v-for="image in images" :key="image.id" class="return-image">
          <el-image
            :src="image.url"
            :alt="image.file.name"
            fit="contain"
            :preview-src-list="images.map(item => item.url)"
            :initial-index="images.indexOf(image)"
            preview-teleported
          />
          <el-tooltip content="移除图片"
            ><el-button
              :icon="Delete"
              :disabled="busy || blocked"
              :aria-label="`移除图片 ${image.file.name}`"
              @click="remove(image.id)"
          /></el-tooltip>
        </div>
        <el-upload
          ref="picker"
          :auto-upload="false"
          :show-file-list="false"
          list-type="picture-card"
          multiple
          accept="image/png,image/jpeg,image/webp"
          :disabled="busy || blocked || images.length >= 6"
          :on-change="select"
          aria-label="添加图片"
        >
          <el-tooltip content="添加图片"
            ><el-icon><Plus /></el-icon
          ></el-tooltip>
        </el-upload>
      </div>
      <el-alert
        v-if="validation || error"
        :title="validation || error"
        type="error"
        :closable="false"
        show-icon
      />
      <el-alert
        v-if="blocked"
        title="提交结果需核对，请关闭弹窗后刷新详情，不要重复提交。"
        type="warning"
        :closable="false"
      />
    </div>
    <template #footer>
      <div class="return-footer">
        <el-button :disabled="busy" @click="close">取消</el-button>
        <el-button
          type="primary"
          :loading="busy"
          :disabled="blocked || (!reason.trim() && !images.length)"
          @click="submit"
          >确认退回</el-button
        >
      </div>
    </template>
  </el-dialog>
</template>

<style scoped>
.return-form {
  display: grid;
  gap: 16px;
  max-height: 65vh;
  overflow-y: auto;
  color: var(--ink);
  font-size: var(--text-base);
}
.return-sku {
  color: var(--ink-muted);
  font-family: var(--font-mono);
}
.return-toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.return-footer {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}
.return-images {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.return-images :deep(.el-upload--picture-card) {
  width: 96px;
  height: 96px;
  border: 1px dashed var(--line);
  border-radius: var(--radius-md);
  background: var(--surface-sunken);
}
.return-image {
  position: relative;
  min-width: 0;
  width: 96px;
  height: 96px;
  aspect-ratio: 1;
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
  overflow: hidden;
  background: var(--surface-base);
}
.return-image .el-image {
  width: 100%;
  height: 100%;
}
.return-image .el-button {
  position: absolute;
  top: 4px;
  right: 4px;
  padding: 8px;
}
</style>
