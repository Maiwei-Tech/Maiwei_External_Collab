<script setup lang="ts">
/**
 * 菜单权限 —— 左侧按实际导航分层、搜索，右侧维护原权限 key。
 * 展示归属与授权继承分开；无独立 key 的页面只提供所属模块入口。
 *
 * 子页按真实授权效果分两组(数据来自后端 covered_by_parent_grant):
 * - 跟随模块:授了模块就自动带上
 * - 必须单独授权:授了模块也不给,得单独勾
 * 这两类在旧页面上长得一模一样,是最容易配错的地方。
 */
import { ref, computed, nextTick, onMounted } from "vue";
import { ElMessage } from "element-plus";
import { http } from "@/utils/http";
import {
  listMenuAcl,
  updateMenuAcl,
  listMenuRouteIcons,
  saveMenuRouteIcons,
  type MenuItem
} from "@/api/portal";
import PageHeader from "@/components/portal/PageHeader.vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import ListRow from "@/components/portal/ListRow.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import MenuAclEditor from "./components/MenuAclEditor.vue";
import { usePermissionStoreHook } from "@/store/modules/permission";
import {
  buildMenuPermissionTree,
  filterMenuPermissionTree,
  flattenMenuPermissionTree,
  type MenuPermissionNode
} from "./menuPermissionTree";

defineOptions({ name: "PortalAdminMenuPermissions" });

/** 侧栏菜单树里 path -> 当前实际渲染的图标。菜单图标没被管理员自定义时,侧栏用的是
 *  路由定义里的默认图标;后台若只显示配置值就会是一片空白,和界面对不上。
 *  这里直接读当前用户的菜单树 —— 它本来就是后端套用过配置之后的结果,天然不会过期。*/
const liveMenuIcons = computed<Map<string, string>>(() => {
  const map = new Map<string, string>();
  const walk = (nodes: any[]) => {
    for (const node of nodes ?? []) {
      const icon = node?.meta?.icon;
      if (node?.path && typeof icon === "string" && icon) {
        map.set(node.path, icon.replace(":", "/"));
      }
      if (node?.children?.length) walk(node.children);
    }
  };
  walk(usePermissionStoreHook().wholeMenus ?? []);
  return map;
});

/** 这个菜单当前实际长什么样:自定义优先,否则取侧栏正在用的那个 */
function effectiveIcon(item: MenuItem): string {
  return (
    item.icon || (item.route ? liveMenuIcons.value.get(item.route) : "") || ""
  );
}

interface DeptNode {
  id: number;
  name: string;
  parent_id: number | null;
  children?: DeptNode[];
}
interface UserOpt {
  id: number;
  username: string;
  full_name: string | null;
  department: { id: number; name: string } | null;
}

const items = ref<MenuItem[]>([]);
const deptTree = ref<DeptNode[]>([]);
const users = ref<UserOpt[]>([]);
const loading = ref(false);
const selectedKey = ref<string | null>(null);
const saving = ref<Record<string, boolean>>({});
const savedAt = ref<Record<string, number>>({});
const childDrawerKey = ref<string | null>(null);
const menuSearch = ref("");
const treeRef = ref<any>();
const selectedNodeId = ref<string | null>(null);
const expandedNodeIds = ref<string[]>([]);
const navigationTree = computed(() =>
  buildMenuPermissionTree(items.value, usePermissionStoreHook().wholeMenus)
);
const navigationNodes = computed(() =>
  flattenMenuPermissionTree(navigationTree.value)
);
const visibleNavigationTree = computed(() =>
  filterMenuPermissionTree(navigationTree.value, menuSearch.value)
);
const expandedKeys = computed(() =>
  menuSearch.value.trim()
    ? flattenMenuPermissionTree(visibleNavigationTree.value)
        .filter(node => node.children.length)
        .map(node => node.id)
    : expandedNodeIds.value
);
const activeNavigationNode = computed(() =>
  navigationNodes.value.find(node => node.id === selectedNodeId.value)
);
const selectedParent = computed(() =>
  items.value.find(item => item.key === selected.value?.parent_key)
);

