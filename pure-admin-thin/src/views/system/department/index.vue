<script setup lang="ts">
import { ref, computed, onMounted, nextTick, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage, ElMessageBox } from "element-plus";
import type { FormInstance } from "element-plus";
import { http } from "@/utils/http";
import { useRenderIcon } from "@/components/ReIcon/src/hooks";
import PageHeader from "@/components/portal/PageHeader.vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import SegmentedControl from "@/components/portal/SegmentedControl.vue";
import ListRow from "@/components/portal/ListRow.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import FactList from "@/components/portal/FactList.vue";
import FactItem from "@/components/portal/FactItem.vue";
import DeptTree from "@/components/portal/DeptTree.vue";
import PathTrail from "@/components/portal/PathTrail.vue";

defineOptions({ name: "SystemDepartment" });

// el-button 的 :icon 要组件;在这里建一次,别在模板里每次渲染都新建
const IconPlus = useRenderIcon("ph/plus");
const IconEdit = useRenderIcon("ph/pencil-simple");
const IconTrash = useRenderIcon("ph/trash");

// ---------- 类型 ----------
interface DeptNode {
  id: number;
  name: string;
  parent_id: number | null;
  description: string | null;
  head_user_ids?: number[] | null;
  visible_dept_ids?: number[] | null;
  member_count?: number;
  children?: DeptNode[];
}
interface UserOption {
  id: number;
  username: string;
  full_name?: string;
  /** 这个人所在的全部部门(多部门;老数据只有单部门时退回它) */
  deptIds: number[];
}
interface DeptUser {
  id: number;
  username: string;
  full_name: string;
  phone: string;
  is_active: boolean;
  must_change_password: boolean;
  department: { id: number; name: string } | null;
  departments?: { id: number; name: string }[];
  role: { id: number; name: string; code: string } | null;
}

// ---------- 状态 ----------
const tree = ref<DeptNode[]>([]);
const userOptions = ref<UserOption[]>([]);
const flatDeptList = ref<DeptNode[]>([]);
const loaded = ref(false); // 首次加载完成前两栏都出占位

const selectedId = ref<number | null>(null);

const detailLoading = ref(false);
const detail = ref<{
  department: { id: number; name: string };
  dept_count: number;
  users: DeptUser[];
} | null>(null);
const usersScope = ref<"self" | "all">("all");

// 编辑面板
const drawerVisible = ref(false);
const drawerMode = ref<"create" | "edit">("create");
const submitLoading = ref(false);
const formRef = ref<FormInstance>();
const formData = ref({
  id: 0,
  name: "",
  parent_id: null as number | null,
  description: "",
  head_user_ids: [] as number[],
  visible_dept_ids: [] as number[]
});

// ---------- 部门索引 ----------
function flatten(nodes: DeptNode[]): DeptNode[] {
  const out: DeptNode[] = [];
  const walk = (arr: DeptNode[]) => {
    for (const n of arr) {
      out.push(n);
      if (n.children?.length) walk(n.children);
    }
  };
  walk(nodes);
  return out;
}
const totalDepts = computed(() => flatDeptList.value.length);
const deptById = computed(
  () => new Map(flatDeptList.value.map(d => [d.id, d] as const))
);
function deptName(id: number): string {
  return deptById.value.get(id)?.name ?? `#${id}`;
}
function descendantIds(id: number): number[] {
  const out = [id];
  const walk = (n: DeptNode) =>
    n.children?.forEach(c => {
      out.push(c.id);
      walk(c);
    });
  const node = deptById.value.get(id);
  if (node) walk(node);
  return out;
}
// 从某个部门往上一路的名字(不含自己)
function ancestorNames(id: number | null): string[] {
  const chain: string[] = [];
  let cur = id != null ? deptById.value.get(id) : undefined;
  while (cur) {
    chain.unshift(cur.name);
    cur = cur.parent_id != null ? deptById.value.get(cur.parent_id) : undefined;
  }
  return chain;
}

// ---------- 拉取 ----------
async function fetchTree() {
  const res = await http.request<any>("get", "/api/departments/tree");
  const data = (res as any).data ?? res;
  tree.value = Array.isArray(data) ? data : [];
  flatDeptList.value = flatten(tree.value);
}

