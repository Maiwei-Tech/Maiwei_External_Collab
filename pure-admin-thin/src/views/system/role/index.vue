<template>
  <div class="role-page main-content">
    <section class="page-head">
      <div class="page-head-main">
        <div>
          <h2>角色管理</h2>
          <p>维护系统角色、默认身份与权限分组入口。</p>
        </div>
      </div>
    </section>

    <section class="role-stats" aria-label="角色概览">
      <div class="stat-cell">
        <span class="stat-label">ROLES</span>
        <strong>{{ tableData.length }}</strong>
      </div>
      <div class="stat-cell">
        <span class="stat-label">GROUPS</span>
        <strong>{{ roleGroupOptions.length }}</strong>
      </div>
      <div class="stat-cell">
        <span class="stat-label">DEFAULT</span>
        <strong>{{ defaultRoleCount }}</strong>
      </div>
    </section>

    <section class="role-panel">
      <div class="toolbar">
        <div class="toolbar-title">
          <span class="toolbar-code">LIST</span>
          <span>角色列表</span>
        </div>
        <el-button type="primary" class="studio-primary" @click="handleAdd">
          <IconifyIconOffline icon="ep/plus" />
          新增角色
        </el-button>
      </div>

      <el-table class="role-table" :data="tableData" style="width: 100%">
        <el-table-column prop="name" label="角色名称" width="150" />
        <el-table-column prop="code" label="角色编码" width="150" />
        <el-table-column prop="description" label="描述" min-width="200" />
        <el-table-column prop="is_default" label="默认角色" width="110">
          <template #default="{ row }">
            <el-tag :type="row.is_default ? 'success' : 'info'">
              {{ row.is_default ? "是" : "否" }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="180" fixed="right">
          <template #default="{ row }">
            <el-button type="primary" link @click="handleEdit(row)"
              >编辑</el-button
            >
            <el-button type="danger" link @click="handleDelete(row)"
              >删除</el-button
            >
          </template>
        </el-table-column>
      </el-table>
    </section>

    <el-dialog
      v-model="dialogVisible"
      class="role-dialog"
      :title="dialogTitle"
      width="500px"
      @close="handleClose"
    >
      <el-form
        ref="formRef"
        :model="formData"
        :rules="rules"
        label-width="88px"
      >
        <el-form-item label="角色组" prop="role_group_id">
          <el-select
            v-model="formData.role_group_id"
            placeholder="请选择角色组"
            style="width: 100%"
          >
            <el-option
              v-for="group in roleGroupOptions"
              :key="group.id"
              :label="group.name"
              :value="group.id"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="角色名称" prop="name">
          <el-input v-model="formData.name" placeholder="请输入角色名称" />
        </el-form-item>
        <el-form-item label="角色编码" prop="code">
          <el-input
            v-model="formData.code"
            placeholder="请输入角色编码"
            :disabled="!!formData.id"
          />
        </el-form-item>
        <el-form-item label="描述">
          <el-input
            v-model="formData.description"
            type="textarea"
            :rows="3"
            placeholder="请输入描述"
          />
        </el-form-item>
        <el-form-item label="默认角色">
          <el-switch v-model="formData.is_default" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button class="studio-ghost" @click="handleClose">取消</el-button>
        <el-button
          type="primary"
          class="studio-primary"
          :loading="submitLoading"
          @click="handleSubmit"
        >
          确定
        </el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import type { FormInstance } from "element-plus";
import { http } from "@/utils/http";

interface Role {
  id: number;
  role_group_id: number;
  name: string;
  code: string;
  description: string;
  is_default: boolean;
  permissions?: any[];
}

interface RoleGroup {
  id: number;
  name: string;
  code: string;
}

const tableData = ref<Role[]>([]);
const roleGroupOptions = ref<RoleGroup[]>([]);
const dialogVisible = ref(false);
const dialogTitle = ref("");
const submitLoading = ref(false);
const formRef = ref<FormInstance>();
const isEdit = ref(false);

const defaultRoleCount = computed(
  () => tableData.value.filter(role => role.is_default).length
);

const formData = ref({
  id: 0,
  role_group_id: null as number | null,
  name: "",
  code: "",
  description: "",
  is_default: false
});

const rules = {
  role_group_id: [
    { required: true, message: "请选择角色组", trigger: "change" }
  ],
  name: [{ required: true, message: "请输入角色名称", trigger: "blur" }],
  code: [{ required: true, message: "请输入角色编码", trigger: "blur" }]
};

const fetchData = async () => {
  try {
    const res = await http.get<any, any>("/api/roles");
    if (res.success && Array.isArray(res.data)) {
      tableData.value = res.data;
    }
  } catch (e) {
    console.error(e);
  }
};

const fetchRoleGroups = async () => {
  try {
    const res = await http.get<any, any>("/api/role-groups");
    if (res.success && Array.isArray(res.data)) {
      roleGroupOptions.value = res.data.map((group: any) => ({
        id: group.id,
        name: group.name,
        code: group.code
      }));
    }
  } catch (e) {
    console.error(e);
  }
};

const handleAdd = () => {
  isEdit.value = false;
  dialogTitle.value = "新增角色";
  formData.value = {
    id: 0,
    role_group_id: null,
    name: "",
    code: "",
    description: "",
    is_default: false
  };
  dialogVisible.value = true;
};

const handleEdit = (row: Role) => {
  isEdit.value = true;
  dialogTitle.value = "编辑角色";
  formData.value = {
    id: row.id,
    role_group_id: row.role_group_id,
    name: row.name,
    code: row.code,
    description: row.description || "",
    is_default: row.is_default
  };
  dialogVisible.value = true;
};

const handleDelete = async (row: Role) => {
  try {
    await ElMessageBox.confirm("确定要删除该角色吗？", "提示", {
      type: "warning"
    });
    await http.delete(`/api/roles/${row.id}`);
    ElMessage.success("删除成功");
    fetchData();
  } catch (e: any) {
    if (e !== "cancel") {
      ElMessage.error(e.message || "删除失败");
    }
  }
};

const handleSubmit = async () => {
  if (!formRef.value) return;
  await formRef.value.validate();

  submitLoading.value = true;
  try {
    const data = {
      role_group_id: formData.value.role_group_id,
      name: formData.value.name,
      code: formData.value.code,
      description: formData.value.description || undefined,
      is_default: formData.value.is_default
    };
    if (isEdit.value) {
      await http.put(`/api/roles/${formData.value.id}`, { data });
      ElMessage.success("编辑成功");
    } else {
      await http.post("/api/roles", { data });
      ElMessage.success("新增成功");
    }
    dialogVisible.value = false;
    fetchData();
  } catch (e: any) {
    ElMessage.error(e.message || "操作失败");
  } finally {
    submitLoading.value = false;
  }
};

const handleClose = () => {
  formRef.value?.resetFields();
  dialogVisible.value = false;
};

onMounted(() => {
  fetchData();
  fetchRoleGroups();
});
</script>

<style scoped lang="scss">
@use "@/style/studio-mixins" as studio;

.role-page {
  padding: 24px;
  color: var(--ink-body);
}

.page-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding-bottom: 12px;
  margin-bottom: 16px;
  border-bottom: 1px solid var(--line);
}

