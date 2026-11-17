<script setup lang="ts">
import {
  ref,
  computed,
  onMounted,
  onDeactivated,
  onBeforeUnmount,
  reactive,
  nextTick,
  watch
} from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import type { FormInstance, FormRules } from "element-plus";
import { http } from "@/utils/http";
import {
  adminListAccounts,
  adminRevealAccountPassword,
  adminListOwnerCandidates,
  adminCreateAccount,
  adminUpdateAccount,
  adminDeleteAccount,
  adminBulkCreateAccounts,
  adminBulkDeleteAccounts,
  type EmployeeAccount,
  type EmployeeAccountCreate,
  type EmployeeAccountUpdate,
  type EmployeeAccountBulkCreate
} from "@/api/employee-accounts";
import { useAccountPasswords } from "@/composables/useAccountPasswords";
import BulkImportButton from "@/components/BulkImportButton.vue";

defineOptions({ name: "AdminEmployeeAccounts" });

// ---------- 类型 ----------
interface UserRow {
  id: number;
  username: string;
  full_name: string;
  is_active: boolean;
  department: { id: number; name: string } | null;
}
interface DeptNode {
  id: number;
  name: string;
  parent_id: number | null;
  children?: DeptNode[];
}

// ---------- 状态 ----------
const loading = ref(false);
const allAccounts = ref<EmployeeAccount[]>([]);
const allUsers = ref<UserRow[]>([]);
const deptTree = ref<DeptNode[]>([]);
const {
  passwords,
  passwordLoading,
  clearPasswords,
  togglePassword,
  copyPassword
} = useAccountPasswords(adminRevealAccountPassword, copyText);

const selectedUserId = ref<number | null>(null);
const treeFilter = ref("");

// 对话框
const dlgVisible = ref(false);
const dlgMode = ref<"create" | "edit" | "bulk">("create");
const dlgSubmitting = ref(false);
const dlgFormRef = ref<FormInstance>();
const dlgRevealPwd = ref(false);
const dlgForm = reactive<EmployeeAccountCreate & { id?: number }>({
  id: undefined,
  owner_user_id: 0,
  name: "",
  login_url: "",
  username: "",
  password: "",
  notes: "",
  sort: 0
});

// 名称预设(可自定义)
const NAME_PRESETS = [
  "NAS账号",
  "领星账号",
  "店小秘账号",
  "1688账号",
  "卖家精灵账号",
  "紫鸟账号"
];

const dlgRules = computed<FormRules>(() => ({
  owner_user_id: [
    { required: true, message: "请选择归属员工", trigger: "change" }
  ],
  name: [{ required: true, message: "请填写名称", trigger: "blur" }],
  username: [{ required: true, message: "请填写登录账号", trigger: "blur" }],
  password: [
    {
      required: dlgMode.value !== "edit",
      message: "请填写密码",
      trigger: "blur"
    }
  ]
}));

watch(dlgVisible, visible => {
  if (!visible) dlgForm.password = "";
});
function clearPasswordForm() {
  dlgForm.password = "";
  dlgVisible.value = false;
}
onDeactivated(clearPasswordForm);
onBeforeUnmount(clearPasswordForm);

// ---------- 加载 ----------
async function loadAll() {
  clearPasswords();
  loading.value = true;
  try {
    // 用 adminListOwnerCandidates 取代通用 /api/users —
    // 后者要 admin_center 权限,只有 account_admin 的同事会 403,
    // 导致下拉/部门树空白。新接口只返 5 个最小字段,跟 UserRow 接口对齐。
    const [accRes, usrRes, treeRes] = await Promise.all([
      adminListAccounts(),
      adminListOwnerCandidates(),
      http.get<unknown, never>("/api/departments/tree")
    ]);
    allAccounts.value = ((accRes as any)?.data ?? accRes) as EmployeeAccount[];
    const u = (usrRes as any)?.data ?? usrRes;
    allUsers.value = Array.isArray(u) ? u : [];
    const t = (treeRes as any)?.data ?? treeRes;
    deptTree.value = Array.isArray(t) ? t : [];
    // 注意:**不**自动预选员工 — 打开就显示 acc-pick 空态,等用户主动点
  } catch (e: any) {
    ElMessage.error(e?.message || "加载失败");
  } finally {
    loading.value = false;
  }
}
onMounted(loadAll);

// ---------- 派生 ----------
const accountCountByUser = computed<Record<number, number>>(() => {
  const out: Record<number, number> = {};
  for (const a of allAccounts.value) {
    out[a.owner_user_id] = (out[a.owner_user_id] || 0) + 1;
  }
  return out;
});

