<script setup lang="ts">
import { ref, computed, onMounted, onUnmounted } from "vue";
import { useRoute } from "vue-router";
import { ElMessage, ElMessageBox } from "element-plus";
import type { FormInstance, FormRules } from "element-plus";
import { http } from "@/utils/http";
import {
  listStores,
  getUserStores,
  setUserStores,
  type Store
} from "@/api/stores";
import { useRenderIcon } from "@/components/ReIcon/src/hooks";
import PageHeader from "@/components/portal/PageHeader.vue";
import MetricGrid from "@/components/portal/MetricGrid.vue";
import MetricCard from "@/components/portal/MetricCard.vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import SegmentedControl from "@/components/portal/SegmentedControl.vue";
import ListRow from "@/components/portal/ListRow.vue";
import MotionList from "@/components/portal/MotionList.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import SelectionBar from "@/components/portal/SelectionBar.vue";
import FactList from "@/components/portal/FactList.vue";
import FactItem from "@/components/portal/FactItem.vue";
import PathTrail from "@/components/portal/PathTrail.vue";
import DeptTree from "@/components/portal/DeptTree.vue";
import AnimatedNumber from "@/components/portal/AnimatedNumber.vue";
import StepList, { type StepItem } from "@/components/portal/StepList.vue";

defineOptions({ name: "SystemUser" });

// el-button 的 :icon 要组件;在这里建一次,别在模板里每次渲染都新建
const IconSync = useRenderIcon("ph/arrow-clockwise");
const IconPlus = useRenderIcon("ph/plus");
const IconSearch = useRenderIcon("ph/magnifying-glass");
const IconEdit = useRenderIcon("ph/pencil-simple");
const IconKey = useRenderIcon("ri/key-2-line");
const IconTrash = useRenderIcon("ph/trash");
const IconDept = useRenderIcon("ph/tree-structure");
const IconStore = useRenderIcon("ri/store-2-line");
const IconCheck = useRenderIcon("ph/check");

// ---------- 类型 ----------
interface User {
  id: number;
  username: string;
  full_name: string;
  phone: string;
  department_id?: number | null; // legacy 单部门(向后兼容,等于 departments[0].id)
  department?: { id: number; name: string }; // legacy 单部门关系
  department_ids?: number[]; // 多部门权威字段
  departments?: { id: number; name: string; is_head_here?: boolean }[];
  is_dept_head?: boolean;
  head_dept_ids?: number[];
  role_id?: number | null;
  role?: { id: number; name: string; code?: string };
  is_active: boolean;
  must_change_password?: boolean;
}
interface Dept {
  id: number;
  name: string;
}
interface Role {
  id: number;
  name: string;
  code?: string;
}

// ---------- 别名 API ----------
async function fetchUserAliases(userId: number): Promise<string[]> {
  const res: any = await http.request<any>(
    "get",
    `/api/users/${userId}/aliases`
  );
  return (res.data ?? res) as string[];
}
async function setUserAliasesApi(userId: number, aliases: string[]) {
  await http.put<any, any>(`/api/users/${userId}/aliases`, {
    data: { aliases }
  });
}

// ---------- 状态 ----------
const tableData = ref<User[]>([]);
const departmentOptions = ref<Dept[]>([]);
const departmentTree = ref<any[]>([]);
const roleOptions = ref<Role[]>([]);
const storeOptions = ref<Store[]>([]);

const loading = ref(false);
const searchDept = ref<number | undefined>(undefined);
const searchRole = ref<number | undefined>(undefined);
const searchStatus = ref<"all" | "active" | "default_pwd" | "disabled">("all");
const keyword = ref("");

// 三栏:左部门树
const treeDeptId = ref<number | null>(null); // null = 全部
const includeChildren = ref(true); // 选某部门时是否含子部门

// 中:选中员工(显示在右 inspector)
const inspectedId = ref<number | null>(null);

// 中:多选(commit 2 用)
const selectedIds = ref<Set<number>>(new Set());

// inspector 数据(右栏需要的店铺/别名)
const inspectorStores = ref<number[]>([]);
const inspectorAliases = ref<string[]>([]);

// 抽屉
const drawerVisible = ref(false);
const isEdit = ref(false);
const submitLoading = ref(false);
const formRef = ref<FormInstance>();

const formData = ref({
  id: 0,
  username: "",
  password: "",
  full_name: "",
  phone: "",
  email: "",
  department_ids: [] as number[], // 多部门数组(权威)
  role_id: null as number | null,
  is_active: true,
  store_ids: [] as number[],
  aliases: [] as string[]
});

const rules: FormRules = {
  username: [{ required: true, message: "请输入账号", trigger: "blur" }],
  password: [{ required: true, message: "请输入密码", trigger: "blur" }],
  full_name: [{ required: true, message: "请输入姓名", trigger: "blur" }],
  phone: [{ required: true, message: "请输入电话", trigger: "blur" }],
  department_ids: [
    {
      required: true,
      message: "请至少选择一个部门",
      trigger: "change",
      validator: (_r: any, v: any, cb: any) => {
        if (Array.isArray(v) && v.length > 0) cb();
        else cb(new Error("请至少选择一个部门"));
      }
    }
  ],
  role_id: [{ required: true, message: "请选择角色", trigger: "change" }]
};

const syncing = ref(false);

// ---------- 业务库变更预览(sync banner) ----------
interface SyncDiff {
  field: string;
  label: string;
  before: any;
  after: any;
  before_ids?: number[];
  after_ids?: number[];
  after_missing_paths?: string[];
}
interface SyncAdded {
  phone: string;
  full_name: string;
  dept_path: string;
  email?: string;
  title?: string;
  supervisor?: string;
}
interface SyncChanged {
  user_id: number;
  username: string;
  full_name: string;
  phone: string;
  diffs: SyncDiff[];
  biz?: any;
}
interface SyncMissing {
  user_id: number;
  username: string;
  full_name: string;
  phone: string;
  departments: { id: number; name: string }[];
  is_active: boolean;
  reason: string;
}
interface SyncPreview {
  added: SyncAdded[];
  changed: SyncChanged[];
  missing: SyncMissing[];
  biz_total: number;
  biz_inactive_total: number;
  portal_total: number;
}

const syncPreview = ref<SyncPreview | null>(null);
const syncPreviewLoading = ref(false);
const reviewOpen = ref(false); // 「逐条处理」浮动面板
const reviewTab = ref<"added" | "changed" | "missing">("changed");
const syncBannerDismissed = ref(false); // session-only,刷新就回来
const applyingId = ref<number | null>(null);

async function loadSyncPreview() {
  syncPreviewLoading.value = true;
  try {
    const res: any = await http.request<any>("get", "/api/users/sync/preview");
    syncPreview.value = (res.data ?? res) as SyncPreview;
  } catch (e: any) {
    console.warn("[sync-preview]", e);
    // 静默失败 — banner 不出现就行
  } finally {
    syncPreviewLoading.value = false;
  }
}

const syncDiffTotal = computed(
  () =>
    (syncPreview.value?.added.length || 0) +
    (syncPreview.value?.changed.length || 0) +
    (syncPreview.value?.missing.length || 0)
);

const reviewTabs = computed(() => [
  {
    label: "资料改动",
    value: "changed" as const,
    count: syncPreview.value?.changed.length || 0
  },
  {
    label: "已不在通讯录",
    value: "missing" as const,
    count: syncPreview.value?.missing.length || 0
  },
  {
    label: "待新增",
    value: "added" as const,
    count: syncPreview.value?.added.length || 0
  }
]);

// 提示条的一句话:「3 人资料有改动 · 1 人已不在通讯录 · 2 人待新增」
const syncSummary = computed(() => {
  const p = syncPreview.value;
  if (!p) return "";
  return [
    p.changed.length && `${p.changed.length} 人资料有改动`,
    p.missing.length && `${p.missing.length} 人已不在通讯录`,
    p.added.length && `${p.added.length} 人待新增`
  ]
    .filter(Boolean)
    .join(" · ");
});

function openReview() {
  // 打开时落在第一类还有待处理的
  const p = syncPreview.value;
  if (p && !p.changed.length)
    reviewTab.value = p.missing.length ? "missing" : "added";
  reviewOpen.value = true;
}

function diffText(v: any): string {
  return Array.isArray(v) ? v.join("、") : v || "—";
}

async function applyChange(c: SyncChanged, fields: string[]) {
  applyingId.value = c.user_id;
  try {
    await http.post(`/api/users/${c.user_id}/apply-business-changes`, {
      data: { fields }
    });
    ElMessage.success(`已应用「${c.full_name}」的变更`);
    await Promise.all([fetchData(), loadSyncPreview()]);
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || "应用失败");
  } finally {
    applyingId.value = null;
  }
}

async function deactivateMissing(m: SyncMissing) {
  try {
    await ElMessageBox.confirm(
      `停用「${m.full_name}」?他将无法登录,但账号清单等数据保留(可重新启用)`,
      "停用员工",
      { type: "warning", confirmButtonText: "停用", cancelButtonText: "取消" }
    );
    applyingId.value = m.user_id;
    await http.post(`/api/users/${m.user_id}/deactivate`);
    ElMessage.success(`已停用「${m.full_name}」`);
    await Promise.all([fetchData(), loadSyncPreview()]);
  } catch (e: any) {
    if (e === "cancel" || e === "close") return;
    ElMessage.error(e?.response?.data?.detail || e?.message || "停用失败");
  } finally {
    applyingId.value = null;
  }
}