.page-head-main {
  display: flex;
  align-items: center;
  gap: 14px;
  min-width: 0;
}

.page-head h2 {
  margin: 0;
  color: var(--ink-strong);
  font-size: 17px;
  font-weight: 600;
  letter-spacing: 0;
}

.page-head p {
  margin: 4px 0 0;
  color: var(--ink-muted);
  font-size: 14px;
  line-height: 1.55;
}

.role-stats {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  overflow: hidden;
  margin-bottom: 16px;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-lg);
}

.stat-cell {
  padding: 18px 22px;

  &:not(:last-child) {
    border-right: 1px solid color-mix(in srgb, var(--line) 80%, transparent);
  }
}

.stat-label {
  display: block;
  margin-bottom: 10px;
  font-family: var(--font-mono);
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.16em;
  color: var(--ink-muted);
}

.stat-cell strong {
  color: var(--ink-strong);
  font-family: var(--font-mono);
  font-size: 22px;
  font-weight: 650;
  line-height: 1;
}

.role-panel {
  padding: 18px;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-lg);
}

.toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 14px;
}

.toolbar-title {
  display: inline-flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
  color: var(--ink-strong);
  font-size: 15px;
  font-weight: 700;
}

.toolbar-code {
  font-family: var(--font-mono);
  font-size: 11px;
  letter-spacing: 0.16em;
  color: var(--brand-600);
}

.role-table {
  :deep(.el-table) {
    @include studio.table-flat;
    font-size: 14px;
  }

  :deep(.el-table__cell) {
    padding: 12px 0;
  }
}

:global(.role-dialog) {
  overflow: hidden;
  border-radius: var(--studio-radius);
}

:global(.role-dialog .el-dialog__header) {
  margin: 0;
  padding: 18px 22px;
  border-bottom: 1px solid color-mix(in srgb, var(--line) 86%, transparent);
}

:global(.role-dialog .el-dialog__body) {
  padding: 22px;
}

:global(.role-dialog .el-form-item__label),
:global(.role-dialog .el-input__inner),
:global(.role-dialog .el-textarea__inner) {
  font-size: 14px;
}

@media (max-width: 640px) {
  .role-page {
    padding: 16px 10px 28px;
  }

  .page-head {
    align-items: flex-start;
  }

  .role-stats {
    grid-template-columns: 1fr;
  }

  .stat-cell:not(:last-child) {
    border-right: 0;
    border-bottom: 1px solid color-mix(in srgb, var(--line) 80%, transparent);
  }

  .toolbar {
    align-items: stretch;
    flex-direction: column;
  }
}
</style>
