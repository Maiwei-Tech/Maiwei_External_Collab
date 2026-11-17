<script setup lang="ts">
import { ref, onMounted, reactive, computed } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import {
  listIframeApps,
  createIframeApp,
  updateIframeApp,
  deleteIframeApp,
  type IframeApp
} from "@/api/portal";
import { useRenderIcon } from "@/components/ReIcon/src/hooks";
import PageHeader from "@/components/portal/PageHeader.vue";
import MetricGrid from "@/components/portal/MetricGrid.vue";
import MetricCard from "@/components/portal/MetricCard.vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import EmptyState from "@/components/portal/EmptyState.vue";

defineOptions({ name: "PortalAdminIframeApps" });

// 按钮图标建一次,模板里 :icon 直接传
const IconPlus = useRenderIcon("ph/plus");
const IconSearch = useRenderIcon("ph/magnifying-glass");

const list = ref<IframeApp[]>([]);
const loading = ref(false);
const search = ref("");

const drawerVisible = ref(false);
const editingId = ref<number | null>(null);
const submitLoading = ref(false);

const form = reactive<Partial<IframeApp>>({
  name: "",
  url: "",
  description: "",
  verified: false
});

async function loadList() {
  loading.value = true;
  try {
    const res: any = await listIframeApps();
    list.value = res.data ?? res;
  } finally {
    loading.value = false;
  }
}
onMounted(loadList);

const filtered = computed(() => {
  const kw = search.value.trim().toLowerCase();
  if (!kw) return list.value;
  return list.value.filter(a =>
    [a.name, a.url, a.description]
      .filter(Boolean)
      .some(v => String(v).toLowerCase().includes(kw))
  );
});

const stats = computed(() => {
  const total = list.value.length;
  const verified = list.value.filter(a => a.verified).length;
  return { total, verified, unverified: total - verified };
});

function hostname(url: string): string {
  try {
    return new URL(url).hostname;
  } catch {
    return url;
  }
}

function openCreate() {
  editingId.value = null;
  Object.assign(form, { name: "", url: "", description: "", verified: false });
  drawerVisible.value = true;
}
function openEdit(row: IframeApp) {
  editingId.value = row.id;
  Object.assign(form, {
    name: row.name,
    url: row.url,
    description: row.description ?? "",
    verified: row.verified
  });
  drawerVisible.value = true;
}
async function submit() {
  if (!form.name || !form.url) {
    ElMessage.warning("名称和 URL 必填");
    return;
  }
  submitLoading.value = true;
  try {
    if (editingId.value == null) {
      await createIframeApp(form);
      ElMessage.success("已创建");
    } else {
      await updateIframeApp(editingId.value, form);
      ElMessage.success("已更新");
    }
    drawerVisible.value = false;
    loadList();
  } catch {
    ElMessage.error("保存失败");
  } finally {
    submitLoading.value = false;
  }
}
async function remove(row: IframeApp) {
  try {
    await ElMessageBox.confirm(`确定删除「${row.name}」?`, "提示", {
      type: "warning"
    });
    await deleteIframeApp(row.id);
    ElMessage.success("已删除");
    loadList();
  } catch (e: any) {
    if (e !== "cancel") ElMessage.error(e?.message || "删除失败");
  }
}

function openExternal(url: string) {
  window.open(url, "_blank", "noopener");
}
</script>

