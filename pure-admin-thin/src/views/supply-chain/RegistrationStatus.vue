<script setup lang="ts">
import { computed } from "vue";
import { useNow } from "@vueuse/core";
import { Refresh } from "@element-plus/icons-vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import type { TaskDetail } from "@/api/supply-chain";

const props = defineProps<{
  job: NonNullable<TaskDetail["registration"]>;
  disabled: boolean;
  readOnly: boolean;
}>();
defineEmits<{
  retry: [];
  refresh: [];
  clearIntent: [];
  correct: [];
  skipRisk: [];
  directRegister: [];
  referenceReview: [];
}>();
const labels: Record<string, string> = {
  queued: "等待自动录入",
  waiting: "等组合子品先录入",
  running: "正在录入",
  retry_wait: "等待自动重试",
  blocked: "需复核资料",
  conflict: "资料冲突",
  verification_required: "外部结果待核验",
  failed: "已转原运营待处理",
  completed: "录入完成",
  cancelled: "已取消",
  awaiting_integration: "历史记录待确认录入"
};
const stepLabels: Record<string, string> = {
  pending: "待处理",
  passed: "已完成",
  not_applicable: "不适用",
  waiting: "等待中",
  insufficient_sample: "样本不足",
  unavailable_continued: "检查异常，已跳过并继续",
  manually_skipped: "人工跳过",
  pending_leader_review: "待组长复核",
  approved_by_leader: "组长已批准",
  failed: "未完成"
};
// 通过之后不是立刻录入,要隔一段时间(默认 1 小时)。不写出来运营会以为点完就进领星了。
const now = useNow({ interval: 30_000 });
const schedule = computed(() => {
  if (!props.job.start_at) return null;
  const at = new Date(props.job.start_at);
  if (Number.isNaN(at.getTime())) return null;
  const two = (value: number) => String(value).padStart(2, "0");
  const clock = `${two(at.getMonth() + 1)}-${two(at.getDate())} ${two(at.getHours())}:${two(at.getMinutes())}`;
  return {
    clock,
    minutes: Math.ceil((at.getTime() - now.value.getTime()) / 60000)
  };
});
const tone = computed(() =>
  props.job.status === "completed"
    ? "success"
    : ["queued", "waiting", "running", "cancelled"].includes(props.job.status)
      ? "info"
      : "warning"
);
</script>