async function fetchUsersGlobal() {
  try {
    const res = await http.request<any>("get", "/api/users");
    const data = (res as any).data?.data ?? (res as any).data ?? res;
    const arr = (data as any[]) || [];
    userOptions.value = arr.map(u => ({
      id: u.id,
      username: u.username,
      full_name: u.full_name,
      deptIds: u.department_ids?.length
        ? u.department_ids
        : u.departments?.length
          ? u.departments.map((d: any) => d.id)
          : u.department_id != null
            ? [u.department_id]
            : []
    }));
  } catch (e) {
    console.error(e);
  }
}

const totalUsers = computed(() => userOptions.value.length);

// 员工按「任一部门 ∈ 集合」算,一人跨几个部门只算一次(和 backend/scope.py、员工管理页的部门树同一口径)
function usersIn(ids: number[]): UserOption[] {
  const set = new Set(ids);
  return userOptions.value.filter(u => u.deptIds.some(d => set.has(d)));
}
// 树上的数字:含下级部门的人数
const totalCountByDept = computed(() => {
  const m = new Map<number, number>();
  for (const d of flatDeptList.value)
    m.set(d.id, usersIn(descendantIds(d.id)).length);
  return m;
});

// ---------- 选择部门 ----------
const selectedNode = computed(() =>
  selectedId.value != null
    ? (deptById.value.get(selectedId.value) ?? null)
    : null
);

let detailSeq = 0;
// keepOld:只切「直属 / 含下级」时留着旧列表(置灰不可点),换部门时先清掉,免得闪出上一个部门的人
async function loadDetail(deptId: number, keepOld = false) {
  const seq = ++detailSeq;
  if (!keepOld) detail.value = null;
  detailLoading.value = true;
  try {
    const res = await http.request<any>(
      "get",
      `/api/departments/${deptId}/users`,
      {
        params: { include_descendants: usersScope.value === "all" }
      }
    );
    if (seq !== detailSeq) return;
    detail.value = (res as any).data ?? res;
  } catch (e: any) {
    if (seq !== detailSeq) return;
    ElMessage.error(e?.message || "加载部门员工失败");
    detail.value = null;
  } finally {
    if (seq === detailSeq) detailLoading.value = false;
  }
}

watch(selectedId, id => {
  if (id != null) loadDetail(id);
  else detail.value = null;
});
watch(usersScope, () => {
  if (selectedId.value != null) loadDetail(selectedId.value, true);
});

// 树变了(删除 / 改上级)以后,选中的部门没了就退到它的上级,再不行选第一个
function keepSelectionValid(fallbackParent: number | null = null) {
  if (selectedId.value != null && deptById.value.has(selectedId.value)) return;
  selectedId.value =
    fallbackParent != null && deptById.value.has(fallbackParent)
      ? fallbackParent
      : (tree.value[0]?.id ?? null);
}

// ---------- 增删改 ----------
function openCreate(parent: DeptNode | null) {
  drawerMode.value = "create";
  formData.value = {
    id: 0,
    name: "",
    parent_id: parent?.id ?? null,
    description: "",
    head_user_ids: [],
    visible_dept_ids: []
  };
  drawerVisible.value = true;
}

function openEdit(node: DeptNode) {
  drawerMode.value = "edit";
  formData.value = {
    id: node.id,
    name: node.name,
    parent_id: node.parent_id,
    description: node.description ?? "",
    head_user_ids: Array.isArray(node.head_user_ids)
      ? [...node.head_user_ids]
      : [],
    visible_dept_ids: Array.isArray(node.visible_dept_ids)
      ? [...node.visible_dept_ids]
      : []
  };
  drawerVisible.value = true;
}

async function handleSubmit() {
  if (!formData.value.name.trim()) {
    ElMessage.warning("请输入部门名称");
    return;
  }
  submitLoading.value = true;
  try {
    const body = {
      name: formData.value.name.trim(),
      parent_id: formData.value.parent_id || undefined,
      description: formData.value.description?.trim() || undefined,
      head_user_ids: formData.value.head_user_ids || [],
      visible_dept_ids: formData.value.visible_dept_ids || []
    };
    if (drawerMode.value === "edit") {
      await http.put(`/api/departments/${formData.value.id}`, { data: body });
      ElMessage.success("已更新");
    } else {
      await http.post("/api/departments", { data: body });
      ElMessage.success("已新建");
    }
    drawerVisible.value = false;
    await fetchTree();
    await fetchUsersGlobal();
    if (selectedId.value) await loadDetail(selectedId.value, true);
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || "保存失败");
  } finally {
    submitLoading.value = false;
  }
}

