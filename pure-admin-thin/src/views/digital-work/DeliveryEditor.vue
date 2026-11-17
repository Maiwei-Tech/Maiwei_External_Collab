<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from "vue";
import {
  ElMessage,
  genFileId,
  type UploadFile,
  type UploadFiles,
  type UploadInstance,
  type UploadRawFile,
  type UploadUserFile
} from "element-plus";
import {
  uploadDeliveryScreenshots,
  type DemandAttachment,
  type DeliveryEvidence
} from "@/api/digital-work";
import DeliveryScreenshots from "./DeliveryScreenshots.vue";
import {
  clipboardScreenshotFiles,
  DELIVERY_SCREENSHOT_MAX_BYTES,
  DELIVERY_SCREENSHOT_MAX_FILES,
  deliveryEntryHref,
  deliveryScreenshotFileError,
  deliveryScreenshotUsage,
  isVerifiedScreenshot
} from "./deliveryEvidence";
import { errorText } from "./constants";

const props = defineProps<{
  modelValue: DeliveryEvidence;
  demandId: number;
  attachments: DemandAttachment[];
  disabled?: boolean;
}>();
const emit = defineEmits<{
  "update:modelValue": [value: DeliveryEvidence];
  uploaded: [files: DemandAttachment[]];
  uploading: [value: boolean];
}>();
const localFiles = ref<UploadUserFile[]>([]);
const screenshotUpload = ref<UploadInstance>();
const uploadedFiles = ref<DemandAttachment[]>([]);
const uploading = ref(false);
const uploadError = ref("");
const previewUrl = ref("");
const objectUrls = new Set<string>();
const blocked = computed(() => props.disabled || uploading.value);
const allFiles = computed(() => {
  const files = new Map(props.attachments.map(file => [file.id, file]));
  uploadedFiles.value.forEach(file => files.set(file.id, file));
  return [...files.values()];
});
const imageFiles = computed(() =>
  allFiles.value.filter(
    file =>
      isVerifiedScreenshot(file) ||
      /\.(png|jpe?g|webp|gif)$/i.test(file.filename)
  )
);
const verifiedFiles = computed(() =>
  imageFiles.value.filter(
    file =>
      isVerifiedScreenshot(file) &&
      props.modelValue.screenshot_ids.includes(file.id)
  )
);
const savedUsage = computed(() => deliveryScreenshotUsage(allFiles.value));
const usage = computed(() =>
  deliveryScreenshotUsage(allFiles.value, localFiles.value)
);
const remaining = computed(() =>
  Math.max(0, DELIVERY_SCREENSHOT_MAX_FILES - savedUsage.value.count)
);
const availableCount = computed(() =>
  Math.max(0, DELIVERY_SCREENSHOT_MAX_FILES - usage.value.count)
);
const capacityHint = computed(() => {
  const megabytes = (bytes: number) => (bytes / 1024 / 1024).toFixed(1);
  return `已上传 ${savedUsage.value.count} 张，待上传 ${localFiles.value.length} 张；共 ${usage.value.count}/10 张、${megabytes(usage.value.bytes)}/30MB。还可选择 ${availableCount.value} 张、${megabytes(Math.max(0, DELIVERY_SCREENSHOT_MAX_BYTES - usage.value.bytes))}MB。`;
});
const entryError = computed(() =>
  props.modelValue.entry_url.trim() &&
  !deliveryEntryHref(props.modelValue.entry_url)
    ? "请使用 HTTP(S) 链接或以 / 开头的门户路径"
    : ""
);

function update(patch: Partial<DeliveryEvidence>) {
  emit("update:modelValue", { ...props.modelValue, ...patch });
}

function toggleImage(id: number, selected: boolean) {
  const ids = props.modelValue.screenshot_ids.filter(value => value !== id);
  update({ screenshot_ids: selected ? [...ids, id] : ids });
}

function dropLocalFiles() {
  objectUrls.forEach(url => URL.revokeObjectURL(url));
  objectUrls.clear();
  localFiles.value = [];
  closePreview();
}

function closePreview() {
  if (previewUrl.value) URL.revokeObjectURL(previewUrl.value);
  previewUrl.value = "";
}

function previewFile(file: UploadFile) {
  closePreview();
  if (file.raw) previewUrl.value = URL.createObjectURL(file.raw);
}

