<script setup lang="ts">
import { computed } from "vue";
import StepList, { type StepItem } from "@/components/portal/StepList.vue";
import {
  formatQueryTime,
  queryScopeSummary,
  waitingMessage,
  type QueryScope
} from "./queryFeedback";

defineOptions({ name: "StockQueryWaiting" });
const props = defineProps<{
  elapsed: number;
  scope: QueryScope;
  previousSeconds: number | null;
}>();
const message = computed(() => waitingMessage(props.elapsed, props.scope.mode));
const steps: StepItem[] = [
  { key: "sent", title: "已发起查询", status: "done" },
  { key: "waiting", title: "等待查询返回", status: "run" },
  { key: "result", title: "查看结果", status: "wait" }
];
</script>

<template>
  <section class="sc-waiting" aria-busy="true" aria-label="库存查询进行中">
    <div class="sc-waiting-copy">
      <div class="sc-waiting-heading">
        <h3>正在等待查询结果</h3>
        <span class="sc-waiting-time">
          已用 <time>{{ formatQueryTime(elapsed) }}</time>
        </span>
      </div>
      <p class="sc-waiting-scope">{{ queryScopeSummary(scope) }}</p>
      <p class="sc-waiting-message">{{ message }}</p>
      <StepList :steps="steps" class="sc-waiting-steps" />
      <div class="sc-waiting-footer">
        <span>请保留当前页面接收结果，完成后可查看自动保存状态。</span>
        <span v-if="previousSeconds !== null">
          上次取数约 {{ formatQueryTime(previousSeconds) }}，仅供参考
        </span>
      </div>
      <details class="sc-waiting-help">
        <summary>等待说明</summary>
        <p>
          库存与采购物流需要分批核对。本页目前只知道请求尚未返回，不能判断后台具体进行到哪一步。
        </p>
        <p>
          遇到领星限流时会自动等待重试，每次查询累计限流等待最多 3
          分钟；其他处理时间另计，这不是整次查询的截止时间。
        </p>
        <p>刷新、关闭或离开此页面可能中断结果接收；尚未返回的结果无法恢复。</p>
      </details>
    </div>
    <div class="sc-waiting-preview" aria-hidden="true">
      <div class="sc-waiting-preview-head">
        <span>商品</span><span>库存与计划</span>
      </div>
      <div v-for="row in 3" :key="row" class="sc-waiting-preview-row">
        <div class="sc-waiting-photo motion-skeleton" />
        <div class="sc-waiting-lines">
          <div class="sc-waiting-name motion-skeleton" />
          <div class="sc-waiting-sku motion-skeleton" />
        </div>
        <div class="sc-waiting-quantity motion-skeleton" />
      </div>
      <p>查询结果将在这里显示</p>
    </div>
  </section>
</template>

<style scoped lang="scss">
.sc-waiting {
  display: grid;
  grid-template-columns: minmax(360px, 1fr) minmax(320px, 0.9fr);
  gap: 48px;
  align-items: center;
  padding: 32px;
  font-size: var(--text-base);
  color: var(--ink-body);
}

.sc-waiting-heading {
  display: flex;
  flex-wrap: wrap;
  gap: 12px 24px;
  align-items: center;

  h3 {
    margin: 0;
    font-size: var(--text-md);
    font-weight: 600;
    color: var(--ink-strong);
  }
}

.sc-waiting-time {
  color: var(--ink-muted);

  time {
    margin-left: 4px;
    font-family: var(--font-mono);
    font-size: var(--text-md);
    font-weight: 600;
    font-variant-numeric: tabular-nums;
    color: var(--ink-strong);
  }
}

.sc-waiting-scope {
  margin: 10px 0 0;
  line-height: 1.6;
  color: var(--ink-muted);
  overflow-wrap: anywhere;
}

.sc-waiting-message {
  min-height: 48px;
  margin: 16px 0 20px;
  line-height: 1.7;
}

.sc-waiting-steps {
  max-width: 420px;
}

.sc-waiting-footer {
  display: grid;
  gap: 4px;
  margin-top: 20px;
  line-height: 1.6;
  color: var(--ink-muted);
}

.sc-waiting-help {
  margin-top: 12px;

  summary {
    width: fit-content;
    color: var(--ink-muted);
    cursor: pointer;

    &:focus-visible {
      outline: 2px solid var(--brand-600);
      outline-offset: 4px;
      border-radius: var(--radius-control);
    }
  }

  p {
    margin: 10px 0 0;
    line-height: 1.7;
    color: var(--ink-muted);
  }
}

.sc-waiting-preview {
  min-width: 0;
  border-block: 1px solid var(--line);

  > p {
    margin: 16px 0;
    color: var(--ink-muted);
    text-align: center;
  }
}

.sc-waiting-preview-head {
  display: flex;
  justify-content: space-between;
  padding: 14px 0;
  color: var(--ink-muted);
  border-bottom: 1px solid var(--line);
}

.sc-waiting-preview-row {
  display: flex;
  gap: 12px;
  align-items: center;
  padding: 18px 0;
  border-bottom: 1px solid var(--line);
}

.sc-waiting-photo {
  flex-shrink: 0;
  width: 48px;
  height: 48px;
}

.sc-waiting-lines {
  display: grid;
  flex: 1;
  gap: 10px;
  min-width: 0;
}

.sc-waiting-name {
  width: 85%;
  height: 14px;
}

.sc-waiting-sku {
  width: 50%;
  height: 12px;
}

.sc-waiting-quantity {
  width: 64px;
  height: 28px;
}

@media (width <= 1100px) {
  .sc-waiting {
    gap: 24px;
    padding: 24px;
  }
}
</style>