<template>
  <div class="ifr-page">
    <PageHeader
      title="嵌入应用"
      subtitle="登记和维护嵌入应用，供公司工具绑定使用"
      icon="ph/browser"
    >
      <el-button class="studio-primary" :icon="IconPlus" @click="openCreate">
        登记新应用
      </el-button>
    </PageHeader>

    <MetricGrid class="ia-metrics">
      <MetricCard label="已登记" :value="stats.total" animate />
      <MetricCard
        label="已验证"
        :value="stats.verified"
        caption="确认可以嵌入"
        animate
      />
      <MetricCard
        label="未验证"
        :value="stats.unverified"
        :tone="stats.unverified ? 'warning' : 'default'"
        caption="嵌入后可能空白"
        animate
      />
    </MetricGrid>

    <SectionCard class="ia-list" flush>
      <div class="list-bar">
        <el-input
          v-model="search"
          class="list-search"
          placeholder="搜索名称、URL 或描述"
          :prefix-icon="IconSearch"
          clearable
        />
        <span class="list-count">
          <b>{{ filtered.length }}</b> / {{ stats.total }} 个
        </span>
      </div>

      <!-- 首次加载:同形状的占位行(动效件 ⑥) -->
      <div
        v-if="loading && !list.length"
        class="list-skeleton"
        aria-hidden="true"
      >
        <div v-for="i in 5" :key="i" class="sk-row">
          <span class="sk-lines">
            <span
              class="motion-skeleton sk-l1"
              :style="{ width: `${22 + ((i * 7) % 14)}%` }"
            />
            <span
              class="motion-skeleton sk-l2"
              :style="{ width: `${40 + ((i * 11) % 20)}%` }"
            />
          </span>
          <span class="motion-skeleton sk-cell" />
          <span class="motion-skeleton sk-cell" />
        </div>
      </div>
      <!-- 之后重新拉数据:旧表格置灰、不能点,搜索照常可用 -->
      <div
        v-else-if="filtered.length"
        :class="['list-body', { 'is-loading': loading }]"
        :inert="loading"
      >
        <el-table :data="filtered" class="studio-table" row-key="id">
          <el-table-column label="应用" min-width="240">
            <template #default="{ row }">
              <div class="ia-name">{{ row.name }}</div>
              <p v-if="row.description" class="ia-desc">
                {{ row.description }}
              </p>
              <div v-else class="ia-desc-empty">未填写描述</div>
            </template>
          </el-table-column>
          <el-table-column label="地址" min-width="220">
            <template #default="{ row }">
              <a
                class="ia-url"
                :href="row.url"
                target="_blank"
                rel="noopener"
                :title="row.url"
                @click.stop
              >
                {{ hostname(row.url) }}
                <IconifyIconOffline
                  icon="ph/arrow-square-out"
                  class="ia-url-icon"
                  aria-hidden="true"
                />
              </a>
            </template>
          </el-table-column>
          <el-table-column label="状态" width="112">
            <template #default="{ row }">
              <StatusBadge v-if="row.verified" tone="success"
                >已验证</StatusBadge
              >
              <StatusBadge v-else tone="warning">未验证</StatusBadge>
            </template>
          </el-table-column>
          <el-table-column label="操作" width="152" align="right">
            <template #default="{ row }">
              <span class="row-ops">
                <button
                  type="button"
                  class="op-btn"
                  :aria-label="`在新标签页打开 ${row.name}`"
                  @click="openExternal(row.url)"
                >
                  打开
                </button>
                <button
                  type="button"
                  class="op-btn"
                  :aria-label="`编辑 ${row.name}`"
                  @click="openEdit(row)"
                >
                  编辑
                </button>
                <button
                  type="button"
                  class="op-btn is-danger"
                  :aria-label="`删除 ${row.name}`"
                  @click="remove(row)"
                >
                  删除
                </button>
              </span>
            </template>
          </el-table-column>
        </el-table>
      </div>
      <EmptyState
        v-else-if="!loading"
        size="compact"
        icon="ph/browser"
        :title="search ? '没有匹配的应用' : '还没有登记应用'"
        :description="
          search
            ? '换个关键词试试。'
            : '登记应用后，请联系管理员完成工具绑定及访问权限配置。'
        "
      >
        <el-button class="studio-primary" :icon="IconPlus" @click="openCreate">
          登记第一个应用
        </el-button>
      </EmptyState>
    </SectionCard>

    <!-- 登记 / 编辑(浮动面板) -->
    <el-drawer
      v-model="drawerVisible"
      :title="editingId == null ? '登记嵌入应用' : '编辑嵌入应用'"
      direction="rtl"
      size="520px"
      class="studio-drawer"
      append-to-body
    >
      <el-form :model="form" label-position="top">
        <el-form-item label="名称" required>
          <el-input
            v-model="form.name"
            placeholder="飞书 / Notion / 公司 Wiki ..."
          />
        </el-form-item>
        <el-form-item label="URL" required>
          <el-input v-model="form.url" placeholder="https://..." />
          <div class="form-hint">以 https:// 开头的完整地址。</div>
        </el-form-item>
        <el-form-item label="描述">
          <el-input
            v-model="form.description"
            type="textarea"
            :rows="3"
            placeholder="一句话说明该应用用途"
          />
        </el-form-item>
        <el-form-item label="已验证可嵌入">
          <el-switch v-model="form.verified" />
          <div class="form-hint">
            打开表示已确认该应用没有设置 X-Frame-Options 阻挡
            iframe。未验证的应用嵌入后可能空白。
          </div>
        </el-form-item>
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
 * 嵌入应用 · 列表 / 管理页(STYLE.md §4.2)
 *   PageHeader → 三张统计卡 → 一张表(搜索 + 细线表格)
 *   登记、编辑用浮动面板(el-drawer.studio-drawer)
 * ============================================================ */