async function handleDelete(node: DeptNode) {
  try {
    await ElMessageBox.confirm(`删除部门「${node.name}」？`, "删除部门", {
      type: "warning",
      confirmButtonText: "删除",
      cancelButtonText: "取消",
      confirmButtonClass: "el-button--danger"
    });
  } catch {
    return;
  }

  try {
    await http.delete(`/api/departments/${node.id}`);
    ElMessage.success("已删除");
    await fetchTree();
    await fetchUsersGlobal();
    keepSelectionValid(node.parent_id);
    return;
  } catch (e: any) {
    if (e?.response?.status !== 400) {
      ElMessage.error(e?.message || "删除失败");
      return;
    }
    const det = e?.response?.data?.detail;
    const cc = det?.child_count ?? 0;
    const uc = det?.user_count ?? 0;
    const has = [cc ? `${cc} 个下级部门` : "", uc ? `${uc} 名员工` : ""]
      .filter(Boolean)
      .join("、");
    const warn =
      `「${node.name}」下面还有 ${has}。` +
      (cc ? "下级部门会一起删掉；" : "") +
      (uc ? "员工账号保留，只是从这些部门移出。" : "");
    try {
      await ElMessageBox.confirm(warn, "删除部门", {
        type: "warning",
        confirmButtonText: `删除 ${cc + 1} 个部门`,
        cancelButtonText: "取消",
        confirmButtonClass: "el-button--danger"
      });
    } catch {
      return;
    }
    try {
      const res: any = await http.delete(
        `/api/departments/${node.id}?cascade=true`
      );
      const info = res?.data?.data ?? res?.data ?? res;
      ElMessage.success(
        `已删除 ${info.deleted_dept_count} 个部门` +
          (info.users_unassigned
            ? `，${info.users_unassigned} 名员工已移出`
            : "")
      );
      await fetchTree();
      await fetchUsersGlobal();
      keepSelectionValid(node.parent_id);
    } catch (e2: any) {
      ElMessage.error(e2?.message || "级联删除失败");
    }
  }
}

// ---------- 初始化 ----------
const route = useRoute();
const router = useRouter();

onMounted(async () => {
  await Promise.all([fetchTree(), fetchUsersGlobal()]);
  loaded.value = true;
  await nextTick();
  // ?focus=部门id(权限总览等页跳过来);没有就选第一个部门,右边直接有内容
  const f = Number(route.query.focus);
  selectedId.value =
    f && deptById.value.has(f) ? f : (tree.value[0]?.id ?? null);
});

// ---------- 组长标记(部门 → 组长 id 集) ----------
const headSetByDept = computed(() => {
  const m = new Map<number, Set<number>>();
  for (const d of flatDeptList.value) {
    if (d.head_user_ids?.length) m.set(d.id, new Set(d.head_user_ids));
  }
  return m;
});
function isHeadRow(row: DeptUser): boolean {
  const depts = row.departments ?? (row.department ? [row.department] : []);
  return depts.some(d => headSetByDept.value.get(d.id)?.has(row.id));
}

// ---------- 显示员工 ----------
function userLabel(u: UserOption) {
  return u.full_name ? `${u.full_name} (${u.username})` : u.username;
}
function userById(id: number): string {
  const u = userOptions.value.find(x => x.id === id);
  return u ? u.full_name || u.username : `#${id}`;
}
function rowDeptNames(u: DeptUser): string {
  const depts = u.departments?.length
    ? u.departments
    : u.department
      ? [u.department]
      : [];
  return depts.map(d => d.name).join("、") || "未分配部门";
}

const headUserNames = computed(() =>
  (selectedNode.value?.head_user_ids || []).map(id => userById(id))
);
const directCount = computed(() =>
  selectedNode.value ? usersIn([selectedNode.value.id]).length : 0
);
const totalCount = computed(() =>
  selectedNode.value
    ? (totalCountByDept.value.get(selectedNode.value.id) ?? 0)
    : 0
);
const ancestors = computed(() =>
  selectedNode.value ? ancestorNames(selectedNode.value.parent_id) : []
);

// 员工行 → 员工管理并选中这个人(员工管理页读 ?focus=)
function goUser(u: DeptUser) {
  router.push({ path: "/system/user", query: { focus: String(u.id) } });
}