function selectNavigationNode(node: MenuPermissionNode) {
  selectedNodeId.value = node.id;
  selectedKey.value = node.itemKey || null;
  childDrawerKey.value = null;
}

function rememberExpansion(node: MenuPermissionNode, expanded: boolean) {
  if (menuSearch.value.trim()) return;
  expandedNodeIds.value = expanded
    ? [...new Set([...expandedNodeIds.value, node.id])]
    : expandedNodeIds.value.filter(id => id !== node.id);
}

function selectPermission(key: string) {
  const node = navigationNodes.value.find(node => node.itemKey === key);
  if (!node) return;
  selectNavigationNode(node);
  menuSearch.value = "";
  nextTick(() => treeRef.value?.setCurrentKey(node.id));
}
// 按路由 path 配的图标:服务器现状 + 编辑中的草稿(保存时只提交两者不同的部分)
const routeIcons = ref<Record<string, string>>({});
const routeIconDraft = ref<Record<string, string>>({});

async function loadAll() {
  loading.value = true;
  try {
    const [aclRes, deptRes, usersRes]: any[] = await Promise.all([
      listMenuAcl(),
      http.request<any>("get", "/api/departments/tree"),
      http.request<any>("get", "/api/users")
    ]);
    items.value = (aclRes as any).data ?? aclRes;
    const deptData = (deptRes as any).data ?? deptRes;
    deptTree.value = Array.isArray(deptData) ? deptData : [];
    const usersData =
      (usersRes as any).data?.data ?? (usersRes as any).data ?? usersRes;
    users.value = (usersData as any[]).map(u => ({
      id: u.id,
      username: u.username,
      full_name: u.full_name,
      department: u.department || null
    }));
    if (!selectedNodeId.value && navigationTree.value.length) {
      selectNavigationNode(navigationTree.value[0]);
    }
  } finally {
    loading.value = false;
  }
}
onMounted(loadAll);
onMounted(async () => {
  try {
    const res: any = await listMenuRouteIcons();
    routeIcons.value = (res?.data ?? res) || {};
    routeIconDraft.value = { ...routeIcons.value };
  } catch {
    routeIcons.value = {};
    routeIconDraft.value = {};
  }
});

/** 侧栏菜单树:path -> 节点。用来列出某个模块下那些「没有独立 menu key」的子页。*/
const menuNodeByPath = computed(() => {
  const map = new Map<string, any>();
  const walk = (nodes: any[]) => {
    for (const n of nodes ?? []) {
      if (n?.path) map.set(n.path, n);
      if (n?.children?.length) walk(n.children);
    }
  };
  walk(usePermissionStoreHook().wholeMenus ?? []);
  return map;
});

/** 注册表里已经有 key 的路由:它们在上面的子页分组里配,不要在这里重复出现 */
const registeredRoutes = computed(
  () => new Set(items.value.map(i => i.route).filter(Boolean) as string[])
);

interface SidebarChild {
  path: string;
  title: string;
}

/** 该模块在侧栏下挂的末级页面里,没有独立 menu key 的那些 —— 只能按路径配图标 */
function sidebarIconChildren(item: MenuItem): SidebarChild[] {
  if (!item.route) return [];
  const root = menuNodeByPath.value.get(item.route);
  if (!root) return [];
  const out: SidebarChild[] = [];
  const walk = (nodes: any[]) => {
    for (const n of nodes ?? []) {
      if (n?.meta?.showLink === false) continue;
      const kids = (n.children ?? []).filter(
        (c: any) => c?.meta?.showLink !== false
      );
      if (kids.length) walk(kids);
      else if (n?.path && !registeredRoutes.value.has(n.path)) {
        out.push({ path: n.path, title: n?.meta?.title || n.path });
      }
    }
  };
  walk(root.children ?? []);
  return out;
}

const selected = computed<MenuItem | null>(
  () => items.value.find(i => i.key === selectedKey.value) || null
);

const childDrawerItem = computed<MenuItem | null>(
  () => items.value.find(i => i.key === childDrawerKey.value) || null
);

function childrenOf(key: string): MenuItem[] {
  return items.value
    .filter(i => i.parent_key === key)
    .sort((a, b) => a.sort - b.sort || a.key.localeCompare(b.key));
}

