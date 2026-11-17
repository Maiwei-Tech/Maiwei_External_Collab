<script setup lang="ts">
import { computed } from "vue";
import type { TeamDemand } from "@/api/digital-work";
import { formatTime } from "./constants";
const props = defineProps<{
  demand?: Omit<TeamDemand, "overdue" | "can_handle"> | null;
  coordinator?: string;
}>();
const steps = computed(() => [
  {
    title: "运营提交",
    person: props.demand?.requester_name || "需求人",
    time: props.demand?.created_at,
    endTime: undefined
  },
  {
    title: "负责人受理 / 分配",
    person: props.demand?.coordinator_name || props.coordinator || "受理负责人",
    time: props.demand?.assigned_at,
    endTime: undefined
  },
  {
    title: "需求对接 / 开发",
    person: props.demand?.owner_name || "指定开发人",
    time: props.demand?.started_at,
    endTime: props.demand?.delivered_at
  },
  {
    title: "需求人反馈 / 归档",
    person: props.demand?.requester_name || "需求人",
    time: props.demand?.completed_at,
    endTime: undefined
  }
]);
const active = computed(() => {
  const row = props.demand;
  if (!row || row.status === "cancelled") return -1;
  if (["待完善交接", "待分配"].includes(row.task_stage)) return 1;
  if (row.status === "returned")
    return row.return_target === "requester" ? 0 : 2;
  return (
    (
      {
        submitted: 1,
        planned: 2,
        developing: 2,
        acceptance: 3,
        done: -1
      } as Record<string, number>
    )[row.status] ?? -1
  );
});
</script>

<template>
  <section class="workflow-trail" aria-label="需求任务流程走向">
    <ol class="flow-steps">
      <li
        v-for="(step, i) in steps"
        :key="step.title"
        :class="{ current: i === active, finished: !!step.time }"
        :aria-current="i === active ? 'step' : undefined"
      >
        <strong>{{ i + 1 }} · {{ step.title }}</strong>
        <span>{{ step.person }}</span>
        <small v-if="demand && step.endTime">
          开始 {{ step.time ? formatTime(step.time) : "未记录" }}<br />交付
          {{ formatTime(step.endTime) }}
        </small>
        <small v-else-if="demand">{{
          step.time ? formatTime(step.time) : "尚无节点记录"
        }}</small>
        <span v-if="i < steps.length - 1" class="arrow" aria-hidden="true"
          >→</span
        >
      </li>
    </ol>
    <p v-if="demand" class="current-task">
      <strong>{{ demand.task_stage }}</strong> · 当前处理人：{{
        demand.current_handler_name
      }}
      · {{ demand.task_action }}
    </p>
    <p v-else class="flow-note">
      资料不足退回运营补充；反馈不通过退回开发人返工。对接内容、工时与每次交接时间在同一任务留档。
    </p>
    <el-collapse v-if="demand?.flow_history?.length">
      <el-collapse-item
        title="流程流转记录（时间 / 处理人 / 对接说明）"
        name="history"
      >
        <ol class="flow-history">
          <li v-for="event in demand.flow_history" :key="event.id">
            <strong>{{ event.flow_snapshot?.action }}</strong>
            <span
              >{{ formatTime(event.created_at) }} · 操作人
              {{ event.author_name }}</span
            >
            <p>
              {{ event.flow_snapshot?.from_handler }}（{{
                event.flow_snapshot?.from_stage
              }}） → {{ event.flow_snapshot?.to_handler }}（{{
                event.flow_snapshot?.to_stage
              }}）
            </p>
            <p>{{ event.content }}</p>
          </li>
        </ol>
      </el-collapse-item>
    </el-collapse>
    <p v-else-if="demand" class="flow-note">
      原有操作见「变更记录」；未记录的历史节点时间不作推算。
    </p>
  </section>
</template>

<style scoped lang="scss">
.workflow-trail {
  margin-bottom: 20px;
  color: var(--ink-body);
  font-size: var(--text-base);
}
.flow-steps {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  list-style: none;
  padding: 0;
  margin: 0;
  border-bottom: 1px solid var(--line);
}
.flow-steps li {
  position: relative;
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 14px 24px 14px 0;
  min-width: 0;
}
strong {
  color: var(--ink-strong);
  font-weight: 600;
  font-size: var(--text-base);
}
small,
span {
  font-size: var(--text-base);
  overflow-wrap: anywhere;
}
small,
.flow-note {
  color: var(--ink-muted);
}
.current strong {
  color: var(--brand-600);
}
.arrow {
  position: absolute;
  right: 8px;
  top: 14px;
  color: var(--ink-muted);
}
.current-task,
.flow-note {
  margin: 12px 0;
  line-height: 1.7;
}
.flow-history {
  list-style: none;
  padding: 0;
  margin: 0;
  li {
    display: grid;
    gap: 6px;
    padding: 14px 0;
    border-bottom: 1px solid var(--line);
  }
  p {
    margin: 0;
    white-space: pre-wrap;
    overflow-wrap: anywhere;
  }
}
:deep(.el-collapse-item__header),
:deep(.el-collapse-item__content) {
  font-size: var(--text-base);
}
@media (max-width: 760px) {
  .flow-steps {
    grid-template-columns: minmax(0, 1fr);
  }
  .flow-steps li {
    padding: 12px 24px 12px 0;
    border-top: 1px solid var(--line);
  }
  .arrow {
    transform: rotate(90deg);
  }
}
</style>
