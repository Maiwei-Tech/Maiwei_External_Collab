<script setup lang="ts">
import {
  queryScopeSummary,
  type QueryFailure,
  type QueryScope
} from "./queryFeedback";

defineOptions({ name: "StockQueryFeedback" });
defineProps<{
  feedback: QueryFailure;
  scope: QueryScope | null;
  canRetry: boolean;
}>();
defineEmits<{ retry: [] }>();
</script>

<template>
  <section class="sc-query-feedback" aria-label="查询反馈">
    <span class="sc-query-feedback-icon" aria-hidden="true">
      <IconifyIconOffline icon="ph/warning" />
    </span>
    <div class="sc-query-feedback-copy">
      <h3>{{ feedback.title }}</h3>
      <p>{{ feedback.description }}</p>
      <p class="sc-query-feedback-guidance">{{ feedback.guidance }}</p>
      <p v-if="scope" class="sc-query-feedback-scope">
        {{ queryScopeSummary(scope) }}
      </p>
      <el-button
        v-if="feedback.allowRetry && canRetry"
        class="studio-ghost"
        @click="$emit('retry')"
      >
        重新查询
      </el-button>
    </div>
  </section>
</template>

<style scoped lang="scss">
.sc-query-feedback {
  display: flex;
  gap: 16px;
  align-items: flex-start;
  max-width: 840px;
  padding: 32px;
  margin: 0 auto;
  font-size: var(--text-base);
  line-height: 1.7;
  color: var(--ink-body);
}

.sc-query-feedback-icon {
  display: grid;
  flex-shrink: 0;
  place-items: center;
  width: 40px;
  height: 40px;
  font-size: var(--text-xl);
  color: var(--warning-ink);
  background: var(--warning-bg);
  border-radius: var(--radius-control);
}

.sc-query-feedback-copy {
  min-width: 0;
  overflow-wrap: anywhere;

  h3 {
    margin: 0;
    font-size: var(--text-md);
    font-weight: 600;
    color: var(--ink-strong);
  }

  p {
    margin: 10px 0 0;
  }

  .el-button {
    margin-top: 16px;
  }
}

.sc-query-feedback-guidance,
.sc-query-feedback-scope {
  color: var(--ink-muted);
}
</style>