async function activateMissing(m: SyncMissing) {
  try {
    applyingId.value = m.user_id;
    await http.post(`/api/users/${m.user_id}/activate`);
    ElMessage.success(`已启用「${m.full_name}」`);
    await Promise.all([fetchData(), loadSyncPreview()]);
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || "启用失败");
  } finally {
    applyingId.value = null;
  }
}

// ---------- 拉取 ----------
// 一次拉全部,左树 + 过滤条本地处理(全员量级,后端 /api/users 不分页)
async function fetchData() {
  loading.value = true;
  try {
    const res = await http.request<any>("get", "/api/users");
    const data = res.data || res;
    tableData.value = Array.isArray(data) ? data : [];
  } catch (e) {
    console.error(e);
  } finally {
    loading.value = false;
  }
}

async function fetchDepartments() {
  try {
    const res = await http.request<any>("get", "/api/departments");
    const data = res.data || res;
    if (Array.isArray(data)) departmentOptions.value = data;
    const tres = await http.request<any>("get", "/api/departments/tree");
    const tdata = (tres as any).data ?? tres;
    departmentTree.value = Array.isArray(tdata) ? tdata : [];
  } catch (e) {
    console.error(e);
  }
}
async function fetchRoles() {
  const res = await http.request<any>("get", "/api/roles");
  const data = res.data || res;
  if (Array.isArray(data)) roleOptions.value = data;
}
async function fetchStoresList() {
  try {
    const res: any = await listStores();
    storeOptions.value = (res.data ?? res) as Store[];
  } catch (e) {
    console.error(e);
  }
}

const route = useRoute();

onMounted(async () => {
  await Promise.all([
    fetchData(),
    fetchDepartments(),
    fetchRoles(),
    fetchStoresList()
  ]);
  // ?focus= 支持:权限总览等页跳转过来直接定位某员工
  const f = Number(route.query.focus);
  if (f) {
    const u = tableData.value.find(x => x.id === f);
    if (u) selectUser(u);
  }
  // 业务库 sync preview 在主数据加载后异步拉,banner 出现的稍晚一点不阻塞页面
  loadSyncPreview();
});

// ---------- 派生 ----------

// 部门树:扁平 + 后代映射
interface FlatDept {
  id: number;
  name: string;
  depth: number;
  descendants: number[];
}
const deptIndex = computed<Map<number, FlatDept>>(() => {
  const map = new Map<number, FlatDept>();
  const walk = (nodes: any[], depth: number) => {
    for (const n of nodes) {
      const desc: number[] = [];
      const collect = (cs?: any[]) => {
        if (!cs) return;
        for (const c of cs) {
          desc.push(c.id);
          collect(c.children);
        }
      };
      collect(n.children);
      map.set(n.id, { id: n.id, name: n.name, depth, descendants: desc });
      if (n.children?.length) walk(n.children, depth + 1);
    }
  };
  walk(departmentTree.value, 0);
  return map;
});

// 员工 → 部门 id 列表(departments[] 权威,legacy 单部门 fallback)
function userDeptIds(u: User): number[] {
  if (u.departments?.length) return u.departments.map(d => d.id);
  const did = u.department?.id ?? u.department_id;
  return did != null ? [did] : [];
}

// 部门 → 员工数(直属 + 含子部门;uid 集合去重,一人跨父子部门不重复计)
const userCountByDept = computed(() => {
  const direct = new Map<number, Set<number>>();
  for (const u of tableData.value) {
    for (const did of userDeptIds(u)) {
      let s = direct.get(did);
      if (!s) {
        s = new Set<number>();
        direct.set(did, s);
      }
      s.add(u.id);
    }
  }
  const total = new Map<number, number>();
  for (const [id, fd] of deptIndex.value.entries()) {
    const uids = new Set<number>(direct.get(id) || []);
    for (const dd of fd.descendants)
      direct.get(dd)?.forEach(uid => uids.add(uid));
    total.set(id, uids.size);
  }
  return { direct, total };
});

function deptUserCount(id: number, includeKids = true): number {
  return includeKids
    ? userCountByDept.value.total.get(id) || 0
    : userCountByDept.value.direct.get(id)?.size || 0;
}

// 经左树过滤后的员工集
const deptScopedData = computed<User[]>(() => {
  if (treeDeptId.value != null) {
    const allowed = new Set<number>([treeDeptId.value]);
    if (includeChildren.value) {
      deptIndex.value
        .get(treeDeptId.value)
        ?.descendants.forEach(d => allowed.add(d));
    }
    return tableData.value.filter(u =>
      userDeptIds(u).some(id => allowed.has(id))
    );
  }
  return tableData.value;
});

// 中列表:过滤后
const filteredData = computed(() => {
  return deptScopedData.value.filter(u => {
    if (searchRole.value && u.role?.id !== searchRole.value) return false;
    if (
      searchStatus.value === "active" &&
      (!u.is_active || u.must_change_password)
    )
      return false;
    // 和统计卡同一口径:默认密码只算还能登录的人
    if (
      searchStatus.value === "default_pwd" &&
      !(u.is_active && u.must_change_password)
    )
      return false;
    if (searchStatus.value === "disabled" && u.is_active) return false;
    const kw = keyword.value.trim().toLowerCase();
    if (!kw) return true;
    return [u.username, u.full_name, u.phone]
      .filter(Boolean)
      .some(v => String(v).toLowerCase().includes(kw));
  });
});

const stats = computed(() => {
  const total = tableData.value.length;
  let dpwd = 0,
    disabled = 0;
  for (const u of tableData.value) {
    if (!u.is_active) disabled++;
    else if (u.must_change_password) dpwd++;
  }
  return { total, dpwd, disabled, normal: total - dpwd - disabled };
});

// 统计卡就是状态筛选;再点一次当前那张回到全部
function pickStatus(s: typeof searchStatus.value) {
  searchStatus.value = searchStatus.value === s ? "all" : s;
}

// 列表切筛选时整块淡出淡入(动效件 ⑤)
const listKey = computed(() =>
  [
    searchStatus.value,
    treeDeptId.value,
    includeChildren.value,
    searchRole.value
  ].join("|")
);

// 行第二行:部门名,组长写在括号里
function deptText(u: User): string {
  if (u.departments?.length)
    return u.departments
      .map(d => d.name + (d.is_head_here ? "（组长）" : ""))
      .join("、");
  return u.department?.name || "未分配部门";
}

// inspector
const inspectedUser = computed<User | null>(() => {
  if (inspectedId.value == null) return null;
  return tableData.value.find(u => u.id === inspectedId.value) || null;
});

// 部门面包屑(从 inspectedUser 的 department 一路向上)
function deptBreadcrumb(deptId: number | null | undefined): string[] {
  if (deptId == null) return [];
  // 从 tree 里找路径
  const trail: string[] = [];
  const findPath = (nodes: any[], path: string[]): boolean => {
    for (const n of nodes) {
      const p = [...path, n.name];
      if (n.id === deptId) {
        trail.push(...p);
        return true;
      }
      if (n.children?.length && findPath(n.children, p)) return true;
    }
    return false;
  };
  findPath(departmentTree.value, []);
  return trail;
}

// 详情里的部门:每个部门一条完整路径;老数据只有单部门字段时照样显示
const inspectorDepts = computed(() => {
  const u = inspectedUser.value;
  if (!u) return [];
  let list: { id: number; name: string; is_head_here?: boolean }[] =
    u.departments || [];
  if (!list.length) {
    const did = u.department?.id ?? u.department_id;
    if (did != null)
      list = [{ id: did, name: u.department?.name || deptNameById(did) }];
  }
  return list.map(d => {
    const trail = deptBreadcrumb(d.id);
    return {
      id: d.id,
      head: !!d.is_head_here,
      trail: trail.length ? trail : [d.name]
    };
  });
});

function deptNameById(id: number): string {
  return (
    deptIndex.value.get(id)?.name ||
    departmentOptions.value.find(d => d.id === id)?.name ||
    `#${id}`
  );
}

async function loadInspectorExtras(uid: number) {
  inspectorStores.value = [];
  inspectorAliases.value = [];
  try {
    const [s, a] = await Promise.all([
      getUserStores(uid),
      fetchUserAliases(uid)
    ]);
    inspectorStores.value = ((s as any).data ?? s) as number[];
    inspectorAliases.value = a || [];
  } catch (e) {
    console.error("[user] inspector extras", e);
  }
}

function selectUser(u: User) {
  inspectedId.value = u.id;
  loadInspectorExtras(u.id);
}
function clearInspector() {
  inspectedId.value = null;
}

function storeNameById(id: number): string {
  const s = storeOptions.value.find(x => x.id === id);
  if (!s) return `#${id}`;
  // 代号与名称相同就只显示一次,避免 "DEMO-8544-UK · DEMO-8544-UK"
  if (s.code && s.code !== s.name) return `${s.name} · ${s.code}`;
  return s.name;
}

// ---------- 多选 ----------
function toggleSelect(uid: number, event?: MouseEvent) {
  event?.stopPropagation();
  const next = new Set(selectedIds.value);
  if (next.has(uid)) next.delete(uid);
  else next.add(uid);
  selectedIds.value = next;
}
function selectAllVisible() {
  const next = new Set(selectedIds.value);
  for (const u of filteredData.value) next.add(u.id);
  selectedIds.value = next;
}
function clearSelection() {
  selectedIds.value = new Set();
}
function isSelected(uid: number): boolean {
  return selectedIds.value.has(uid);
}
const allVisibleSelected = computed(() => {
  if (!filteredData.value.length) return false;
  return filteredData.value.every(u => selectedIds.value.has(u.id));
});
const someVisibleSelected = computed(
  () =>
    !allVisibleSelected.value &&
    filteredData.value.some(u => selectedIds.value.has(u.id))
);

