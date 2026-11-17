<script setup lang="ts">
/**
 * 员工权限总览页 — admin 的「以员工为中心」运营视角。
 *
 * 质感光影(STYLE.md §4.2):PageHeader → 四个关键数字 → 两栏
 *   - 左栏:员工细线行 + 搜索 + 角色筛选
 *   - 右栏:选中员工的完整权限快照(身份 / 数据 scope / 可见菜单+工具+看板)
 *           + 跳转到具体配置页的链接
 *
 * 这页**只读 + 跳转**,所有真正的"编辑"还是去现有页面
 * (/system/user, /system/department, /portal/admin/* )。
 *
 * 后端聚合端点:GET /api/admin/permission-overview/users{,/:id}
 */
import { ref, computed, onMounted } from "vue";
import { ElMessage } from "element-plus";
import { useRouter } from "vue-router";
import {
  listUserOverview,
  getUserOverview,
  type UserOverviewRow,
  type UserOverviewDetail
} from "@/api/permission-overview";
import { useRenderIcon } from "@/components/ReIcon/src/hooks";
import PageHeader from "@/components/portal/PageHeader.vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import MetricGrid from "@/components/portal/MetricGrid.vue";
import MetricCard from "@/components/portal/MetricCard.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import SegmentedControl from "@/components/portal/SegmentedControl.vue";
import ListRow from "@/components/portal/ListRow.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import FactList from "@/components/portal/FactList.vue";
import FactItem from "@/components/portal/FactItem.vue";

defineOptions({ name: "SystemPermissionOverview" });

const IconSearch = useRenderIcon("ph/magnifying-glass");

const router = useRouter();

const rows = ref<UserOverviewRow[]>([]);
const detail = ref<UserOverviewDetail | null>(null);
const loading = ref(false);
const detailLoading = ref(false);
const selectedId = ref<number | null>(null);
const search = ref("");
const roleFilter = ref<"all" | "admin" | "user" | "head">("all");
const roleOptions: { label: string; value: typeof roleFilter.value }[] = [
  { label: "全部", value: "all" },
  { label: "管理员", value: "admin" },
  { label: "普通", value: "user" },
  { label: "组长", value: "head" }
];

async function loadList() {
  loading.value = true;
  try {
    const res: any = await listUserOverview();
    rows.value = (res.data ?? res) as UserOverviewRow[];
    if (rows.value.length && selectedId.value == null) {
      void selectUser(rows.value[0].id);
    }
  } finally {
    loading.value = false;
  }
}

async function selectUser(id: number) {
  selectedId.value = id;
  detailLoading.value = true;
  try {
    const res: any = await getUserOverview(id);
    detail.value = (res.data ?? res) as UserOverviewDetail;
  } catch (e: any) {
    ElMessage.error(e?.message || "加载详情失败");
    detail.value = null;
  } finally {
    detailLoading.value = false;
  }
}

onMounted(loadList);

const filteredRows = computed(() => {
  const kw = search.value.trim().toLowerCase();
  return rows.value.filter(r => {
    if (roleFilter.value === "admin" && r.role_code !== "admin") return false;
    if (roleFilter.value === "user" && r.role_code === "admin") return false;
    if (roleFilter.value === "head" && !r.is_dept_head) return false;
    if (!r.is_active && roleFilter.value !== "all") return false;
    if (!kw) return true;
    return (
      r.full_name.toLowerCase().includes(kw) ||
      r.username.toLowerCase().includes(kw) ||
      r.dept_names.some(d => d.toLowerCase().includes(kw))
    );
  });
});

const stats = computed(() => ({
  total: rows.value.length,
  admin: rows.value.filter(r => r.role_code === "admin").length,
  heads: rows.value.filter(r => r.is_dept_head).length,
  storeless: rows.value.filter(
    r => r.role_code !== "admin" && r.store_count === 0
  ).length
}));

function userInitial(r: { full_name: string; username: string }) {
  return (r.full_name || r.username || "?").charAt(0);
}

function viaLabel(via: string): string {
  if (via === "admin") return "admin 短路";
  if (via === "user_acl") return "个人 ACL";
  if (via === "dept_acl") return "部门 ACL";
  return via;
}

// 当字用:取 *-ink(白底 ≥ 4.5:1),色相与原来一致(品牌蓝 / 绿 / 灰)
function viaColor(via: string): string {
  if (via === "admin") return "var(--brand-ink)";
  if (via === "user_acl") return "var(--success-ink)";
  return "var(--ink-muted)";
}