/** 授了模块就自动带上的子页 */
function followedChildren(key: string): MenuItem[] {
  return childrenOf(key).filter(
    c => c.surface === "navigation" && c.grantable && c.covered_by_parent_grant
  );
}
/** 授了模块也不给、必须单独勾的子页 */
function explicitChildren(key: string): MenuItem[] {
  return childrenOf(key).filter(
    c => c.surface === "navigation" && c.grantable && !c.covered_by_parent_grant
  );
}
/** 系统写死、页面上改不了的 */
function lockedChildren(key: string): MenuItem[] {
  return childrenOf(key).filter(
    c => c.surface === "navigation" && !c.grantable
  );
}
/** 只管接口、不出现在侧栏的 */
function capabilityChildren(key: string): MenuItem[] {
  return childrenOf(key).filter(c => c.surface === "capability");
}

function hasAclOpen(item: MenuItem): boolean {
  return (item.department_ids?.length || 0) + (item.user_ids?.length || 0) > 0;
}
function effectiveCount(item: MenuItem): number {
  const set = new Set<number>(item.user_ids || []);
  for (const u of users.value) {
    if (u.department && item.department_ids?.includes(u.department.id)) {
      set.add(u.id);
    }
  }
  return set.size;
}

/** 左侧列表的状态摘要 */
function moduleState(item: MenuItem): string {
  if (!item.acl_managed) return "全员";
  if (!hasAclOpen(item)) return "未单独授权";
  return `${effectiveCount(item)} 人`;
}

function navigationState(node: MenuPermissionNode): string {
  const item = items.value.find(item => item.key === node.itemKey);
  if (!item)
    return node.children.length ? `${node.children.length} 项` : "随页面规则";
  if (item.acl_managed && !item.grantable) return "系统限制";
  if (item.surface === "capability") return "操作权限";
  if (item.covered_by_parent_grant && !hasAclOpen(item)) return "跟随模块";
  return moduleState(item);
}

/** 子页行的状态摘要 */
function childState(item: MenuItem): string {
  if (!hasAclOpen(item)) return "未单独授权";
  const parts: string[] = [];
  if (item.department_ids?.length)
    parts.push(`${item.department_ids.length} 部门`);
  if (item.user_ids?.length) parts.push(`${item.user_ids.length} 人`);
  return parts.join(" · ");
}

const systemConditionText: Record<string, string> = {
  admin_only: "仅管理员",
  amz_person: "还需是店铺负责人或部门组长"
};
function conditionLabel(item: MenuItem): string {
  if (!item.system_condition) return "";
  return systemConditionText[item.system_condition] || item.system_condition;
}

async function save(item: MenuItem) {
  saving.value[item.key] = true;
  try {
    await updateMenuAcl(item.key, {
      display_label: item.display_label || "",
      icon: item.icon || "",
      sort: item.sort ?? item.default_sort,
      department_ids: item.acl_managed ? item.department_ids || [] : [],
      user_ids: item.acl_managed ? item.user_ids || [] : []
    });
    const changed: Record<string, string> = {};
    for (const [route, icon] of Object.entries(routeIconDraft.value)) {
      if ((routeIcons.value[route] || "") !== (icon || "")) {
        changed[route] = icon || "";
      }
    }
    if (Object.keys(changed).length) {
      await saveMenuRouteIcons(changed);
      Object.assign(routeIcons.value, changed);
    }
    item.display_label = item.display_label?.trim() || "";
    item.icon = item.icon?.trim() || "";
    item.sort = item.sort ?? item.default_sort;
    item.label = item.display_label || item.default_label;
    // 不弹 success toast:底栏「已保存」pill + 左列表行标记已经够,
    // 且更聚焦。失败仍然弹,那个必须打断。
    savedAt.value[item.key] = Date.now();
    setTimeout(() => {
      delete savedAt.value[item.key];
    }, 4000);
  } catch (e: any) {
    ElMessage.error(e?.message || "保存失败");
  } finally {
    saving.value[item.key] = false;
  }
}

function clearAll(item: MenuItem) {
  item.department_ids = [];
  item.user_ids = [];
}
function isSaved(key: string): boolean {
  return Boolean(savedAt.value[key]);
}
</script>

