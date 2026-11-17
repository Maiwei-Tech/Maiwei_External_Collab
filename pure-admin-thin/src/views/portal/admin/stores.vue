<script setup lang="ts">
import { ref, onMounted, reactive, computed } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { http } from "@/utils/http";
import {
  listStores,
  createStore,
  updateStore,
  deleteStore,
  type Store
} from "@/api/stores";
import { useRenderIcon } from "@/components/ReIcon/src/hooks";
import PageHeader from "@/components/portal/PageHeader.vue";
import MetricGrid from "@/components/portal/MetricGrid.vue";
import MetricCard from "@/components/portal/MetricCard.vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import SelectionBar from "@/components/portal/SelectionBar.vue";
import SegmentedControl from "@/components/portal/SegmentedControl.vue";

defineOptions({ name: "PortalAdminStores" });

// 按钮图标建一次,模板里 :icon 直接传
const IconSync = useRenderIcon("ph/arrow-clockwise");
const IconPlus = useRenderIcon("ph/plus");
const IconSearch = useRenderIcon("ph/magnifying-glass");
const IconOwner = useRenderIcon("ri/user-star-line");
const IconTeam = useRenderIcon("ri/team-line");
const IconTrash = useRenderIcon("ph/trash");

interface UserOption {
  id: number;
  username: string;
  full_name?: string;
}

const list = ref<Store[]>([]);
const users = ref<UserOption[]>([]);
const loading = ref(false);
const syncing = ref(false);
const search = ref("");
const filterPlatforms = ref<string[]>([]);
const filterStatus = ref<"all" | "active" | "archived">("all");

// 多选 + 折叠分组
const selectedIds = ref<Set<number>>(new Set());
const collapsedPlatforms = ref<Set<string>>(new Set());
const bulkBusy = ref(false);
const showStoreSync = ref(false); // 同步对话框可见?

const drawerVisible = ref(false);
const editingId = ref<number | null>(null);
const submitLoading = ref(false);

const form = reactive<Partial<Store>>({
  name: "",
  code: "",
  platform: "Amazon",
  region: "",
  description: "",
  owner_user_id: null,
  status: "active",
  user_ids: []
});

async function loadAll() {
  loading.value = true;
  try {
    const [storesRes, usersRes]: any = await Promise.all([
      listStores(),
      http.request<any>("get", "/api/users")
    ]);
    list.value = (storesRes.data ?? storesRes) as Store[];
    const usersData =
      (usersRes as any).data?.data ?? (usersRes as any).data ?? usersRes;
    users.value = (usersData as any[]).map(u => ({
      id: u.id,
      username: u.username,
      full_name: u.full_name
    }));
  } catch (e: any) {
    ElMessage.error(e?.message || "加载失败");
  } finally {
    loading.value = false;
  }
}
onMounted(loadAll);

const filtered = computed(() => {
  const kw = search.value.trim().toLowerCase();
  return list.value.filter(s => {
    if (
      filterPlatforms.value.length &&
      !filterPlatforms.value.includes(s.platform || "其他")
    )
      return false;
    if (filterStatus.value !== "all" && s.status !== filterStatus.value)
      return false;
    if (!kw) return true;
    return [s.name, s.code, s.platform, s.region]
      .filter(Boolean)
      .some(v => String(v).toLowerCase().includes(kw));
  });
});

// 平台分组
const PLATFORM_ORDER = ["Amazon", "eBay", "Walmart", "Shopee", "TikTok"];
interface PlatformGroup {
  platform: string;
  stores: Store[];
  activeCount: number;
  total: number;
}
const grouped = computed<PlatformGroup[]>(() => {
  const buckets = new Map<string, Store[]>();
  for (const s of filtered.value) {
    const key = s.platform || "其他";
    if (!buckets.has(key)) buckets.set(key, []);
    buckets.get(key)!.push(s);
  }
  const order = [...PLATFORM_ORDER];
  for (const k of buckets.keys())
    if (!order.includes(k) && k !== "其他") order.push(k);
  if (buckets.has("其他")) order.push("其他");
  const groups: PlatformGroup[] = [];
  for (const platform of order) {
    const stores = buckets.get(platform);
    if (!stores?.length) continue;
    const activeCount = stores.filter(x => x.status === "active").length;
    groups.push({ platform, stores, activeCount, total: stores.length });
  }
  return groups;
});