// ---------- 组长能看到谁(和 backend/scope.py 同一规则,只算不改) ----------
// 可见范围勾了 = 只看勾选的部门(本部门不自动算进去);没勾 = 只看本部门直属的人(不含下级部门);
// 组长本人总能看到自己。
function scopePreview(
  deptId: number | null,
  headIds: number[],
  visible: number[]
) {
  if (!headIds.length) return null;
  const ids = visible.length ? visible : deptId != null ? [deptId] : [];
  const parts = ids.map(id => ({
    id,
    name: deptName(id),
    n: usersIn([id]).length
  }));
  const seen = new Set(usersIn(ids).map(u => u.id));
  headIds.forEach(h => seen.add(h));
  const missed =
    deptId != null && visible.length && !visible.includes(deptId)
      ? usersIn([deptId]).filter(u => !seen.has(u.id))
      : [];
  return { parts, total: seen.size, missed, byVisible: visible.length > 0 };
}
const selectedScope = computed(() =>
  selectedNode.value
    ? scopePreview(
        selectedNode.value.id,
        selectedNode.value.head_user_ids || [],
        selectedNode.value.visible_dept_ids || []
      )
    : null
);
const visibleNames = computed(() =>
  (selectedNode.value?.visible_dept_ids || []).map(deptName).join("、")
);
const formScope = computed(() =>
  scopePreview(
    drawerMode.value === "edit" ? formData.value.id : null,
    formData.value.head_user_ids,
    formData.value.visible_dept_ids
  )
);
function includeSelfInScope() {
  const id = formData.value.id;
  if (id && !formData.value.visible_dept_ids.includes(id))
    formData.value.visible_dept_ids = [...formData.value.visible_dept_ids, id];
}
const drawerSubtitle = computed(() => {
  const up = ancestorNames(formData.value.parent_id);
  return up.length ? `上级：${up.join(" / ")}` : "顶级部门";
});

// 父级选项(排除自己 + 子孙)
const parentOptions = computed(() => {
  if (drawerMode.value === "create") return tree.value;
  const editId = formData.value.id;
  const blocked = new Set<number>([editId]);
  const collectDesc = (n: DeptNode) => {
    if (n.children)
      for (const c of n.children) {
        blocked.add(c.id);
        collectDesc(c);
      }
  };
  const target = flatDeptList.value.find(d => d.id === editId);
  if (target) collectDesc(target);
  const filterFn = (arr: DeptNode[]): DeptNode[] =>
    arr
      .filter(n => !blocked.has(n.id))
      .map(n => ({ ...n, children: n.children ? filterFn(n.children) : [] }));
  return filterFn(tree.value);
});
</script>

