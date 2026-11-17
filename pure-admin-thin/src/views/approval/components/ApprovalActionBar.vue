<script setup lang="ts">
import { computed, ref } from "vue";
import { ElMessage } from "element-plus";
import {
  addSignApprovalTask,
  approveApprovalTask,
  rejectApprovalTask,
  transferApprovalTask
} from "@/api/approval";
import type { ApprovalTask } from "../types";

const props = defineProps<{ tasks: ApprovalTask[]; canActTaskIds: number[] }>();
const emit = defineEmits<{ (e: "done"): void }>();

const opinion = ref("");
const transferUid = ref<number | null>(null);
const addSignUids = ref("");
const busy = ref(false);
const actionableTasks = computed(() =>
  props.tasks.filter(item => props.canActTaskIds.includes(item.id))
);

async function act(taskId: number, approve: boolean) {
  busy.value = true;
  try {
    if (approve) {
      await approveApprovalTask(taskId, { opinion: opinion.value });
    } else {
      await rejectApprovalTask(taskId, { opinion: opinion.value });
    }
    ElMessage.success("已处理");
    opinion.value = "";
    emit("done");
  } catch (error: any) {
    ElMessage.error(error?.message || "处理失败");
  } finally {
    busy.value = false;
  }
}

async function transfer(taskId: number) {
  if (!transferUid.value) {
    ElMessage.warning("请填写转交用户 ID");
    return;
  }
  busy.value = true;
  try {
    await transferApprovalTask(taskId, {
      targetUid: transferUid.value,
      opinion: opinion.value
    });
    ElMessage.success("已转交");
    transferUid.value = null;
    opinion.value = "";
    emit("done");
  } catch (error: any) {
    ElMessage.error(error?.message || "转交失败");
  } finally {
    busy.value = false;
  }
}

async function addSign(taskId: number) {
  const targetUids = addSignUids.value
    .split(/[\n,，]/)
    .map(item => Number(item.trim()))
    .filter(uid => Number.isFinite(uid));
  if (!targetUids.length) {
    ElMessage.warning("请填写加签用户 ID");
    return;
  }
  busy.value = true;
  try {
    await addSignApprovalTask(taskId, { targetUids });
    ElMessage.success("已加签");
    addSignUids.value = "";
    emit("done");
  } catch (error: any) {
    ElMessage.error(error?.message || "加签失败");
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <div v-if="canActTaskIds.length" class="action-bar">
    <el-input
      v-model="opinion"
      type="textarea"
      :rows="3"
      placeholder="审批意见"
    />
    <div class="actions">
      <template v-for="task in actionableTasks" :key="task.id">
        <el-button :loading="busy" @click="act(task.id, false)"
          >驳回 {{ task.assignee }}</el-button
        >
        <el-button type="primary" :loading="busy" @click="act(task.id, true)"
          >同意 {{ task.assignee }}</el-button
        >
      </template>
    </div>
    <div v-if="actionableTasks[0]" class="secondary-actions">
      <el-input-number
        v-model="transferUid"
        :min="1"
        controls-position="right"
        placeholder="转交用户 ID"
      />
      <el-button :loading="busy" @click="transfer(actionableTasks[0].id)"
        >转交</el-button
      >
      <el-input v-model="addSignUids" placeholder="加签用户 ID,逗号分隔" />
      <el-button :loading="busy" @click="addSign(actionableTasks[0].id)"
        >加签</el-button
      >
    </div>
  </div>
</template>

<style scoped>
.action-bar {
  display: grid;
  gap: 10px;
  padding: 14px;
  border: 1px solid var(--line);
  border-radius: 8px;
  background: var(--surface-panel);
}
.actions {
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 8px;
}
.secondary-actions {
  display: grid;
  grid-template-columns: 160px auto minmax(180px, 1fr) auto;
  gap: 8px;
  align-items: center;
  padding-top: 10px;
  border-top: 1px solid var(--line);
}
@media (max-width: 760px) {
  .secondary-actions {
    grid-template-columns: 1fr;
  }
}
</style>