<template>
  <div class="mp-page">
    <PageHeader
      title="菜单权限"
      :subtitle="`${items.length} 个设置项 · 按网站菜单层级查找，分组不会连带授权`"
      icon="ri/shield-keyhole-line"
    />

    <div class="mp-console">
      <!-- 左:实际导航层级，不使用授权 parent_key 作为菜单分组 -->
      <SectionCard class="mp-nav" title="页面与权限" flush>
        <div class="nav-search">
          <el-input
            v-model="menuSearch"
            placeholder="搜索页面、路径或权限键"
            aria-label="搜索页面、路径或权限键"
            clearable
          >
            <template #prefix>
              <IconifyIconOffline icon="ph/magnifying-glass" />
            </template>
          </el-input>
        </div>
        <div class="nav-scroll">
          <!-- 首次加载:同形状的占位行(动效件 ⑥) -->
          <div
            v-if="loading && !items.length"
            class="nav-skeleton"
            aria-hidden="true"
          >
            <div v-for="i in 9" :key="i" class="sk-nav-row">
              <span class="motion-skeleton sk-icon" />
              <span
                class="motion-skeleton sk-text"
                :style="{ width: `${36 + ((i * 17) % 34)}%` }"
              />
            </div>
          </div>
          <el-tree
            v-else-if="visibleNavigationTree.length"
            :key="menuSearch.trim()"
            ref="treeRef"
            :data="visibleNavigationTree"
            :props="{ label: 'label', children: 'children' }"
            node-key="id"
            :current-node-key="selectedNodeId ?? undefined"
            :default-expanded-keys="expandedKeys"
            :expand-on-click-node="false"
            highlight-current
            class="nav-tree"
            aria-label="菜单权限层级"
            @node-click="selectNavigationNode"
            @node-expand="node => rememberExpansion(node, true)"
            @node-collapse="node => rememberExpansion(node, false)"
          >
            <template #default="{ data: node }">
              <span class="nav-node" :title="node.path || node.label">
                <span v-if="node.icon" class="menu-icon">
                  <EntityIcon :icon="node.icon" :alt="node.label">
                    <span>{{ node.label.charAt(0) }}</span>
                  </EntityIcon>
                </span>
                <span class="nav-label">{{ node.label }}</span>
                <span class="nav-state">{{ navigationState(node) }}</span>
              </span>
            </template>
          </el-tree>
          <EmptyState
            v-else-if="menuSearch.trim()"
            size="compact"
            icon="ph/magnifying-glass"
            title="没有匹配的页面或权限"
            description="试试页面名称、路径或权限键，也可清空搜索查看全部。"
          />
          <EmptyState
            v-else
            size="compact"
            icon="ri/shield-keyhole-line"
            title="没有读到菜单"
            description="菜单列表为空或加载失败，刷新页面重试。"
          />
        </div>
      </SectionCard>

      <!-- 右:模块详情。换模块时内容淡出淡入(动效件 ⑤) -->
      <SectionCard class="mp-detail">
        <div
          v-if="loading && !items.length"
          class="dt-skeleton"
          aria-hidden="true"
        >
          <span class="motion-skeleton sk-title" />
          <span
            v-for="i in 5"
            :key="i"
            class="motion-skeleton sk-line"
            :style="{ width: `${48 + ((i * 13) % 36)}%` }"
          />
        </div>
        <Transition v-else name="motion-swap" mode="out-in">
          <div v-if="selected" :key="selected.key" class="dt">
            <header class="dt-head">
              <span class="menu-icon is-lg">
                <EntityIcon
                  :icon="effectiveIcon(selected)"
                  :alt="selected.label"
                >
                  <span>{{ selected.label.charAt(0) }}</span>
                </EntityIcon>
              </span>
              <div class="dt-titles">
                <h2 class="dt-name">
                  {{ activeNavigationNode?.label || selected.label }}
                </h2>
                <span class="dt-key">{{ selected.key }}</span>
              </div>
              <StatusBadge v-if="!selected.acl_managed" tone="success">
                固定对全员可见
              </StatusBadge>
              <StatusBadge v-else-if="!selected.grantable"
                >系统控制</StatusBadge
              >
              <StatusBadge v-else-if="hasAclOpen(selected)" tone="success">
                已配置授权 {{ effectiveCount(selected) }} 人
              </StatusBadge>
              <StatusBadge v-else>未配置单独授权</StatusBadge>
            </header>

            <NoticeBar
              v-if="!selected.acl_managed"
              tone="info"
              description="这一项固定对所有登录用户可见，只能改显示名称和排序。"
            />
            <NoticeBar
              v-if="selected.render_group && selected.surface === 'navigation'"
              tone="info"
              :description="`此页面显示在「${selected.render_group}」分组，当前维护的是它自己的权限设置。`"
            />
            <NoticeBar
              v-if="selected.parent_key && selected.grantable"
              tone="info"
              :description="
                selected.covered_by_parent_grant
                  ? `此页面接受「${selectedParent?.default_label || selected.parent_key}」的已有授权，也可在这里额外单独授权。`
                  : '此页面单独授权，展开或授权所属菜单分组不会自动开放此页面。'
              "
            />
            <NoticeBar
              v-if="selected.acl_managed && !selected.grantable"
              tone="info"
              :description="
                conditionLabel(selected) ||
                '该项由系统规则控制，不能在这里授权。'
              "
            />
            <NoticeBar
              v-if="selected.permission_notes"
              tone="info"
              :description="selected.permission_notes"
            />

            <MenuAclEditor
              v-if="selected.grantable || !selected.acl_managed"
              :key="selected.key"
              v-model:display-label="selected.display_label"
              v-model:icon="selected.icon"
              v-model:sort="selected.sort"
              v-model:department-ids="selected.department_ids"
              v-model:user-ids="selected.user_ids"
              :default-label="selected.default_label"
              :dept-tree="deptTree"
              :users="users"
              :acl-editable="selected.acl_managed && selected.grantable"
            />

            <section v-if="followedChildren(selected.key).length" class="grp">
              <div class="grp-head">
                <h3 class="grp-title">跟随模块授权</h3>
                <span class="grp-hint">授了上面的模块，这些子页自动可见</span>
              </div>
              <ListRow
                v-for="c in followedChildren(selected.key)"
                :key="c.key"
                as="button"
                @click="childDrawerKey = c.key"
              >
                <template #title>
                  <span class="row-name">
                    {{ c.label }}
                    <StatusBadge v-if="c.render_group" :dot="false">
                      侧栏 · {{ c.render_group }}
                    </StatusBadge>
                  </span>
                </template>
                <template v-if="c.system_condition" #default>
                  <span class="row-cond">{{ conditionLabel(c) }}</span>
                </template>
                <template #trailing>
                  <span class="row-state">{{ childState(c) }}</span>
                </template>
              </ListRow>
            </section>

            <section v-if="explicitChildren(selected.key).length" class="grp">
              <div class="grp-head">
                <h3 class="grp-title">必须单独授权</h3>
                <span class="grp-hint">授了模块也不会给，要在这里单独勾</span>
              </div>
              <ListRow
                v-for="c in explicitChildren(selected.key)"
                :key="c.key"
                as="button"
                @click="childDrawerKey = c.key"
              >
                <template #title>
                  <span class="row-name">
                    {{ c.label }}
                    <StatusBadge v-if="c.render_group" :dot="false">
                      侧栏 · {{ c.render_group }}
                    </StatusBadge>
                  </span>
                </template>
                <template v-if="c.permission_notes" #default>
                  <span class="row-cond">{{ c.permission_notes }}</span>
                </template>
                <template #trailing>
                  <span class="row-state">{{ childState(c) }}</span>
                </template>
              </ListRow>
            </section>

            <section v-if="lockedChildren(selected.key).length" class="grp">
              <div class="grp-head">
                <h3 class="grp-title">系统限制</h3>
                <span class="grp-hint">条件写在代码里，这里改不了</span>
              </div>
              <ListRow v-for="c in lockedChildren(selected.key)" :key="c.key">
                <template #title>
                  <span class="row-locked">{{ c.label }}</span>
                </template>
                <template #trailing>
                  <span class="row-state">{{
                    conditionLabel(c) || "系统控制"
                  }}</span>
                </template>
              </ListRow>
            </section>

            <section v-if="capabilityChildren(selected.key).length" class="grp">
              <div class="grp-head">
                <h3 class="grp-title">内部能力</h3>
                <span class="grp-hint">只管接口，不出现在侧栏</span>
              </div>
              <ListRow
                v-for="c in capabilityChildren(selected.key)"
                :key="c.key"
                as="button"
                @click="childDrawerKey = c.key"
              >
                <template #title>{{ c.label }}</template>
                <template v-if="c.permission_notes" #default>
                  <span class="row-cond">{{ c.permission_notes }}</span>
                </template>
                <template #trailing>
                  <span class="row-state">{{ childState(c) }}</span>
                </template>
              </ListRow>
            </section>

            <section v-if="sidebarIconChildren(selected).length" class="grp">
              <div class="grp-head">
                <h3 class="grp-title">侧栏子页 · 只配图标</h3>
                <span class="grp-hint">
                  这些页面没有独立权限键、可见性跟随本模块，这里只改它们在侧栏显示的图标（颜色跟随菜单选中状态）
                </span>
              </div>
              <ListRow
                v-for="c in sidebarIconChildren(selected)"
                :key="c.path"
                :title="c.title"
              >
                <template #leading>
                  <span class="menu-icon">
                    <EntityIcon
                      :icon="
                        routeIconDraft[c.path] || liveMenuIcons.get(c.path)
                      "
                      :alt="c.title"
                    >
                      <span>{{ c.title.charAt(0) }}</span>
                    </EntityIcon>
                  </span>
                </template>
                <template #meta>
                  <span class="row-path">{{ c.path }}</span>
                </template>
                <template #trailing>
                  <IconField
                    v-model="routeIconDraft[c.path]"
                    :allow-upload="false"
                  />
                </template>
              </ListRow>
            </section>
          </div>
          <div
            v-else-if="activeNavigationNode"
            :key="activeNavigationNode.id"
            class="dt"
          >
            <h2 class="dt-name">{{ activeNavigationNode.label }}</h2>
            <NoticeBar
              tone="info"
              :description="
                activeNavigationNode.children.length
                  ? '这是显示分组，请选择下方页面维护对应权限。展开分组不会授予整组权限。'
                  : '此页面没有独立菜单授权项，访问仍由所属模块、工具权限及页面业务规则控制。'
              "
            />
            <ListRow
              v-for="node in activeNavigationNode.children"
              :key="node.id"
              as="button"
              :title="node.label"
              @click="selectNavigationNode(node)"
            >
              <template #trailing>{{ navigationState(node) }}</template>
            </ListRow>
            <el-button
              v-if="activeNavigationNode.ownerKey"
              class="studio-ghost"
              @click="selectPermission(activeNavigationNode.ownerKey)"
              >查看所属模块设置</el-button
            >
          </div>
          <EmptyState
            v-else
            key="none"
            size="compact"
            icon="ri/shield-keyhole-line"
            title="选择页面查看授权"
            description="可展开左侧菜单，或搜索具体页面。"
          />
        </Transition>

        <!-- 常驻保存条:滚动时贴在卡片底部 -->
        <template
          v-if="selected && (selected.grantable || !selected.acl_managed)"
          #footer
        >
          <div class="mp-actions">
            <el-button
              class="studio-ghost"
              :disabled="
                !selected.acl_managed ||
                !selected.grantable ||
                !hasAclOpen(selected)
              "
              @click="clearAll(selected)"
            >
              清空授权
            </el-button>
            <span class="mp-spacer" />
            <Transition name="motion-fade">
              <StatusBadge v-if="isSaved(selected.key)" tone="success">
                已保存
              </StatusBadge>
            </Transition>
            <el-button
              class="studio-primary"
              :loading="saving[selected.key]"
              :disabled="selected.acl_managed && !selected.grantable"
              @click="save(selected)"
            >
              保存
            </el-button>
          </div>
        </template>
      </SectionCard>
    </div>

    <!-- 子页授权(浮动面板,动效件 ⑦) -->
    <el-drawer
      :model-value="Boolean(childDrawerItem)"
      class="studio-drawer"
      size="min(520px, 92vw)"
      append-to-body
      @update:model-value="v => !v && (childDrawerKey = null)"
    >
      <template #header>
        <div class="panel-head">
          <h2>{{ childDrawerItem ? childDrawerItem.label : "" }}</h2>
          <p v-if="childDrawerItem" class="panel-key">
            {{ childDrawerItem.key }}
          </p>
        </div>
      </template>
      <div v-if="childDrawerItem" class="mp-drawer">
        <NoticeBar tone="info">
          <template v-if="childDrawerItem.covered_by_parent_grant">
            这个子页跟随「{{
              selected?.label
            }}」，已有模块权限的人都能看到。这里额外单独授权的部门/员工，即使没有模块权限也能看到。
          </template>
          <template v-else-if="childDrawerItem.surface === 'capability'">
            这一项不出现在侧栏，只控制接口访问。
          </template>
          <template v-else>
            这个子页不跟随「{{
              selected?.label
            }}」，只有在这里勾上的部门/员工才能看到。
          </template>
        </NoticeBar>

        <MenuAclEditor
          :key="childDrawerItem.key"
          v-model:display-label="childDrawerItem.display_label"
          v-model:icon="childDrawerItem.icon"
          v-model:sort="childDrawerItem.sort"
          v-model:department-ids="childDrawerItem.department_ids"
          v-model:user-ids="childDrawerItem.user_ids"
          :default-label="childDrawerItem.default_label"
          :dept-tree="deptTree"
          :users="users"
        />
      </div>
      <template v-if="childDrawerItem" #footer>
        <div class="mp-actions">
          <el-button
            class="studio-ghost"
            :disabled="!hasAclOpen(childDrawerItem)"
            @click="clearAll(childDrawerItem)"
          >
            清空授权
          </el-button>
          <span class="mp-spacer" />
          <Transition name="motion-fade">
            <StatusBadge v-if="isSaved(childDrawerItem.key)" tone="success">
              已保存
            </StatusBadge>
          </Transition>
          <el-button
            class="studio-primary"
            :loading="saving[childDrawerItem.key]"
            @click="save(childDrawerItem)"
          >
            保存
          </el-button>
        </div>
      </template>
    </el-drawer>
  </div>
