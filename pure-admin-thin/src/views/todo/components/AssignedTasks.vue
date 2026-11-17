<script setup lang="ts">
import { onMounted, ref } from "vue";
import { listTodoAssignments, type TodoAssignment } from "@/api/todo";
import SectionCard from "@/components/portal/SectionCard.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import TodoAttachments from "./TodoAttachments.vue";
import NotificationState from "./NotificationState.vue";

const rows = ref<TodoAssignment[]>([]);
const loading = ref(false);
const failed = ref(false);
async function reload() {
  if (loading.value) return;
  loading.value = true;
  failed.value = false;
  try {
    const result = await listTodoAssignments();
    rows.value = (result as any).data ?? result;
  } catch {
    failed.value = true;
  } finally {
    loading.value = false;
  }
}
onMounted(reload);
defineExpose({ reload });
</script>

<template>
  <SectionCard
    title="我指派的"
    subtitle="仅显示你创建且仍在管理范围内的指派，最多最近200条；不包含他人的个人待办。"
  >
    <template #extra
      ><el-button class="studio-ghost" :loading="loading" @click="reload"
        >刷新</el-button
      ></template
    >
    <NoticeBar
      v-if="failed"
      title="加载指派记录失败"
      description="请点击刷新重试。"
    />
    <el-table
      v-else
      v-loading="loading"
      :data="rows"
      row-key="id"
      class="studio-table"
      empty-text="暂时没有指派记录，可点击“指派待办”创建。"
    >
      <el-table-column type="expand">
        <template #default="{ row }">
          <div class="assigned-detail">
            <p class="assigned-description">
              {{ row.todo?.description || "无补充说明" }}
            </p>
            <p>
              截止时间：{{ row.todo?.due_at?.replace("T", " ") || "未设置" }}
            </p>
            <a
              v-if="row.todo?.dispatch?.source_url"
              :href="row.todo.dispatch.source_url"
              target="_blank"
              rel="noopener noreferrer"
              class="source-link"
              >打开业务来源</a
            >
            <TodoAttachments
              :files="row.todo?.attachments || []"
              :editable="false"
            />
            <NotificationState
              :dispatch="row"
              :inactive="row.status !== 'pending'"
              @changed="reload"
            />
          </div>
        </template>
      </el-table-column>
      <el-table-column label="待办" min-width="220"
        ><template #default="{ row }">{{
          row.todo?.title || row.title
        }}</template></el-table-column
      >
      <el-table-column prop="assignee_name" label="执行人" min-width="100" />
      <el-table-column label="状态" min-width="100"
        ><template #default="{ row }"
          ><StatusBadge
            :tone="
              row.status === 'done'
                ? 'success'
                : row.status === 'deleted'
                  ? 'neutral'
                  : 'warning'
            "
            >{{
              row.status === "done"
                ? "已完成"
                : row.status === "deleted"
                  ? "执行人已删除"
                  : "待处理"
            }}</StatusBadge
          ></template
        ></el-table-column
      >
      <el-table-column label="飞书通知" min-width="180"
        ><template #default="{ row }"
          ><NotificationState
            :dispatch="row"
            :inactive="row.status !== 'pending'"
            @changed="reload" /></template
      ></el-table-column>
    </el-table>
  </SectionCard>
</template>

<style scoped lang="scss">
.assigned-detail {
  padding: 12px 20px;
  color: var(--ink-body);
  font-size: var(--text-base);
}
.assigned-description {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.source-link {
  color: var(--ink-strong);
  text-decoration: underline;
}
</style>