function toggleGroup(p: string) {
  const next = new Set(collapsedPlatforms.value);
  if (next.has(p)) next.delete(p);
  else next.add(p);
  collapsedPlatforms.value = next;
}
function isGroupCollapsed(p: string): boolean {
  return collapsedPlatforms.value.has(p);
}
function collapseAllGroups() {
  collapsedPlatforms.value = new Set(grouped.value.map(g => g.platform));
}
function expandAllGroups() {
  collapsedPlatforms.value = new Set();
}

const platformOptions = computed(() => {
  const s = new Set<string>();
  for (const x of list.value) if (x.platform) s.add(x.platform);
  return [...s].sort();
});

const stats = computed(() => {
  let active = 0,
    archived = 0,
    withOwner = 0;
  for (const s of list.value) {
    if (s.status === "active") active++;
    else archived++;
    if (s.owner_user_id) withOwner++;
  }
  return { total: list.value.length, active, archived, withOwner };
});

function userLabel(u: UserOption) {
  return u.full_name ? `${u.full_name} (${u.username})` : u.username;
}

function userById(id: number | null | undefined) {
  if (id == null) return "—";
  const u = users.value.find(x => x.id === id);
  return u ? u.full_name || u.username : `#${id}`;
}

function openCreate() {
  editingId.value = null;
  Object.assign(form, {
    name: "",
    code: "",
    platform: "Amazon",
    region: "",
    description: "",
    owner_user_id: null,
    status: "active",
    user_ids: []
  });
  drawerVisible.value = true;
}

function openEdit(row: Store) {
  editingId.value = row.id;
  Object.assign(form, {
    name: row.name,
    code: row.code ?? "",
    platform: row.platform ?? "",
    region: row.region ?? "",
    description: row.description ?? "",
    owner_user_id: row.owner_user_id ?? null,
    status: row.status,
    user_ids: [...(row.user_ids || [])]
  });
  drawerVisible.value = true;
}

async function submit() {
  if (!form.name?.trim()) {
    ElMessage.warning("店铺名称必填");
    return;
  }
  submitLoading.value = true;
  try {
    if (editingId.value == null) await createStore(form as any);
    else await updateStore(editingId.value, form as any);
    ElMessage.success(editingId.value == null ? "已创建" : "已更新");
    drawerVisible.value = false;
    loadAll();
  } catch (e: any) {
    ElMessage.error(e?.message || "保存失败");
  } finally {
    submitLoading.value = false;
  }
}

async function remove(row: Store) {
  try {
    await ElMessageBox.confirm(`确定删除店铺「${row.name}」?`, "提示", {
      type: "warning"
    });
    await deleteStore(row.id);
    ElMessage.success("已删除");
    loadAll();
  } catch (e: any) {
    if (e !== "cancel") ElMessage.error(e?.message || "删除失败");
  }
}

// ---------- 多选 + 批量 ----------
function toggleSelect(id: number, e?: MouseEvent) {
  e?.stopPropagation();
  const next = new Set(selectedIds.value);
  if (next.has(id)) next.delete(id);
  else next.add(id);
  selectedIds.value = next;
}
function isSelected(id: number) {
  return selectedIds.value.has(id);
}
function clearSelection() {
  selectedIds.value = new Set();
}
function selectAllInGroup(g: PlatformGroup) {
  const next = new Set(selectedIds.value);
  for (const s of g.stores) next.add(s.id);
  selectedIds.value = next;
}
const allFilteredSelected = computed(() => {
  if (!filtered.value.length) return false;
  return filtered.value.every(s => selectedIds.value.has(s.id));
});
function toggleAllFiltered() {
  if (allFilteredSelected.value) clearSelection();
  else selectedIds.value = new Set(filtered.value.map(s => s.id));
}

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

async function bulkDelete() {
  if (!selectedIds.value.size) return;
  try {
    await ElMessageBox.confirm(
      `永久删除选中的 ${selectedIds.value.size} 家店铺?`,
      "批量删除",
      { type: "warning", confirmButtonText: "删除" }
    );
  } catch {
    return;
  }
  const ids = [...selectedIds.value];
  bulkBusy.value = true;
  try {
    const r = await runBulk(ids, id => deleteStore(id));
    ElMessage.success(
      `已删除 ${r.success} 家${r.fail ? `,失败 ${r.fail}` : ""}`
    );
    clearSelection();
    loadAll();
  } finally {
    bulkBusy.value = false;
  }
}