// ---------- 批量动作 ----------
const bulkBusy = ref(false);

async function runBulk<T>(
  ids: number[],
  fn: (id: number) => Promise<T>
): Promise<{ success: number; fail: number }> {
  const results = await Promise.allSettled(ids.map(fn));
  let success = 0,
    fail = 0;
  for (const r of results) r.status === "fulfilled" ? success++ : fail++;
  return { success, fail };
}

async function bulkChangeDept(targetDeptId: number) {
  if (!selectedIds.value.size) return;
  const ids = [...selectedIds.value];
  const target = deptIndex.value.get(targetDeptId);
  try {
    await ElMessageBox.confirm(
      `将选中的 ${ids.length} 人改到「${target?.name || ""}」?该操作会替换他们原有的全部部门。`,
      "批量改部门",
      { type: "warning", confirmButtonText: "改部门" }
    );
  } catch {
    return;
  }
  bulkBusy.value = true;
  try {
    const r = await runBulk(ids, id =>
      http.put(`/api/users/${id}`, { data: { department_ids: [targetDeptId] } })
    );
    ElMessage.success(
      `已将 ${r.success} 人改到「${target?.name || ""}」${r.fail ? `,失败 ${r.fail}` : ""}`
    );
    clearSelection();
    fetchData();
  } finally {
    bulkBusy.value = false;
  }
}

async function bulkResetPassword() {
  if (!selectedIds.value.size) return;
  try {
    await ElMessageBox.confirm(
      `把选中的 ${selectedIds.value.size} 人密码全部重置为默认密码 REPLACE_ME_EXTERNAL_SECRET?`,
      "批量重置密码",
      { type: "warning", confirmButtonText: "重置" }
    );
  } catch {
    return;
  }
  const ids = [...selectedIds.value];
  bulkBusy.value = true;
  try {
    const r = await runBulk(ids, id =>
      http.post(`/api/users/${id}/reset-password`)
    );
    ElMessage.success(
      `已重置 ${r.success} 人${r.fail ? `,失败 ${r.fail}` : ""}`
    );
    clearSelection();
    fetchData();
  } finally {
    bulkBusy.value = false;
  }
}

async function bulkToggleActive(active: boolean) {
  if (!selectedIds.value.size) return;
  const ids = [...selectedIds.value];
  bulkBusy.value = true;
  try {
    const r = await runBulk(ids, id =>
      http.put(`/api/users/${id}`, { data: { is_active: active } })
    );
    ElMessage.success(
      `${active ? "已启用" : "已禁用"} ${r.success} 人${r.fail ? `,失败 ${r.fail}` : ""}`
    );
    clearSelection();
    fetchData();
  } finally {
    bulkBusy.value = false;
  }
}

async function bulkAddStores(addStoreIds: number[]) {
  if (!selectedIds.value.size || !addStoreIds.length) return;
  const ids = [...selectedIds.value];
  bulkBusy.value = true;
  try {
    const r = await runBulk(ids, async id => {
      const cur: any = await getUserStores(id);
      const curList = ((cur.data ?? cur) as number[]) || [];
      const merged = [...new Set([...curList, ...addStoreIds])];
      return setUserStores(id, merged);
    });
    ElMessage.success(
      `${r.success} 人加上 ${addStoreIds.length} 个店铺权限${r.fail ? `,失败 ${r.fail}` : ""}`
    );
    clearSelection();
    fetchData();
  } finally {
    bulkBusy.value = false;
  }
}

async function bulkDelete() {
  if (!selectedIds.value.size) return;
  try {
    await ElMessageBox.confirm(
      `永久删除选中的 ${selectedIds.value.size} 人?此操作不可撤销。`,
      "批量删除",
      {
        type: "warning",
        confirmButtonText: "删除",
        confirmButtonClass: "el-button--danger"
      }
    );
  } catch {
    return;
  }
  const ids = [...selectedIds.value];
  bulkBusy.value = true;
  try {
    const r = await runBulk(ids, id => http.delete(`/api/users/${id}`));
    ElMessage.success(
      `已删除 ${r.success} 人${r.fail ? `,失败 ${r.fail}` : ""}`
    );
    clearSelection();
    if (inspectedId.value && ids.includes(inspectedId.value)) clearInspector();
    fetchData();
  } finally {
    bulkBusy.value = false;
  }
}

// 批量动作的下拉(改部门 / 加店铺)
const showDeptMenu = ref(false);
const showStoreMenu = ref(false);
const storeAddSelection = ref<number[]>([]);
function commitStoreMenu() {
  bulkAddStores(storeAddSelection.value);
  storeAddSelection.value = [];
  showStoreMenu.value = false;
}

// ---------- 新增 / 编辑 ----------
// 当前编辑行担任组长的部门数(编辑抽屉只读 hint 用)
const editingHeadDeptCount = computed(() => {
  if (!isEdit.value) return 0;
  const u = tableData.value.find(x => x.id === formData.value.id);
  return u?.head_dept_ids?.length || 0;
});

function openCreate() {
  isEdit.value = false;
  formData.value = {
    id: 0,
    username: "",
    password: "",
    full_name: "",
    phone: "",
    email: "",
    department_ids: [],
    role_id: null,
    is_active: true,
    store_ids: [],
    aliases: []
  };
  drawerVisible.value = true;
}

async function openEdit(row: User) {
  isEdit.value = true;
  // 部门:优先用多部门数组,fallback 单部门
  const deptIds =
    row.department_ids &&
    Array.isArray(row.department_ids) &&
    row.department_ids.length > 0
      ? row.department_ids
      : row.departments?.length
        ? row.departments.map(d => d.id)
        : row.department?.id
          ? [row.department.id]
          : row.department_id
            ? [row.department_id]
            : [];
  formData.value = {
    id: row.id,
    username: row.username,
    password: "",
    full_name: row.full_name || "",
    phone: row.phone || "",
    email: "",
    department_ids: deptIds,
    role_id: row.role?.id ?? row.role_id ?? null,
    is_active: row.is_active,
    store_ids: [],
    aliases: []
  };
  drawerVisible.value = true;
  try {
    const [storesRes, aliasesArr] = await Promise.all([
      getUserStores(row.id),
      fetchUserAliases(row.id)
    ]);
    formData.value.store_ids = ((storesRes as any).data ??
      storesRes) as number[];
    formData.value.aliases = aliasesArr || [];
  } catch (e) {
    console.error("[user] load extras failed", e);
  }
}

async function handleSubmit() {
  if (!formRef.value) return;
  await formRef.value.validate();
  submitLoading.value = true;
  try {
    const data: any = { ...formData.value };
    const storeIds = data.store_ids as number[];
    const aliases = data.aliases as string[];
    delete data.store_ids;
    delete data.aliases;
    let userId = formData.value.id;
    if (isEdit.value) {
      delete data.password;
      delete data.username;
      delete data.email;
      await http.put(`/api/users/${userId}`, { data });
    } else {
      const res: any = await http.post("/api/users", { data });
      userId = (res.data?.id ?? res.id) as number;
    }
    if (userId) {
      try {
        await Promise.all([
          setUserStores(userId, storeIds || []),
          setUserAliasesApi(userId, aliases || [])
        ]);
      } catch (e) {
        console.error("[user] sync extras failed", e);
      }
    }
    ElMessage.success(isEdit.value ? "已更新" : "已创建");
    drawerVisible.value = false;
    fetchData();
  } catch (e: any) {
    ElMessage.error(e?.message || "保存失败");
  } finally {
    submitLoading.value = false;
  }
}

async function handleDelete(row: User) {
  try {
    await ElMessageBox.confirm(
      `确定删除「${row.full_name || row.username}」?`,
      "提示",
      { type: "warning" }
    );
    await http.delete(`/api/users/${row.id}`);
    ElMessage.success("已删除");
    fetchData();
  } catch (e: any) {
    if (e !== "cancel") ElMessage.error(e?.message || "删除失败");
  }
}

async function handleResetPassword(row: User) {
  try {
    await ElMessageBox.confirm(
      `将「${row.full_name || row.username}」的密码重置为默认密码 "REPLACE_ME_EXTERNAL_SECRET",该用户下次登录强制改密。继续?`,
      "重置密码",
      { type: "warning", confirmButtonText: "重置" }
    );
    await http.post(`/api/users/${row.id}/reset-password`);
    ElMessage.success("已重置为默认密码 REPLACE_ME_EXTERNAL_SECRET");
    fetchData();
  } catch (e: any) {
    if (e !== "cancel") ElMessage.error(e?.message || "重置失败");
  }
}

// ---------- 从飞书同步(浮动面板:开始前 → 进行中 → 结果) ----------
// 后端一次请求跑完两步(飞书 → 业务库 → 网站库),中途不回报进度:
// 进行中只显示已用时间,不画百分比;结果回来再把两步的数字亮出来。
type SyncState = "idle" | "running" | "done" | "fail1" | "fail2" | "timeout";
const syncOpen = ref(false);
const syncState = ref<SyncState>("idle");
const syncElapsed = ref(0); // 秒
const syncFinishedAt = ref<Date | null>(null);
const syncError = ref("");
const syncResult = ref<{ business: any; portal: any }>({
  business: {},
  portal: {}
});
const justSynced = ref(false); // 页头按钮完成后绿 4 秒
let syncTimer: ReturnType<typeof setInterval> | undefined;
let justSyncedTimer: ReturnType<typeof setTimeout> | undefined;