// 部门 → 员工 树
interface UserTreeNode {
  type: "dept" | "user";
  id: number;
  key: string;
  label: string;
  count?: number;
  user?: UserRow;
  children?: UserTreeNode[];
}
function deptToUserTree(deptNodes: DeptNode[]): UserTreeNode[] {
  const usersByDept = new Map<number | null, UserRow[]>();
  for (const u of allUsers.value) {
    const did = u.department?.id ?? null;
    if (!usersByDept.has(did)) usersByDept.set(did, []);
    usersByDept.get(did)!.push(u);
  }

  function buildDept(d: DeptNode): UserTreeNode {
    const userKids = (usersByDept.get(d.id) || [])
      .filter(u => u.is_active)
      .sort((a, b) =>
        (a.full_name || a.username).localeCompare(
          b.full_name || b.username,
          "zh"
        )
      )
      .map<UserTreeNode>(u => ({
        type: "user",
        id: u.id,
        key: `user-${u.id}`,
        label: u.full_name || u.username,
        count: accountCountByUser.value[u.id] || 0,
        user: u
      }));
    const childKids = (d.children || []).map(buildDept);
    return {
      type: "dept",
      id: d.id,
      key: `dept-${d.id}`,
      label: d.name,
      children: [...childKids, ...userKids]
    };
  }
  const tree = deptNodes.map(buildDept);

  const orphans = (usersByDept.get(null) || [])
    .filter(u => u.is_active)
    .sort((a, b) =>
      (a.full_name || a.username).localeCompare(b.full_name || b.username, "zh")
    );
  if (orphans.length > 0) {
    tree.push({
      type: "dept",
      id: -1,
      key: "dept--1",
      label: "未分配部门",
      children: orphans.map(u => ({
        type: "user",
        id: u.id,
        key: `user-${u.id}`,
        label: u.full_name || u.username,
        count: accountCountByUser.value[u.id] || 0,
        user: u
      }))
    });
  }
  return tree;
}
const userTree = computed(() => deptToUserTree(deptTree.value));

const filterFn = (value: string, data: any) => {
  if (!value) return true;
  return (data.label as string).toLowerCase().includes(value.toLowerCase());
};

const selectedUser = computed<UserRow | null>(() => {
  if (selectedUserId.value === null) return null;
  return allUsers.value.find(u => u.id === selectedUserId.value) || null;
});

const selectedAccounts = computed<EmployeeAccount[]>(() => {
  if (selectedUserId.value === null) return [];
  return allAccounts.value
    .filter(a => a.owner_user_id === selectedUserId.value)
    .sort((a, b) => a.sort - b.sort || a.id - b.id);
});

const allUserOptions = computed(() => {
  return allUsers.value
    .filter(u => u.is_active)
    .sort((a, b) =>
      (a.full_name || a.username).localeCompare(b.full_name || b.username, "zh")
    );
});

// ---------- tree click ----------
const treeRef = ref<any>(null);
function onLabelClick(data: UserTreeNode) {
  if (data.type === "user") {
    selectedUserId.value = data.id;
  }
}

watch(treeFilter, val => {
  treeRef.value?.filter(val);
});

const isAllExpanded = ref(true);
function toggleExpandAll() {
  if (!treeRef.value) return;
  isAllExpanded.value = !isAllExpanded.value;
  const store = (treeRef.value as any).store;
  if (!store) return;
  for (const k in store.nodesMap) {
    store.nodesMap[k].expanded = isAllExpanded.value;
  }
}

// ---------- 批量勾选 ----------
const checkedKeys = ref<string[]>([]);
function onTreeCheckChange() {
  if (!treeRef.value) return;
  const all = treeRef.value.getCheckedKeys() as string[];
  checkedKeys.value = all;
}
const selectedBulkUsers = computed<UserRow[]>(() => {
  const ids = new Set<number>();
  for (const k of checkedKeys.value) {
    if (typeof k === "string" && k.startsWith("user-")) {
      ids.add(Number(k.slice(5)));
    }
  }
  return allUsers.value
    .filter(u => ids.has(u.id))
    .sort((a, b) =>
      (a.full_name || a.username).localeCompare(b.full_name || b.username, "zh")
    );
});
function clearChecked() {
  if (!treeRef.value) return;
  treeRef.value.setCheckedKeys([]);
  checkedKeys.value = [];
}

// ---------- 对话框 ----------
function openCreate() {
  dlgMode.value = "create";
  dlgRevealPwd.value = true;
  Object.assign(dlgForm, {
    id: undefined,
    owner_user_id: selectedUserId.value || 0,
    name: "",
    login_url: "",
    username: "",
    password: "",
    notes: "",
    sort: 0
  });
  dlgVisible.value = true;
  nextTick(() => dlgFormRef.value?.clearValidate());
}

function openEdit(row: EmployeeAccount) {
  dlgMode.value = "edit";
  dlgRevealPwd.value = false;
  Object.assign(dlgForm, {
    id: row.id,
    owner_user_id: row.owner_user_id,
    name: row.name,
    login_url: row.login_url || "",
    username: row.username,
    password: "",
    notes: row.notes || "",
    sort: row.sort
  });
  dlgVisible.value = true;
  nextTick(() => dlgFormRef.value?.clearValidate());
}

function openBulkCreate() {
  if (selectedBulkUsers.value.length === 0) return;
  dlgMode.value = "bulk";
  dlgRevealPwd.value = true;
  Object.assign(dlgForm, {
    id: undefined,
    owner_user_id: 0,
    name: "",
    login_url: "",
    username: "",
    password: "",
    notes: "",
    sort: 0
  });
  dlgVisible.value = true;
  nextTick(() => dlgFormRef.value?.clearValidate());
}