<template>
  <div class="dept-page">
    <PageHeader
      title="部门管理"
      :subtitle="`${totalDepts} 个部门 · ${totalUsers} 人在编`"
      icon="ri/organization-chart"
    >
      <el-button
        class="studio-primary"
        :icon="IconPlus"
        @click="openCreate(null)"
      >
        新建顶级部门
      </el-button>
    </PageHeader>

    <div class="dp-console">
      <!-- 左:部门树(和员工管理页同一个 DeptTree) -->
      <SectionCard class="dp-tree" title="部门" flush>
        <div class="tree-scroll">
          <div v-if="!loaded" class="tree-skeleton" aria-hidden="true">
            <div v-for="i in 7" :key="i" class="sk-tree-row">
              <span
                class="motion-skeleton"
                :style="{ width: `${40 + ((i * 17) % 35)}%` }"
              />
            </div>
          </div>
          <DeptTree
            v-else-if="tree.length"
            v-model="selectedId"
            :data="tree"
            :count="n => totalCountByDept.get(n.id) ?? 0"
          >
            <template #extra="{ data }">
              <span
                v-if="data.head_user_ids?.length"
                class="tree-head"
                :title="`组长 ${data.head_user_ids.length} 人`"
                :aria-label="`组长 ${data.head_user_ids.length} 人`"
              >
                <IconifyIconOffline icon="ri/user-star-line" />{{
                  data.head_user_ids.length
                }}
              </span>
            </template>
            <template #action="{ data }">
              <button
                type="button"
                class="tree-add"
                :title="`在「${data.name}」下新建部门`"
                :aria-label="`在「${data.name}」下新建部门`"
                @click="openCreate(data)"
              >
                <IconifyIconOffline icon="ph/plus" />
              </button>
            </template>
          </DeptTree>
          <EmptyState
            v-else
            size="compact"
            icon="ri/organization-chart"
            title="还没有部门"
            description="点页头的「新建顶级部门」开始建；在员工管理页从飞书同步时也会自动建。"
          />
        </div>
        <template #footer>
          <div class="tree-legend">
            <span>
              <IconifyIconOffline icon="ri/user-star-line" />组长人数
            </span>
            <span>右边数字：含下级部门的人数</span>
          </div>
        </template>
      </SectionCard>

      <!-- 右:部门详情。换部门时内容淡出淡入(动效件 ⑤) -->
      <SectionCard class="dp-detail">
        <div v-if="!loaded" class="dd" aria-hidden="true">
          <span class="motion-skeleton sk-line" style="width: 28%" />
          <span class="motion-skeleton sk-title" style="width: 40%" />
          <span
            v-for="i in 4"
            :key="i"
            class="motion-skeleton sk-line"
            :style="{ width: `${50 + ((i * 13) % 30)}%` }"
          />
        </div>
        <Transition v-else name="motion-swap" mode="out-in">
          <div v-if="selectedNode" :key="selectedNode.id" class="dd">
            <div class="dd-head">
              <div class="dd-titles">
                <PathTrail v-if="ancestors.length" :segs="ancestors" />
                <h2 class="dd-name">{{ selectedNode.name }}</h2>
                <p v-if="selectedNode.description" class="dd-desc">
                  {{ selectedNode.description }}
                </p>
              </div>
              <div class="dd-actions">
                <el-button
                  class="studio-primary"
                  :icon="IconEdit"
                  @click="openEdit(selectedNode)"
                >
                  编辑
                </el-button>
                <el-button
                  class="studio-ghost"
                  :icon="IconPlus"
                  @click="openCreate(selectedNode)"
                >
                  新建下级部门
                </el-button>
                <el-button
                  class="studio-danger"
                  :icon="IconTrash"
                  @click="handleDelete(selectedNode)"
                >
                  删除
                </el-button>
              </div>
            </div>

            <FactList>
              <FactItem label="组长">
                <span v-if="headUserNames.length" class="chips">
                  <span v-for="n in headUserNames" :key="n" class="chip">{{
                    n
                  }}</span>
                </span>
                <span v-else class="pf-empty">未设置</span>
              </FactItem>
              <FactItem label="组长能看到">
                <template v-if="selectedScope">
                  <span class="scope-line">
                    <span>{{
                      selectedScope.parts
                        .map(p => `${p.name} ${p.n} 人`)
                        .join("、")
                    }}</span>
                    <span class="scope-total">
                      共 <span class="num">{{ selectedScope.total }}</span> 人
                    </span>
                  </span>
                  <span class="scope-note">{{
                    selectedScope.byVisible
                      ? "按「可见范围」，只看勾选的部门"
                      : "没设可见范围 = 只看本部门直属的人，不含下级部门"
                  }}</span>
                </template>
                <span v-else class="pf-empty">没设组长，这一项不生效</span>
              </FactItem>
              <FactItem label="下级部门">
                <span v-if="selectedNode.children?.length" class="chips">
                  <button
                    v-for="c in selectedNode.children"
                    :key="c.id"
                    type="button"
                    class="chip chip-btn"
                    @click="selectedId = c.id"
                  >
                    {{ c.name
                    }}<span class="num">{{
                      totalCountByDept.get(c.id) ?? 0
                    }}</span>
                  </button>
                </span>
                <span v-else class="pf-empty">没有</span>
              </FactItem>
              <FactItem label="人数">
                <span class="num">{{ directCount }}</span> 直属 ·
                <span class="num">{{ totalCount }}</span> 含下级部门
              </FactItem>
            </FactList>

            <NoticeBar
              v-if="selectedScope?.missed.length"
              :title="`组长看不到本部门的 ${selectedScope.missed.length} 人：${selectedScope.missed
                .map(u => u.full_name || u.username)
                .join('、')}`"
              :description="`可见范围只勾了「${visibleNames}」，没勾「${selectedNode.name}」自己。`"
            >
              <template #actions>
                <el-button
                  class="studio-ghost"
                  size="small"
                  @click="openEdit(selectedNode)"
                >
                  去改
                </el-button>
              </template>
            </NoticeBar>

            <div class="dd-members">
              <div class="dd-members-head">
                <h3>员工</h3>
                <SegmentedControl
                  v-model="usersScope"
                  :options="[
                    { label: '直属', value: 'self', count: directCount },
                    { label: '含下级部门', value: 'all', count: totalCount }
                  ]"
                  aria-label="员工范围"
                />
              </div>
              <div v-if="!detail" class="dd-list" aria-hidden="true">
                <div v-for="i in 4" :key="i" class="sk-row">
                  <span class="sk-lines">
                    <span class="motion-skeleton sk-l1" />
                    <span class="motion-skeleton sk-l2" />
                  </span>
                </div>
              </div>
              <Transition v-else name="motion-swap" mode="out-in">
                <div
                  :key="`${usersScope}-${detail.department.id}`"
                  :class="['dd-list', { 'is-loading': detailLoading }]"
                  :inert="detailLoading"
                >
                  <template v-if="detail.users.length">
                    <ListRow
                      v-for="u in detail.users"
                      :key="u.id"
                      as="button"
                      @click="goUser(u)"
                    >
                      <template #title>
                        <span class="row-name">
                          {{ u.full_name || u.username }}
                          <StatusBadge v-if="isHeadRow(u)" :dot="false">
                            组长
                          </StatusBadge>
                          <StatusBadge
                            v-if="u.is_active && u.must_change_password"
                            tone="warning"
                            :dot="false"
                          >
                            默认密码
                          </StatusBadge>
                          <StatusBadge v-if="!u.is_active" :dot="false">
                            已禁用
                          </StatusBadge>
                          <StatusBadge
                            v-if="u.role?.code === 'admin'"
                            :dot="false"
                          >
                            {{ u.role.name }}
                          </StatusBadge>
                        </span>
                      </template>
                      <template #meta>
                        {{ rowDeptNames(u) }}
                        <span class="row-id">@{{ u.username }}</span>
                      </template>
                    </ListRow>
                  </template>
                  <EmptyState
                    v-else
                    size="compact"
                    icon="ri/team-line"
                    :title="
                      usersScope === 'self'
                        ? '没有直属员工'
                        : '这个部门还没有员工'
                    "
                    :description="
                      usersScope === 'self' && totalCount
                        ? '人都在下级部门，切到「含下级部门」看看。'
                        : '员工归属以飞书通讯录为准，同步后会出现在这里。'
                    "
                  />
                </div>
              </Transition>
            </div>
          </div>
          <EmptyState
            v-else
            key="none"
            size="compact"
            icon="ri/organization-chart"
            title="还没有部门"
            description="点页头的「新建顶级部门」开始建。"
          />
        </Transition>
      </SectionCard>
    </div>

    <!-- 新建 / 编辑(浮动面板,一页两段) -->
    <el-drawer
      v-model="drawerVisible"
      class="studio-drawer"
      size="520px"
      append-to-body
    >
      <template #header>
        <div class="panel-head">
          <h2>{{ drawerMode === "create" ? "新建部门" : "编辑部门" }}</h2>
          <p>{{ drawerSubtitle }}</p>
        </div>
      </template>
      <el-form
        ref="formRef"
        :model="formData"
        label-position="top"
        class="edit-form"
      >
        <section class="form-sec">
          <h3 class="form-sec-title">基础信息</h3>
          <el-form-item label="部门名称" required>
            <el-input
              v-model="formData.name"
              placeholder="如：演示业务组03"
              maxlength="50"
              show-word-limit
            />
          </el-form-item>
          <el-form-item label="上级部门">
            <el-tree-select
              v-model="formData.parent_id"
              :data="parentOptions"
              :props="{ label: 'name', value: 'id', children: 'children' }"
              check-strictly
              clearable
              filterable
              placeholder="留空 = 顶级部门"
              class="full-width"
            />
          </el-form-item>
          <el-form-item label="说明">
            <el-input
              v-model="formData.description"
              type="textarea"
              :rows="3"
              placeholder="部门职责（可选）"
              maxlength="200"
              show-word-limit
            />
          </el-form-item>
        </section>

        <section class="form-sec">
          <h3 class="form-sec-title">组长与数据范围</h3>
          <el-form-item label="组长">
            <el-select
              v-model="formData.head_user_ids"
              multiple
              filterable
              collapse-tags
              collapse-tags-tooltip
              placeholder="选组长（可多人，可空）"
              class="full-width"
            >
              <el-option
                v-for="u in userOptions"
                :key="u.id"
                :label="userLabel(u)"
                :value="u.id"
              />
            </el-select>
          </el-form-item>
          <el-form-item label="可见范围">
            <el-tree-select
              v-model="formData.visible_dept_ids"
              :data="tree"
              :props="{ label: 'name', value: 'id', children: 'children' }"
              multiple
              check-strictly
              collapse-tags
              collapse-tags-tooltip
              clearable
              placeholder="留空 = 只看本部门"
              class="full-width"
            />
            <div class="form-hint">
              留空 = 组长只看本部门直属的人（不含下级部门）。勾了 =
              只看勾选的部门，本部门要看也得勾上。
            </div>
          </el-form-item>

          <!-- 保存后组长在看板里能看到谁:和 backend/scope.py 同一规则实时算 -->
          <div class="scope-preview" aria-live="polite">
            <template v-if="formScope">
              <span class="sp-title">
                保存后，{{ formData.head_user_ids.map(userById).join("、") }}
                在看板里能看到：
              </span>
              <span v-for="p in formScope.parts" :key="p.id" class="sp-row">
                <span>{{ p.name }}</span>
                <span class="num">{{ p.n }} 人</span>
              </span>
              <span v-if="!formScope.parts.length" class="sp-row">
                <span>本部门（新建，还没有人）</span>
                <span class="num">0 人</span>
              </span>
              <span class="sp-row sp-total">
                <span>合计（去重，含组长本人）</span>
                <span class="num">{{ formScope.total }} 人</span>
              </span>
              <span v-if="formScope.missed.length" class="sp-warn">
                <IconifyIconOffline icon="ph/warning" />
                看不到「{{ formData.name }}」的{{
                  formScope.missed
                    .map(u => u.full_name || u.username)
                    .join("、")
                }}
                <button
                  type="button"
                  class="link-btn"
                  @click="includeSelfInScope"
                >
                  把它也勾上
                </button>
              </span>
            </template>
            <span v-else class="sp-empty">没设组长，可见范围不生效。</span>
          </div>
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
          {{ drawerMode === "create" ? "创建" : "保存" }}
        </el-button>
      </template>
    </el-drawer>
  </div>
</template>

<style scoped lang="scss">
/* ============================================================
 * 部门管理 · 列表 / 管理页(STYLE.md §4.2,recipes · 部门管理)
 *   PageHeader → 两栏:部门树(DeptTree)/ 部门详情(路径 + 事实列表 + 员工细线行)
 *   新建、编辑用浮动面板;「组长能看到谁」按 backend/scope.py 的规则实时算出来
 * ============================================================ */
.dept-page {
  box-sizing: border-box;
  width: 100%;
  min-width: 0;
  padding: 0 20px 56px;
  container: dept / inline-size;
}

.dp-console {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 16px;
  align-items: start;
}

@container dept (width >= 820px) {
  .dp-console {
    grid-template-columns: minmax(250px, 300px) minmax(0, 1fr);
  }

  .dp-tree {
    position: sticky;
    top: 16px;
  }
}

/* ---------- 左:部门树 ---------- */
.tree-scroll {
  max-height: 360px;
  padding-bottom: 6px;
  overflow: auto;
}

/* 宽屏左右两栏时树吸顶,高度跟窗口走;要写在上面那条默认高度之后才压得住 */
@container dept (width >= 820px) {
  .tree-scroll {
    max-height: calc(100vh - 230px);
  }
}

.tree-head {
  display: inline-flex;
  gap: 2px;
  align-items: center;
  font-family: var(--font-mono);
  font-size: var(--text-sm);
  color: var(--ink-muted);

  :deep(svg) {
    width: 14px;
    height: 14px;
  }
}

.tree-add {
  display: grid;
  place-items: center;
  width: 22px;
  height: 22px;
  padding: 0;
  font-size: 14px;
  color: var(--ink-muted);
  cursor: pointer;
  background: none;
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

.tree-legend {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 14px;
  font-size: var(--text-sm);
  color: var(--ink-muted);

  span {
    display: inline-flex;
    gap: 4px;
    align-items: center;
  }
}

.tree-skeleton {
  display: grid;
  gap: 14px;
  padding: 6px 16px 10px;
}

.sk-tree-row .motion-skeleton {
  display: block;
  height: 14px;
  border-radius: 4px;
}

/* ---------- 右:部门详情 ---------- */
.dd {
  display: grid;
  gap: 18px;
}

.sk-line,
.sk-title {
  display: block;
  height: 14px;
  border-radius: 4px;
}

.sk-title {
  height: 22px;
}

.dd-head {
  display: flex;
  flex-wrap: wrap;
  gap: 12px 16px;
  align-items: flex-start;
}

.dd-titles {
  display: grid;
  flex: 1 1 14em;
  gap: 4px;
  min-width: 0;
}

.dd-name {
  margin: 0;
  font-size: var(--text-lg);
  font-weight: 600;
  line-height: 1.35;
  color: var(--ink-strong);
}

.dd-desc {
  margin: 0;
  font-size: var(--text-reading);
  color: var(--ink-muted);
}

.dd-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;

  :deep(.el-button + .el-button) {
    margin-left: 0;
  }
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
  font-family: inherit;
  font-size: var(--text-sm);
  color: var(--ink-body);
  white-space: nowrap;
  background: var(--surface-sunken);
  border: 1px solid color-mix(in srgb, var(--line) 90%, transparent);
  border-radius: var(--radius-control);
}

.chip-btn {
  cursor: pointer;
  transition:
    color var(--motion-fast) var(--ease-out),
    border-color var(--motion-fast) var(--ease-out);

  &:hover {
    color: var(--ink-strong);
    border-color: var(--ink-faint);
  }

  &:focus-visible {
    outline: 2px solid var(--brand-600);
    outline-offset: 1px;
  }

  .num {
    margin-left: 4px;
    color: var(--ink-faint);
  }
}

.scope-line {
  display: flex;
  flex-wrap: wrap;
  gap: 2px 8px;
  align-items: baseline;
}

.scope-total {
  color: var(--ink-muted);

  .num {
    font-weight: 600;
    color: var(--ink-strong);
  }
}

.scope-note {
  display: block;
  margin-top: 2px;
  font-size: var(--text-sm);
  color: var(--ink-muted);
}

.pf-empty {
  color: var(--ink-faint);
}

.num {
  font-family: var(--font-mono);
  font-variant-numeric: tabular-nums;
}

.dd-members {
  margin-inline: -16px;
  border-top: 1px solid color-mix(in srgb, var(--line) 80%, transparent);
}

.dd-members-head {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 12px;
  align-items: center;
  justify-content: space-between;
  padding: 14px 16px 10px;

  h3 {
    margin: 0;
    font-size: var(--text-md);
    font-weight: 600;
    color: var(--ink-strong);
  }
}

.dd-list {
  border-top: 1px solid color-mix(in srgb, var(--line) 72%, transparent);
  transition: opacity var(--motion-fast) var(--ease-out);

  &.is-loading {
    opacity: 0.55;
  }
}

.row-name {
  display: inline-flex;
  flex-wrap: wrap;
  gap: 4px 8px;
  align-items: center;
}

.row-id {
  margin-left: 8px;
  font-family: var(--font-mono);
  font-size: var(--text-sm);
  color: var(--ink-faint);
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

.sk-lines {
  display: grid;
  flex: 1;
  gap: 6px;
}

.sk-l1 {
  width: 30%;
  height: 13px;
  border-radius: 4px;
}

.sk-l2 {
  width: 55%;
  height: 11px;
  border-radius: 4px;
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
}

.full-width {
  width: 100%;
}

.scope-preview {
  display: grid;
  gap: 6px;
  padding: 12px 14px;
  font-size: var(--text-reading);
  color: var(--ink-body);
  background: var(--surface-sunken);
  border-radius: var(--radius-card);
}

.sp-title {
  font-weight: 600;
  color: var(--ink-strong);
}

.sp-row {
  display: flex;
  gap: 8px;
  justify-content: space-between;
}

.sp-total {
  padding-top: 6px;
  font-weight: 600;
  color: var(--ink-strong);
  border-top: 1px dashed color-mix(in srgb, var(--line) 90%, transparent);
}

.sp-warn {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 8px;
  align-items: center;
  color: var(--warning-ink);
}

.sp-empty {
  color: var(--ink-muted);
}

.link-btn {
  padding: 2px 0;
  font-family: inherit;
  font-size: var(--text-reading);
  font-weight: 500;
  color: var(--brand-ink);
  cursor: pointer;
  background: none;
  border: 0;

  &:hover {
    text-decoration: underline;
  }

  &:focus-visible {
    outline: 2px solid var(--brand-600);
    outline-offset: 2px;
  }
}
</style>
