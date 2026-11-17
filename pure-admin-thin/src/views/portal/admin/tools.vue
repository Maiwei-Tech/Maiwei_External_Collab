<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { http } from "@/utils/http";
import {
  createTool,
  deleteTool,
  listIframeApps,
  listTools,
  moveTool,
  updateTool,
  type IframeApp,
  type Tool
} from "@/api/portal";
import { useRenderIcon } from "@/components/ReIcon/src/hooks";
import UserPicker, { type UserOpt } from "@/components/UserPicker/index.vue";
import PageHeader from "@/components/portal/PageHeader.vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import ListRow from "@/components/portal/ListRow.vue";
import SegmentedControl from "@/components/portal/SegmentedControl.vue";
import {
  createToolDraft,
  filterManagedTools,
  hasToolAcl,
  toolAclSummary,
  toolCategories,
  toolMoveNeighbor,
  type ToolEditorSection
} from "./toolsManagement";

defineOptions({ name: "PortalAdminTools" });

interface Department {
  id: number;
  name: string;
  children?: Department[];
}

const IconPlus = useRenderIcon("ph/plus");
const IconSearch = useRenderIcon("ph/magnifying-glass");
const tools = ref<Tool[]>([]);
const apps = ref<IframeApp[]>([]);
const departments = ref<Department[]>([]);
const users = ref<UserOpt[]>([]);
const loading = ref(false);
const loadError = ref("");
const search = ref("");
const categoryFilter = ref("all");
const modeFilter = ref<Tool["open_mode"] | "">("");
const visibilityFilter = ref<"" | "configured" | "admin">("");
const busy = ref(false);
const drawerOpen = ref(false);
const editingId = ref<number | null>(null);
const editorSection = ref<ToolEditorSection>("basic");
const editorSections = [
  { value: "basic", label: "基本信息" },
  { value: "access", label: "访问设置" },
  { value: "visibility", label: "可见范围" }
] as const;
const modeLabels = {
  iframe: "嵌入应用",
  newtab: "新标签页",
  internal: "内部页面"
};

const draft = reactive(createToolDraft());
const categories = computed(() => toolCategories(tools.value));
const activeCategory = computed(
  () =>
    categories.value.find(category => category.id === categoryFilter.value) ||
    categories.value[0]
);
watch(categories, options => {
  if (!options.some(option => option.id === categoryFilter.value))
    categoryFilter.value = "all";
});
const filtered = computed(() =>
  filterManagedTools(tools.value, {
    keyword: search.value,
    category: activeCategory.value.value,
    mode: modeFilter.value,
    visibility: visibilityFilter.value
  })
);
const hasFilters = computed(() =>
  Boolean(
    search.value ||
      categoryFilter.value !== "all" ||
      modeFilter.value ||
      visibilityFilter.value
  )
);
const departmentNames = computed(() => {
  const names = new Map<number, string>();
  const walk = (nodes: Department[]) => {
    for (const node of nodes) {
      names.set(node.id, node.name);
      if (node.children) walk(node.children);
    }
  };
  walk(departments.value);
  return names;
});
const userNames = computed(
  () =>
    new Map(users.value.map(user => [user.id, user.full_name || user.username]))
);

function visibilityNames(tool: Tool): string[] {
  return [
    ...tool.department_ids.map(
      id => departmentNames.value.get(id) || `部门 #${id}`
    ),
    ...tool.user_ids.map(id => userNames.value.get(id) || `员工 #${id}`)
  ];
}

function resetFilters() {
  categoryFilter.value = "all";
  search.value = "";
  modeFilter.value = "";
  visibilityFilter.value = "";
}

async function load() {
  loading.value = true;
  loadError.value = "";
  try {
    const [toolRows, appRows, deptRows, userRows] = await Promise.all([
      listTools(),
      listIframeApps(),
      http.request<{ data: Department[] }>("get", "/api/departments/tree"),
      http.request<{ data: UserOpt[] }>("get", "/api/users")
    ]);
    tools.value = toolRows;
    apps.value = appRows;
    departments.value = deptRows.data;
    users.value = userRows.data;
  } catch {
    loadError.value = "工具资料加载失败，请重新加载后再编辑。";
  } finally {
    loading.value = false;
  }
}
onMounted(load);

function edit(tool?: Tool, section: ToolEditorSection = "basic") {
  editingId.value = tool?.id ?? null;
  Object.assign(draft, createToolDraft(tool));
  if (!tool) draft.category = activeCategory.value.value || "";
  editorSection.value = section;
  drawerOpen.value = true;
}