async function dlgSave() {
  if (!dlgFormRef.value) return;
  await dlgFormRef.value.validate();
  dlgSubmitting.value = true;
  try {
    if (dlgMode.value === "bulk") {
      const data: EmployeeAccountBulkCreate = {
        owner_user_ids: selectedBulkUsers.value.map(u => u.id),
        name: dlgForm.name.trim(),
        login_url: dlgForm.login_url || null,
        username: dlgForm.username.trim(),
        password: dlgForm.password,
        notes: dlgForm.notes || null,
        sort: dlgForm.sort || 0
      };
      const res: any = await adminBulkCreateAccounts(data);
      const r = res?.data ?? res;
      ElMessage.success(`已分发给 ${r.created} 个员工`);
      clearChecked();
    } else if (dlgMode.value === "create") {
      const data: EmployeeAccountCreate = {
        owner_user_id: dlgForm.owner_user_id,
        name: dlgForm.name.trim(),
        login_url: dlgForm.login_url || null,
        username: dlgForm.username.trim(),
        password: dlgForm.password,
        notes: dlgForm.notes || null,
        sort: dlgForm.sort || 0
      };
      await adminCreateAccount(data);
      ElMessage.success("已新建账号");
    } else {
      const data: EmployeeAccountUpdate = {
        name: dlgForm.name.trim(),
        login_url: dlgForm.login_url || null,
        username: dlgForm.username.trim(),
        notes: dlgForm.notes || null,
        sort: dlgForm.sort || 0
      };
      if (dlgForm.password.trim()) data.password = dlgForm.password;
      await adminUpdateAccount(dlgForm.id!, data);
      ElMessage.success("已更新账号");
    }
    dlgVisible.value = false;
    await loadAll();
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || "保存失败");
  } finally {
    dlgSubmitting.value = false;
  }
}

// ---------- 表格行多选 + 批量删除 ----------
const tableRef = ref<any>(null);
const selectedRows = ref<EmployeeAccount[]>([]);
function onTableSelectionChange(rows: EmployeeAccount[]) {
  selectedRows.value = rows;
}
function clearTableSelection() {
  tableRef.value?.clearSelection();
  selectedRows.value = [];
}
watch(selectedUserId, () => {
  clearPasswords();
  selectedRows.value = [];
  nextTick(() => tableRef.value?.clearSelection());
});

async function bulkDeleteSelected() {
  const count = selectedRows.value.length;
  if (count === 0) return;
  try {
    await ElMessageBox.confirm(
      `确定删除选中的 ${count} 个账号吗?此操作永久不可恢复`,
      "批量删除",
      {
        type: "warning",
        confirmButtonText: `永久删除 ${count} 个`,
        cancelButtonText: "取消",
        confirmButtonClass: "el-button--danger"
      }
    );
    const ids = selectedRows.value.map(r => r.id);
    const res: any = await adminBulkDeleteAccounts(ids);
    const r = res?.data ?? res;
    ElMessage.success(`已删除 ${r.deleted} 个账号`);
    clearTableSelection();
    await loadAll();
  } catch (e: any) {
    if (e === "cancel" || e === "close") return;
    ElMessage.error(e?.response?.data?.detail || e?.message || "删除失败");
  }
}

async function deleteOne(row: EmployeeAccount) {
  try {
    await ElMessageBox.confirm(
      `确定删除「${row.name}」?该账号将永久消失,无法恢复`,
      "删除账号",
      {
        type: "warning",
        confirmButtonText: "永久删除",
        cancelButtonText: "取消",
        confirmButtonClass: "el-button--danger"
      }
    );
    await adminDeleteAccount(row.id);
    ElMessage.success("已删除");
    await loadAll();
  } catch (e: any) {
    if (e === "cancel" || e === "close") return;
    ElMessage.error(e?.message || "删除失败");
  }
}

async function copyText(text: string, label: string) {
  if (!text) return;
  try {
    await navigator.clipboard.writeText(text);
    ElMessage.success(`${label}已复制`);
  } catch {
    const ta = document.createElement("textarea");
    ta.value = text;
    document.body.appendChild(ta);
    ta.select();
    try {
      document.execCommand("copy");
      ElMessage.success(`${label}已复制`);
    } catch {
      ElMessage.error("复制失败");
    }
    document.body.removeChild(ta);
  }
}

function fmtDate(s: string | null | undefined) {
  if (!s) return "—";
  return new Date(s).toLocaleString("zh-CN", { hour12: false });
}
</script>