// 「上次用时」只存在这台电脑的浏览器里,没有就不显示
const LAST_SYNC_KEY = "portal:users:last-feishu-sync";
function readLastSync(): { at: string; sec: number } | null {
  try {
    const v = JSON.parse(localStorage.getItem(LAST_SYNC_KEY) || "null");
    return v && typeof v.sec === "number" ? v : null;
  } catch {
    return null;
  }
}
const lastSync = ref(readLastSync());

function clockText(sec: number): string {
  const s = Math.max(0, Math.floor(sec));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}
function timeText(d: Date): string {
  const hm = `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
  const today = new Date().toDateString() === d.toDateString();
  return today ? `今天 ${hm}` : `${d.getMonth() + 1}月${d.getDate()}日 ${hm}`;
}

function openSync() {
  // 上一次成功的结果看过就翻篇;失败 / 超时留着,点开能看到原因
  if (syncState.value === "done") syncState.value = "idle";
  reviewOpen.value = false;
  syncOpen.value = true;
}

const syncSubtitle = computed(() => {
  switch (syncState.value) {
    case "running":
      return "正在同步…";
    case "done":
      return `${syncFinishedAt.value ? timeText(syncFinishedAt.value).replace("今天 ", "") : ""} 完成，用时 ${clockText(syncElapsed.value)}`;
    case "timeout":
      return "没有收到结果";
    case "fail1":
    case "fail2":
      return "没有同步完";
    default:
      return "把飞书通讯录的变化同步到网站";
  }
});

const syncSteps = computed<StepItem[]>(() => {
  const st = syncState.value;
  const pull: StepItem = {
    key: "pull",
    title: "拉取飞书通讯录，更新业务库",
    status: "wait",
    desc: "人员以飞书为准：飞书里已移除的人，会从业务库删除；飞书没有的字段保留原值。"
  };
  const push: StepItem = {
    key: "push",
    title: "把新人同步到网站",
    status: "wait",
    desc: "只新建账号和部门，不改网站里已有的人。新账号默认密码 REPLACE_ME_EXTERNAL_SECRET。"
  };
  if (st === "running") pull.status = "run";
  if (st === "done") pull.status = push.status = "done";
  if (st === "fail1") {
    pull.status = "fail";
    pull.desc = syncError.value;
    push.status = "skip";
    push.desc = "第 1 步没成功，这一步没有跑。";
  }
  if (st === "fail2") {
    pull.status = "done";
    push.status = "fail";
    push.desc = syncError.value;
  }
  if (st === "timeout") {
    pull.status = push.status = "unknown";
    pull.desc = `等了 ${clockText(syncElapsed.value)} 没有收到服务器的回复。`;
    push.desc = "不知道有没有跑到这一步。";
  }
  return [pull, push];
});

const syncSkipped = computed(() => {
  const p = syncResult.value.portal || {};
  const incomplete =
    (p.skipped_no_phone_count ?? 0) +
    (p.skipped_no_name_count ?? 0) +
    (p.skipped_dup_phone_count ?? 0);
  const existing = p.skipped_existing_count ?? 0;
  const status = p.skipped_status_count ?? 0;
  return {
    existing,
    status,
    incomplete,
    total: existing + status + incomplete
  };
});

const syncCreated = computed(() => syncResult.value.portal.created ?? 0);
const pullStats = computed(() => {
  const b = syncResult.value.business || {};
  return [
    { label: "拉取", value: b.fetched ?? 0 },
    { label: "新增", value: b.inserted ?? 0 },
    { label: "更新", value: b.updated ?? 0 },
    { label: "删除", value: b.deleted ?? 0 },
    { label: "没变", value: b.unchanged ?? 0 }
  ];
});
const pushStats = computed(() => [
  { label: "新建员工", value: syncCreated.value },
  {
    label: "新建部门",
    value: syncResult.value.portal.departments_created ?? 0
  },
  { label: "跳过", value: syncSkipped.value.total }
]);

function stopSyncTimer() {
  if (syncTimer) clearInterval(syncTimer);
  syncTimer = undefined;
}
onUnmounted(() => {
  stopSyncTimer();
  if (justSyncedTimer) clearTimeout(justSyncedTimer);
});

async function runSync() {
  syncState.value = "running";
  syncing.value = true;
  syncError.value = "";
  syncResult.value = { business: {}, portal: {} };
  syncElapsed.value = 0;
  const t0 = Date.now();
  stopSyncTimer();
  syncTimer = setInterval(() => {
    syncElapsed.value = (Date.now() - t0) / 1000;
  }, 1000);
  try {
    const res: any = await http.post("/api/users/sync/from-feishu", {
      timeout: 120_000
    });
    const d = res.data ?? res;
    syncResult.value = {
      business: d.feishu_to_business ?? {},
      portal: d.business_to_portal ?? {}
    };
    syncElapsed.value = (Date.now() - t0) / 1000;
    syncState.value = "done";
    syncFinishedAt.value = new Date();
    lastSync.value = { at: new Date().toISOString(), sec: syncElapsed.value };
    try {
      localStorage.setItem(LAST_SYNC_KEY, JSON.stringify(lastSync.value));
    } catch {
      // 浏览器不让存就算了,只是少一个参照
    }
    justSynced.value = true;
    if (justSyncedTimer) clearTimeout(justSyncedTimer);
    justSyncedTimer = setTimeout(() => (justSynced.value = false), 4000);
    if (!syncOpen.value)
      ElMessage.success(
        `飞书同步完成：网站新建 ${syncResult.value.portal.created ?? 0} 人`
      );
    await Promise.all([fetchData(), loadSyncPreview()]);
  } catch (e: any) {
    syncElapsed.value = (Date.now() - t0) / 1000;
    const detail = e?.response?.data?.detail;
    const message =
      (typeof detail === "object" ? detail?.message : detail) ||
      e?.message ||
      "同步失败";
    const timedOut =
      !e?.response &&
      (["ECONNABORTED", "ETIMEDOUT"].includes(e?.code) ||
        /timeout/i.test(String(e?.message || "")));
    if (timedOut) {
      // 前端等满 2 分钟;服务器那边可能还在跑
      syncState.value = "timeout";
    } else if (detail?.business_updated) {
      syncResult.value = {
        business: detail.feishu_to_business ?? {},
        portal: {}
      };
      syncState.value = "fail2";
    } else {
      syncState.value = "fail1";
    }
    syncError.value = message;
    if (!syncOpen.value)
      ElMessage.warning("飞书同步没有完成，点「从飞书同步」看原因");
  } finally {
    stopSyncTimer();
    syncing.value = false;
  }
}

async function refreshAfterTimeout() {
  syncOpen.value = false;
  syncState.value = "idle";
  await Promise.all([fetchData(), loadSyncPreview()]);
}

function userStatusInfo(u: User): { label: string; type: any } {
  if (!u.is_active) return { label: "已禁用", type: "info" };
  if (u.must_change_password) return { label: "默认密码", type: "warning" };
  return { label: "正常", type: "success" };
}
</script>

<template>
  <div class="user-page">
    <PageHeader
      title="员工管理"
      :subtitle="`${stats.total} 人在编 · 资料以飞书通讯录为准`"
      icon="ri/team-line"
    >
      <!-- 进行中还能点,点了回到同步面板;完成后绿 4 秒再变回来 -->
      <el-button
        v-if="syncState === 'running'"
        class="studio-ghost sync-btn is-running"
        @click="syncOpen = true"
      >
        <span class="spin-ic" aria-hidden="true" />
        同步中
        <span class="sync-clock">{{ clockText(syncElapsed) }}</span>
      </el-button>
      <el-button
        v-else-if="justSynced"
        class="studio-ghost sync-btn is-synced"
        :icon="IconCheck"
        @click="openSync"
      >
        已同步
      </el-button>
      <el-button v-else class="studio-ghost" :icon="IconSync" @click="openSync">
        从飞书同步
      </el-button>
      <el-button class="studio-primary" :icon="IconPlus" @click="openCreate">
        新增员工
      </el-button>
    </PageHeader>

    <!-- 统计卡就是状态筛选:点「默认密码」列表只剩这些人,再点一次回到全部 -->
    <MetricGrid class="up-metrics">
      <MetricCard
        label="在编"
        :value="stats.total"
        caption="全部员工"
        animate
        clickable
        :active="searchStatus === 'all'"
        @click="pickStatus('all')"
      />
      <MetricCard
        label="正常"
        :value="stats.normal"
        caption="可以正常登录"
        animate
        clickable
        :active="searchStatus === 'active'"
        @click="pickStatus('active')"
      />
      <MetricCard
        label="默认密码"
        :value="stats.dpwd"
        :tone="stats.dpwd ? 'warning' : 'default'"
        caption="要提醒本人改密"
        animate
        clickable
        :active="searchStatus === 'default_pwd'"
        @click="pickStatus('default_pwd')"
      />
      <MetricCard
        label="已禁用"
        :value="stats.disabled"
        caption="不能登录"
        animate
        clickable
        :active="searchStatus === 'disabled'"
        @click="pickStatus('disabled')"
      />
    </MetricGrid>

    <!-- 和飞书通讯录的差异:一行常驻提示,逐条处理放浮动面板 -->
    <Transition name="motion-fade">
      <NoticeBar
        v-if="syncPreview && syncDiffTotal > 0 && !syncBannerDismissed"
        class="up-notice"
        :title="`飞书通讯录和网站有 ${syncDiffTotal} 处不一致`"
        :description="syncSummary"
      >
        <template #actions>
          <el-button class="studio-ghost" size="small" @click="openReview">
            逐条处理
          </el-button>
          <button
            type="button"
            class="link-btn"
            @click="syncBannerDismissed = true"
          >
            本次先收起
          </button>
        </template>
      </NoticeBar>
    </Transition>

    <div class="up-console">
      <!-- 左:部门树 -->
      <SectionCard class="up-tree" title="部门" flush>
        <div class="tree-scroll">
          <DeptTree
            v-model="treeDeptId"
            :data="departmentTree"
            :count="n => deptUserCount(n.id, includeChildren)"
            all-label="全部"
            :all-count="stats.total"
          />
        </div>
        <template #footer>
          <div class="tree-foot">
            <span>含子部门员工</span>
            <el-switch v-model="includeChildren" aria-label="含子部门员工" />
          </div>
        </template>
      </SectionCard>

      <!-- 中:员工列表 -->
      <SectionCard class="up-list" flush>
        <!-- 勾选后工具条原地换成批量操作条(动效件 ⑤) -->
        <div :class="['list-bar', { 'is-selecting': selectedIds.size }]">
          <Transition name="motion-swap" mode="out-in">
            <SelectionBar
              v-if="selectedIds.size"
              key="selection"
              :count="selectedIds.size"
              unit="人"
              @clear="clearSelection"
            >
              <el-popover trigger="click" :width="260" placement="bottom-start">
                <template #reference>
                  <el-button
                    class="studio-ghost"
                    size="small"
                    :icon="IconDept"
                    :disabled="bulkBusy"
                  >
                    改部门
                  </el-button>
                </template>
                <div class="bulk-pop">
                  <div class="bulk-pop-title">改到哪个部门</div>
                  <el-tree
                    :data="departmentTree"
                    :props="{ label: 'name', children: 'children' }"
                    node-key="id"
                    :expand-on-click-node="false"
                    :default-expand-all="false"
                    @node-click="(d: any) => bulkChangeDept(d.id)"
                  />
                </div>
              </el-popover>
              <el-popover
                v-model:visible="showStoreMenu"
                trigger="click"
                :width="320"
                placement="bottom-start"
              >
                <template #reference>
                  <el-button
                    class="studio-ghost"
                    size="small"
                    :icon="IconStore"
                    :disabled="bulkBusy"
                  >
                    加店铺权限
                  </el-button>
                </template>
                <div class="bulk-pop">
                  <div class="bulk-pop-title">追加店铺权限（原有的保留）</div>
                  <el-select
                    v-model="storeAddSelection"
                    multiple
                    filterable
                    placeholder="选择要追加的店铺"
                    class="bulk-pop-select"
                  >
                    <el-option
                      v-for="s in storeOptions"
                      :key="s.id"
                      :label="s.code ? `${s.name} · ${s.code}` : s.name"
                      :value="s.id"
                    />
                  </el-select>
                  <el-button
                    class="studio-primary"
                    size="small"
                    :disabled="!storeAddSelection.length"
                    @click="commitStoreMenu"
                  >
                    追加到 {{ selectedIds.size }} 人
                  </el-button>
                </div>
              </el-popover>
              <el-button
                class="studio-ghost"
                size="small"
                :icon="IconKey"
                :disabled="bulkBusy"
                @click="bulkResetPassword"
              >
                重置密码
              </el-button>
              <el-button
                class="studio-ghost"
                size="small"
                :disabled="bulkBusy"
                @click="bulkToggleActive(true)"
              >
                启用
              </el-button>
              <el-button
                class="studio-ghost"
                size="small"
                :disabled="bulkBusy"
                @click="bulkToggleActive(false)"
              >
                禁用
              </el-button>
              <el-button
                class="studio-danger"
                size="small"
                :icon="IconTrash"
                :disabled="bulkBusy"
                @click="bulkDelete"
              >
                删除
              </el-button>
            </SelectionBar>
            <div v-else key="tools" class="list-tools">
              <el-input
                v-model="keyword"
                class="list-search"
                placeholder="搜索姓名、账号或手机号"
                :prefix-icon="IconSearch"
                clearable
              />
              <el-select
                v-model="searchRole"
                class="list-role"
                placeholder="全部角色"
                clearable
              >
                <el-option
                  v-for="r in roleOptions"
                  :key="r.id"
                  :label="r.name"
                  :value="r.id"
                />
              </el-select>
              <span class="list-count">
                <b>{{ filteredData.length }}</b> 人
              </span>
            </div>
          </Transition>
        </div>

        <div v-if="filteredData.length" class="list-all">
          <el-checkbox
            :model-value="allVisibleSelected"
            :indeterminate="someVisibleSelected"
            @change="allVisibleSelected ? clearSelection() : selectAllVisible()"
          >
            全选这 {{ filteredData.length }} 人
          </el-checkbox>
        </div>

        <!-- 首次加载:同形状的占位行(动效件 ⑥) -->
        <div
          v-if="loading && !tableData.length"
          class="list-skeleton"
          aria-hidden="true"
        >
          <div v-for="i in 8" :key="i" class="sk-row">
            <span class="motion-skeleton sk-check" />
            <span class="sk-lines">
              <span class="motion-skeleton sk-l1" />
              <span class="motion-skeleton sk-l2" />
            </span>
          </div>
        </div>
        <Transition v-else name="motion-swap" mode="out-in">
          <div v-if="filteredData.length" :key="listKey" class="list-rows">
            <ListRow
              v-for="row in filteredData"
              :key="row.id"
              :active="inspectedId === row.id"
              class="ul-row"
              tabindex="0"
              @click="selectUser(row)"
              @keydown.enter.self="selectUser(row)"
            >
              <template #leading>
                <el-checkbox
                  :model-value="selectedIds.has(row.id)"
                  :aria-label="`选中 ${row.full_name || row.username}`"
                  @click.stop
                  @change="toggleSelect(row.id)"
                />
              </template>
              <template #title>
                <span class="row-name">
                  {{ row.full_name || row.username }}
                  <StatusBadge
                    v-if="row.is_active && row.must_change_password"
                    tone="warning"
                    :dot="false"
                  >
                    默认密码
                  </StatusBadge>
                  <StatusBadge v-if="!row.is_active" :dot="false">
                    已禁用
                  </StatusBadge>
                  <StatusBadge v-if="row.role?.code === 'admin'" :dot="false">
                    {{ row.role.name }}
                  </StatusBadge>
                </span>
              </template>
              <template #meta>
                <span class="row-depts">{{ deptText(row) }}</span>
                <span class="row-id">
                  @{{ row.username
                  }}<template v-if="row.phone"> · {{ row.phone }}</template>
                </span>
              </template>
              <template #trailing>
                <button
                  type="button"
                  class="icon-btn"
                  :aria-label="`编辑 ${row.full_name || row.username}`"
                  @click.stop="openEdit(row)"
                >
                  <IconifyIconOffline icon="ph/pencil-simple" />
                </button>
              </template>
            </ListRow>
          </div>
          <EmptyState
            v-else
            key="empty"
            size="compact"
            icon="ph/magnifying-glass"
            title="没有符合条件的员工"
            description="换个关键词，或者点上面的「在编」看全部。"
          />
        </Transition>
      </SectionCard>

      <!-- 右:详情。换人时内容淡出淡入(动效件 ⑤) -->
      <SectionCard class="up-inspector">
        <Transition name="motion-swap" mode="out-in">
          <div v-if="inspectedUser" :key="inspectedUser.id" class="insp">
            <div class="insp-head">
              <div class="insp-titles">
                <div class="insp-name">
                  {{ inspectedUser.full_name || inspectedUser.username }}
                  <StatusBadge v-if="!inspectedUser.is_active"
                    >已禁用</StatusBadge
                  >
                  <StatusBadge
                    v-else-if="inspectedUser.must_change_password"
                    tone="warning"
                  >
                    默认密码
                  </StatusBadge>
                  <StatusBadge v-else tone="success">正常</StatusBadge>
                </div>
                <div class="insp-user">@{{ inspectedUser.username }}</div>
              </div>
              <button
                type="button"
                class="icon-btn"
                aria-label="关闭详情"
                @click="clearInspector"
              >
                <IconifyIconOffline icon="ph/x" />
              </button>
            </div>

            <FactList>
              <FactItem label="部门">
                <template v-if="inspectorDepts.length">
                  <div v-for="d in inspectorDepts" :key="d.id" class="bc">
                    <PathTrail :segs="d.trail" leaf />
                    <StatusBadge v-if="d.head" :dot="false">组长</StatusBadge>
                  </div>
                </template>
                <span v-else class="pf-empty">未分配部门</span>
              </FactItem>
              <FactItem v-if="inspectedUser.head_dept_ids?.length" label="组长">
                {{ inspectedUser.head_dept_ids.map(deptNameById).join("、") }}
                <div class="pf-hint">调整组长请到部门管理</div>
              </FactItem>
              <FactItem label="角色">
                <template v-if="inspectedUser.role?.name">{{
                  inspectedUser.role.name
                }}</template>
                <span v-else class="pf-empty">未设置</span>
              </FactItem>
              <FactItem label="手机号">
                <span v-if="inspectedUser.phone" class="mono">{{
                  inspectedUser.phone
                }}</span>
                <span v-else class="pf-empty">未登记</span>
              </FactItem>
              <FactItem label="姓名别名">
                <span v-if="inspectorAliases.length" class="chips">
                  <span v-for="a in inspectorAliases" :key="a" class="chip">{{
                    a
                  }}</span>
                </span>
                <span v-else class="pf-empty">未登记</span>
              </FactItem>
              <FactItem label="店铺权限">
                <span v-if="inspectorStores.length" class="chips">
                  <span
                    v-for="sid in inspectorStores"
                    :key="sid"
                    class="chip"
                    >{{ storeNameById(sid) }}</span
                  >
                </span>
                <span v-else class="pf-empty">未分配店铺</span>
              </FactItem>
            </FactList>

            <NoticeBar
              v-if="
                inspectedUser.is_active && inspectedUser.must_change_password
              "
              title="还在用默认密码"
              description="REPLACE_ME_EXTERNAL_SECRET"
            >
              <template #actions>
                <el-button
                  class="studio-ghost"
                  size="small"
                  @click="handleResetPassword(inspectedUser)"
                >
                  立即重置
                </el-button>
              </template>
            </NoticeBar>

            <div class="insp-actions">
              <el-button
                class="studio-primary"
                :icon="IconEdit"
                @click="openEdit(inspectedUser)"
              >
                编辑
              </el-button>
              <el-button
                class="studio-ghost"
                :icon="IconKey"
                @click="handleResetPassword(inspectedUser)"
              >
                重置密码
              </el-button>
              <el-button
                class="studio-danger insp-del"
                :icon="IconTrash"
                @click="handleDelete(inspectedUser)"
              >
                删除
              </el-button>
            </div>
          </div>
          <EmptyState
            v-else
            key="none"
            size="compact"
            icon="ri/team-line"
            title="选一个员工查看详情"
            description="点中间任意一行；左边切部门可以快速筛选。"
          />
        </Transition>
      </SectionCard>
    </div>

    <!-- 逐条处理通讯录差异(浮动面板,动效件 ⑦) -->
    <el-drawer
      v-model="reviewOpen"
      class="studio-drawer review-drawer"
      size="480px"
      append-to-body
    >
      <template #header>
        <div class="panel-head">
          <h2>处理通讯录差异</h2>
          <p>划掉的是网站现在的，加粗的是飞书的；点「应用」才会改。</p>
        </div>
      </template>
      <template v-if="syncPreview">
        <div class="review-tools">
          <SegmentedControl
            v-model="reviewTab"
            :options="reviewTabs"
            aria-label="差异类型"
          />
        </div>
        <div class="review-body">
          <Transition name="motion-swap" mode="out-in">
            <div :key="reviewTab">
              <MotionList
                v-if="reviewTab === 'changed' && syncPreview.changed.length"
              >
                <ListRow
                  v-for="c in syncPreview.changed"
                  :key="c.user_id"
                  :title="c.full_name"
                >
                  <template #meta>
                    <span class="mono">{{ c.phone }}</span>
                  </template>
                  <div v-for="d in c.diffs" :key="d.field" class="diff">
                    <span class="diff-label">{{ d.label }}</span>
                    <span class="diff-before">{{ diffText(d.before) }}</span>
                    <IconifyIconOffline
                      icon="ph/arrow-right"
                      class="diff-arrow"
                      aria-hidden="true"
                    />
                    <span class="diff-after">{{ diffText(d.after) }}</span>
                    <button
                      v-if="c.diffs.length > 1"
                      type="button"
                      class="link-btn"
                      :disabled="applyingId === c.user_id"
                      @click="applyChange(c, [d.field])"
                    >
                      只应用这一项
                    </button>
                  </div>
                  <template #trailing>
                    <el-button
                      class="studio-ghost"
                      size="small"
                      :loading="applyingId === c.user_id"
                      @click="
                        applyChange(
                          c,
                          c.diffs.map(x => x.field)
                        )
                      "
                    >
                      应用
                    </el-button>
                  </template>
                </ListRow>
              </MotionList>
              <MotionList
                v-else-if="
                  reviewTab === 'missing' && syncPreview.missing.length
                "
              >
                <ListRow
                  v-for="m in syncPreview.missing"
                  :key="m.user_id"
                  :meta="m.reason"
                >
                  <template #title>
                    <span class="row-name">
                      {{ m.full_name }}
                      <StatusBadge v-if="!m.is_active" :dot="false">
                        已禁用
                      </StatusBadge>
                      <StatusBadge v-else tone="warning" :dot="false">
                        仍可登录
                      </StatusBadge>
                    </span>
                  </template>
                  <div class="diff-note">
                    <span class="mono">{{ m.phone }}</span>
                    <template v-if="m.departments.length">
                      · 原部门 {{ m.departments.map(d => d.name).join("、") }}
                    </template>
                  </div>
                  <template #trailing>
                    <el-button
                      v-if="m.is_active"
                      class="studio-danger"
                      size="small"
                      :loading="applyingId === m.user_id"
                      @click="deactivateMissing(m)"
                    >
                      停用账号
                    </el-button>
                    <el-button
                      v-else
                      class="studio-ghost"
                      size="small"
                      :loading="applyingId === m.user_id"
                      @click="activateMissing(m)"
                    >
                      重新启用
                    </el-button>
                  </template>
                </ListRow>
              </MotionList>
              <MotionList
                v-else-if="reviewTab === 'added' && syncPreview.added.length"
              >
                <ListRow
                  v-for="a in syncPreview.added"
                  :key="a.phone"
                  :title="a.full_name"
                  :meta="
                    [a.dept_path || '部门未知', a.title]
                      .filter(Boolean)
                      .join(' · ')
                  "
                >
                  <div class="diff-note">
                    <span class="mono">{{ a.phone }}</span>
                    <template v-if="a.supervisor">
                      · 上级 {{ a.supervisor }}
                    </template>
                  </div>
                </ListRow>
              </MotionList>
              <EmptyState
                v-else
                size="compact"
                icon="ph/check-circle"
                title="这一类处理完了"
                description="切到别的分类看看。"
              />
            </div>
          </Transition>
        </div>
      </template>
      <template
        v-if="reviewTab === 'added' && syncPreview?.added.length"
        #footer
      >
        <div class="review-foot">
          <span class="review-note">新增的人要从飞书同步一次才会建账号</span>
          <el-button class="studio-primary" @click="openSync">
            从飞书同步，创建这 {{ syncPreview.added.length }} 人
          </el-button>
        </div>
      </template>
    </el-drawer>

    <!-- 从飞书同步(浮动面板:开始前 → 进行中 → 结果;关掉不中断) -->
    <el-drawer
      v-model="syncOpen"
      class="studio-drawer sync-drawer"
      size="480px"
      append-to-body
    >
      <template #header>
        <div class="panel-head">
          <h2>从飞书同步员工</h2>
          <p>{{ syncSubtitle }}</p>
        </div>
      </template>
      <Transition name="motion-swap" mode="out-in">
        <div :key="syncState" class="sync-body">
          <StepList :steps="syncSteps">
            <template #pull="{ step }">
              <div v-if="step.status === 'run'" class="sync-live">
                <span>
                  已用
                  <span class="sync-clock">{{ clockText(syncElapsed) }}</span>
                </span>
                <span v-if="lastSync"
                  >上次用时 {{ clockText(lastSync.sec) }}</span
                >
              </div>
              <div
                v-else-if="step.status === 'done'"
                class="sync-stats motion-settle"
              >
                <span
                  v-for="it in pullStats"
                  :key="it.label"
                  :class="['sync-stat', { 'is-zero': !it.value }]"
                >
                  <b><AnimatedNumber :value="it.value" /></b>
                  <span>{{ it.label }}</span>
                </span>
              </div>
              <div
                v-else
                :class="['sync-desc', { 'is-error': step.status === 'fail' }]"
              >
                {{ step.desc }}
              </div>
            </template>
            <template #push="{ step }">
              <template v-if="step.status === 'done'">
                <div class="sync-stats motion-settle" :style="{ '--m-i': 4 }">
                  <span
                    v-for="it in pushStats"
                    :key="it.label"
                    :class="['sync-stat', { 'is-zero': !it.value }]"
                  >
                    <b><AnimatedNumber :value="it.value" /></b>
                    <span>{{ it.label }}</span>
                  </span>
                </div>
                <div v-if="syncSkipped.total" class="sync-note">
                  跳过的：已在网站 {{ syncSkipped.existing }} · 飞书状态异常
                  {{ syncSkipped.status }} · 资料不完整或重号
                  {{ syncSkipped.incomplete }}
                </div>
              </template>
              <div
                v-else
                :class="['sync-desc', { 'is-error': step.status === 'fail' }]"
              >
                {{ step.desc }}
              </div>
            </template>
          </StepList>

          <div v-if="syncState === 'idle' && lastSync" class="sync-note">
            上次同步：{{ timeText(new Date(lastSync.at)) }}，用时
            {{ clockText(lastSync.sec) }}
          </div>
          <div v-if="syncState === 'running'" class="sync-honest">
            服务器一次跑完两步，中途不回报进度，所以这里只显示已用时间。大部分时间花在第
            1 步（逐个部门调飞书接口）。
          </div>
          <NoticeBar
            v-if="syncState === 'done' && syncCreated"
            tone="info"
            :title="`新建的 ${syncCreated} 人用默认密码 ${syncResult.portal.default_password_hint || 'REPLACE_ME_EXTERNAL_SECRET'}`"
            description="已经算进「默认密码」统计卡，记得提醒本人改密。"
          />
          <NoticeBar
            v-if="syncState === 'fail1'"
            tone="info"
            title="业务库和网站都没有改动"
            description="可以直接重试。"
          />
          <NoticeBar
            v-if="syncState === 'fail2'"
            tone="info"
            title="可以放心重试"
            description="业务库会重新对一遍；已经建过账号的人会跳过。"
          />
          <NoticeBar
            v-if="syncState === 'timeout'"
            title="服务器可能还在跑"
            description="过几分钟点「刷新页面数据」，看统计和提示条有没有变化；先别连着重试。"
          />
        </div>
      </Transition>
      <template #footer>
        <div class="sync-foot">
          <template v-if="syncState === 'idle'">
            <el-button class="studio-ghost" @click="syncOpen = false">
              取消
            </el-button>
            <el-button class="studio-primary" :icon="IconSync" @click="runSync">
              开始同步
            </el-button>
          </template>
          <template v-else-if="syncState === 'running'">
            <span class="sync-foot-note">关掉面板不会中断同步</span>
            <el-button class="studio-ghost" @click="syncOpen = false">
              放到后台
            </el-button>
          </template>
          <el-button
            v-else-if="syncState === 'done'"
            class="studio-primary"
            @click="syncOpen = false"
          >
            完成
          </el-button>
          <template v-else-if="syncState === 'timeout'">
            <el-button class="studio-ghost" @click="syncOpen = false">
              关闭
            </el-button>
            <el-button class="studio-primary" @click="refreshAfterTimeout">
              刷新页面数据
            </el-button>
          </template>
          <template v-else>
            <el-button class="studio-ghost" @click="syncOpen = false">
              关闭
            </el-button>
            <el-button class="studio-primary" :icon="IconSync" @click="runSync">
              重试
            </el-button>
          </template>
        </div>
      </template>
    </el-drawer>

    <!-- 新增 / 编辑(浮动面板,一页两段) -->
    <el-drawer
      v-model="drawerVisible"
      class="studio-drawer"
      size="520px"
      append-to-body
    >
      <template #header>
        <div class="panel-head">
          <h2>{{ isEdit ? "编辑员工" : "新增员工" }}</h2>
          <p v-if="isEdit">@{{ formData.username }}</p>
        </div>
      </template>
      <el-form
        ref="formRef"
        :model="formData"
        :rules="rules"
        label-position="top"
        class="edit-form"
      >
        <section class="form-sec">
          <h3 class="form-sec-title">基础信息</h3>
          <el-form-item label="账号" prop="username">
            <el-input
              v-model="formData.username"
              placeholder="登录用账号"
              :disabled="isEdit"
            />
          </el-form-item>
          <el-form-item v-if="!isEdit" label="密码" prop="password">
            <el-input
              v-model="formData.password"
              type="password"
              show-password
              placeholder="至少 6 位"
            />
          </el-form-item>
          <el-form-item label="姓名" prop="full_name">
            <el-input v-model="formData.full_name" placeholder="员工姓名" />
          </el-form-item>
          <el-form-item label="手机号" prop="phone">
            <el-input
              v-model="formData.phone"
              placeholder="纯数字，作为唯一标识"
            />
          </el-form-item>
          <el-form-item label="部门" prop="department_ids">
            <el-tree-select
              v-model="formData.department_ids"
              :data="departmentTree"
              :props="{ label: 'name', value: 'id', children: 'children' }"
              multiple
              check-strictly
              filterable
              clearable
              collapse-tags
              collapse-tags-tooltip
              placeholder="可选多个部门（支持搜索）"
              class="full-width"
            />
            <div class="form-hint">
              一个人可以同时在多个部门，任一部门有权限就能看到。
            </div>
            <div v-if="isEdit && editingHeadDeptCount" class="form-hint">
              该员工是 {{ editingHeadDeptCount }}
              个部门的组长；调整组长请到部门管理。
            </div>
          </el-form-item>
          <el-form-item label="角色" prop="role_id">
            <el-select
              v-model="formData.role_id"
              placeholder="选择角色"
              class="full-width"
            >
              <el-option
                v-for="r in roleOptions"
                :key="r.id"
                :label="r.name"
                :value="r.id"
              />
            </el-select>
          </el-form-item>
          <el-form-item label="启用">
            <el-switch v-model="formData.is_active" />
            <span class="form-hint inline">关掉后不能登录</span>
          </el-form-item>
        </section>

        <section class="form-sec">
          <h3 class="form-sec-title">数据范围</h3>
          <el-form-item label="姓名别名">
            <el-select
              v-model="formData.aliases"
              multiple
              filterable
              allow-create
              default-first-option
              placeholder="输入后回车添加，如 Yulin Zhu"
              no-data-text="输入后回车添加"
              class="full-width"
            />
            <div class="form-hint">
              BI 按姓名匹配数据时用；飞书显示名和全名不一致时登记。
            </div>
          </el-form-item>
          <el-form-item label="店铺权限">
            <el-select
              v-model="formData.store_ids"
              multiple
              collapse-tags
              collapse-tags-tooltip
              filterable
              placeholder="选择能看的店铺"
              class="full-width"
            >
              <el-option
                v-for="s in storeOptions"
                :key="s.id"
                :label="s.code ? `${s.name} · ${s.code}` : s.name"
                :value="s.id"
              />
            </el-select>
            <div class="form-hint">
              影响产品经营工作台和发货看板能看到哪些店铺。
            </div>
          </el-form-item>
        </section>
      </el-form>

      <template #footer>
        <el-button class="studio-ghost" @click="drawerVisible = false">
          取消
        </el-button>
        <el-button
          class="studio-primary"
          :loading="submitLoading"
          @click="handleSubmit"
        >
          {{ isEdit ? "保存" : "创建" }}
        </el-button>
      </template>
    </el-drawer>
  </div>
</template>

<style scoped lang="scss">
/* ============================================================
 * 员工管理 · 列表 / 管理页(STYLE.md §4.2,recipes · 员工管理)
 *   PageHeader → 四张可点的统计卡(= 状态筛选)→ 通讯录差异提示条
 *   → 三栏:部门树 / 员工细线行 / 右侧详情(事实列表)
 *   编辑、处理差异都用浮动面板(el-drawer.studio-drawer)
 * ============================================================ */
.user-page {
  box-sizing: border-box;
  width: 100%;
  min-width: 0;
  padding: 0 20px 56px;
  container: users / inline-size;
}

/* 两层类名压过 MetricGrid 自己的 auto-fit 列 */
.user-page .up-metrics {
  grid-template-columns: repeat(4, minmax(0, 1fr));
  margin-bottom: 16px;
}

@container users (width < 720px) {
  .user-page .up-metrics {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

.up-notice {
  margin-bottom: 16px;
}

/* ---------- 三栏:宽屏 树 / 列表 / 详情;中屏 树在上、列表和详情两栏;窄屏一栏 ---------- */
.up-console {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 16px;
  align-items: start;
}

@container users (width >= 760px) {
  .up-console {
    grid-template-columns: minmax(0, 1fr) minmax(280px, 320px);
  }

  .up-tree {
    grid-column: 1 / -1;
  }

  .up-inspector {
    position: sticky;
    top: 16px;
  }
}

@container users (width >= 1060px) {
  .up-console {
    grid-template-columns: minmax(220px, 260px) minmax(0, 1fr) minmax(
        300px,
        340px
      );
  }

  .up-tree {
    position: sticky;
    top: 16px;
    grid-column: auto;
  }
}

/* ---------- 左:部门树 ---------- */
.tree-scroll {
  max-height: 320px;
  padding-bottom: 6px;
  overflow: auto;
}

@container users (width >= 1060px) {
  .tree-scroll {
    max-height: calc(100vh - 260px);
  }
}

.tree-foot {
  display: flex;
  gap: 12px;
  align-items: center;
  justify-content: space-between;
  font-size: var(--text-reading);
  color: var(--ink-body);
}

/* ---------- 中:员工列表 ---------- */
.list-bar {
  position: sticky;
  top: 0;
  z-index: 2;
  display: flex;
  align-items: center;
  min-height: 58px;
  padding: 10px 16px;
  background: color-mix(in srgb, var(--surface-panel) 94%, transparent);
  border-bottom: 1px solid color-mix(in srgb, var(--line) 80%, transparent);
  backdrop-filter: blur(8px);
  transition: background-color var(--motion-base) var(--ease-out);

  &.is-selecting {
    background: color-mix(in srgb, var(--brand-600) 5%, var(--surface-panel));
  }
}

.list-tools {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
  width: 100%;
}

.list-search {
  flex: 1 1 200px;
  min-width: 0;
}

.list-role {
  width: 140px;
}

.list-count {
  margin-left: auto;
  font-size: var(--text-reading);
  color: var(--ink-muted);
  white-space: nowrap;

  b {
    font-family: var(--font-mono);
    font-size: var(--text-base);
    font-weight: 600;
    font-variant-numeric: tabular-nums;
    color: var(--ink-strong);
  }
}

.list-all {
  display: flex;
  align-items: center;
  padding: 4px 16px;
  border-bottom: 1px solid color-mix(in srgb, var(--line) 80%, transparent);

  :deep(.el-checkbox__label) {
    font-size: var(--text-sm);
    color: var(--ink-muted);
  }
}

/* 员工行:整行可点(选中后右侧看详情),但行里还有勾选框和编辑按钮,所以不是 button */
.ul-row {
  cursor: pointer;
  transition: background-color var(--motion-fast) var(--ease-out);

  &:not(.is-active):hover {
    background: color-mix(in srgb, var(--brand-600) 4%, transparent);
  }

  &.is-active:hover {
    background: color-mix(in srgb, var(--brand-600) 8%, transparent);
  }

  &:focus-visible {
    outline: 2px solid var(--brand-600);
    outline-offset: -2px;
  }
}

.row-name {
  display: inline-flex;
  flex-wrap: wrap;
  gap: 4px 8px;
  align-items: center;
}

.row-depts {
  color: var(--ink-body);
}

.row-id {
  margin-left: 8px;
  font-family: var(--font-mono);
  font-size: var(--text-sm);
  color: var(--ink-faint);
}

.icon-btn {
  display: grid;
  place-items: center;
  width: 30px;
  height: 30px;
  padding: 0;
  font-size: 16px;
  color: var(--ink-faint);
  cursor: pointer;
  background: transparent;
  border: 0;
  border-radius: var(--radius-control);
  transition:
    color var(--motion-fast) var(--ease-out),
    background-color var(--motion-fast) var(--ease-out);

  &:hover {
    color: var(--ink-strong);
    background: var(--surface-sunken);
  }

  &:focus-visible {
    outline: 2px solid var(--brand-600);
    outline-offset: 1px;
  }
}

.list-skeleton {
  padding-bottom: 6px;
}

.sk-row {
  display: flex;
  gap: 12px;
  align-items: center;
  padding: 14px 16px;

  & + & {
    border-top: 1px solid color-mix(in srgb, var(--line) 72%, transparent);
  }
}

.sk-check {
  width: 14px;
  height: 14px;
  border-radius: 3px;
}

.sk-lines {
  display: grid;
  flex: 1;
  gap: 6px;
}

.sk-l1 {
  width: 34%;
  height: 13px;
  border-radius: 4px;
}

.sk-l2 {
  width: 62%;
  height: 11px;
  border-radius: 4px;
}

/* ---------- 右:详情 ---------- */
.insp {
  display: grid;
  gap: 16px;
}

.insp-head {
  display: flex;
  gap: 10px;
  align-items: flex-start;
}

.insp-titles {
  flex: 1;
  min-width: 0;
}

.insp-name {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 8px;
  align-items: center;
  font-size: var(--text-lg);
  font-weight: 600;
  line-height: 1.35;
  color: var(--ink-strong);
}

.insp-user {
  margin-top: 2px;
  font-family: var(--font-mono);
  font-size: var(--text-sm);
  color: var(--ink-faint);
}

.bc {
  display: flex;
  flex-wrap: wrap;
  gap: 2px 8px;
  align-items: center;

  & + & {
    margin-top: 4px;
  }
}

.pf-empty {
  color: var(--ink-faint);
}

.pf-hint {
  margin-top: 2px;
  font-size: var(--text-sm);
  color: var(--ink-muted);
}

.chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.chip {
  display: inline-flex;
  align-items: center;
  padding: 1px 8px;
  font-size: var(--text-sm);
  color: var(--ink-body);
  white-space: nowrap;
  background: var(--surface-sunken);
  border: 1px solid color-mix(in srgb, var(--line) 90%, transparent);
  border-radius: var(--radius-control);
}

.insp-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;

  :deep(.el-button + .el-button) {
    margin-left: 0;
  }

  .insp-del {
    margin-left: auto;
  }
}

/* ---------- 浮动面板(teleport 到 body 后仍带本组件的 scoped 哈希) ---------- */
.panel-head {
  h2 {
    margin: 0;
    font-size: var(--text-md);
    font-weight: 600;
    line-height: 1.4;
    color: var(--ink-strong);
  }

  p {
    margin: 2px 0 0;
    font-size: var(--text-reading);
    font-weight: 400;
    color: var(--ink-muted);
    letter-spacing: 0;
  }
}

.review-tools {
  padding: 14px 20px 12px;
}

.review-body {
  position: relative;
  border-top: 1px solid color-mix(in srgb, var(--line) 72%, transparent);

  :deep(.portal-row) {
    align-items: flex-start;
    padding-inline: 20px;
  }
}

.diff {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 8px;
  align-items: center;
  font-size: var(--text-reading);
}

.diff-label {
  min-width: 3em;
  font-size: var(--text-sm);
  color: var(--ink-muted);
}

.diff-before {
  color: var(--ink-faint);
  text-decoration: line-through;
  text-decoration-color: color-mix(in srgb, var(--ink-faint) 60%, transparent);
}

.diff-after {
  font-weight: 600;
  color: var(--ink-strong);
}

.diff-arrow {
  color: var(--ink-ghost);
}

.diff-note {
  font-size: var(--text-sm);
  color: var(--ink-muted);
}

.review-foot {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 12px;
  align-items: center;
  justify-content: flex-end;
}

.review-note {
  margin-right: auto;
  font-size: var(--text-reading);
  color: var(--ink-muted);
}

.edit-form {
  display: grid;
  gap: 8px;
}

.form-sec + .form-sec {
  padding-top: 16px;
  border-top: 1px solid color-mix(in srgb, var(--line) 80%, transparent);
}

.form-sec-title {
  margin: 0 0 12px;
  font-size: var(--text-sm);
  font-weight: 600;
  color: var(--ink-muted);
}

.form-hint {
  margin-top: 4px;
  font-size: var(--text-sm);
  line-height: 1.5;
  color: var(--ink-muted);

  &.inline {
    margin: 0 0 0 12px;
  }
}

.full-width {
  width: 100%;
}

/* ---------- 从飞书同步 ---------- */
.sync-btn.is-running {
  color: var(--brand-ink);
  background: color-mix(in srgb, var(--brand-600) 6%, var(--surface-panel));
  border-color: color-mix(in srgb, var(--brand-600) 30%, transparent);

  :deep(> span) {
    gap: 6px;
  }
}

.sync-btn.is-synced {
  color: var(--success-ink);
  background: var(--success-bg);
  border-color: color-mix(in srgb, var(--success) 40%, transparent);
}

.sync-clock {
  font-family: var(--font-mono);
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}

.spin-ic {
  width: 14px;
  height: 14px;
  border: 2px solid color-mix(in srgb, var(--brand-600) 22%, transparent);
  border-top-color: var(--brand-600);
  border-radius: 50%;
  animation: sync-spin 900ms linear infinite;
}

@keyframes sync-spin {
  to {
    transform: rotate(360deg);
  }
}

@media (prefers-reduced-motion: reduce) {
  .spin-ic {
    border-right-color: var(--brand-600);
    animation: none;
  }
}

.sync-body {
  display: grid;
  gap: 18px;
}

.sync-live {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 12px;
  align-items: baseline;
  font-size: var(--text-reading);
  color: var(--ink-muted);

  .sync-clock {
    font-size: var(--text-md);
    color: var(--ink-strong);
  }
}

/* 结果数字:两步依次落定(动效件 ①),数字从 0 滚起(动效件 ③) */
.sync-stats {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 18px;
  margin-top: 6px;
}

.sync-stat {
  display: grid;
  min-width: 3.5em;

  b {
    font-family: var(--font-mono);
    font-size: var(--text-md);
    font-weight: 600;
    font-variant-numeric: tabular-nums;
    color: var(--ink-strong);
  }

  span {
    font-size: var(--text-sm);
    color: var(--ink-muted);
  }

  &.is-zero b {
    color: var(--ink-faint);
  }
}

.sync-desc {
  font-size: var(--text-reading);
  line-height: 1.6;
  color: var(--ink-muted);

  &.is-error {
    color: var(--danger-ink);
  }
}

.sync-note {
  font-size: var(--text-sm);
  color: var(--ink-muted);
}

.sync-honest {
  padding-top: 12px;
  font-size: var(--text-sm);
  line-height: 1.6;
  color: var(--ink-muted);
  border-top: 1px dashed color-mix(in srgb, var(--line) 90%, transparent);
}

.sync-foot {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
  justify-content: flex-end;

  :deep(.el-button + .el-button) {
    margin-left: 0;
  }
}

.sync-foot-note {
  margin-right: auto;
  font-size: var(--text-reading);
  color: var(--ink-muted);
}

/* ---------- 其它 ---------- */
.link-btn {
  padding: 2px 0;
  font-family: inherit;
  font-size: var(--text-reading);
  font-weight: 500;
  color: var(--ink-muted);
  cursor: pointer;
  background: none;
  border: 0;
  transition: color var(--motion-fast) var(--ease-out);

  &:hover:not(:disabled) {
    color: var(--ink-strong);
  }

  &:disabled {
    cursor: not-allowed;
    opacity: 0.5;
  }

  &:focus-visible {
    outline: 2px solid var(--brand-600);
    outline-offset: 2px;
  }
}

.bulk-pop {
  display: grid;
  gap: 10px;
}

.bulk-pop-title {
  font-size: var(--text-sm);
  font-weight: 600;
  color: var(--ink-muted);
}

.bulk-pop-select {
  width: 100%;
}

@container users (width < 560px) {
  .row-id {
    display: block;
    margin-left: 0;
  }
}
</style>

<!-- 非 scoped:两个浮动面板的 .el-drawer 根元素 teleport 到 <body>,拿不到 scoped 哈希。
     .review-drawer 是本页专属类;浮动外壳(离边、圆角、投影、进出场)全由 .studio-drawer 给。 -->
<style lang="scss">
.el-drawer.studio-drawer.review-drawer .el-drawer__body {
  padding: 0;
}
</style>
