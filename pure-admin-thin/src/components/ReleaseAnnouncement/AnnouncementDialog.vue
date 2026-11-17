<script setup lang="ts">
import { computed, nextTick, ref, useId } from "vue";
import { MdPreview, type ExposePreviewParam } from "md-editor-v3";
import { usePublicMarkdownImages } from "@/composables/usePublicMarkdownImages";
import "md-editor-v3/lib/preview.css";
import { useDark } from "@pureadmin/utils";
import type { Announcement } from "@/api/portal";
import "./markdown";

const props = defineProps<{
  modelValue: boolean;
  announcement: Partial<Announcement> | null;
  preview?: boolean;
}>();
const emit = defineEmits<{
  "update:modelValue": [value: boolean];
  close: [];
}>();
const visible = computed({
  get: () => props.modelValue,
  set: value => emit("update:modelValue", value)
});
const { isDark } = useDark();
const previewId = `announcement-reader-${useId()}`;
const heading = ref<HTMLElement>();
const markdownPreview = ref<ExposePreviewParam>();
const localMarkdownImageHtml = usePublicMarkdownImages(() => props.announcement?.content || "", () => markdownPreview.value?.rerender());
const dateText = computed(() => {
  const date = props.announcement?.publish_at || props.announcement?.created_at;
  return date ? new Date(date).toLocaleDateString("zh-CN") : "";
});

function focusHeading() {
  nextTick(() => heading.value?.focus({ preventScroll: true }));
}
</script>

<template>
  <el-dialog
    v-model="visible"
    class="ra-dialog"
    width="880px"
    align-center
    append-to-body
    destroy-on-close
    :close-on-click-modal="false"
    @opened="focusHeading"
    @close="emit('close')"
  >
    <template #header="{ titleId }">
      <div class="ra-head">
        <span class="ra-mark" aria-hidden="true">
          <IconifyIconOffline icon="ri/rocket-2-line" />
        </span>
        <div class="ra-head-text">
          <h2 :id="titleId" ref="heading" class="ra-title" tabindex="-1">
            {{ announcement?.title || "公告预览" }}
          </h2>
          <div v-if="announcement?.version || dateText" class="ra-meta">
            <span v-if="announcement?.version" class="ra-ver">{{
              announcement.version
            }}</span>
            <span v-if="dateText">{{ dateText }}</span>
          </div>
        </div>
      </div>
    </template>

    <MdPreview
      ref="markdownPreview"
      :id="previewId"
      class="announcement-markdown"
      :model-value="announcement?.content || '暂无公告内容。'"
      :sanitize="localMarkdownImageHtml"
      :theme="isDark ? 'dark' : 'light'"
      no-highlight
      no-mermaid
      no-katex
      no-echarts
    />

    <template #footer>
      <div class="ra-footer">
        <span v-if="preview" class="ra-preview-hint"
          >仅预览，不会发布或标记已读</span
        >
        <el-button class="studio-primary" @click="visible = false">
          {{ preview ? "关闭预览" : "我知道了" }}
        </el-button>
      </div>
    </template>
  </el-dialog>
</template>

<style scoped lang="scss">
@use "./markdown" as announcement;
.ra-head {
  display: flex;
  gap: 12px;
  align-items: flex-start;
}
.ra-mark {
  display: grid;
  flex: 0 0 auto;
  place-items: center;
  width: 40px;
  height: 40px;
  font-size: var(--text-xl);
  color: var(--brand-600);
  background: color-mix(in srgb, var(--brand-600) 12%, var(--surface-panel));
  border-radius: var(--radius-card);
}
.ra-head-text {
  min-width: 0;
}
.ra-title {
  margin: 0;
  font-size: var(--text-lg);
  font-weight: 600;
  line-height: 1.5;
  color: var(--ink-strong);
  overflow-wrap: anywhere;
  outline: none;
}
.ra-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: center;
  margin-top: 6px;
  font-size: var(--text-reading);
  color: var(--ink-muted);
}
.ra-ver {
  padding: 1px 8px;
  font-family: var(--font-mono);
  background: var(--surface-sunken);
  border: 1px solid var(--line);
  border-radius: var(--radius-pill);
}
.ra-footer {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  align-items: center;
  justify-content: flex-end;
}
.ra-preview-hint {
  margin-right: auto;
  font-size: var(--text-reading);
  color: var(--ink-muted);
}
.announcement-markdown {
  --md-bk-color: transparent;
  --md-color: var(--ink-body);

  min-width: 0;
  font-family: var(--font-sans);
  color: var(--ink-body);
  background: transparent;

  :deep(.md-editor-preview-wrapper) {
    padding: 0;
  }
  :deep(.md-editor-preview) {
    @include announcement.content;
  }
}
</style>

<style lang="scss">
@use "@/style/studio-mixins" as studio;

.ra-dialog.el-dialog {
  @include studio.card-strong;

  display: flex;
  flex-direction: column;
  max-width: calc(100vw - 48px);
  max-height: calc(100dvh - 48px);
  padding: 0;
  overflow: hidden;

  .el-dialog__header {
    flex: 0 0 auto;
    margin: 0;
    padding: 24px 56px 20px 24px;
    border-bottom: 1px solid var(--line);
  }
  .el-dialog__body {
    min-height: 0;
    padding: 24px;
    overflow-y: auto;
    overscroll-behavior: contain;
  }
  .el-dialog__footer {
    flex: 0 0 auto;
    padding: 16px 24px;
    border-top: 1px solid var(--line);
  }
}
@media (width <= 640px) {
  // 覆盖 index.scss 的窄屏弹窗 !important，保留公告自身的留白和关闭按钮空间。
  .el-overlay-dialog .ra-dialog.el-dialog {
    width: calc(100vw - 16px) !important;
    max-width: calc(100vw - 16px) !important;
    max-height: calc(100dvh - 16px);
    margin: 8px auto !important;

    .el-dialog__header {
      padding: 16px 44px 16px 16px !important;
    }
    .el-dialog__body,
    .el-dialog__footer {
      padding: 16px !important;
    }

    .el-button {
      min-height: 44px;
    }
  }
}
</style>