</template>

<style scoped lang="scss">
@use "@/style/studio-mixins" as studio;

/* ============================================================
 * 菜单权限 · 列表 / 管理页(STYLE.md §4.2)
 *   PageHeader → 两栏:实际菜单树及搜索 / 对应权限设置
 *   原授权子项保留浮动面板(el-drawer.studio-drawer);详情底部常驻保存条
 * ============================================================ */
.mp-page {
  box-sizing: border-box;
  width: 100%;
  min-width: 0;
  padding: 0 20px 56px;
  container: menuacl / inline-size;
}

.mp-console {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 16px;
  align-items: start;
}

@container menuacl (width >= 820px) {
  .mp-console {
    grid-template-columns: minmax(300px, 340px) minmax(0, 1fr);
  }

  .mp-nav {
    position: sticky;
    top: 16px;
  }
}

/* ---------- 左:模块 ---------- */
.nav-scroll {
  max-height: 360px;
  padding-bottom: 6px;
  overflow: auto;
}

/* 宽屏两栏时模块列表吸顶,高度跟窗口走;写在默认高度之后才压得住 */
@container menuacl (width >= 820px) {
  .nav-scroll {
    max-height: calc(100vh - 270px);
  }
}

.nav-search {
  padding: 0 12px 12px;
}