function fileChanged(file: UploadFile, files: UploadFiles) {
  if (file.url) objectUrls.add(file.url);
  if (!file.raw) return;
  const error = deliveryScreenshotFileError(
    file.raw,
    deliveryScreenshotUsage(
      allFiles.value,
      files.filter(item => item.uid !== file.uid)
    )
  );
  if (error) {
    ElMessage.warning(error);
    localFiles.value = localFiles.value.filter(item => item.uid !== file.uid);
    // 同时更新 Upload 内部队列，避免同一次多选把前一张被拒图片带回来。
    if (screenshotUpload.value) void screenshotUpload.value.handleRemove(file);
    else fileRemoved(file);
  } else {
    uploadError.value = "";
  }
}

function fileRemoved(file: UploadFile | UploadUserFile) {
  closePreview();
  if (!file.url) return;
  URL.revokeObjectURL(file.url);
  objectUrls.delete(file.url);
}

async function pasteScreenshots(event: ClipboardEvent) {
  if (blocked.value || event.defaultPrevented) return;
  const target = event.target;
  if (
    target instanceof HTMLElement &&
    target.closest(
      'input, textarea, [contenteditable]:not([contenteditable="false"])'
    )
  ) {
    return;
  }
  const files = clipboardScreenshotFiles(event.clipboardData);
  if (!files.length) return;
  event.preventDefault();
  if (!screenshotUpload.value) {
    ElMessage.warning("交付截图已达 10 张，请从已上传的图片中选择");
    return;
  }
  const demandId = props.demandId;
  for (const file of files) {
    if (demandId !== props.demandId || blocked.value) return;
    const raw = Object.assign(file, { uid: genFileId() }) as UploadRawFile;
    screenshotUpload.value?.handleStart(raw);
    // 每张都走 fileChanged；等本地队列同步后再校验下一张的剩余容量。
    await nextTick();
  }
}

async function upload() {
  const files = localFiles.value.flatMap(file => (file.raw ? [file.raw] : []));
  if (!files.length || blocked.value) return;
  if (usage.value.count > DELIVERY_SCREENSHOT_MAX_FILES) {
    uploadError.value = "交付截图最多 10 张，请减少待上传图片";
    return;
  }
  if (usage.value.bytes > DELIVERY_SCREENSHOT_MAX_BYTES) {
    uploadError.value = "交付截图合计不能超过 30MB，请减少截图或压缩后上传";
    return;
  }
  uploading.value = true;
  emit("uploading", true);
  uploadError.value = "";
  const demandId = props.demandId;
  try {
    const saved = await uploadDeliveryScreenshots(demandId, files);
    if (demandId !== props.demandId) return;
    uploadedFiles.value.push(...saved);
    update({
      screenshot_ids: [
        ...new Set([
          ...props.modelValue.screenshot_ids,
          ...saved.map(file => file.id)
        ])
      ]
    });
    dropLocalFiles();
    emit("uploaded", saved);
    ElMessage.success("截图已上传并选入本次交付");
  } catch (error) {
    if (demandId === props.demandId) uploadError.value = errorText(error);
  } finally {
    uploading.value = false;
    emit("uploading", false);
  }
}

watch(
  () => props.demandId,
  () => {
    dropLocalFiles();
    uploadedFiles.value = [];
    uploadError.value = "";
  }
);
onBeforeUnmount(dropLocalFiles);
defineExpose({ hasPendingFiles: () => localFiles.value.length > 0 });
</script>