<template>
  <div v-loading="loading" class="adm-page">
    <!-- ============== Sticky page head ============== -->
    <div class="page-head">
      <h2>账号分发</h2>
    </div>

    <!-- ============== Page-level actions ============== -->
    <div class="adm-actions">
      <BulkImportButton
        label="批量分发账号"
        variant="ghost"
        template-url="/api/admin/employee-accounts/import-template"
        import-url="/api/admin/employee-accounts/bulk-import"
        template-filename="账号分发模板.xlsx"
        @success="loadAll"
      />
    </div>

    <!-- ============== Body grid:左员工树 + 右账号面板 ============== -->
    <div class="adm-body">
      <!-- ===== 左 ===== -->
      <aside class="emp">
        <div class="emp-head">
          <div class="emp-eyebrow">员工</div>
          <button
            class="emp-toolbtn"
            type="button"
            :title="isAllExpanded ? '折叠全部' : '展开全部'"
            @click="toggleExpandAll"
          >
            <span class="mono">{{ isAllExpanded ? "−" : "+" }}</span>
            {{ isAllExpanded ? "折叠" : "展开" }}
          </button>
        </div>

        <!-- 批量分发条:置顶,选中 > 0 时浮现 -->
        <div v-if="selectedBulkUsers.length > 0" class="bulkbar">
          <div class="bb-row">
            <span class="bb-eyebrow">已选</span>
            <span class="bb-num mono">{{ selectedBulkUsers.length }}</span>
            <span class="bb-text">人</span>
            <button class="bb-clear" type="button" @click="clearChecked">
              清除
            </button>
          </div>
          <button class="bb-cta" type="button" @click="openBulkCreate">
            批量分发公用账号
          </button>
        </div>

        <!-- 搜索条 -->
        <div class="emp-search">
          <span class="emp-search-icon mono">⌕</span>
          <input
            v-model="treeFilter"
            type="text"
            class="emp-search-input"
            placeholder="搜索员工 / 部门"
          />
          <button
            v-if="treeFilter"
            class="emp-search-clear mono"
            type="button"
            @click="treeFilter = ''"
          >
            ×
          </button>
        </div>

        <!-- 树 -->
        <el-tree
          ref="treeRef"
          :data="userTree"
          node-key="key"
          show-checkbox
          :check-on-click-node="false"
          :props="{ label: 'label', children: 'children' }"
          :filter-node-method="filterFn"
          :expand-on-click-node="false"
          default-expand-all
          class="emp-tree"
          @check-change="onTreeCheckChange"
        >
          <template #default="{ data }">
            <span
              class="trow"
              :class="{
                'is-user': data.type === 'user',
                'is-dept': data.type === 'dept',
                'is-active': data.type === 'user' && selectedUserId === data.id,
                'is-empty': data.type === 'user' && !data.count,
                'is-clickable': data.type === 'user'
              }"
              @click.stop="onLabelClick(data)"
            >
              <span class="trow-label">{{ data.label }}</span>
              <span v-if="data.type === 'user'" class="trow-count mono">
                {{ data.count }}
              </span>
            </span>
          </template>
        </el-tree>
      </aside>

      <!-- ===== 右 ===== -->
      <main class="acc">
        <!-- 未选员工 -->
        <div v-if="!selectedUser" class="acc-pick">
          <div class="ap-icon">
            <IconifyIconOffline icon="ph/arrow-left-bold" />
          </div>
          <div class="ap-title">从左侧选择员工查看账号</div>
          <div class="ap-sub">点击姓名 · 切换右侧内容</div>
        </div>

        <template v-else>
          <!-- 选中员工 head -->
          <div class="acc-head">
            <div class="acc-head-info">
              <div class="acc-eyebrow">当前员工</div>
              <div class="acc-name-row">
                <h3 class="acc-name">
                  {{ selectedUser.full_name || selectedUser.username }}
                </h3>
                <span v-if="selectedUser.department" class="acc-meta-dept">
                  {{ selectedUser.department.name }}
                </span>
                <span class="acc-meta-count">
                  {{ selectedAccounts.length }} 个账号
                </span>
              </div>
            </div>
            <button class="acc-cta" type="button" @click="openCreate">
              <span class="mono">+</span>
              新建账号
            </button>
          </div>

          <!-- 0 账号空态 -->
          <div v-if="selectedAccounts.length === 0" class="acc-empty">
            <div class="ae-mark mono">∅</div>
            <div class="ae-title">还没给该员工分配任何账号</div>
            <button class="ae-cta" type="button" @click="openCreate">
              <span class="mono">+</span>
              给
              {{ selectedUser.full_name || selectedUser.username }} 加第一个账号
            </button>
          </div>

          <!-- 批量删除条 -->
          <div v-if="selectedRows.length > 0" class="dangerbar">
            <div class="db-row">
              <span class="db-eyebrow">已选</span>
              <span class="db-num mono">{{ selectedRows.length }}</span>
              <span class="db-text">项</span>
            </div>
            <div class="db-actions">
              <button
                class="db-cancel"
                type="button"
                @click="clearTableSelection"
              >
                取消选择
              </button>
              <button class="db-go" type="button" @click="bulkDeleteSelected">
                <span class="mono">⌫</span>
                批量删除
              </button>
            </div>
          </div>

          <!-- 表格 -->
          <el-table
            v-if="selectedAccounts.length > 0"
            ref="tableRef"
            :data="selectedAccounts"
            class="acc-table"
            @selection-change="onTableSelectionChange"
          >
            <el-table-column type="selection" width="42" />

            <el-table-column label="名称" min-width="180">
              <template #default="{ row }">
                <span class="cell-name">{{ row.name }}</span>
              </template>
            </el-table-column>

            <el-table-column label="登录账号" min-width="200">
              <template #default="{ row }">
                <div class="cell-inline">
                  <span class="cell-mono mono">{{ row.username }}</span>
                  <button
                    class="ibtn"
                    type="button"
                    title="复制"
                    @click="copyText(row.username, '账号')"
                  >
                    ⎘
                  </button>
                </div>
              </template>
            </el-table-column>

            <el-table-column label="密码" min-width="200">
              <template #default="{ row }">
                <div class="cell-inline">
                  <span class="cell-mono mono cell-pwd">
                    {{ passwords[row.id] ?? "••••••••" }}
                  </span>
                  <button
                    class="ibtn"
                    type="button"
                    :title="row.id in passwords ? '隐藏' : '查看'"
                    :disabled="passwordLoading[row.id]"
                    @click="togglePassword(row.id)"
                  >
                    {{ row.id in passwords ? "◔" : "◉" }}
                  </button>
                  <button
                    class="ibtn"
                    type="button"
                    title="复制密码"
                    :disabled="passwordLoading[row.id]"
                    @click="copyPassword(row.id)"
                  >
                    ⎘
                  </button>
                </div>
              </template>
            </el-table-column>

            <el-table-column label="登录地址" min-width="220">
              <template #default="{ row }">
                <a
                  v-if="row.login_url"
                  :href="
                    row.login_url.startsWith('http')
                      ? row.login_url
                      : `https://${row.login_url}`
                  "
                  target="_blank"
                  rel="noopener noreferrer"
                  class="cell-link mono"
                  >{{ row.login_url }}</a
                >
                <span v-else class="cell-empty mono">—</span>
              </template>
            </el-table-column>

            <el-table-column label="更新" width="170">
              <template #default="{ row }">
                <span class="cell-time mono">{{
                  fmtDate(row.updated_at)
                }}</span>
              </template>
            </el-table-column>

            <el-table-column label="操作" width="120" fixed="right">
              <template #default="{ row }">
                <div class="cell-actions">
                  <el-button link size="small" @click="openEdit(row)"
                    >编辑</el-button
                  >
                  <el-button
                    link
                    size="small"
                    type="danger"
                    @click="deleteOne(row)"
                    >删除</el-button
                  >
                </div>
              </template>
            </el-table-column>
          </el-table>
        </template>
      </main>
    </div>

    <!-- ============== Dialog ============== -->
    <el-dialog
      v-model="dlgVisible"
      :title="
        dlgMode === 'create'
          ? '新建账号'
          : dlgMode === 'edit'
            ? '编辑账号'
            : `批量分发 · ${selectedBulkUsers.length} 名员工`
      "
      width="560px"
      :close-on-click-modal="false"
      destroy-on-close
    >
      <el-form
        ref="dlgFormRef"
        :model="dlgForm"
        :rules="dlgRules"
        label-position="top"
        @keyup.enter="dlgSave"
      >
        <el-form-item
          v-if="dlgMode !== 'bulk'"
          label="归属员工"
          prop="owner_user_id"
        >
          <el-select
            v-model="dlgForm.owner_user_id"
            :disabled="dlgMode === 'edit'"
            filterable
            placeholder="选择员工"
            style="width: 100%"
          >
            <el-option
              v-for="u in allUserOptions"
              :key="u.id"
              :label="`${u.full_name || u.username}${u.department ? '  ·  ' + u.department.name : ''}`"
              :value="u.id"
            />
          </el-select>
        </el-form-item>

        <el-form-item v-else label="将分发给以下员工">
          <div class="bulk-chips">
            <span v-for="u in selectedBulkUsers" :key="u.id" class="bulk-chip">
              {{ u.full_name || u.username }}
              <span v-if="u.department" class="bulk-chip-dept">{{
                u.department.name
              }}</span>
            </span>
          </div>
          <div class="form-hint">为以上每个员工各创建一份相同的账号记录</div>
        </el-form-item>

        <el-form-item label="名称" prop="name">
          <el-select
            v-model="dlgForm.name"
            filterable
            allow-create
            default-first-option
            placeholder="选择常用账号或输入自定义"
            style="width: 100%"
          >
            <el-option
              v-for="n in NAME_PRESETS"
              :key="n"
              :label="n"
              :value="n"
            />
          </el-select>
        </el-form-item>

        <el-form-item label="登录地址">
          <el-input
            v-model="dlgForm.login_url"
            placeholder="https://sellercentral.amazon.com"
          />
        </el-form-item>

        <div class="dlg-grid">
          <el-form-item label="登录账号" prop="username">
            <el-input
              v-model="dlgForm.username"
              placeholder="邮箱 / 用户名 / 手机号"
            />
          </el-form-item>
          <el-form-item
            :label="dlgMode === 'edit' ? '新密码' : '密码'"
            prop="password"
          >
            <el-input
              v-model="dlgForm.password"
              :type="dlgRevealPwd ? 'text' : 'password'"
              :placeholder="dlgMode === 'edit' ? '留空保留原密码' : '密码'"
              autocomplete="new-password"
            >
              <template #suffix>
                <button
                  type="button"
                  class="pwd-toggle"
                  :title="dlgRevealPwd ? '隐藏' : '显示'"
                  @click="dlgRevealPwd = !dlgRevealPwd"
                >
                  <span class="mono">{{ dlgRevealPwd ? "◔" : "◉" }}</span>
                </button>
              </template>
            </el-input>
          </el-form-item>
        </div>

        <el-form-item label="备注">
          <el-input
            v-model="dlgForm.notes"
            type="textarea"
            :rows="3"
            placeholder="如:绑定邮箱、二步验证去向、密保问题等"
          />
        </el-form-item>

        <el-form-item label="排序">
          <el-input-number v-model="dlgForm.sort" :min="0" :max="9999" />
          <span class="form-hint">数字小的排前</span>
        </el-form-item>
      </el-form>

      <template #footer>
        <el-button @click="dlgVisible = false">取消</el-button>
        <el-button type="primary" :loading="dlgSubmitting" @click="dlgSave">
          {{
            dlgMode === "bulk"
              ? `分发给 ${selectedBulkUsers.length} 人`
              : "保存"
          }}
        </el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped lang="scss">