.nav-tree {
  --el-tree-node-hover-bg-color: var(--surface-sunken);

  font-size: var(--text-reading);
  color: var(--ink-body);
  background: transparent;

  :deep(.el-tree-node__content) {
    height: auto;
    min-height: 44px;
    padding-block: 8px;
    padding-right: 12px;
  }

  :deep(.el-tree-node.is-current > .el-tree-node__content) {
    @include studio.row-active;
  }
}

.nav-node {
  display: flex;
  flex: 1;
  gap: 8px;
  align-items: center;
  min-width: 0;
}

.nav-label {
  flex: 1;
  min-width: 0;
  line-height: 1.5;
  overflow-wrap: anywhere;
  white-space: normal;
}

.nav-state {
  flex: none;
  font-size: var(--text-reading);
  font-variant-numeric: tabular-nums;
  color: var(--ink-body);
  white-space: nowrap;
}

/* 菜单图标:中性底色的小方块;图标库带底色时 EntityIcon 整格染色,靠这里的 overflow 裁圆角 */
.menu-icon {
  display: grid;
  flex: none;
  place-items: center;
  width: 24px;
  height: 24px;
  overflow: hidden;
  font-size: var(--text-sm);
  font-weight: 600;
  color: var(--ink-body);
  background: var(--surface-sunken);
  border: 1px solid color-mix(in srgb, var(--line) 80%, transparent);
  border-radius: var(--radius-control);

  :deep(img) {
    width: 100%;
    height: 100%;
    object-fit: cover;
  }

  &.is-lg {
    width: 38px;
    height: 38px;
    font-size: var(--text-md);
    border-radius: var(--radius-card);
  }
}