<template>
  <section class="sc-section" aria-label="领星自动录入">
    <NoticeBar
      v-if="job.status === 'queued' && schedule && !job.direct_registration"
      class="sc-registration-delay"
      tone="warning"
      title="等待自动录入，领星尚未录入"
    >
      <span class="sc-registration-schedule">
        <span class="sc-registration-schedule-time">
          <span>预计开始校验和录入</span>
          <strong>{{ schedule.clock }}</strong>
        </span>
        <strong class="sc-registration-countdown">
          {{
            schedule.minutes > 0
              ? `约 ${schedule.minutes} 分钟后开始`
              : "已到预计时间，等待开始"
          }}
        </strong>
      </span>
      <span class="sc-registration-delay-note">
        <template v-if="job.entry_mode !== 'direct'">
          审核通过后默认延迟1小时，再开始校验和录入。
          <template v-if="schedule.minutes > 0">
            预计开始前可由主管撤销审核。
          </template>
        </template>
        <template v-else>确认后将按预计时间开始校验和录入。</template>
      </span>
    </NoticeBar>
    <el-alert
      v-else
      :title="
        job.reference_review?.status === 'pending'
          ? '领星：待组长复核'
          : job.direct_registration && job.status === 'queued'
            ? '直接录入：等待服务器优先执行'
            : `领星：${labels[job.status] || job.status}`
      "
      :description="job.message"
      :type="tone"
      :closable="false"
      show-icon
    />
    <p
      v-if="job.status === 'waiting' && schedule"
      class="sc-registration-start"
    >
      预计 {{ schedule.clock }} 开始录入（{{
        schedule.minutes > 0
          ? `约 ${schedule.minutes} 分钟后`
          : "已到点，等待队列认领"
      }}）；在此之前撤销审核不会产生任何外部写入。
    </p>
    <p
      v-if="job.reference_review?.status === 'pending'"
      class="sc-registration-start"
    >
      组长：{{
        job.reference_review.reviewer_names.join("、") || "待维护在职组长"
      }}。
      请等待组长在待办中明确审批，批准后系统继续原录入任务。修改资料后重新核对本次匹配依据。
    </p>
    <p
      v-else-if="job.reference_review?.status === 'rejected'"
      class="sc-registration-start"
    >
      本次组长复核未批准，仍不录入。可先核对或修改资料，再重新提交检查。
    </p>
    <p v-else-if="job.can_correct" class="sc-registration-start">
      原运营可直接修改录入资料，保存后重新上传领星，无需主管再次审批，保留原审核和绩效记录。
    </p>
    <p
      v-else-if="
        job.correction_block_reason &&
        [
          'failed',
          'blocked',
          'retry_wait',
          'awaiting_integration',
          'conflict',
          'verification_required'
        ].includes(job.status)
      "
      class="sc-registration-start"
    >
      {{ job.correction_block_reason }}
    </p>
    <p v-if="job.status === 'failed'" class="sc-registration-start">
      自动重试已暂停。故障排除后，由原运营重新提交录入；沿用已审核的供应商资料和图片，不重复计绩效。有外部请求记录时先核验，不盲目重传。
    </p>
    <p v-if="job.purchaser_name" class="sc-registration-start">
      领星采购员：{{ job.purchaser_name }}
    </p>
    <p v-if="job.supplier_moq_default" class="sc-registration-start">
      {{ job.supplier_moq_default.label }}
    </p>
    <p v-if="job.purchase_freight_default" class="sc-registration-start">
      {{ job.purchase_freight_default.label }}
    </p>
    <p v-if="job.risk_waiver" class="sc-registration-start">
      本版AI风险筛查已由 {{ job.risk_waiver.actor_name }} 人工确认跳过：{{
        job.risk_waiver.reason
      }}
    </p>
    <p v-if="job.direct_registration" class="sc-registration-start">
      {{
        job.direct_registration.actor_role === "requester" ? "开发人" : "管理员"
      }}
      {{ job.direct_registration.actor_name }} 已于
      {{ job.direct_registration.confirmed_at }}
      授权本版直接录入，跳过品类白名单、AI风险和同类图搜毛利筛查。 原因：{{
        job.direct_registration.reason
      }}。提交资料和处理结果已留档，最终以领星读回核验为准。
    </p>
    <p v-if="job.can_clear_intent" class="sc-registration-start">
      这条记录<b>可能已经发到领星</b>，系统分不清「对方没收到」和「收到了但我们没读回」，
      所以不会自动重发。请到领星后台按 SKU 查一次：确实没有，再点下面解除标记。
    </p>
    <details v-if="job.steps?.length">
      <summary>处理进度</summary>
      <dl class="sc-registration-steps">
        <template v-for="step in job.steps" :key="step.key">
          <dt>{{ step.label }}</dt>
          <dd>{{ step.message || stepLabels[step.status] || step.status }}</dd>
        </template>
      </dl>
    </details>
    <div class="sc-actions">
      <el-button
        v-if="job.reference_review?.can_request && !readOnly"
        class="studio-primary"
        :disabled="disabled"
        @click="$emit('referenceReview')"
        >提交组长复核</el-button
      >
      <el-button :icon="Refresh" :disabled="disabled" @click="$emit('refresh')">
        刷新录入状态
      </el-button>
      <slot v-if="job.status === 'completed'" name="completed-actions" />
      <el-button
        v-if="job.can_correct && !readOnly"
        type="primary"
        :disabled="disabled"
        @click="$emit('correct')"
      >
        修改资料并重传
      </el-button>
      <el-button
        v-if="job.can_retry && !readOnly"
        :disabled="disabled"
        @click="$emit('retry')"
      >
        {{
          job.status === "awaiting_integration"
            ? "确认开始录入"
            : job.status === "failed"
              ? "重新提交录入"
              : "核验并重试"
        }}
      </el-button>
      <el-button
        v-if="job.can_direct_register && !readOnly"
        class="studio-danger"
        :disabled="disabled"
        @click="$emit('directRegister')"
        >直接录入领星</el-button
      >
      <el-button
        v-if="job.can_skip_risk && !readOnly"
        class="studio-danger"
        :disabled="disabled"
        @click="$emit('skipRisk')"
        >跳过风险检查并录入</el-button
      >
      <el-button
        v-if="job.can_clear_intent"
        type="danger"
        plain
        :disabled="disabled"
        @click="$emit('clearIntent')"
      >
        已在领星核对：确实没有，解除标记
      </el-button>
    </div>
  </section>
</template>

<style scoped>
.sc-registration-delay {
  align-items: flex-start;
  padding: 16px;
}
.sc-registration-delay :deep(.pn-main) {
  flex-direction: column;
  gap: 12px;
  align-items: stretch;
}
.sc-registration-delay :deep(.pn-title) {
  font-size: var(--text-md);
  color: var(--warning-ink);
}
.sc-registration-delay :deep(.pn-desc) {
  display: block;
  font-size: var(--text-base);
}
.sc-registration-schedule {
  display: flex;
  flex-wrap: wrap;
  gap: 12px 24px;
  align-items: center;
  justify-content: space-between;
}
.sc-registration-schedule-time {
  display: flex;
  flex-direction: column;
  gap: 6px;
  color: var(--ink-body);
}
.sc-registration-schedule-time strong {
  font-size: var(--text-xl);
  font-weight: 700;
  color: var(--ink-strong);
  font-variant-numeric: tabular-nums;
}
.sc-registration-countdown {
  font-size: var(--text-lg);
  color: var(--warning-ink);
}
.sc-registration-delay-note {
  display: block;
  margin-top: 12px;
  color: var(--ink-body);
  overflow-wrap: anywhere;
}
.sc-registration-start {
  margin: 10px 0 0;
  font-size: var(--text-base);
  color: var(--el-text-color-regular);
}
.sc-registration-steps {
  display: grid;
  grid-template-columns: minmax(90px, auto) minmax(0, 1fr);
  gap: 10px;
  font-size: var(--text-base);
}
dd {
  margin: 0;
  overflow-wrap: anywhere;
}
summary {
  margin-block: 12px;
  cursor: pointer;
  font-size: var(--text-base);
}
</style>