async function save() {
  if (busy.value) return;
  if (!draft.name.trim()) {
    editorSection.value = "basic";
    return void ElMessage.warning("请填写工具名称");
  }
  if (draft.open_mode === "internal" && !draft.route?.trim().startsWith("/")) {
    editorSection.value = "access";
    return void ElMessage.warning("请填写以 / 开头的内部页面路由");
  }
  if (
    draft.open_mode !== "internal" &&
    !draft.iframe_app_id &&
    !draft.url?.trim()
  ) {
    editorSection.value = "access";
    return void ElMessage.warning("请选择嵌入应用或填写工具 URL");
  }
  if (draft.open_mode === "newtab" && !draft.url?.trim()) {
    editorSection.value = "access";
    return void ElMessage.warning("请填写工具 URL");
  }
  busy.value = true;
  try {
    const payload = {
      ...draft,
      name: draft.name.trim(),
      sort: draft.sort ?? 0
    };
    const saved =
      editingId.value == null
        ? await createTool(payload)
        : await updateTool(editingId.value, payload);
    tools.value = [
      ...tools.value.filter(tool => tool.id !== saved.id),
      saved
    ].sort((a, b) => a.sort - b.sort || a.id - b.id);
    drawerOpen.value = false;
    ElMessage.success("工具已保存");
  } catch (error: any) {
    const detail = error?.response?.data?.detail;
    ElMessage.error(
      typeof detail === "string" ? detail : "保存失败，请检查填写内容后重试"
    );
  } finally {
    busy.value = false;
  }
}

async function remove(tool: Tool) {
  try {
    await ElMessageBox.confirm(
      `删除「${tool.name}」后，员工将无法从工具入口打开它。`,
      "删除工具",
      {
        type: "warning",
        confirmButtonText: "删除工具",
        cancelButtonText: "取消"
      }
    );
  } catch {
    return;
  }
  busy.value = true;
  try {
    await deleteTool(tool.id);
    tools.value = tools.value.filter(row => row.id !== tool.id);
    ElMessage.success("工具已删除");
  } catch {
    ElMessage.error("删除失败，请重试");
  } finally {
    busy.value = false;
  }
}

async function move(tool: Tool, offset: -1 | 1) {
  const neighbor = toolMoveNeighbor(filtered.value, tool.id, offset);
  if (!neighbor || busy.value) return;
  busy.value = true;
  try {
    await moveTool(tool.id, neighbor.id);
    await load();
  } catch {
    ElMessage.error("排序失败，请重新加载后重试");
  } finally {
    busy.value = false;
  }
}

function handleCommand(command: string, tool: Tool) {
  if (busy.value) return;
  if (command === "up") void move(tool, -1);
  if (command === "down") void move(tool, 1);
  if (command === "delete") void remove(tool);
}
</script>

