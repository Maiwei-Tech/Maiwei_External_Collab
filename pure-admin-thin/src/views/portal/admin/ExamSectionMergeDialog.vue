<script setup lang="ts">
import { computed, ref, watch } from "vue";
import {
  adminSectionsApi,
  type ExamSection,
  type ExamSectionMergeResult
} from "@/api/exam";
import { apiErrorInfo } from "./examAdminErrors";
import {
  buildSectionMergePayload,
  runSectionMergeFlow,
  sectionMergeError,
  sectionMergePreview
} from "./examSectionMerge";

const props = defineProps<{
  open: boolean;
  paperId: number | null;
  sections: ExamSection[];
  onMerged: (result: ExamSectionMergeResult) => Promise<void>;
}>();
const emit = defineEmits<{
  "update:open": [value: boolean];
}>();

const selectedIds = ref<number[]>([]);
const label = ref("");
const submitting = ref(false);
const submitError = ref("");
const mergedResult = ref<ExamSectionMergeResult | null>(null);
const preview = computed(() =>
  sectionMergePreview(props.sections, selectedIds.value)
);
const validationError = computed(() =>
  sectionMergeError(selectedIds.value, label.value)
);

function resetForm() {
  selectedIds.value = [];
  label.value = "";
  submitError.value = "";
  mergedResult.value = null;
}

function closeDialog() {
  if (!submitting.value) emit("update:open", false);
}

async function submitMerge() {
  submitError.value = validationError.value;
  if (submitError.value || props.paperId == null) return;

  submitting.value = true;
  const outcome = await runSectionMergeFlow(async () => {
    const response: any = await adminSectionsApi.merge(
      props.paperId as number,
      buildSectionMergePayload(selectedIds.value, label.value)
    );
    return (response.data ?? response) as ExamSectionMergeResult;
  }, props.onMerged);
  if (outcome.ok === true) {
    emit("update:open", false);
  } else if (outcome.phase === "refresh") {
    mergedResult.value = outcome.result;
    submitError.value = "合并已成功，但刷新失败，请重新加载";
  } else {
    submitError.value = apiErrorInfo(outcome.error, "合并失败").message;
  }
  submitting.value = false;
}

async function retryRefresh() {
  if (!mergedResult.value) return;
  submitting.value = true;
  const outcome = await runSectionMergeFlow(
    async () => mergedResult.value as ExamSectionMergeResult,
    props.onMerged
  );
  if (outcome.ok === true) {
    emit("update:open", false);
  } else {
    submitError.value = "合并已成功，但刷新失败，请重新加载";
  }
  submitting.value = false;
}

watch(
  () => props.open,
  open => {
    if (!open) resetForm();
  }
);
</script>

<template>
  <el-dialog
    :model-value="open"
    title="合并题组"
    width="520px"
    :close-on-click-modal="false"
    :close-on-press-escape="!submitting"
    :show-close="!submitting"
    class="section-merge-dialog"
    @close="closeDialog"
  >
    <div class="section-merge-body">
      <div class="section-merge-field">
        <label id="section-merge-selection-label" class="section-merge-label"
          >选择要合并的题组</label
        >
        <el-checkbox-group
          v-model="selectedIds"
          class="section-merge-options"
          aria-labelledby="section-merge-selection-label"
          :disabled="submitting || !!mergedResult"
        >
          <el-checkbox
            v-for="section in sections"
            :key="section.id"
            :value="section.id"
          >
            <span class="section-merge-option-label">{{ section.label }}</span>
            <span class="section-merge-option-count"
              >{{ section.total_question_count }} 道题</span
            >
          </el-checkbox>
        </el-checkbox-group>
      </div>

      <div class="section-merge-field">
        <label class="section-merge-label" for="section-merge-label"
          >合并后的题组名称</label
        >
        <el-input
          id="section-merge-label"
          v-model="label"
          maxlength="120"
          placeholder="请输入题组名称"
          :disabled="submitting || !!mergedResult"
        />
      </div>

      <p class="section-merge-preview">
        将合并 {{ preview.sectionCount }} 个题组 · 共
        {{ preview.questionCount }} 道题
      </p>
      <p v-if="submitError" class="section-merge-error" role="alert">
        {{ submitError }}
      </p>
    </div>

    <template #footer>
      <div class="section-merge-footer">
        <el-button :disabled="submitting" @click="closeDialog">取消</el-button>
        <el-button
          type="primary"
          :loading="submitting"
          @click="mergedResult ? retryRefresh() : submitMerge()"
        >
          {{ mergedResult ? "重新加载" : "确认合并" }}
        </el-button>
      </div>
    </template>
  </el-dialog>
</template>

<style scoped lang="scss">
.section-merge-body {
  display: flex;
  flex-direction: column;
  gap: 18px;
}

.section-merge-field {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.section-merge-label,
.section-merge-preview,
.section-merge-error,
.section-merge-option-label,
.section-merge-option-count {
  font-size: 14px;
}

.section-merge-label {
  color: var(--ink-strong);
  font-weight: 600;
}

.section-merge-options {
  display: grid;
  gap: 8px;
}

.section-merge-options :deep(.el-checkbox) {
  width: 100%;
  height: auto;
  margin-right: 0;
  padding: 11px 12px;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: var(--surface-panel);
}

.section-merge-options :deep(.el-checkbox__label) {
  display: flex;
  flex: 1;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  color: var(--ink-strong);
}

.section-merge-options :deep(.el-checkbox.is-checked) {
  border-color: var(--brand-600);
}

.section-merge-option-label {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.section-merge-option-count {
  flex-shrink: 0;
  color: var(--ink-muted);
}

.section-merge-field :deep(.el-input__wrapper) {
  min-height: 40px;
  background: var(--surface-panel);
  box-shadow: 0 0 0 1px var(--line) inset;
}

.section-merge-field :deep(.el-input__inner) {
  font-size: 14px;
  color: var(--ink-strong);
}

.section-merge-preview {
  margin: 0;
  color: var(--ink-muted);
}

.section-merge-error {
  margin: -8px 0 0;
  color: var(--danger);
}

.section-merge-footer {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
}
</style>