.nav-skeleton {
  display: grid;
  gap: 16px;
  padding: 12px 16px;
}

.sk-nav-row {
  display: flex;
  gap: 12px;
  align-items: center;
}

.sk-icon {
  flex: none;
  width: 24px;
  height: 24px;
}

.sk-text {
  height: 14px;
}

/* ---------- 右:模块详情 ---------- */
.dt {
  display: grid;
  gap: 16px;
}

.dt-skeleton {
  display: grid;
  gap: 14px;
}

.sk-title {
  width: 36%;
  height: 22px;
}

.sk-line {
  height: 14px;
}

.dt-head {
  display: flex;
  flex-wrap: wrap;
  gap: 10px 12px;
  align-items: center;
}

.dt-titles {
  display: flex;
  flex: 1 1 12em;
  flex-wrap: wrap;
  gap: 2px 10px;
  align-items: baseline;
  min-width: 0;
}

.dt-name {
  margin: 0;
  font-size: var(--text-lg);
  font-weight: 600;
  line-height: 1.35;
  color: var(--ink-strong);
}

.dt-key {
  font-family: var(--font-mono);
  font-size: var(--text-sm);
  color: var(--ink-muted);
}

/* 子页分组:贴卡片左右边的细线分段,行用 ListRow */
.grp {
  margin-inline: -16px;
  border-top: 1px solid color-mix(in srgb, var(--line) 80%, transparent);
}