<template>
  <div class="tools-admin">
    <PageHeader
      title="工具管理"
      subtitle="维护工具的图标、名称、打开方式、排序和可见范围"
      icon="ri/tools-line"
    >
      <el-button class="studio-ghost" :disabled="loading || busy" @click="load"
        >重新加载</el-button
      >
      <el-button
        class="studio-primary"
        :icon="IconPlus"
        :disabled="loading || busy || !!loadError"
        @click="edit()"
        >新建工具</el-button
      >
    </PageHeader>

    <NoticeBar v-if="loadError" tone="danger" class="tools-error">{{
      loadError
    }}</NoticeBar>
    <div class="tools-layout">
      <SectionCard title="分类" flush class="tools-categories">
        <div class="category-list">
          <ListRow
            v-for="category in categories"
            :key="category.id"
            as="button"
            :chevron="false"
            :title="category.label"
            :active="categoryFilter === category.id"
            @click="categoryFilter = category.id"
          >
            <template #trailing>{{ category.count }}</template>
          </ListRow>
        </div>
      </SectionCard>
      <SectionCard flush class="tools-results">
        <div class="tools-bar">
          <el-select
            v-model="categoryFilter"
            aria-label="工具分类"
            class="mobile-category"
          >
            <el-option
              v-for="category in categories"
              :key="category.id"
              :value="category.id"
              :label="`${category.label}（${category.count}）`"
            />
          </el-select>
          <el-input
            v-model="search"
            placeholder="搜索名称、分类、URL 或路由"
            aria-label="搜索工具"
            :prefix-icon="IconSearch"
            clearable
            class="tool-search"
          />
          <el-select
            v-model="modeFilter"
            aria-label="按打开方式筛选"
            placeholder="全部打开方式"
            class="tool-filter"
          >
            <el-option value="" label="全部打开方式" />
            <el-option
              v-for="(label, value) in modeLabels"
              :key="value"
              :value="value"
              :label="label"
            />
          </el-select>
          <el-select
            v-model="visibilityFilter"
            aria-label="按可见范围筛选"
            placeholder="全部可见范围"
            class="tool-filter scope-filter"
          >
            <el-option value="" label="全部可见范围" />
            <el-option value="configured" label="已配置部门 / 员工" />
            <el-option value="admin" label="仅管理员" />
          </el-select>
          <el-button
            class="studio-ghost"
            :disabled="!hasFilters"
            @click="resetFilters"
            >清空筛选</el-button
          >
        </div>
        <div class="tools-result-count" role="status">
          <strong>{{ activeCategory.label }}</strong>
          <span>显示 {{ filtered.length }} / 共 {{ tools.length }} 个工具</span>
        </div>
        <div
          v-loading="loading"
          :inert="loading || busy || !!loadError"
          class="tools-table"
        >
          <el-table
            v-if="filtered.length"
            :data="filtered"
            row-key="id"
            class="studio-table"
            max-height="max(320px, calc(100vh - 300px))"
          >
            <el-table-column label="工具" min-width="280">
              <template #default="{ row }">
                <div class="tool-name">
                  <span class="tool-icon">
                    <EntityIcon :icon="row.icon" :alt="row.name">{{
                      row.name.slice(0, 1)
                    }}</EntityIcon>
                  </span>
                  <div>
                    <b>{{ row.name }}</b>
                    <p :title="row.description || row.route || row.url">
                      {{ row.description || row.route || row.url || "—" }}
                    </p>
                  </div>
                </div>
              </template>
            </el-table-column>
            <el-table-column label="分类" width="110">
              <template #default="{ row }">{{
                row.category || "未分类"
              }}</template>
            </el-table-column>
            <el-table-column label="打开方式" width="110"
              ><template #default="{ row }">{{
                modeLabels[row.open_mode]
              }}</template></el-table-column
            >
            <el-table-column label="侧栏入口" width="120"
              ><template #default="{ row }">{{
                row.pinned_to_menu ? "已加入侧栏" : "未加入侧栏"
              }}</template></el-table-column
            >
            <el-table-column label="可见范围" min-width="240">
              <template #default="{ row }">
                <el-button
                  link
                  class="scope-action"
                  :aria-label="`设置 ${row.name} 的可见范围`"
                  :title="
                    visibilityNames(row).join('、') || '尚未配置部门或员工'
                  "
                  @click="edit(row, 'visibility')"
                >
                  <span class="tool-scope">
                    <span>{{ toolAclSummary(row) }}</span>
                    <span class="tool-scope-names">{{
                      hasToolAcl(row)
                        ? visibilityNames(row).slice(0, 2).join("、")
                        : "点击设置部门或员工"
                    }}</span>
                  </span>
                </el-button>
              </template>
            </el-table-column>
            <el-table-column label="操作" width="150" fixed="right">
              <template #default="{ row, $index }">
                <div class="tool-row-actions">
                  <el-button
                    link
                    class="row-action"
                    :aria-label="`编辑 ${row.name}`"
                    @click="edit(row)"
                    >编辑</el-button
                  >
                  <el-dropdown
                    trigger="click"
                    @command="command => handleCommand(command, row)"
                  >
                    <el-button
                      link
                      class="row-action"
                      :aria-label="`${row.name} 的更多操作`"
                    >
                      更多 <IconifyIconOffline icon="ph/caret-down" />
                    </el-button>
                    <template #dropdown>
                      <el-dropdown-menu>
                        <el-dropdown-item command="up" :disabled="$index === 0"
                          >上移（当前列表）</el-dropdown-item
                        >
                        <el-dropdown-item
                          command="down"
                          :disabled="$index === filtered.length - 1"
                          >下移（当前列表）</el-dropdown-item
                        >
                        <el-dropdown-item
                          command="delete"
                          divided
                          class="tool-delete-menu"
                          >删除工具</el-dropdown-item
                        >
                      </el-dropdown-menu>
                    </template>
                  </el-dropdown>
                </div>
              </template>
            </el-table-column>
          </el-table>
          <EmptyState
            v-else-if="!loading"
            size="compact"
            icon="ri/tools-line"
            :title="
              loadError
                ? '工具尚未加载'
                : hasFilters
                  ? '没有匹配的工具'
                  : '暂无工具'
            "
            :description="
              hasFilters
                ? '调整分类或其他筛选条件，也可清空筛选查看全部。'
                : '点击新建工具添加入口。'
            "
          />
        </div>
        <template #footer>
          <p class="tools-order-hint">
            排序按全局顺序保存；上移 / 下移与当前列表的相邻工具交换位置。
          </p>
        </template>
      </SectionCard>
    </div>

    <el-drawer
      v-model="drawerOpen"
      :title="editingId == null ? '新建工具' : '编辑工具'"
      class="studio-drawer"
      size="min(680px, 94vw)"
      append-to-body
      :close-on-click-modal="!busy"
      :close-on-press-escape="!busy"
      :show-close="!busy"
      :before-close="done => !busy && done()"
    >
      <div class="tool-editor-top" :inert="busy">
        <div class="tool-editor-summary">
          <strong>{{ draft.name.trim() || "未命名工具" }}</strong>
          <span
            >草稿可见范围：{{ toolAclSummary(draft) }} · 修改后保存生效</span
          >
        </div>
        <SegmentedControl
          v-model="editorSection"
          :options="editorSections"
          aria-label="工具编辑分区"
        />
      </div>
      <el-form
        :model="draft"
        label-position="top"
        :inert="busy"
        class="tool-form"
        @submit.prevent="save"
      >
        <section v-show="editorSection === 'basic'" aria-label="工具基本信息">
          <el-form-item label="工具名称" required
            ><el-input v-model="draft.name" placeholder="填写工具名称"
          /></el-form-item>
          <el-form-item label="图标"
            ><IconField v-model="draft.icon"
          /></el-form-item>
          <el-form-item label="分类">
            <el-select
              v-model="draft.category"
              filterable
              allow-create
              default-first-option
              clearable
              placeholder="选择已有分类，也可输入新分类"
            >
              <el-option
                v-for="category in categories.filter(
                  category => category.value
                )"
                :key="category.id"
                :value="category.value!"
                :label="category.label"
              />
            </el-select>
          </el-form-item>
          <el-form-item label="描述"
            ><el-input v-model="draft.description" type="textarea" :rows="2"
          /></el-form-item>
        </section>
        <section v-show="editorSection === 'access'" aria-label="工具访问设置">
          <el-form-item label="打开方式">
            <el-select v-model="draft.open_mode"
              ><el-option
                v-for="(label, value) in modeLabels"
                :key="value"
                :label="label"
                :value="value"
            /></el-select>
          </el-form-item>
          <el-form-item
            v-if="draft.open_mode === 'internal'"
            label="内部页面路由"
            required
            ><el-input v-model="draft.route" placeholder="/stock-check/index"
          /></el-form-item>
          <template v-else>
            <el-form-item v-if="draft.open_mode === 'iframe'" label="嵌入应用">
              <el-select
                v-model="draft.iframe_app_id"
                clearable
                filterable
                placeholder="选择已登记的嵌入应用"
                ><el-option
                  v-for="app in apps"
                  :key="app.id"
                  :label="app.name"
                  :value="app.id"
              /></el-select>
            </el-form-item>
            <el-form-item
              label="工具 URL"
              :required="draft.open_mode === 'newtab' || !draft.iframe_app_id"
              ><el-input v-model="draft.url" placeholder="https://..."
            /></el-form-item>
          </template>
          <el-form-item label="侧栏菜单"
            ><el-switch
              v-model="draft.pinned_to_menu"
              active-text="在工具菜单中显示"
          /></el-form-item>
          <el-form-item label="排序"
            ><el-input-number v-model="draft.sort" :min="0" :precision="0" />
            <p class="tool-hint">
              全局排序，数字越小越靠前；也可在列表“更多”中上移 / 下移。
            </p></el-form-item
          >
        </section>
        <section
          v-show="editorSection === 'visibility'"
          aria-label="工具可见范围"
        >
          <NoticeBar tone="info" class="tool-acl-notice">
            部门和员工均未选择时，仅管理员可见。工具入口可见不代表获得内部业务操作权限。
          </NoticeBar>
          <el-form-item label="可见部门">
            <el-tree-select
              v-model="draft.department_ids"
              :data="departments"
              node-key="id"
              :props="{ label: 'name', children: 'children' }"
              multiple
              show-checkbox
              check-strictly
              filterable
              clearable
              collapse-tags
              collapse-tags-tooltip
              :max-collapse-tags="2"
              placeholder="选择部门"
            />
          </el-form-item>
          <UserPicker v-model="draft.user_ids" :users="users" />
        </section>
      </el-form>
      <template #footer>
        <el-button
          class="studio-ghost"
          :disabled="busy"
          @click="drawerOpen = false"
          >取消</el-button
        >
        <el-button class="studio-primary" :loading="busy" @click="save"
          >保存工具</el-button
        >
      </template>
    </el-drawer>
  </div>