/* ============================================================
 * Account Admin · 账号分发
 * Apple HIG 式克制:紧凑 toolbar + hairline 列表,无装饰横幅/竖条
 * ============================================================ */
.adm-page {
  padding: 0 48px 64px;
  min-height: 100%;
  position: relative;

  .mono {
    font-family: var(--font-mono);
    font-feature-settings:
      "tnum" 1,
      "lnum" 1;
  }
}

/* .page-head 走全局规则(src/style/index.scss),含展开/折叠过渡 */

/* ---- Page-level actions toolbar ---- */
.adm-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  margin-bottom: 16px;
}

/* ---- Body ---- */
.adm-body {
  display: grid;
  grid-template-columns: 320px 1fr;
  gap: 20px;
  align-items: flex-start;
}
@media (max-width: 1080px) {
  .adm-body {
    grid-template-columns: 1fr;
  }
}

/* ---- 左 aside ---- */
.emp {
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: calc(var(--radius-lg) + 8px);
  padding: 14px 14px 12px;
  display: flex;
  flex-direction: column;
  gap: 12px;
  position: sticky;
  top: 96px;
  max-height: calc(100vh - 110px);
  overflow: hidden;
}
@media (max-width: 1080px) {
  .emp {
    position: static;
    max-height: 480px;
  }
}

