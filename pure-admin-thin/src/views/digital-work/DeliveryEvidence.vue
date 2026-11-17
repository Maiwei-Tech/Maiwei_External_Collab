<script setup lang="ts">
import { computed } from "vue";
import type { DemandDelivery } from "@/api/digital-work";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import DeliveryScreenshots from "./DeliveryScreenshots.vue";
import {
  deliveryEntryHref,
  isCompleteDeliveryTest,
  isVerifiedScreenshot
} from "./deliveryEvidence";
import { formatTime } from "./constants";

const props = defineProps<{
  demandId: number;
  delivery?: DemandDelivery | null;
}>();
const href = computed(() => deliveryEntryHref(props.delivery?.entry_url || ""));
const screenshots = computed(() =>
  (props.delivery?.screenshots || []).filter(isVerifiedScreenshot)
);
const tests = computed(() => props.delivery?.tests || []);
</script>

<template>
  <section class="delivery-evidence" aria-label="开发交付截图">
    <div class="delivery-evidence__heading">
      <strong>开发人交付</strong>
      <span v-if="delivery"
        >{{ delivery.author_name }} ·
        {{ formatTime(delivery.created_at) }}</span
      >
    </div>
    <p v-if="!delivery" class="delivery-evidence__missing">
      尚无本轮开发交付记录，请开发人补充交付截图后再验收。
    </p>
    <template v-if="delivery">
      <div
        v-if="delivery.entry_url || delivery.entry_note"
        class="delivery-evidence__entry"
      >
        <strong>验收页面入口</strong>
        <a v-if="href" :href="href" target="_blank" rel="noopener noreferrer"
          >打开功能页面 →</a
        >
        <p v-if="delivery.entry_url" class="delivery-evidence__path">
          {{ delivery.entry_url }}
        </p>
        <p v-if="delivery.entry_note" class="delivery-evidence__note">
          {{ delivery.entry_note }}
        </p>
      </div>
    </template>
    <div class="delivery-evidence__screenshots">
      <strong>交付截图 · {{ screenshots.length }} 张</strong>
      <DeliveryScreenshots
        v-if="screenshots.length"
        :demand-id="demandId"
        :screenshots="screenshots"
      />
      <p v-else class="delivery-evidence__missing">
        缺少交付截图，请开发人补充已实现页面或实际运行结果的截图。
      </p>
    </div>
    <el-collapse
      v-if="tests.length"
      :key="demandId"
      class="delivery-evidence__history"
    >
      <el-collapse-item
        :title="`历史测试记录 · ${tests.length} 条`"
        name="tests"
      >
        <article
          v-for="(test, index) in tests"
          :key="index"
          class="delivery-test"
        >
          <div class="delivery-test__heading">
            <strong
              >{{ index + 1 }}.
              {{ test.scenario.trim() || "未填写测试场景" }}</strong
            >
            <StatusBadge
              :tone="
                !isCompleteDeliveryTest(test)
                  ? 'warning'
                  : test.result === 'passed'
                    ? 'success'
                    : 'danger'
              "
            >
              {{
                !isCompleteDeliveryTest(test)
                  ? "测试记录不完整"
                  : test.result === "passed"
                    ? "测试通过"
                    : "测试未通过"
              }}
            </StatusBadge>
          </div>
          <dl>
            <dt>操作步骤</dt>
            <dd>{{ test.steps.trim() || "未记录" }}</dd>
            <dt>预期结果</dt>
            <dd>{{ test.expected.trim() || "未记录" }}</dd>
            <dt>实际结果</dt>
            <dd>{{ test.actual.trim() || "未记录" }}</dd>
          </dl>
        </article>
      </el-collapse-item>
    </el-collapse>
  </section>
</template>

<style scoped lang="scss">
.delivery-evidence {
  font-size: var(--text-base);
  line-height: 1.7;
  color: var(--ink-body);
}

.delivery-evidence__heading,
.delivery-test__heading {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 16px;
  align-items: center;
  justify-content: space-between;
}

.delivery-evidence__heading {
  margin-bottom: 16px;

  > strong {
    margin: 0;
    font-size: var(--text-md);
    font-weight: 600;
    color: var(--ink-strong);
  }

  span {
    font-size: var(--text-reading);
    color: var(--ink-muted);
  }
}

.delivery-evidence__entry,
.delivery-evidence__screenshots {
  padding-bottom: 16px;
  margin-bottom: 16px;
  border-bottom: 1px solid var(--line);

  > strong {
    display: block;
    margin-bottom: 8px;
    color: var(--ink-strong);
  }
}

.delivery-evidence__entry a {
  color: var(--brand-ink);
  text-decoration: underline;
  text-underline-offset: 3px;
}

.delivery-evidence__path,
.delivery-evidence__note {
  margin: 6px 0 0;
  overflow-wrap: anywhere;
  white-space: pre-wrap;
}

.delivery-evidence__path {
  color: var(--ink-muted);
}

.delivery-evidence__missing {
  margin: 0;
  color: var(--warning-ink);
}

.delivery-test {
  padding: 12px 0;
  border-bottom: 1px solid var(--line);

  &:last-child {
    padding-bottom: 0;
    border-bottom: 0;
  }

  dl {
    display: grid;
    grid-template-columns: 80px minmax(0, 1fr);
    gap: 8px 12px;
    margin: 12px 0 0;
  }

  dt {
    color: var(--ink-muted);
  }

  dd {
    margin: 0;
    overflow-wrap: anywhere;
    white-space: pre-wrap;
  }
}

@media (width <= 640px) {
  .delivery-test dl {
    grid-template-columns: minmax(0, 1fr);
    gap: 4px;
  }
}
</style>