const bulkUserMenu = ref(false);
const bulkUserMode = ref<"add" | "remove">("add");
const bulkUserSelection = ref<number[]>([]);
async function bulkChangeAccess() {
  if (!selectedIds.value.size || !bulkUserSelection.value.length) return;
  const ids = [...selectedIds.value];
  const userIds = [...bulkUserSelection.value];
  bulkBusy.value = true;
  try {
    const r = await runBulk(ids, async id => {
      const store = list.value.find(x => x.id === id);
      if (!store) throw new Error("not found");
      const cur = new Set(store.user_ids || []);
      if (bulkUserMode.value === "add") userIds.forEach(u => cur.add(u));
      else userIds.forEach(u => cur.delete(u));
      return updateStore(id, { ...store, user_ids: [...cur] } as any);
    });
    ElMessage.success(
      `${bulkUserMode.value === "add" ? "加上" : "移除"} ${r.success} 家${r.fail ? `,失败 ${r.fail}` : ""}`
    );
    clearSelection();
    bulkUserSelection.value = [];
    bulkUserMenu.value = false;
    loadAll();
  } finally {
    bulkBusy.value = false;
  }
}

const bulkOwnerMenu = ref(false);
const bulkOwnerSelection = ref<number | null>(null);
async function bulkChangeOwner() {
  if (!selectedIds.value.size) return;
  const owner = bulkOwnerSelection.value;
  const ids = [...selectedIds.value];
  bulkBusy.value = true;
  try {
    const r = await runBulk(ids, id => {
      const store = list.value.find(x => x.id === id);
      if (!store) throw new Error("not found");
      return updateStore(id, { ...store, owner_user_id: owner } as any);
    });
    ElMessage.success(
      `改负责人 ${r.success} 家${r.fail ? `,失败 ${r.fail}` : ""}`
    );
    clearSelection();
    bulkOwnerSelection.value = null;
    bulkOwnerMenu.value = false;
    loadAll();
  } finally {
    bulkBusy.value = false;
  }
}

// ---------- 问题店铺 ----------
const problemStores = computed<Store[]>(() => {
  return list.value.filter(
    s =>
      s.status === "active" &&
      (!s.owner_user_id || !s.user_ids || s.user_ids.length === 0)
  );
});
const showAlertStrip = ref(true);

async function syncFromBusiness() {
  try {
    await ElMessageBox.confirm(
      "将从业务库 amz_shop_list 拉取所有店铺,Merchandising(运营)字段会作为店铺负责人。已存在的店铺会强制覆盖负责人字段。继续?",
      "从业务库同步店铺",
      { type: "info", confirmButtonText: "开始同步" }
    );
  } catch {
    return;
  }
  syncing.value = true;
  try {
    const res: any = await http.request(
      "post",
      "/api/stores/sync-from-business"
    );
    const d = res.data ?? res;
    ElMessage.success(
      `同步完成:新建 ${d.created},更新 ${d.updated},ACL 加 ${d.acl_added}`
    );
    if (d.skipped_count > 0) {
      ElMessageBox.alert(
        `有 ${d.skipped_count} 个 (姓名@店铺) 在门户里没有对应账号:\n\n${d.skipped_no_matching_user.join("\n")}`,
        "未匹配的负责人",
        { confirmButtonText: "知道了" }
      );
    }
    loadAll();
  } catch (e: any) {
    if (e !== "cancel") ElMessage.error(e?.message || "同步失败");
  } finally {
    syncing.value = false;
  }
}

// ---------- 以下只管显示 ----------

// 统计卡就是状态筛选:点一张只看这些店铺,再点一次当前那张回到全部
function pickStatus(s: "all" | "active" | "archived") {
  filterStatus.value = filterStatus.value === s ? "all" : s;
}

const someFilteredSelected = computed(
  () =>
    !allFilteredSelected.value &&
    filtered.value.some(s => selectedIds.value.has(s.id))
);

