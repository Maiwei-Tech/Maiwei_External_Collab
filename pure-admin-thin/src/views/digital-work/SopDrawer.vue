<script setup lang="ts">
import { computed } from "vue";
import { MdPreview } from "md-editor-v3";
import "md-editor-v3/lib/preview.css";
import { useDark } from "@pureadmin/utils";
import sop from "../../../../docs/operations/digital-work-sop.md?raw";

const props = defineProps<{ open: boolean }>();
const emit = defineEmits<{ "update:open": [value: boolean] }>();
const visible = computed({
  get: () => props.open,
  set: value => emit("update:open", value)
});
const { isDark } = useDark();
</script>

<template>
  <el-drawer
    v-model="visible"
    title="数字化需求流程 SOP"
    size="min(960px, 100%)"
    class="studio-drawer"
    append-to-body
    destroy-on-close
  >
    <MdPreview
      :model-value="sop"
      :theme="isDark ? 'dark' : 'light'"
      class="markdown-content"
      no-highlight
      no-mermaid
      no-katex
      no-prettier
    />
  </el-drawer>
</template>

<style scoped lang="scss">
.markdown-content {
  --md-bk-color: transparent;
  --md-color: var(--ink-body);
  color: var(--ink-body);
  font-family: inherit;
  font-size: var(--text-base);
  line-height: 1.7;
  overflow-wrap: anywhere;
  :deep(.md-editor-preview-wrapper) {
    padding: 0;
  }
  :deep(p),
  :deep(li),
  :deep(td),
  :deep(th) {
    font-size: var(--text-base);
    color: var(--ink-body);
  }
  :deep(table) {
    display: block;
    max-width: 100%;
    overflow-x: auto;
  }
  :deep(td),
  :deep(th) {
    border-color: var(--line);
  }
  :deep(pre),
  :deep(code) {
    background: var(--surface-panel);
    font-family: var(--font-mono);
  }
  :deep(img) {
    max-width: 100%;
    border: 1px solid var(--line);
    border-radius: var(--radius-md);
  }
}
</style>