// 跳转 chips
function goEditUser() {
  if (!detail.value) return;
  router.push({
    path: "/system/user",
    query: { focus: String(detail.value.user.id) }
  });
}
function goEditDept(deptId: number) {
  router.push({ path: "/system/department", query: { focus: String(deptId) } });
}
function goStores() {
  router.push("/portal/admin/stores");
}
function goMenuAcl() {
  router.push("/portal/admin/menu-permissions");
}
</script>

<template>
  <div class="po-page">
    <PageHeader
      title="员工权限总览"
      subtitle="按员工查看身份、数据范围和可见的菜单、工具 · 本页只读，修改到对应配置页"
      icon="ri/shield-check-line"
    />

    <MetricGrid class="po-metrics">
      <MetricCard label="员工" :value="stats.total" animate />
      <MetricCard label="管理员" :value="stats.admin" animate />
      <MetricCard label="部门组长" :value="stats.heads" animate />
      <MetricCard
        label="无店铺"
        :value="stats.storeless"
        :tone="stats.storeless ? 'warning' : 'default'"
        caption="非管理员且未绑店铺，BI 看板会显示为空"
        animate
      />
    </MetricGrid>

    <div class="po-console">
      <!-- 左:员工列表 -->
      <SectionCard class="po-list" flush>
        <div class="list-bar">
          <el-input
            v-model="search"
            :prefix-icon="IconSearch"
            placeholder="搜索姓名 / 手机 / 部门"
          />
          <SegmentedControl
            v-model="roleFilter"
            :options="roleOptions"
            aria-label="角色筛选"
          />
        </div>

        <div class="list-scroll">
          <!-- 首次加载:同形状的占位行(动效件 ⑥) -->
          <div
            v-if="loading && !rows.length"
            class="list-skeleton"
            aria-hidden="true"
          >
            <div v-for="i in 8" :key="i" class="sk-row">
              <span class="motion-skeleton sk-avatar" />
              <span class="sk-lines">
                <span class="motion-skeleton sk-l1" />
                <span class="motion-skeleton sk-l2" />
              </span>
            </div>
          </div>
          <template v-else-if="filteredRows.length">
            <ListRow
              v-for="r in filteredRows"
              :key="r.id"
              as="button"
              :chevron="false"
              :active="selectedId === r.id"
              :class="['po-row', { 'is-inactive': !r.is_active }]"
              @click="selectUser(r.id)"
            >
              <template #leading>
                <span class="avatar" aria-hidden="true">{{
                  userInitial(r)
                }}</span>
              </template>
              <template #title>
                <span class="row-name">
                  <span class="row-text">{{ r.full_name || r.username }}</span>
                  <StatusBadge v-if="r.role_code === 'admin'" :dot="false">
                    管理员
                  </StatusBadge>
                  <StatusBadge v-if="r.is_dept_head" :dot="false">
                    组长
                  </StatusBadge>
                  <StatusBadge v-if="!r.is_active" :dot="false">
                    已停用
                  </StatusBadge>
                </span>
              </template>
              <template #meta>
                {{ r.dept_names.join(" / ") || "未分配部门" }} ·
                <span class="num">{{ r.store_count }}</span> 店 /
                <span class="num">{{ r.alias_count }}</span> 别名
              </template>
            </ListRow>
          </template>
          <EmptyState
            v-else
            size="compact"
            icon="ph/magnifying-glass"
            :title="search ? '没有匹配的员工' : '没有员工'"
          />
        </div>
      </SectionCard>

      <!-- 右:权限快照。换人时旧内容置灰等新数据,到了再淡出淡入(动效件 ⑤) -->
      <SectionCard class="po-detail">
        <div
          v-if="!detail && detailLoading"
          class="dt-skeleton"
          aria-hidden="true"
        >
          <div class="sk-head">
            <span class="motion-skeleton sk-avatar-lg" />
            <span class="motion-skeleton sk-title" />
          </div>
          <span
            v-for="i in 6"
            :key="i"
            class="motion-skeleton sk-line"
            :style="{ width: `${44 + ((i * 13) % 40)}%` }"
          />
        </div>
        <EmptyState
          v-else-if="!detail"
          size="compact"
          icon="ri/shield-check-line"
          title="选一个员工查看权限"
          description="点左侧任意一行。"
        />
        <Transition v-else name="motion-swap" mode="out-in">
          <div
            v-if="detail"
            :key="detail.user.id"
            :class="['dt', { 'is-loading': detailLoading }]"
            :inert="detailLoading"
          >
            <!-- ① 身份 -->
            <header class="dt-head">
              <span class="avatar is-lg" aria-hidden="true">{{
                userInitial(detail.user)
              }}</span>
              <div class="dt-titles">
                <div class="dt-name">
                  {{ detail.user.full_name || detail.user.username }}
                  <StatusBadge
                    v-if="detail.user.role_code === 'admin'"
                    :dot="false"
                  >
                    管理员
                  </StatusBadge>
                  <StatusBadge v-else-if="detail.user.role_code" :dot="false">
                    {{ detail.user.role_code }}
                  </StatusBadge>
                  <StatusBadge v-if="!detail.user.is_active"
                    >已停用</StatusBadge
                  >
                </div>
                <div class="dt-user">@{{ detail.user.username }}</div>
              </div>
              <button type="button" class="link-btn" @click="goEditUser">
                去员工管理
                <IconifyIconOffline icon="ph/arrow-right" aria-hidden="true" />
              </button>
            </header>

            <FactList>
              <FactItem label="部门">
                <span v-if="detail.departments.length" class="chips">
                  <button
                    v-for="d in detail.departments"
                    :key="d.id"
                    type="button"
                    class="chip chip-btn"
                    :title="
                      d.is_head_here
                        ? '本部门组长，点击去配置'
                        : '点击去部门设置'
                    "
                    @click="goEditDept(d.id)"
                  >
                    {{ d.name }}
                    <span v-if="d.is_head_here" class="chip-head">
                      <IconifyIconOffline
                        icon="ri/user-star-line"
                        aria-hidden="true"
                      />组长
                    </span>
                  </button>
                </span>
                <span v-else class="pf-empty">未绑任何部门</span>
              </FactItem>
            </FactList>

            <!-- ② 数据范围 -->
            <section class="sec">
              <h3 class="sec-title">数据范围</h3>

              <div class="blk">
                <div class="blk-head">
                  <span class="blk-title">店铺绑定</span>
                  <span class="blk-note">影响 SKU / 铺货看板</span>
                  <button type="button" class="link-btn" @click="goStores">
                    去店铺管理
                    <IconifyIconOffline
                      icon="ph/arrow-right"
                      aria-hidden="true"
                    />
                  </button>
                </div>
                <span v-if="detail.stores.length" class="chips">
                  <span
                    v-for="s in detail.stores.slice(0, 30)"
                    :key="s.id"
                    class="chip"
                    >{{ s.name }}</span
                  >
                  <span v-if="detail.stores.length > 30" class="chip-more">
                    还有 {{ detail.stores.length - 30 }} 个
                  </span>
                </span>
                <NoticeBar
                  v-else
                  title="未绑任何店铺"
                  description="进 SKU / 铺货看板会显示为空。"
                />
              </div>

              <div class="blk">
                <div class="blk-head">
                  <span class="blk-title">姓名别名</span>
                  <span class="blk-note">
                    影响发货 / 仓库 BI 看板，匹配 initiator
                  </span>
                  <button type="button" class="link-btn" @click="goEditUser">
                    去配置
                    <IconifyIconOffline
                      icon="ph/arrow-right"
                      aria-hidden="true"
                    />
                  </button>
                </div>
                <span v-if="detail.aliases.length" class="chips">
                  <span v-for="a in detail.aliases" :key="a" class="chip">{{
                    a
                  }}</span>
                </span>
                <NoticeBar v-else title="未配别名">
                  进发货 / 仓库 BI 看板会显示为空。系统按
                  <code class="code">full_name</code> 兜底匹配，业务库 initiator
                  写的是花名时需要配上。
                </NoticeBar>
              </div>

              <div v-if="detail.head_of_depts.length" class="blk">
                <div class="blk-head">
                  <span class="blk-title">组长扩展</span>
                  <span class="blk-note">作为部门组长能多看的范围</span>
                </div>
                <div class="head-line">
                  <span>组长身份生效在：</span>
                  <span class="chips">
                    <button
                      v-for="d in detail.head_of_depts"
                      :key="d.id"
                      type="button"
                      class="chip chip-btn"
                      title="本部门组长，点击去配置"
                      @click="goEditDept(d.id)"
                    >
                      {{ d.name }}
                      <span class="chip-head">
                        <IconifyIconOffline
                          icon="ri/user-star-line"
                          aria-hidden="true"
                        />组长
                      </span>
                    </button>
                  </span>
                </div>
                <div class="head-stats">
                  额外可见
                  <b class="num">{{
                    detail.head_extension.extra_member_count
                  }}</b>
                  位成员 · 共多
                  <b class="num">{{
                    detail.head_extension.extra_store_count
                  }}</b>
                  个店铺（取自部门成员合集）
                </div>
              </div>
            </section>

            <!-- ③ 可见菜单 / 工具 / 看板 -->
            <section class="sec">
              <h3 class="sec-title">可见菜单 / 工具 / 看板</h3>

              <div class="blk">
                <div class="blk-head">
                  <span class="blk-title">顶级菜单</span>
                  <button type="button" class="link-btn" @click="goMenuAcl">
                    去菜单权限
                    <IconifyIconOffline
                      icon="ph/arrow-right"
                      aria-hidden="true"
                    />
                  </button>
                </div>
                <span v-if="detail.visible_menus.length" class="chips">
                  <span
                    v-for="m in detail.visible_menus"
                    :key="m"
                    class="chip is-code"
                    >{{ m }}</span
                  >
                </span>
                <NoticeBar v-else title="无任何顶级菜单可见" />
              </div>

              <div class="blk">
                <div class="blk-head">
                  <span class="blk-title">工具</span>
                  <span class="blk-note">应用 Tool ACL</span>
                </div>
                <div v-if="detail.visible_tools.length" class="res-list">
                  <div
                    v-for="t in detail.visible_tools"
                    :key="t.id"
                    class="res-row"
                  >
                    <span class="res-name">{{ t.name }}</span>
                    <span class="res-via" :style="{ color: viaColor(t.via) }">
                      via {{ viaLabel(t.via) }}
                    </span>
                  </div>
                </div>
                <span v-else class="pf-empty">无可见工具</span>
              </div>
            </section>
          </div>
        </Transition>
      </SectionCard>
    </div>
  </div>
