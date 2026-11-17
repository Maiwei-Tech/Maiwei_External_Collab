<script setup lang="ts">
import { computed } from "vue";

const props = defineProps<{
  requester: string;
  ready: boolean;
  content: string;
  confirmed: boolean;
  busy: boolean;
  rating: number;
  link: string;
}>();
const emit = defineEmits<{
  "update:content": [value: string];
  "update:confirmed": [value: boolean];
  "update:rating": [value: number];
  "update:link": [value: string];
  submit: [outcome: "accepted" | "rework" | "comment"];
}>();
const opinion = computed({
  get: () => props.content,
  set: value => emit("update:content", value)
});
const approval = computed({
  get: () => props.confirmed,
  set: value => emit("update:confirmed", value)
});
const score = computed({
  get: () => props.rating,
  set: value => emit("update:rating", value)
});
const reference = computed({
  get: () => props.link,
  set: value => emit("update:link", value)
});
function submitAccepted() {
  if (props.busy || !props.ready || !props.confirmed || !props.content.trim())
    return;
  emit("submit", "accepted");
}
</script>

<template>
  <section class="requester-acceptance" aria-label="需求人验收确认">
    <h3>需求人验收 · {{ requester }}</h3>
    <p>先查看交付截图并核对实际结果，再填写验收意见并明确认可。</p>
    <p v-if="!ready" class="acceptance-missing" role="status">
      尚未提供有效交付截图，请开发人补齐后再验收；仍可保存反馈或退回补充。
    </p>
    <el-form label-position="top" :disabled="busy" @submit.prevent>
      <el-form-item label="实测结果 / 需要改进的问题" required>
        <el-input
          v-model="opinion"
          type="textarea"
          :rows="3"
          maxlength="10000"
          placeholder="例如：已核对供应商交付和质检明细，筛选与导出结果符合要求；或写明复现步骤和问题"
        />
      </el-form-item>
      <el-checkbox v-model="approval" class="approval-check">
        我已核对实际结果，并认可本轮交付符合需求和验收标准
      </el-checkbox>
      <p class="approval-note">通过后记录你的姓名、时间和验收意见。</p>
      <div class="acceptance-actions">
        <el-button
          class="studio-primary"
          :loading="busy"
          :disabled="busy || !ready || !confirmed || !content.trim()"
          @click="submitAccepted"
          >认可并验收通过</el-button
        >
        <el-button
          class="studio-ghost"
          :disabled="busy || !content.trim()"
          @click="emit('submit', 'rework')"
          >退回开发补充 / 返工</el-button
        >
        <el-button
          text
          :disabled="busy || !content.trim()"
          @click="emit('submit', 'comment')"
          >保存反馈，继续核对</el-button
        >
      </div>
      <el-collapse class="optional-feedback">
        <el-collapse-item title="补充评价与参考链接（选填）" name="reference">
          <el-form-item label="满意度（选填）"
            ><el-rate v-model="score" clearable
          /></el-form-item>
          <el-form-item label="相关文档 / 录屏链接"
            ><el-input
              v-model="reference"
              maxlength="2000"
              placeholder="https://…"
          /></el-form-item>
        </el-collapse-item>
      </el-collapse>
    </el-form>
  </section>
</template>

<style scoped lang="scss">
.requester-acceptance {
  padding: 20px 0;
  font-size: var(--text-reading);
  color: var(--ink-body);
  border-bottom: 1px solid var(--line);

  h3 {
    margin: 0;
    font-size: var(--text-md);
    color: var(--ink-strong);
  }

  p {
    margin: 8px 0 16px;
    line-height: 1.7;
  }
}

.approval-check {
  align-items: flex-start;
  height: auto;

  :deep(.el-checkbox__label) {
    font-size: var(--text-reading);
    line-height: 1.7;
    white-space: normal;
  }

  :deep(.el-checkbox__input) {
    margin-top: 4px;
  }
}

.approval-note {
  color: var(--ink-muted);
}

.acceptance-missing {
  color: var(--warning-ink);
}

.acceptance-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;

  :deep(.el-button + .el-button) {
    margin-left: 0;
  }
}

.optional-feedback {
  margin-top: 16px;
}
</style>
