<script setup lang="ts">
import { onMounted, ref } from "vue";
import { useRouter } from "vue-router";
import { ElMessage, ElMessageBox } from "element-plus";
import {
  createApprovalTemplate,
  disableApprovalTemplate,
  listApprovalTemplates
} from "@/api/approval";
import type { ApprovalTemplateSummary } from "../types";

defineOptions({ name: "ApprovalAdmin" });

const router = useRouter();
const loading = ref(false);
const rows = ref<ApprovalTemplateSummary[]>([]);

async function load() {
  loading.value = true;
  try {
    const res = await listApprovalTemplates();
    rows.value = res.items || [];
  } catch (error: any) {
    ElMessage.error(error?.message || "加载失败");
  } finally {
    loading.value = false;
  }
}

async function createFlow() {
  const { value } = await ElMessageBox.prompt(
    "请输入审批流程名称",
    "新建流程",
    {
      inputValue: "新的审批流程"
    }
  );
  const res = await createApprovalTemplate({ name: value });
  router.push(`/approval/admin/designer/${res.id}`);
}

async function disable(row: ApprovalTemplateSummary) {
  await disableApprovalTemplate(row.id);
  ElMessage.success("已停用");
  load();
}

onMounted(load);
</script>

<template>
  <div v-loading="loading" class="approval-admin">
    <div class="admin-toolbar">
      <div class="title">审批管理</div>
      <el-button type="primary" @click="createFlow">新建流程</el-button>
    </div>
    <el-table :data="rows" class="admin-table">
      <el-table-column prop="name" label="流程名称" min-width="280" />
      <el-table-column prop="status" label="状态" width="110" />
      <el-table-column prop="updatedAt" label="更新时间" width="190" />
      <el-table-column label="操作" width="120">
        <template #default="{ row }">
          <el-button
            link
            type="primary"
            @click="router.push(`/approval/admin/designer/${row.id}`)"
            >编辑</el-button
          >
          <el-button link type="danger" @click="disable(row)">停用</el-button>
        </template>
      </el-table-column>
    </el-table>
  </div>
</template>

<style scoped>
.approval-admin {
  padding: 16px;
  width: min(760px, 100%);
  box-sizing: border-box;
  overflow-x: hidden;
}
.admin-toolbar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 12px;
}
.title {
  font-size: 18px;
  font-weight: 650;
  color: var(--ink-strong);
}
.admin-table {
  width: 100%;
  border: 1px solid var(--line);
  border-radius: 8px;
}
</style>