.grp-head {
  display: flex;
  flex-wrap: wrap;
  gap: 2px 10px;
  align-items: baseline;
  padding: 14px 16px 4px;
}

.grp-title {
  margin: 0;
  font-size: var(--text-base);
  font-weight: 600;
  color: var(--ink-strong);
}

.grp-hint {
  font-size: var(--text-reading);
  color: var(--ink-muted);
}

.row-name {
  display: inline-flex;
  flex-wrap: wrap;
  gap: 4px 8px;
  align-items: center;
}

.row-cond {
  font-size: var(--text-reading);
  line-height: 1.5;
  color: var(--ink-muted);
}

.row-state {
  font-size: var(--text-sm);
  color: var(--ink-muted);
  white-space: nowrap;
}

.row-path {
  font-family: var(--font-mono);
  font-size: var(--text-xs);
  color: var(--ink-muted);
}

/* 系统限制的子页不可点,名称降一档 */
.row-locked {
  color: var(--ink-body);
}

/* ---------- 保存条:SectionCard 的 footer 贴在卡片底部常驻 ---------- */
.mp-detail :deep(.psc-foot) {
  position: sticky;
  bottom: 0;
  z-index: 2;
  background: color-mix(in srgb, var(--surface-panel) 94%, transparent);
  backdrop-filter: blur(8px);
}

.mp-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 10px;
  align-items: center;
  width: 100%;

  :deep(.el-button + .el-button) {
    margin-left: 0;
  }
}

.mp-spacer {
  flex: 1;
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

  .panel-key {
    font-family: var(--font-mono);
    font-size: var(--text-sm);
  }
}

.mp-drawer {
  display: grid;
  gap: 20px;
}
</style>
