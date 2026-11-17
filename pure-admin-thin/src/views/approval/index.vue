<script setup lang="ts">
import { onMounted, ref } from "vue";
import { useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import { listApprovalInstances } from "@/api/approval";
import type { ApprovalInstanceSummary } from "./types";

defineOptions({ name: "ApprovalIndex" });

const router = useRouter();
const loading = ref(false);
const scope = ref<"pending" | "mine" | "done" | "cc" | "all">("pending");
const rows = ref<ApprovalInstanceSummary[]>([]);
const tabs = [
  { key: "pending", label: "待我审批" },
  { key: "mine", label: "我发起的" },
  { key: "done", label: "已办" },
  { key: "cc", label: "抄送我的" },
  { key: "all", label: "全部相关" }
] as const;

async function load() {
  loading.value = true;
  try {
    const res = await listApprovalInstances({
      scope: scope.value,
      pageSize: 50
    });
    rows.value = res.items || [];
  } catch (error: any) {
    ElMessage.error(error?.message || "加载失败");
  } finally {
    loading.value = false;
  }
}

function open(row: ApprovalInstanceSummary) {
  router.push(`/approval/detail/${row.id}`);
}

onMounted(load);
</script>

<template>
  <div v-loading="loading" class="approval-page">
    <div class="approval-toolbar">
      <div class="title">审批中心</div>
      <el-button type="primary" @click="router.push('/approval/launch')"
        >发起审批</el-button
      >
    </div>
    <el-tabs v-model="scope" @tab-change="load">
      <el-tab-pane
        v-for="tab in tabs"
        :key="tab.key"
        :label="tab.label"
        :name="tab.key"
      />
    </el-tabs>
    <el-table :data="rows" class="approval-table" @row-click="open">
      <el-table-column prop="code" label="编号" width="150" />
      <el-table-column prop="title" label="标题" min-width="220" />
      <el-table-column prop="summary" label="摘要" min-width="180" />
      <el-table-column prop="initiator" label="发起人" width="120" />
      <el-table-column prop="status" label="状态" width="110">
        <template #default="{ row }">
          <el-tag effect="plain">{{ row.status }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column prop="createdAt" label="发起时间" width="180" />
    </el-table>
  </div>
</template>

<style scoped>
.approval-page {
  padding: 16px;
}
.approval-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 10px;
}
.title {
  font-size: 18px;
  font-weight: 650;
  color: var(--ink-strong);
}
.approval-table {
  border: 1px solid var(--line);
  border-radius: 8px;
}
</style>