// 表格按平台分组:每组先出一行组头(合并整行),组没折叠才接着列出店铺
interface GroupRow {
  __group: true;
  key: string;
  group: PlatformGroup;
}
type TableRow = Store | GroupRow;
const TABLE_COLS = 7;
function isGroupRow(r: TableRow): r is GroupRow {
  return (r as GroupRow).__group === true;
}
const tableRows = computed<TableRow[]>(() => {
  const out: TableRow[] = [];
  for (const g of grouped.value) {
    out.push({ __group: true, key: `g:${g.platform}`, group: g });
    if (!isGroupCollapsed(g.platform)) out.push(...g.stores);
  }
  return out;
});
function rowKey(r: TableRow) {
  return isGroupRow(r) ? r.key : String(r.id);
}
function spanMethod({
  row,
  columnIndex
}: {
  row: TableRow;
  columnIndex: number;
}) {
  if (!isGroupRow(row)) return;
  return columnIndex === 0 ? [1, TABLE_COLS] : [0, 0];
}
function rowClassName({ row }: { row: TableRow }) {
  if (isGroupRow(row)) return "is-group";
  return [
    row.status !== "active" ? "is-archived" : "",
    isSelected(row.id) ? "is-picked" : ""
  ].join(" ");
}
// 点组头 = 折叠 / 展开;点店铺行 = 勾选(和原来点卡片一样)
function onRowClick(row: TableRow, _col: unknown, e: Event) {
  if (isGroupRow(row)) toggleGroup(row.group.platform);
  else toggleSelect(row.id, e as MouseEvent);
}
function accessNames(row: Store) {
  const names = (row.users || [])
    .map(u => u.full_name || u.username)
    .slice(0, 3)
    .join("、");
  return (row.users?.length || 0) > 3 ? `${names} …` : names;
}
</script>