.emp-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding-bottom: 10px;
  border-bottom: 1px solid var(--line);
}
.emp-eyebrow {
  font-family: var(--font-sans);
  font-size: 13px;
  letter-spacing: 0;
  color: var(--ink-muted);
  font-weight: 600;
}
.emp-toolbtn {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  height: 26px;
  padding: 0 9px;
  background: transparent;
  border: 1px solid var(--line);
  border-radius: calc(var(--radius-lg) + 2px);
  font-family: var(--font-sans);
  font-size: 12px;
  font-weight: 500;
  color: var(--ink-body);
  cursor: pointer;
  transition: all 0.15s ease-out;

  .mono {
    font-size: 14px;
    line-height: 1;
    color: var(--ink-faint);
  }

  &:hover {
    border-color: var(--brand-600);
    color: var(--brand-600);
    .mono {
      color: var(--brand-600);
    }
  }
}

/* ---- 批量分发条 ---- */
.bulkbar {
  flex-shrink: 0;
  background: color-mix(in srgb, var(--brand-600) 5%, transparent);
  border: 1px solid color-mix(in srgb, var(--brand-600) 20%, transparent);
  border-radius: calc(var(--radius-lg) + 4px);
  padding: 10px 12px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.bb-row {
  display: flex;
  align-items: baseline;
  gap: 6px;
}
.bb-eyebrow {
  font-family: var(--font-sans);
  font-size: 13px;
  font-weight: 600;
  letter-spacing: 0;
  color: var(--ink-muted);
}
.bb-num {
  font-size: 20px;
  font-weight: 600;
  letter-spacing: -0.02em;
  line-height: 1;
  color: var(--brand-600);
}
.bb-text {
  font-size: 12.5px;
  color: var(--ink-body);
}
.bb-clear {
  margin-left: auto;
  background: transparent;
  border: none;
  color: var(--ink-faint);
  font-size: 11px;
  cursor: pointer;
  padding: 2px 4px;
  font-family: var(--font-sans);
  &:hover {
    color: var(--ink-body);
    text-decoration: underline;
    text-underline-offset: 2px;
  }
}
.bb-cta {
  width: 100%;
  height: 34px;
  background: var(--brand-600);
  border: 1px solid var(--brand-600);
  border-radius: calc(var(--radius-lg) + 4px);
  font-family: var(--font-sans);
  font-size: 13px;
  font-weight: 500;
  color: var(--ink-0);
  cursor: pointer;
  transition: background 0.15s ease-out;
  &:hover {
    background: var(--brand-700);
    border-color: var(--brand-700);
  }
}

/* ---- 搜索框 ---- */
.emp-search {
  display: flex;
  align-items: center;
  gap: 8px;
  height: 34px;
  padding: 0 12px;
  background: var(--surface-base);
  border: 1px solid var(--line);
  border-radius: calc(var(--radius-lg) + 4px);
  transition: border-color 0.15s ease-out;

  &:focus-within {
    border-color: var(--brand-600);
  }
}
.emp-search-icon {
  color: var(--ink-faint);
  font-size: 14px;
}
.emp-search-input {
  flex: 1;
  border: none;
  outline: none;
  background: transparent;
  font-family: var(--font-sans);
  font-size: 13.5px;
  color: var(--ink-strong);
  &::placeholder {
    color: var(--ink-faint);
  }
}
.emp-search-clear {
  width: 18px;
  height: 18px;
  border: none;
  background: var(--surface-sunken);
  color: var(--ink-muted);
  border-radius: 999px;
  cursor: pointer;
  font-size: 13px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  &:hover {
    background: var(--ink-300);
    color: var(--surface-panel);
  }
}

/* ---- 树 ---- */
.emp-tree {
  flex: 1;
  overflow-y: auto;
  padding-right: 2px;
  background: transparent;

  :deep(.el-tree-node__content) {
    height: 32px;
  }
  :deep(.el-tree-node__content:hover) {
    background: var(--surface-sunken);
  }
  :deep(.el-tree-node__expand-icon) {
    color: var(--ink-faint);
  }
  :deep(.el-checkbox__inner) {
    border-color: var(--ink-300);
    border-radius: var(--radius-sm);
  }
  :deep(.el-checkbox__input.is-checked .el-checkbox__inner),
  :deep(.el-checkbox__input.is-indeterminate .el-checkbox__inner) {
    background: var(--brand-600);
    border-color: var(--brand-600);
  }
}

.trow {
  display: flex;
  align-items: center;
  justify-content: space-between;
  width: 100%;
  padding-right: 10px;
  font-size: 13.5px;
  cursor: default;

  &.is-clickable {
    cursor: pointer;
  }
  &.is-dept {
    font-weight: 500;
    color: var(--ink-strong);
  }
  &.is-user {
    font-weight: 400;
    color: var(--ink-body);
    &.is-empty .trow-count {
      opacity: 0.36;
    }
    &.is-active {
      color: var(--brand-600);
      font-weight: 500;
    }
  }
}
.trow-label {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.trow-count {
  font-size: 10.5px;
  font-weight: 500;
  color: var(--ink-faint);
  background: var(--surface-base);
  border: 1px solid var(--line);
  padding: 1px 7px;
  border-radius: calc(var(--radius-lg) + 2px);
  min-width: 22px;
  text-align: center;
  letter-spacing: 0.04em;
}
.trow.is-active .trow-count {
  background: var(--brand-600);
  color: var(--ink-0);
  border-color: var(--brand-600);
}

/* ---- 右 main ---- */
.acc {
  display: flex;
  flex-direction: column;
  gap: 16px;
  min-height: 480px;
}

/* 未选员工(空态) */
.acc-pick {
  position: relative;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: calc(var(--radius-lg) + 8px);
  padding: 80px 32px;
  text-align: center;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 14px;
  overflow: hidden;
}
.ap-icon {
  margin: 6px 0 2px;
  :deep(svg) {
    width: 36px;
    height: 36px;
    color: var(--brand-600);
  }
}
.ap-title {
  font-family: var(--font-sans);
  font-size: 17px;
  font-weight: 600;
  letter-spacing: -0.005em;
  color: var(--ink-strong);
  margin: 0;
}
.ap-sub {
  font-family: var(--font-sans);
  font-size: 13px;
  color: var(--ink-muted);
  letter-spacing: 0;
  margin: 0;
}

/* 选中员工 head */
.acc-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding: 18px 20px;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: calc(var(--radius-lg) + 8px);
}
.acc-head-info {
  flex: 1;
  min-width: 0;
}
.acc-eyebrow {
  font-family: var(--font-sans);
  font-size: 13px;
  letter-spacing: 0;
  color: var(--ink-muted);
  font-weight: 600;
  margin-bottom: 6px;
}
.acc-name-row {
  display: flex;
  align-items: baseline;
  gap: 12px;
  flex-wrap: wrap;
}
.acc-name {
  font-family: var(--font-sans);
  font-size: 18px;
  font-weight: 600;
  letter-spacing: -0.01em;
  color: var(--ink-strong);
  margin: 0;
}
.acc-meta-dept {
  font-size: 13.5px;
  color: var(--ink-muted);
}
.acc-meta-count {
  font-family: var(--font-sans);
  font-size: 13px;
  color: var(--ink-faint);
  letter-spacing: 0;
  padding: 2px 8px;
  border: 1px solid var(--line);
  border-radius: calc(var(--radius-lg) + 2px);
}

/* CTA */
.acc-cta {
  flex-shrink: 0;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 36px;
  padding: 0 16px;
  background: var(--brand-600);
  border: 1px solid var(--brand-600);
  border-radius: calc(var(--radius-lg) + 4px);
  font-family: var(--font-sans);
  font-size: 13.5px;
  font-weight: 500;
  color: var(--ink-0);
  cursor: pointer;
  transition: background 0.15s ease-out;
  letter-spacing: 0.02em;

  .mono {
    font-size: 14px;
    line-height: 1;
  }

  &:hover {
    background: var(--brand-700);
    border-color: var(--brand-700);
  }
}

/* 0 账号空态 */
.acc-empty {
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: calc(var(--radius-lg) + 8px);
  padding: 64px 32px;
  text-align: center;
}
.ae-mark {
  font-size: 56px;
  line-height: 1;
  color: var(--ink-300);
  margin-bottom: 14px;
}
.ae-title {
  font-family: var(--font-sans);
  font-size: 16px;
  font-weight: 400;
  color: var(--ink-body);
  margin-bottom: 18px;
}
.ae-cta {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 36px;
  padding: 0 16px;
  background: var(--brand-600);
  border: 1px solid var(--brand-600);
  border-radius: calc(var(--radius-lg) + 4px);
  font-family: var(--font-sans);
  font-size: 13.5px;
  font-weight: 500;
  color: var(--ink-0);
  cursor: pointer;
  transition: background 0.15s ease-out;
  .mono {
    font-size: 14px;
    line-height: 1;
  }
  &:hover {
    background: var(--brand-700);
    border-color: var(--brand-700);
  }
}

/* 危险条 */
.dangerbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 14px;
  background: color-mix(in srgb, var(--danger) 6%, transparent);
  border: 1px solid color-mix(in srgb, var(--danger) 24%, transparent);
  border-radius: calc(var(--radius-lg) + 4px);
}
.db-row {
  display: flex;
  align-items: baseline;
  gap: 6px;
}
.db-eyebrow {
  font-family: var(--font-sans);
  font-size: 13px;
  font-weight: 600;
  letter-spacing: 0;
  color: var(--danger);
}
.db-num {
  font-size: 20px;
  font-weight: 600;
  letter-spacing: -0.02em;
  line-height: 1;
  color: var(--danger);
}
.db-text {
  font-size: 12.5px;
  color: var(--ink-body);
}
.db-actions {
  display: flex;
  gap: 8px;
}
.db-cancel {
  height: 30px;
  padding: 0 12px;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: calc(var(--radius-lg) + 2px);
  font-family: var(--font-sans);
  font-size: 12.5px;
  color: var(--ink-body);
  cursor: pointer;
  transition: all 0.15s ease-out;
  &:hover {
    border-color: var(--ink-400);
    color: var(--ink-strong);
  }
}
.db-go {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 30px;
  padding: 0 12px;
  background: var(--danger);
  border: 1px solid var(--danger);
  border-radius: calc(var(--radius-lg) + 2px);
  font-family: var(--font-sans);
  font-size: 12.5px;
  font-weight: 500;
  color: var(--ink-0);
  cursor: pointer;
  transition: background 0.15s ease-out;
  .mono {
    font-size: 13px;
  }
  &:hover {
    background: color-mix(in srgb, var(--danger) 84%, var(--ink-900));
    border-color: color-mix(in srgb, var(--danger) 84%, var(--ink-900));
  }
}