.ifr-page {
  box-sizing: border-box;
  width: 100%;
  min-width: 0;
  padding: 0 20px 56px;
}

/* 两层类名压过 MetricGrid 自己的 auto-fit 列:三张卡永远一排 */
.ifr-page .ia-metrics {
  grid-template-columns: repeat(3, minmax(0, 1fr));
  margin-bottom: 16px;
}

/* ---------- 工具条 ---------- */
.list-bar {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
  min-height: 58px;
  padding: 10px 16px;
  border-bottom: 1px solid color-mix(in srgb, var(--line) 80%, transparent);
}

.list-search {
  flex: 1 1 220px;
  min-width: 0;
  max-width: 360px;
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

/* ---------- 表格 ---------- */
.list-body {
  transition: opacity var(--motion-fast) var(--ease-out);

  &.is-loading {
    opacity: 0.55;
  }
}

.ia-name {
  font-weight: 600;
  color: var(--ink-strong);
}

.ia-desc {
  display: -webkit-box;
  margin: 2px 0 0;
  overflow: hidden;
  -webkit-line-clamp: 2;
  font-size: var(--text-reading);
  line-height: 1.5;
  color: var(--ink-muted);
  -webkit-box-orient: vertical;
}

.ia-desc-empty {
  margin-top: 2px;
  font-size: var(--text-reading);
  color: var(--ink-muted);
}

.ia-url {
  display: inline-flex;
  gap: 4px;
  align-items: center;
  font-family: var(--font-mono);
  font-size: var(--text-reading);
  color: var(--brand-ink);
  overflow-wrap: anywhere;
  text-decoration: none;

  &:hover {
    text-decoration: underline;
  }

  &:focus-visible {
    outline: 2px solid var(--brand-600);
    outline-offset: 2px;
  }
}

.ia-url-icon {
  flex: none;
  font-size: 14px;
  color: var(--ink-muted);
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
  padding: 14px 16px;

  & + & {
    border-top: 1px solid color-mix(in srgb, var(--line) 72%, transparent);
  }

  .motion-skeleton {
    border-radius: var(--radius-pill);
  }
}

.sk-lines {
  display: grid;
  flex: 1;
  gap: 6px;
}

.sk-l1 {
  height: 13px;
}

.sk-l2 {
  height: 11px;
}

.sk-cell {
  width: 12%;
  height: 12px;
}

/* ---------- 浮动面板(teleport 到 body 后仍带本组件的 scoped 哈希) ---------- */
.form-hint {
  width: 100%;
  margin-top: 4px;
  font-size: var(--text-sm);
  line-height: 1.5;
  color: var(--ink-muted);
}
</style>
