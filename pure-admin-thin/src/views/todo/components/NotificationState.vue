<script setup lang="ts">
import { computed, ref } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { retryTodoNotification, type TodoDispatchInfo } from "@/api/todo";
import StatusBadge from "@/components/portal/StatusBadge.vue";

const props = defineProps<{
  dispatch: Pick<
    TodoDispatchInfo,
    "id" | "notification_status" | "notification_error"
  >;
  inactive?: boolean;
}>();
const emit = defineEmits<{ changed: [] }>();
const busy = ref(false);
const labels: Record<string, string> = {
  pending: "通知待发送",
  sending: "通知发送中",
  sent: "飞书已通知",
  failed: "飞书未送达",
  unknown: "通知结果待核对",
  skipped: "未发送通知"
};
const label = computed(
  () => labels[props.dispatch.notification_status] ?? "通知状态待核对"
);
async function retry() {
  let confirmed = false;
  if (["unknown", "sending"].includes(props.dispatch.notification_status)) {
    try {
      await ElMessageBox.confirm(
        "请先核对接收人的飞书消息。上次可能已经送达，重发可能产生重复通知。",
        "核对后重发通知",
        {
          confirmButtonText: "已核对，重发",
          cancelButtonText: "暂不重发",
          type: "warning"
        }
      );
      confirmed = true;
    } catch {
      return;
    }
  }
  busy.value = true;
  try {
    const response = await retryTodoNotification(props.dispatch.id, confirmed);
    const result = (response as any).data ?? response;
    emit("changed");
    if (result.notification_status === "sent")
      ElMessage.success("飞书通知已发送");
    else
      ElMessage.warning(
        result.notification_error || "待办已保存，请核对通知状态"
      );
  } catch (error: any) {
    ElMessage.error(
      error?.response?.data?.detail || "通知结果待核对，请刷新记录"
    );
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <div class="notification-state" role="status">
    <StatusBadge
      :tone="
        dispatch.notification_status === 'sent'
          ? 'success'
          : dispatch.notification_status === 'skipped'
            ? 'neutral'
            : 'warning'
      "
      >{{ label }}</StatusBadge
    >
    <span v-if="dispatch.notification_error" class="notification-detail">{{
      dispatch.notification_error
    }}</span>
    <el-button
      v-if="!inactive && dispatch.notification_status !== 'sent'"
      class="studio-ghost"
      size="small"
      :loading="busy"
      @click="retry"
      >{{
        ["unknown", "sending"].includes(dispatch.notification_status)
          ? "核对后重发"
          : dispatch.notification_status === "skipped"
            ? "发送通知"
            : "重试通知"
      }}</el-button
    >
  </div>
</template>

<style scoped lang="scss">
.notification-state {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  font-size: var(--text-reading);
}
.notification-detail {
  color: var(--ink-muted);
  overflow-wrap: anywhere;
}
</style>