/* ---- 表格 ---- */
.acc-table {
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: calc(var(--radius-lg) + 8px);
  overflow: hidden;

  &:deep(.el-table__inner-wrapper::before) {
    display: none;
  }
  &:deep(.el-table th.el-table__cell) {
    background: var(--surface-base);
    font-family: var(--font-sans);
    font-size: 13px;
    font-weight: 600;
    letter-spacing: 0;
    color: var(--ink-muted);
    border-bottom: 1px solid var(--line);
  }
  &:deep(.el-table td.el-table__cell) {
    font-size: 13.5px;
    border-bottom: 1px solid var(--line);
    padding: 12px 12px;
  }
  &:deep(.el-table tr:hover > td.el-table__cell) {
    background: var(--surface-sunken);
  }
  &:deep(.el-checkbox__inner) {
    border-color: var(--ink-300);
    border-radius: var(--radius-sm);
  }
  &:deep(.el-checkbox__input.is-checked .el-checkbox__inner),
  &:deep(.el-checkbox__input.is-indeterminate .el-checkbox__inner) {
    background: var(--brand-600);
    border-color: var(--brand-600);
  }
}

.cell-name {
  font-weight: 500;
  color: var(--ink-strong);
  font-size: 14px;
}
.cell-inline {
  display: flex;
  align-items: center;
  gap: 6px;
}
.cell-mono {
  font-size: 13px;
  color: var(--ink-strong);
}
.cell-pwd {
  letter-spacing: 0.05em;
}
.cell-link {
  font-size: 13px;
  color: var(--brand-600);
  text-decoration: none;
  word-break: break-all;
  &:hover {
    text-decoration: underline;
    text-underline-offset: 3px;
  }
}
.cell-time {
  font-size: 12px;
  color: var(--ink-faint);
}
.cell-empty {
  color: var(--ink-300);
  font-size: 12px;
}
.cell-actions {
  display: flex;
  gap: 4px;
}