<template>
  <div class="delivery-editor">
    <el-form label-position="top" :disabled="blocked">
      <el-form-item
        label="功能页面入口（选填）"
        :error="entryError || undefined"
      >
        <el-input
          :model-value="modelValue.entry_url"
          placeholder="有页面时填写链接或门户路径；无页面的项目可留空"
          maxlength="2000"
          @update:model-value="update({ entry_url: $event })"
        />
      </el-form-item>
      <el-form-item label="打开与使用说明（选填）">
        <el-input
          :model-value="modelValue.entry_note"
          type="textarea"
          :rows="2"
          placeholder="例如：进入供应商管理，选择供应商，点击「交付与质量」"
          maxlength="3000"
          @update:model-value="update({ entry_note: $event })"
        />
      </el-form-item>
      <div
        class="delivery-editor__section delivery-editor__screenshots"
        :tabindex="blocked ? -1 : 0"
        role="group"
        aria-label="必填交付截图，点击此区域后可按 Ctrl+V 粘贴截图"
        @paste="pasteScreenshots"
      >
        <strong
          >交付截图 <span class="delivery-editor__required">*</span></strong
        >
        <p class="delivery-editor__hint">
          至少提供一张已实现页面或实际运行结果截图。点击此区域后按 Ctrl+V
          粘贴，或选择图片；每张最多 10MB，截图独立计量。
        </p>
        <p class="delivery-editor__capacity" aria-live="polite">
          {{ capacityHint }}
        </p>
        <div v-if="imageFiles.length" class="delivery-editor__saved">
          <el-checkbox
            v-for="file in imageFiles"
            :key="file.id"
            :model-value="modelValue.screenshot_ids.includes(file.id)"
            :disabled="blocked"
            @update:model-value="toggleImage(file.id, !!$event)"
            >{{ file.filename }}</el-checkbox
          >
        </div>
        <DeliveryScreenshots
          v-if="verifiedFiles.length"
          :demand-id="demandId"
          :screenshots="verifiedFiles"
        />
        <el-upload
          v-if="remaining || localFiles.length"
          ref="screenshotUpload"
          v-model:file-list="localFiles"
          class="delivery-editor__upload"
          :class="{ 'delivery-editor__upload--full': !availableCount }"
          :auto-upload="false"
          list-type="picture-card"
          accept=".png,.jpg,.jpeg,.webp,.gif"
          :limit="remaining"
          :disabled="blocked"
          :on-change="fileChanged"
          :on-remove="fileRemoved"
          :on-preview="previewFile"
          :on-exceed="
            () => ElMessage.warning(`当前还可选择 ${availableCount} 张截图`)
          "
          ><span>选择截图</span></el-upload
        >
        <p v-else class="delivery-editor__hint">
          交付截图已达 10 张，请从已上传的图片中选择。
        </p>
        <div v-if="localFiles.length" class="delivery-editor__upload-action">
          <el-button
            class="studio-ghost"
            :loading="uploading"
            :disabled="!!disabled"
            @click="upload"
            >上传所选截图</el-button
          >
          <span>上传成功后才会随交付提交</span>
        </div>
        <p v-if="uploadError" class="delivery-editor__error" role="alert">
          {{ uploadError }}
        </p>
      </div>
    </el-form>
    <el-image-viewer
      v-if="previewUrl"
      :url-list="[previewUrl]"
      teleported
      hide-on-click-modal
      @close="closePreview"
    />
  </div>
</template>

<style scoped lang="scss">
.delivery-editor {
  font-size: var(--text-base);
  line-height: 1.7;
  color: var(--ink-body);

  :deep(.el-form-item__label),
  :deep(.el-checkbox__label) {
    font-size: var(--text-reading);
  }

  :deep(.el-upload--picture-card),
  :deep(.el-upload-list--picture-card .el-upload-list__item) {
    width: 96px;
    height: 96px;
    border-radius: var(--radius-control);
  }

  :deep(.el-upload--picture-card) {
    font-size: var(--text-reading);
    color: var(--ink-muted);
    background: var(--surface-sunken);
    border: 1px dashed var(--line);
  }
}

.delivery-editor__section {
  padding: 16px 0;
  border-top: 1px solid var(--line);
}

.delivery-editor__screenshots:focus-visible {
  outline: 2px solid var(--brand-600);
  outline-offset: 4px;
}

.delivery-editor__capacity {
  margin: 0 0 12px;
  font-size: var(--text-reading);
  color: var(--ink-body);
}

.delivery-editor__error,
.delivery-editor__required {
  color: var(--danger-ink);
}

.delivery-editor__hint,
.delivery-editor__upload-action span {
  margin: 6px 0 12px;
  font-size: var(--text-reading);
  color: var(--ink-muted);
}

.delivery-editor__saved {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  margin-bottom: 12px;

  :deep(.el-checkbox) {
    max-width: 100%;
    height: auto;
    min-height: 32px;
    margin-right: 0;
  }

  :deep(.el-checkbox__label) {
    overflow-wrap: anywhere;
    white-space: normal;
  }
}

.delivery-editor__upload {
  margin-top: 12px;
}

.delivery-editor__upload--full :deep(.el-upload--picture-card) {
  display: none;
}

.delivery-editor__upload-action {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 12px;
  align-items: center;
}
</style>