<template>
  <div class="store-page">
    <PageHeader
      title="店铺"
      subtitle="可访问员工决定产品经营工作台和发货看板的数据范围"
      icon="ri/store-2-line"
    >
      <el-button
        class="studio-ghost"
        :icon="IconSync"
        :loading="syncing"
        @click="syncFromBusiness"
      >
        从业务库同步
      </el-button>
      <el-button class="studio-primary" :icon="IconPlus" @click="openCreate">
        新建店铺
      </el-button>
    </PageHeader>

    <!-- 统计卡就是状态筛选:点「已归档」列表只剩归档店铺,再点一次回到全部 -->
    <MetricGrid class="sp-metrics">
      <MetricCard
        label="店铺总数"
        :value="stats.total"
        animate
        clickable
        :active="filterStatus === 'all'"
        @click="pickStatus('all')"
      />
      <MetricCard
        label="启用中"
        :value="stats.active"
        animate
        clickable
        :active="filterStatus === 'active'"
        @click="pickStatus('active')"
      />
      <MetricCard
        label="已归档"
        :value="stats.archived"
        animate
        clickable
        :active="filterStatus === 'archived'"
        @click="pickStatus('archived')"
      />
      <MetricCard label="已分配负责人" :value="stats.withOwner" animate />
    </MetricGrid>

    <!-- 启用中但缺负责人 / 可访问员工:常驻提示,点店铺名直接编辑 -->
    <Transition name="motion-fade">
      <NoticeBar
        v-if="showAlertStrip && problemStores.length"
        class="sp-notice"
        :title="`${problemStores.length} 家启用中的店铺缺少负责人或可访问员工`"
      >
        <span class="issue-list">
          <button
            v-for="s in problemStores.slice(0, 30)"
            :key="s.id"
            type="button"
            class="issue-chip"
            @click="openEdit(s)"
          >
            <span class="issue-name">{{ s.name }}</span>
            <span v-if="!s.owner_user_id" class="issue-tag">未分配负责人</span>
            <span v-if="!s.user_ids?.length" class="issue-tag">
              未分配员工
            </span>
          </button>
          <span v-if="problemStores.length > 30" class="issue-more">
            还有 {{ problemStores.length - 30 }} 家
          </span>
        </span>
        <template #actions>
          <button
            type="button"
            class="link-btn"
            @click="showAlertStrip = false"
          >
            本次先收起
          </button>
        </template>
      </NoticeBar>
    </Transition>

    <SectionCard class="sp-list" flush>
      <!-- 勾选后工具条原地换成批量操作条(动效件 ⑤) -->
      <div :class="['list-bar', { 'is-selecting': selectedIds.size }]">
        <Transition name="motion-swap" mode="out-in">
          <SelectionBar
            v-if="selectedIds.size"
            key="selection"
            :count="selectedIds.size"
            unit="家"
            @clear="clearSelection"
          >
            <el-popover
              v-model:visible="bulkOwnerMenu"
              trigger="click"
              :width="280"
              placement="bottom-start"
            >
              <template #reference>
                <el-button
                  class="studio-ghost"
                  size="small"
                  :icon="IconOwner"
                  :disabled="bulkBusy"
                >
                  改负责人
                </el-button>
              </template>
              <div class="bulk-pop">
                <div class="bulk-pop-title">
                  给 {{ selectedIds.size }} 家店铺设置负责人
                </div>
                <el-select
                  v-model="bulkOwnerSelection"
                  placeholder="选择负责人（留空 = 清除）"
                  clearable
                  filterable
                  class="full-width"
                >
                  <el-option
                    v-for="u in users"
                    :key="u.id"
                    :label="userLabel(u)"
                    :value="u.id"
                  />
                </el-select>
                <el-button
                  class="studio-primary"
                  size="small"
                  @click="bulkChangeOwner"
                >
                  应用到 {{ selectedIds.size }} 家
                </el-button>
              </div>
            </el-popover>
            <el-popover
              v-model:visible="bulkUserMenu"
              trigger="click"
              :width="320"
              placement="bottom-start"
            >
              <template #reference>
                <el-button
                  class="studio-ghost"
                  size="small"
                  :icon="IconTeam"
                  :disabled="bulkBusy"
                >
                  加 / 移除可访问员工
                </el-button>
              </template>
              <div class="bulk-pop">
                <div class="bulk-pop-title">
                  调整 {{ selectedIds.size }} 家店铺的可访问员工
                </div>
                <SegmentedControl
                  v-model="bulkUserMode"
                  :options="[
                    { label: '追加', value: 'add' },
                    { label: '移除', value: 'remove' }
                  ]"
                  aria-label="追加还是移除"
                />
                <el-select
                  v-model="bulkUserSelection"
                  multiple
                  filterable
                  collapse-tags
                  placeholder="选择员工"
                  class="full-width"
                >
                  <el-option
                    v-for="u in users"
                    :key="u.id"
                    :label="userLabel(u)"
                    :value="u.id"
                  />
                </el-select>
                <el-button
                  class="studio-primary"
                  size="small"
                  :disabled="!bulkUserSelection.length"
                  @click="bulkChangeAccess"
                >
                  {{ bulkUserMode === "add" ? "加到" : "从中移除" }}
                  {{ selectedIds.size }} 家
                </el-button>
              </div>
            </el-popover>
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
              v-model="search"
              class="list-search"
              placeholder="搜索店铺名、代号、平台或地区"
              :prefix-icon="IconSearch"
              clearable
            />
            <el-select
              v-model="filterPlatforms"
              class="list-platform"
              multiple
              collapse-tags
              collapse-tags-tooltip
              placeholder="全部平台"
              clearable
            >
              <el-option
                v-for="p in platformOptions"
                :key="p"
                :label="p"
                :value="p"
              />
            </el-select>
            <span class="list-count">
              <b>{{ filtered.length }}</b> / {{ stats.total }} 家
            </span>
          </div>
        </Transition>
      </div>

      <div v-if="filtered.length" class="list-all">
        <el-checkbox
          :model-value="allFilteredSelected"
          :indeterminate="someFilteredSelected"
          @change="toggleAllFiltered"
        >
          全选筛选出的 {{ filtered.length }} 家 · {{ grouped.length }} 个平台
        </el-checkbox>
        <span class="list-all-ops">
          <button type="button" class="link-btn" @click="expandAllGroups">
            全部展开
          </button>
          <button type="button" class="link-btn" @click="collapseAllGroups">
            全部折叠
          </button>
        </span>
      </div>

      <!-- 首次加载:同形状的占位行(动效件 ⑥) -->
      <div
        v-if="loading && !list.length"
        class="list-skeleton"
        aria-hidden="true"
      >
        <div v-for="i in 8" :key="i" class="sk-row">
          <span
            class="motion-skeleton sk-name"
            :style="{ width: `${18 + ((i * 7) % 12)}%` }"
          />
          <span class="motion-skeleton sk-cell" />
          <span class="motion-skeleton sk-cell" />
          <span
            class="motion-skeleton sk-wide"
            :style="{ width: `${16 + ((i * 11) % 14)}%` }"
          />
        </div>
      </div>
      <!-- 之后重新拉数据:旧表格置灰、不能点,筛选照常可用 -->
      <div
        v-else-if="filtered.length"
        :class="['list-body', { 'is-loading': loading }]"
        :inert="loading"
      >
        <el-table
          :data="tableRows"
          class="studio-table sp-table"
          :row-key="rowKey"
          :span-method="spanMethod"
          :row-class-name="rowClassName"
          @row-click="onRowClick"
        >
          <el-table-column width="52">
            <template #default="{ row }">
              <!-- 组头:合并整行 -->
              <div v-if="isGroupRow(row)" class="grp">
                <button
                  type="button"
                  class="grp-toggle"
                  :aria-expanded="!isGroupCollapsed(row.group.platform)"
                  @click.stop="toggleGroup(row.group.platform)"
                >
                  <IconifyIconOffline
                    :icon="
                      isGroupCollapsed(row.group.platform)
                        ? 'ph/caret-right'
                        : 'ph/caret-down'
                    "
                    class="grp-caret"
                    aria-hidden="true"
                  />
                  <span class="grp-name">{{ row.group.platform }}</span>
                </button>
                <span class="grp-count">
                  <b>{{ row.group.activeCount }}</b> 家启用 · 共
                  <b>{{ row.group.total }}</b> 家
                </span>
                <button
                  type="button"
                  class="link-btn grp-pick"
                  @click.stop="selectAllInGroup(row.group)"
                >
                  全选本组
                </button>
              </div>
              <el-checkbox
                v-else
                :model-value="isSelected(row.id)"
                :aria-label="`选中 ${row.name}`"
                @click.stop
                @change="toggleSelect(row.id)"
              />
            </template>
          </el-table-column>
          <el-table-column label="店铺" min-width="200">
            <template #default="{ row }">
              <div class="st-name">{{ row.name }}</div>
              <div v-if="row.code && row.code !== row.name" class="st-code">
                {{ row.code }}
              </div>
            </template>
          </el-table-column>
          <el-table-column label="地区" width="84">
            <template #default="{ row }">
              <span v-if="row.region" class="st-region">{{ row.region }}</span>
              <span v-else class="st-empty">未填写</span>
            </template>
          </el-table-column>
          <el-table-column label="负责人" min-width="112">
            <template #default="{ row }">
              <span v-if="row.owner_user_id">{{
                userById(row.owner_user_id)
              }}</span>
              <span v-else class="st-empty">未分配</span>
            </template>
          </el-table-column>
          <el-table-column label="可访问员工" min-width="220">
            <template #default="{ row }">
              <div v-if="row.users?.length" class="st-access">
                <b>{{ row.users.length }}</b> 人
                <span class="st-access-names">{{ accessNames(row) }}</span>
              </div>
              <span v-else class="st-empty">未分配</span>
            </template>
          </el-table-column>
          <el-table-column label="状态" width="100">
            <template #default="{ row }">
              <StatusBadge v-if="row.status === 'active'" tone="success">
                启用中
              </StatusBadge>
              <StatusBadge v-else>已归档</StatusBadge>
            </template>
          </el-table-column>
          <el-table-column label="操作" width="112" align="right">
            <template #default="{ row }">
              <span class="row-ops">
                <button
                  type="button"
                  class="op-btn"
                  :aria-label="`编辑 ${row.name}`"
                  @click.stop="openEdit(row)"
                >
                  编辑
                </button>
                <button
                  type="button"
                  class="op-btn is-danger"
                  :aria-label="`删除 ${row.name}`"
                  @click.stop="remove(row)"
                >
                  删除
                </button>
              </span>
            </template>
          </el-table-column>
        </el-table>
      </div>
      <EmptyState
        v-else-if="list.length"
        size="compact"
        icon="ph/magnifying-glass"
        title="没有符合条件的店铺"
        description="换个关键词或平台，或者点上面的「店铺总数」看全部。"
      />
      <EmptyState
        v-else
        size="compact"
        icon="ri/store-2-line"
        title="还没有店铺"
        description="点「新建店铺」手动添加，或者「从业务库同步」一次拉全。"
      />
    </SectionCard>

    <!-- 新建 / 编辑(浮动面板,一页两段) -->
    <el-drawer
      v-model="drawerVisible"
      :title="editingId == null ? '新建店铺' : '编辑店铺'"
      direction="rtl"
      size="540px"
      class="studio-drawer"
      append-to-body
    >
      <el-form :model="form" label-position="top" class="edit-form">
        <section class="form-sec">
          <h3 class="form-sec-title">基础信息</h3>
          <el-form-item label="店铺名称" required>
            <el-input
              v-model="form.name"
              placeholder="如：DEMO-8544-UK / MAIWEI-US-Amazon-Main"
            />
          </el-form-item>
          <el-form-item label="代号">
            <el-input v-model="form.code" placeholder="可选，简码" />
          </el-form-item>
          <el-form-item label="平台">
            <el-input
              v-model="form.platform"
              placeholder="Amazon / eBay / Shopee / TikTok"
            />
          </el-form-item>
          <el-form-item label="地区">
            <el-input
              v-model="form.region"
              placeholder="US / UK / DE / JP ..."
            />
          </el-form-item>
          <el-form-item label="描述">
            <el-input
              v-model="form.description"
              type="textarea"
              :rows="2"
              placeholder="可选"
            />
          </el-form-item>
        </section>

        <section class="form-sec">
          <h3 class="form-sec-title">负责人与权限</h3>
          <el-form-item label="主负责人">
            <el-select
              v-model="form.owner_user_id"
              placeholder="可选，单人主负责"
              clearable
              filterable
              class="full-width"
            >
              <el-option
                v-for="u in users"
                :key="u.id"
                :label="userLabel(u)"
                :value="u.id"
              />
            </el-select>
            <div class="form-hint">
              从业务库同步时，Merchandising 字段会自动填进来。
            </div>
          </el-form-item>
          <el-form-item label="可访问员工">
            <el-select
              v-model="form.user_ids"
              multiple
              collapse-tags
              collapse-tags-tooltip
              placeholder="可见此店铺数据的员工"
              filterable
              class="full-width"
            >
              <el-option
                v-for="u in users"
                :key="u.id"
                :label="userLabel(u)"
                :value="u.id"
              />
            </el-select>
            <div class="form-hint">
              影响产品经营工作台 / 发货看板的数据范围。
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
          @click="submit"
        >
          {{ editingId == null ? "创建" : "保存" }}
        </el-button>
      </template>
    </el-drawer>
  </div>