</template>

<style scoped lang="scss">
.tools-admin {
  min-width: 0;
  padding: 0 20px 48px;
  container: tooladmin / inline-size;
}

.tools-layout {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 16px;
  align-items: start;
}

.tools-categories {
  display: none;
}

.category-list {
  max-height: calc(100vh - 240px);
  overflow: auto;
}

.tools-results {
  min-width: 0;
}

@container tooladmin (width >= 1100px) {
  .tools-layout {
    grid-template-columns: 220px minmax(0, 1fr);
  }

  .tools-categories {
    position: sticky;
    top: 16px;
    display: block;
  }

  .tools-bar .mobile-category {
    display: none;
  }
}

.tools-error {
  margin-bottom: 16px;
}

.tools-bar {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
  padding: 16px;
}

.tool-search {
  flex: 1 1 240px;
  min-width: 0;
}

.tool-filter,
.mobile-category {
  flex: 0 0 150px;
  min-width: 0;
}

.scope-filter {
  flex-basis: 180px;
}

.tools-result-count {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 16px;
  align-items: baseline;
  padding: 0 16px 12px;
  font-size: var(--text-reading);
  color: var(--ink-muted);

  strong {
    font-weight: 600;
    color: var(--ink-strong);
  }
}

.tools-order-hint,
.tool-hint {
  font-size: var(--text-reading);
  color: var(--ink-muted);
}