</template>

<style scoped lang="scss">
/* ============================================================
 * 员工权限总览 · 列表 / 管理页(STYLE.md §4.2)
 *   PageHeader → 四个关键数字 → 两栏:员工细线行 / 右侧权限快照
 *   本页只读,所有「去 XX」都是跳到对应配置页
 * ============================================================ */
.po-page {
  box-sizing: border-box;
  width: 100%;
  min-width: 0;
  padding: 0 20px 56px;
  container: permov / inline-size;
}

/* 两层类名压过 MetricGrid 自己的 auto-fit 列 */
.po-page .po-metrics {
  grid-template-columns: repeat(4, minmax(0, 1fr));
  margin-bottom: 16px;
}

@container permov (width < 720px) {
  .po-page .po-metrics {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

.po-console {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 16px;
  align-items: start;
}

@container permov (width >= 880px) {
  .po-console {
    grid-template-columns: minmax(280px, 340px) minmax(0, 1fr);
  }

  .po-list {
    position: sticky;
    top: 16px;
  }
}

/* ---------- 左:员工列表 ---------- */
.list-bar {
  display: grid;
  gap: 10px;
  padding: 12px 16px;
  border-bottom: 1px solid color-mix(in srgb, var(--line) 80%, transparent);
}

.list-scroll {
  max-height: 420px;
  overflow: auto;
}

/* 宽屏两栏时列表吸顶,高度跟窗口走;写在默认高度之后才压得住 */
@container permov (width >= 880px) {
  .list-scroll {
    max-height: calc(100vh - 340px);
  }
}

.row-name {
  display: inline-flex;
  flex-wrap: wrap;
  gap: 4px 8px;
  align-items: center;
}

.po-row.is-inactive .row-text {
  color: var(--ink-muted);
}

.avatar {
  display: grid;
  flex: none;
  place-items: center;
  width: 30px;
  height: 30px;
  font-size: var(--text-sm);
  font-weight: 600;
  color: var(--ink-body);
  background: var(--surface-sunken);
  border: 1px solid color-mix(in srgb, var(--line) 80%, transparent);
  border-radius: 50%;

  &.is-lg {
    width: 44px;
    height: 44px;
    font-size: var(--text-md);
  }
}

.num {
  font-family: var(--font-mono);
  font-variant-numeric: tabular-nums;
}

.list-skeleton {
  padding-bottom: 6px;
}

.sk-row {
  display: flex;
  gap: 12px;
  align-items: center;
  padding: 12px 16px;

  & + & {
    border-top: 1px solid color-mix(in srgb, var(--line) 72%, transparent);
  }
}

.sk-avatar {
  flex: none;
  width: 30px;
  height: 30px;
  border-radius: 50%;
}

.sk-lines {
  display: grid;
  flex: 1;
  gap: 6px;
}

.sk-l1 {
  width: 34%;
  height: 13px;
}

.sk-l2 {
  width: 62%;
  height: 11px;
}

/* ---------- 右:权限快照 ---------- */
.dt {
  display: grid;
  gap: 18px;
  transition: opacity var(--motion-fast) var(--ease-out);

  &.is-loading {
    opacity: 0.55;
  }
}

.dt-skeleton {
  display: grid;
  gap: 14px;
}

.sk-head {
  display: flex;
  gap: 12px;
  align-items: center;
}

.sk-avatar-lg {
  flex: none;
  width: 44px;
  height: 44px;
  border-radius: 50%;
}

.sk-title {
  width: 32%;
  height: 22px;
}

.sk-line {
  height: 14px;
}

.dt-head {
  display: flex;
  flex-wrap: wrap;
  gap: 10px 14px;
  align-items: center;
}

.dt-titles {
  flex: 1 1 12em;
  min-width: 0;
}

.dt-name {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 8px;
  align-items: center;
  font-size: var(--text-lg);
  font-weight: 600;
  line-height: 1.35;
  color: var(--ink-strong);
}

.dt-user {
  margin-top: 2px;
  font-family: var(--font-mono);
  font-size: var(--text-sm);
  color: var(--ink-muted);
}

/* 分段:贴卡片左右边的细线 + 段标题 */
.sec {
  display: grid;
  gap: 14px;
  padding: 16px 16px 0;
  margin-inline: -16px;
  border-top: 1px solid color-mix(in srgb, var(--line) 80%, transparent);
}

.sec-title {
  margin: 0;
  font-size: var(--text-md);
  font-weight: 600;
  color: var(--ink-strong);
}

.blk {
  display: grid;
  gap: 8px;
  min-width: 0;
}

.blk + .blk {
  padding-top: 14px;
  border-top: 1px solid color-mix(in srgb, var(--line) 72%, transparent);
}

.blk-head {
  display: flex;
  flex-wrap: wrap;
  gap: 2px 10px;
  align-items: baseline;

  .link-btn {
    margin-left: auto;
  }
}

.blk-title {
  font-size: var(--text-base);
  font-weight: 600;
  color: var(--ink-strong);
}

.blk-note {
  font-size: var(--text-reading);
  color: var(--ink-muted);
}

.chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.chip {
  display: inline-flex;
  gap: 6px;
  align-items: center;
  padding: 2px 8px;
  font-family: inherit;
  font-size: var(--text-sm);
  color: var(--ink-body);
  white-space: nowrap;
  background: var(--surface-sunken);
  border: 1px solid color-mix(in srgb, var(--line) 90%, transparent);
  border-radius: var(--radius-control);

  &.is-code {
    font-family: var(--font-mono);
  }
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
}

.chip-head {
  display: inline-flex;
  gap: 2px;
  align-items: center;
  color: var(--ink-muted);

  :deep(svg) {
    width: 14px;
    height: 14px;
  }
}

.chip-more {
  display: inline-flex;
  align-items: center;
  padding: 2px 4px;
  font-size: var(--text-sm);
  color: var(--ink-muted);
}

.pf-empty {
  font-size: var(--text-reading);
  color: var(--ink-muted);
}

.code {
  padding: 0 4px;
  font-family: var(--font-mono);
  font-size: var(--text-sm);
  background: color-mix(in srgb, var(--ink-strong) 6%, transparent);
  border-radius: var(--radius-sm);
}

.head-line {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  align-items: center;
  font-size: var(--text-reading);
  color: var(--ink-body);
}

.head-stats {
  font-size: var(--text-reading);
  color: var(--ink-muted);

  b {
    font-weight: 600;
    color: var(--ink-strong);
  }
}

.res-list {
  display: grid;
}

.res-row {
  display: flex;
  gap: 12px;
  align-items: baseline;
  justify-content: space-between;
  padding: 7px 0;
  font-size: var(--text-reading);

  & + & {
    border-top: 1px solid color-mix(in srgb, var(--line) 72%, transparent);
  }
}

.res-name {
  min-width: 0;
  color: var(--ink-body);
}

.res-via {
  flex: none;
  font-size: var(--text-sm);
}

.link-btn {
  display: inline-flex;
  gap: 4px;
  align-items: center;
  padding: 2px 0;
  font-family: inherit;
  font-size: var(--text-sm);
  font-weight: 500;
  color: var(--brand-ink);
  white-space: nowrap;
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

  :deep(svg) {
    width: 14px;
    height: 14px;
  }
}
</style>