</template>

<style scoped lang="scss">
/* ============================================================
 * 店铺 · 列表 / 管理页(STYLE.md §4.2)
 *   PageHeader → 四张统计卡(前三张 = 状态筛选)→ 缺负责人 / 员工的常驻提示
 *   → 一张表:工具条(勾选后换成批量操作条)+ 按平台分组的细线表格
 *   新建、编辑用浮动面板(el-drawer.studio-drawer)
 * ============================================================ */
@use "@/style/studio-mixins" as studio;

.store-page {
  box-sizing: border-box;
  width: 100%;
  min-width: 0;
  padding: 0 20px 56px;
  container: stores / inline-size;
}

/* 两层类名压过 MetricGrid 自己的 auto-fit 列 */
.store-page .sp-metrics {
  grid-template-columns: repeat(4, minmax(0, 1fr));
  margin-bottom: 16px;
}

@container stores (width < 720px) {
  .store-page .sp-metrics {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

.sp-notice {
  margin-bottom: 16px;
}

/* ---------- 常驻提示里的店铺 ---------- */
.issue-list {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  align-items: center;
  margin-top: 4px;
}

.issue-chip {
  @include studio.chip;

  max-width: 100%;
  cursor: pointer;
  transition: border-color var(--motion-fast) var(--ease-out);

  &:hover {
    border-color: var(--ink-muted);
  }

  &:focus-visible {
    outline: 2px solid var(--brand-600);
    outline-offset: 1px;
  }
}

.issue-name {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  font-weight: 600;
  color: var(--ink-strong);
}

.issue-tag {
  font-size: var(--text-sm);
  color: var(--warning-ink);
}

.issue-more {
  font-size: var(--text-sm);
  color: var(--ink-muted);
}

/* ---------- 工具条 / 批量操作条 ---------- */
.list-bar {
  position: sticky;
  top: 0;
  z-index: 3;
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
  flex: 1 1 220px;
  min-width: 0;
  max-width: 360px;
}

.list-platform {
  width: 200px;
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
  flex-wrap: wrap;
  gap: 4px 12px;
  align-items: center;
  padding: 4px 16px;
  border-bottom: 1px solid color-mix(in srgb, var(--line) 80%, transparent);

  :deep(.el-checkbox__label) {
    font-size: var(--text-sm);
    color: var(--ink-muted);
  }
}

.list-all-ops {
  display: inline-flex;
  gap: 14px;
  margin-left: auto;
}

.bulk-pop {
  display: grid;
  gap: 10px;
  justify-items: start;
}

.bulk-pop-title {
  font-size: var(--text-sm);
  font-weight: 600;
  color: var(--ink-muted);
}

.full-width {
  width: 100%;
}

/* ---------- 表格 ---------- */
.list-body {
  transition: opacity var(--motion-fast) var(--ease-out);

  &.is-loading {
    opacity: 0.55;
  }
}

.sp-table {
  /* 店铺行整行可点(= 勾选,和原来点卡片一样) */
  :deep(.el-table__row) {
    cursor: pointer;
  }

  /* 组头:合并整行,浅灰底;点整行折叠 / 展开 */
  :deep(.el-table__row.is-group > td.el-table__cell) {
    background: var(--surface-sunken);
  }

  /* 勾选行:淡蓝底 + 左侧蓝条(蓝条只画在第一格) */
  :deep(.el-table__row.is-picked > td.el-table__cell) {
    @include studio.row-active;
  }

  :deep(.el-table__row.is-picked > td.el-table__cell + td.el-table__cell) {
    box-shadow: none;
  }

  :deep(.el-table__row.is-archived .st-name) {
    color: var(--ink-muted);
  }
}

.grp {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 14px;
  align-items: center;
}

.grp-toggle {
  display: inline-flex;
  gap: 6px;
  align-items: center;
  padding: 2px 0;
  font-family: inherit;
  font-size: var(--text-base);
  font-weight: 600;
  color: var(--ink-strong);
  cursor: pointer;
  background: none;
  border: 0;

  &:focus-visible {
    outline: 2px solid var(--brand-600);
    outline-offset: 2px;
  }
}

.grp-caret {
  font-size: 14px;
  color: var(--ink-muted);
}

.grp-count {
  font-size: var(--text-reading);
  color: var(--ink-muted);

  b {
    font-family: var(--font-mono);
    font-weight: 600;
    font-variant-numeric: tabular-nums;
    color: var(--ink-strong);
  }
}

.grp-pick {
  margin-left: auto;
}

.st-name {
  font-weight: 600;
  color: var(--ink-strong);
  overflow-wrap: anywhere;
}

.st-code,
.st-region {
  font-family: var(--font-mono);
  font-size: var(--text-sm);
  color: var(--ink-muted);
}

.st-empty {
  color: var(--ink-muted);
}

.st-access {
  display: flex;
  gap: 8px;
  align-items: baseline;
  min-width: 0;

  b {
    font-family: var(--font-mono);
    font-weight: 600;
    font-variant-numeric: tabular-nums;
    color: var(--ink-strong);
  }
}

.st-access-names {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  color: var(--ink-muted);
  white-space: nowrap;
}

.row-ops {
  display: inline-flex;
  gap: 2px;
  justify-content: flex-end;
}

.op-btn {
  padding: 4px 6px;
  font-family: inherit;
  font-size: var(--text-sm);
  font-weight: 500;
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

  &.is-danger:hover {
    color: var(--danger-ink);
    background: var(--danger-bg);
  }

  &:focus-visible {
    outline: 2px solid var(--brand-600);
    outline-offset: 1px;
  }
}

/* ---------- 首次加载占位 ---------- */
.list-skeleton {
  padding-bottom: 6px;
}

.sk-row {
  display: flex;
  gap: 24px;
  align-items: center;
  padding: 16px;

  & + & {
    border-top: 1px solid color-mix(in srgb, var(--line) 72%, transparent);
  }

  .motion-skeleton {
    height: 12px;
    border-radius: var(--radius-pill);
  }
}

.sk-cell {
  width: 9%;
}

/* ---------- 浮动面板(teleport 到 body 后仍带本组件的 scoped 哈希) ---------- */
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

/* ---------- 其它 ---------- */
.link-btn {
  padding: 2px 0;
  font-family: inherit;
  font-size: var(--text-reading);
  font-weight: 500;
  color: var(--ink-muted);
  white-space: nowrap;
  cursor: pointer;
  background: none;
  border: 0;
  transition: color var(--motion-fast) var(--ease-out);

  &:hover {
    color: var(--ink-strong);
  }

  &:focus-visible {
    outline: 2px solid var(--brand-600);
    outline-offset: 2px;
  }
}
</style>