.tools-order-hint {
  margin: 0;
  line-height: 1.6;
}

.tools-table {
  min-height: 160px;
  overflow-x: auto;
}

.tool-name {
  display: flex;
  gap: 12px;
  align-items: center;
  min-width: 0;
}

.tool-name > div {
  min-width: 0;
}

.tool-icon {
  display: flex;
  flex: 0 0 32px;
  align-items: center;
  justify-content: center;
  width: 32px;
  height: 32px;
  overflow: hidden;
  font-size: var(--text-xl);
  background: var(--surface-sunken);
  border-radius: var(--radius-control);
}

.tool-icon :deep(img) {
  width: 100%;
  height: 100%;
  object-fit: contain;
}

.tool-name p {
  margin: 4px 0 0;
  overflow: hidden;
  text-overflow: ellipsis;
  font-size: var(--text-reading);
  color: var(--ink-muted);
  white-space: nowrap;
}

.tool-row-actions {
  display: flex;
  gap: 8px;
  align-items: center;
}

.row-action {
  min-height: 32px;
  padding-inline: 8px;
  color: var(--ink-muted);
  border-radius: var(--radius-control);

  &:hover {
    color: var(--ink-strong);
    background: var(--surface-sunken);
  }
}

.scope-action {
  width: 100%;
  height: auto;
  padding: 4px 0;
  font-size: var(--text-reading);
  color: var(--ink-body);
  text-align: left;
  white-space: normal;

  :deep(> span) {
    justify-content: flex-start;
    width: 100%;
    min-width: 0;
  }
}

.tool-scope {
  display: flex;
  flex-direction: column;
  gap: 4px;
  width: 100%;
  min-width: 0;
  line-height: 1.5;
}

.tool-scope-names {
  overflow: hidden;
  text-overflow: ellipsis;
  color: var(--ink-muted);
  white-space: nowrap;
}

.tool-delete-menu:hover {
  color: var(--danger-ink);
  background: var(--danger-bg);
}

.tool-editor-top {
  position: sticky;
  top: 0;
  z-index: 2;
  padding-bottom: 20px;
  background: var(--surface-panel);
}

.tool-editor-summary {
  display: grid;
  gap: 6px;
  margin-bottom: 16px;
  overflow-wrap: anywhere;

  strong {
    font-size: var(--text-base);
    font-weight: 600;
    color: var(--ink-strong);
  }

  span {
    font-size: var(--text-reading);
    line-height: 1.5;
    color: var(--ink-muted);
  }
}

.tool-acl-notice {
  margin-bottom: 20px;
}

.tool-form :deep(.el-select),
.tool-form :deep(.el-tree-select) {
  width: 100%;
}

.tool-hint {
  width: 100%;
  margin: 8px 0 16px;
  line-height: 1.6;
}

@container tooladmin (width < 640px) {
  .tools-bar .tool-search,
  .tools-bar .mobile-category {
    flex: 1 1 100%;
  }

  .tool-filter {
    flex: 1 1 140px;
  }
}

@media (width <= 640px) {
  .tools-admin {
    padding: 0 12px 32px;
  }

  .tools-bar {
    flex-wrap: wrap;
    gap: 8px;
  }
}
</style>