/* 表内小按钮 */
.ibtn {
  flex-shrink: 0;
  width: 22px;
  height: 22px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  background: transparent;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  color: var(--ink-muted);
  font-family: var(--font-mono);
  font-size: 12px;
  cursor: pointer;
  transition: all 0.15s ease-out;

  &:hover {
    border-color: var(--brand-600);
    color: var(--brand-600);
  }
}

/* ---- Dialog ---- */
.dlg-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 14px;
}
.form-hint {
  margin-left: 8px;
  font-family: var(--font-sans);
  font-size: 13px;
  color: var(--ink-faint);
  letter-spacing: 0;
}
.bulk-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  width: 100%;
  max-height: 132px;
  overflow-y: auto;
  padding: 10px;
  background: var(--surface-base);
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
}
.bulk-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 4px 10px;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  font-size: 12.5px;
  color: var(--ink-strong);
}
.bulk-chip-dept {
  font-family: var(--font-sans);
  font-size: 13px;
  color: var(--ink-faint);
  letter-spacing: 0;
}
.pwd-toggle {
  border: none;
  background: transparent;
  cursor: pointer;
  color: var(--ink-faint);
  display: inline-flex;
  align-items: center;
  font-family: var(--font-mono);
  &:hover {
    color: var(--brand-600);
  }
}

/* ---------- 手机端 ---------- */
@media (max-width: 720px) {
  .adm-page {
    padding: 0 16px 48px;
  }
  /* page-head 默认走全局,这里只单独覆盖横向(本页 padding=16px 而非 48px) */
  .page-head {
    margin-left: -16px;
    margin-right: -16px;
    padding: 22px 16px 16px;
    h2 {
      font-size: 24px;
    }
  }

  .acc-head {
    flex-direction: column;
    align-items: stretch;
    gap: 12px;
  }
  .acc-cta {
    justify-content: center;
  }
  .dlg-grid {
    grid-template-columns: 1fr;
  }
}
</style>
