<script setup lang="ts">
import { computed } from "vue";
import type { Demand } from "@/api/digital-work";
const props = defineProps<{
  demand: Pick<Demand, "id" | "title" | "owner_id" | "status">;
  userId: number;
  manager?: boolean;
}>();
// Official AppLink supports summary and optional times; invitees are selected in Feishu.
const href = computed(
  () =>
    "https://applink.feishu.cn/client/calendar/event/create?summary=" +
    encodeURIComponent(
      `需求对接 · DW-${props.demand.id} · ${props.demand.title}`
    )
);
</script>

<template>
  <el-tooltip
    v-if="
      (demand.owner_id === userId || manager) &&
      !['done', 'cancelled'].includes(demand.status)
    "
    content="打开飞书新建日程，已带入需求主题；请选择时间并邀请需求人，会议中告知参会人后开启录音。"
    placement="top"
  >
    <el-button
      tag="a"
      :href="href"
      target="_blank"
      rel="noopener noreferrer"
      link
      @click.stop
    >
      预约飞书会议
    </el-button>
  </el-tooltip>
</template>

<style scoped>
.el-button {
  font-size: var(--text-base);
}
</style>
