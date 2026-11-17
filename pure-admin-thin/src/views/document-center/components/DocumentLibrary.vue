<script setup lang="ts">
import { computed, reactive, ref } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import {
  createDocument,
  deleteDocument,
  updateDocument,
  type DocumentItem,
  type DocType,
  type WorkflowNode
} from "@/api/documents";
import EmptyState from "@/components/portal/EmptyState.vue";
import { detectDocType, docTypeMeta } from "../logic/docType";

defineOptions({ name: "DocumentLibrary" });

const props = defineProps<{
  list: DocumentItem[];
  loading: boolean;
  isAdmin: boolean;
  nodes: WorkflowNode[];
}>();

const emit = defineEmits<{ reload: [] }>();

const search = ref("");
const activeCategory = ref("全部");
const activeType = ref<"全部" | DocType>("全部");

function categoryOf(document: DocumentItem): string {
  return document.category || "未分类";
}

const categories = computed(() => {
  const seen = new Set<string>();
  for (const document of props.list) seen.add(categoryOf(document));
  return ["全部", ...Array.from(seen)];
});

const typesPresent = computed(() => {
  const seen = new Set<DocType>();
  for (const document of props.list) seen.add(document.doc_type);
  return Array.from(seen);
});

const filtered = computed(() => {
  const keyword = search.value.trim().toLowerCase();
  return props.list.filter(document => {
    const category = categoryOf(document);
    if (activeCategory.value !== "全部" && category !== activeCategory.value)
      return false;
    if (activeType.value !== "全部" && document.doc_type !== activeType.value)
      return false;
    if (keyword) {
      const haystack =
        `${document.title} ${document.url} ${document.description ?? ""} ${category}`.toLowerCase();
      if (!haystack.includes(keyword)) return false;
    }
    return true;
  });
});

const hasFilter = computed(
  () =>
    activeCategory.value !== "全部" ||
    activeType.value !== "全部" ||
    search.value.trim() !== ""
);

const associationMap = computed(() => {
  const map = new Map<number, string[]>();
  const nodes = [...props.nodes].sort(
    (a, b) => (a.sort ?? 0) - (b.sort ?? 0) || a.id - b.id
  );
  for (const node of nodes) {
    for (const document of node.documents ?? []) {
      const titles = map.get(document.id) ?? [];
      if (!titles.includes(node.title)) titles.push(node.title);
      map.set(document.id, titles);
    }
  }
  return map;
});

function relatedNodeTitles(documentId: number): string[] {
  return associationMap.value.get(documentId) ?? [];
}

function hostOf(url: string): string {
  try {
    return new URL(url).hostname;
  } catch {
    return url;
  }
}

function openExternal(url: string) {
  window.open(url, "_blank", "noopener");
}

const drawerVisible = ref(false);
const editingId = ref<number | null>(null);
const submitLoading = ref(false);
const form = reactive({
  title: "",
  url: "",
  category: "",
  description: "",
  sort: 0
});

const previewType = computed(() => detectDocType(form.url || ""));

function openCreate() {
  editingId.value = null;
  Object.assign(form, {
    title: "",
    url: "",
    category: "",
    description: "",
    sort: 0
  });
  drawerVisible.value = true;
}

function openEdit(row: DocumentItem) {
  editingId.value = row.id;
  Object.assign(form, {
    title: row.title,
    url: row.url,
    category: categoryOf(row) === "未分类" ? "" : categoryOf(row),
    description: row.description ?? "",
    sort: row.sort ?? 0
  });
  drawerVisible.value = true;
}

async function submit() {
  const title = form.title.trim();
  const url = form.url.trim();
  if (!title) {
    ElMessage.warning("标题必填");
    return;
  }
  if (!/^https?:\/\//i.test(url)) {
    ElMessage.warning("链接需以 http:// 或 https:// 开头");
    return;
  }
  submitLoading.value = true;
  try {
    const payload = {
      title,
      url,
      category: form.category.trim(),
      description: form.description.trim() || null,
      sort: form.sort || 0
    };
    if (editingId.value == null) {
      await createDocument(payload);
      ElMessage.success("已收录");
    } else {
      await updateDocument(editingId.value, payload);
      ElMessage.success("已更新");
    }
    drawerVisible.value = false;
    emit("reload");
  } catch (error: any) {
    ElMessage.error(error?.response?.data?.detail || "保存失败");
  } finally {
    submitLoading.value = false;
  }
}

async function remove(row: DocumentItem) {
  try {
    await ElMessageBox.confirm(`确定删除「${row.title}」?`, "提示", {
      type: "warning"
    });
    await deleteDocument(row.id);
    ElMessage.success("已删除");
    emit("reload");
  } catch (error: any) {
    if (error !== "cancel")
      ElMessage.error(error?.response?.data?.detail || "删除失败");
  }
}
</script>

<template>
  <div v-loading="loading" class="dc-library">
    <div class="dc-bar">
      <div class="dc-head">
        <h3 class="dc-title">资料库</h3>
        <span class="dc-count">
          {{ list.length }} 篇 · {{ categories.length - 1 }} 个分类
        </span>
      </div>
      <button v-if="isAdmin" type="button" class="dc-add" @click="openCreate">
        <IconifyIconOffline icon="ph/plus" /> 收录文档
      </button>
    </div>

    <div class="dc-filters">
      <div class="dc-pills">
        <button
          v-for="category in categories"
          :key="category"
          type="button"
          class="dc-pill"
          :class="{ active: activeCategory === category }"
          @click="activeCategory = category"
        >
          {{ category }}
        </button>
      </div>
      <div class="dc-filters-2">
        <div v-if="typesPresent.length > 1" class="dc-types">
          <button
            type="button"
            class="dc-type-chip"
            :class="{ active: activeType === '全部' }"
            @click="activeType = '全部'"
          >
            全部类型
          </button>
          <button
            v-for="type in typesPresent"
            :key="type"
            type="button"
            class="dc-type-chip"
            :class="{ active: activeType === type }"
            @click="activeType = type"
          >
            <IconifyIconOffline :icon="docTypeMeta(type).icon" />
            {{ docTypeMeta(type).label }}
          </button>
        </div>
        <label class="dc-search">
          <IconifyIconOffline icon="ph/magnifying-glass" />
          <input
            v-model="search"
            type="text"
            placeholder="搜标题 / 分类 / 链接"
            spellcheck="false"
          />
        </label>
      </div>
    </div>

    <EmptyState
      v-if="!loading && filtered.length === 0"
      icon="ph/folder-open"
      :title="hasFilter ? '没有匹配的文档' : '还没有收录任何文档'"
      :description="
        hasFilter
          ? '换个分类 / 类型 / 关键词试试'
          : isAdmin
            ? '点「收录文档」把飞书云文档加进来'
            : '稍后管理员会陆续收录'
      "
    >
      <button
        v-if="isAdmin && !hasFilter"
        type="button"
        class="dc-add"
        @click="openCreate"
      >
        <IconifyIconOffline icon="ph/plus" /> 收录第一个文档
      </button>
    </EmptyState>

    <div v-else class="dc-grid">
      <div
        v-for="document in filtered"
        :key="document.id"
        class="dc-card"
        @click="openExternal(document.url)"
      >
        <div class="dc-card-top">
          <span class="dc-badge">
            <IconifyIconOffline :icon="docTypeMeta(document.doc_type).icon" />
            {{ docTypeMeta(document.doc_type).label }}
          </span>
          <span class="dc-cat">{{ categoryOf(document) }}</span>
        </div>
        <div class="dc-card-title">{{ document.title }}</div>
        <p v-if="document.description" class="dc-card-desc">
          {{ document.description }}
        </p>
        <div v-if="relatedNodeTitles(document.id).length" class="dc-related">
          <span class="dc-related-label">关联:</span>
          <span
            v-for="title in relatedNodeTitles(document.id)"
            :key="title"
            class="dc-node-chip"
          >
            {{ title }}
          </span>
        </div>
        <div class="dc-card-foot">
          <span class="dc-host">
            <IconifyIconOffline icon="ph/link" /> {{ hostOf(document.url) }}
          </span>
          <div v-if="isAdmin" class="dc-actions" @click.stop>
            <button type="button" title="编辑" @click="openEdit(document)">
              <IconifyIconOffline icon="ph/pencil-simple" />
            </button>
            <button
              type="button"
              title="删除"
              class="danger"
              @click="remove(document)"
            >
              <IconifyIconOffline icon="ph/trash" />
            </button>
          </div>
        </div>
      </div>
    </div>

    <el-drawer
      v-model="drawerVisible"
      :title="editingId == null ? '收录文档' : '编辑文档'"
      direction="rtl"
      size="min(460px, 100vw)"
    >
      <el-form :model="form" label-position="top" class="dc-form">
        <el-form-item label="标题" required>
          <el-input
            v-model="form.title"
            maxlength="200"
            placeholder="文档标题"
          />
        </el-form-item>
        <el-form-item label="飞书文档链接" required>
          <el-input
            v-model="form.url"
            type="textarea"
            :rows="2"
            placeholder="https://example.invalid/demo-document"
          />
          <div class="dc-preview">
            识别类型:
            <span class="dc-badge">
              <IconifyIconOffline :icon="docTypeMeta(previewType).icon" />
              {{ docTypeMeta(previewType).label }}
            </span>
          </div>
        </el-form-item>
        <el-form-item label="分类">
          <el-select
            v-model="form.category"
            class="dc-w-full"
            placeholder="选已有或输入新分类(空 = 未分类)"
            filterable
            allow-create
            default-first-option
            clearable
          >
            <el-option
              v-for="category in categories.filter(item => item !== '全部')"
              :key="category"
              :label="category"
              :value="category === '未分类' ? '' : category"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="说明(可选)">
          <el-input
            v-model="form.description"
            type="textarea"
            :rows="2"
            maxlength="500"
            placeholder="一句话说明这是什么文档"
          />
        </el-form-item>
        <el-form-item label="排序(小在前)">
          <el-input-number
            v-model="form.sort"
            :min="0"
            :step="1"
            :controls="false"
          />
        </el-form-item>
      </el-form>

      <template #footer>
        <div class="dc-drawer-foot">
          <el-button @click="drawerVisible = false">取消</el-button>
          <el-button type="primary" :loading="submitLoading" @click="submit">
            {{ editingId == null ? "收录" : "保存" }}
          </el-button>
        </div>
      </template>
    </el-drawer>
  </div>
</template>

<style scoped lang="scss">
.dc-library {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.dc-bar {
  display: flex;
  flex-wrap: wrap;
  gap: 10px 16px;
  align-items: center;
  justify-content: space-between;
}

.dc-head {
  display: flex;
  gap: 12px;
  align-items: baseline;
}

.dc-title {
  margin: 0;
  color: var(--ink-strong);
  font-size: var(--text-lg);
  font-weight: 700;
}

.dc-count {
  color: var(--ink-faint);
  font-size: var(--text-sm);
  font-variant-numeric: tabular-nums;
}

.dc-add {
  display: inline-flex;
  gap: 5px;
  align-items: center;
  min-height: 34px;
  padding: 6px 16px;
  color: var(--ink-0);
  font-size: var(--text-sm);
  font-weight: 600;
  cursor: pointer;
  background: var(--brand-600);
  border: 1px solid var(--brand-600);
  border-radius: var(--radius-lg);
  transition: background 0.16s;

  &:hover {
    background: color-mix(in srgb, var(--brand-600) 88%, var(--ink-strong));
  }
}

.dc-filters {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 12px 14px;
  background: var(--surface-sunken);
  border: 1px solid var(--line);
  border-radius: var(--radius-lg);
}

.dc-pills,
.dc-types {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.dc-pill,
.dc-type-chip {
  display: inline-flex;
  gap: 4px;
  align-items: center;
  min-height: 32px;
  padding: 4px 12px;
  color: var(--ink-body);
  font-size: var(--text-sm);
  font-weight: 600;
  cursor: pointer;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-lg);
  transition:
    color 0.16s,
    background 0.16s,
    border-color 0.16s;

  &:hover {
    border-color: color-mix(in srgb, var(--brand-600) 36%, var(--line));
  }

  &.active {
    color: var(--ink-0);
    background: var(--brand-600);
    border-color: var(--brand-600);
  }
}

.dc-type-chip {
  color: var(--ink-muted);
  background: transparent;

  &.active {
    color: var(--brand-600);
    background: color-mix(in srgb, var(--brand-600) 8%, var(--surface-panel));
    border-color: var(--brand-600);
  }
}

.dc-filters-2 {
  display: flex;
  flex-wrap: wrap;
  gap: 10px 16px;
  align-items: center;
  justify-content: space-between;
}

.dc-search {
  display: inline-flex;
  gap: 6px;
  align-items: center;
  min-width: min(260px, 100%);
  height: 34px;
  padding: 0 12px;
  color: var(--ink-faint);
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-lg);

  &:focus-within {
    border-color: var(--brand-600);
  }

  input {
    width: 100%;
    color: var(--ink-strong);
    font-size: var(--text-base);
    background: transparent;
    border: 0;
    outline: none;
  }
}

.dc-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(280px, 1fr));
  gap: 12px;
}

.dc-card {
  display: flex;
  flex-direction: column;
  gap: 8px;
  min-width: 0;
  padding: 14px 16px;
  cursor: pointer;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-lg);
  transition:
    border-color 0.16s,
    box-shadow 0.16s,
    transform 0.16s;

  &:hover {
    border-color: color-mix(in srgb, var(--brand-600) 40%, var(--line));
    box-shadow: 0 4px 16px color-mix(in srgb, var(--ink-900) 9%, transparent);
    transform: translateY(-2px);
  }
}

.dc-card-top,
.dc-card-foot {
  display: flex;
  gap: 8px;
  align-items: center;
  justify-content: space-between;
  min-width: 0;
}

.dc-badge,
.dc-node-chip {
  display: inline-flex;
  gap: 4px;
  align-items: center;
  min-height: 24px;
  padding: 2px 8px;
  color: var(--ink-body);
  font-size: var(--text-sm);
  font-weight: 600;
  background: var(--surface-sunken);
  border-radius: var(--radius-lg);

  :deep(svg) {
    color: var(--brand-600);
  }
}

.dc-cat {
  overflow: hidden;
  color: var(--ink-faint);
  font-size: var(--text-sm);
  white-space: nowrap;
  text-overflow: ellipsis;
}

.dc-card-title {
  display: -webkit-box;
  overflow: hidden;
  color: var(--ink-strong);
  font-size: var(--text-md);
  font-weight: 600;
  line-height: 1.35;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
}

.dc-card-desc {
  display: -webkit-box;
  margin: 0;
  overflow: hidden;
  color: var(--ink-muted);
  font-size: var(--text-base);
  line-height: 1.5;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
}

.dc-related {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  align-items: center;
}

.dc-related-label {
  color: var(--ink-faint);
  font-size: var(--text-sm);
}

.dc-host {
  display: inline-flex;
  gap: 4px;
  align-items: center;
  min-width: 0;
  overflow: hidden;
  color: var(--ink-ghost);
  font-family: var(--font-mono);
  font-size: var(--text-sm);
  white-space: nowrap;
  text-overflow: ellipsis;
}

.dc-actions {
  display: inline-flex;
  flex: 0 0 auto;
  gap: 4px;

  button {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 30px;
    height: 30px;
    color: var(--ink-muted);
    cursor: pointer;
    background: var(--surface-panel);
    border: 1px solid var(--line);
    border-radius: var(--radius-lg);
    transition:
      color 0.16s,
      border-color 0.16s;

    &:hover {
      color: var(--brand-600);
      border-color: color-mix(in srgb, var(--brand-600) 36%, var(--line));
    }

    &.danger:hover {
      color: var(--danger);
      border-color: color-mix(in srgb, var(--danger) 36%, var(--line));
    }
  }
}

.dc-form {
  :deep(.el-form-item__label) {
    color: var(--ink-muted);
    font-weight: 600;
  }

  :deep(.el-input__inner),
  :deep(.el-textarea__inner) {
    font-size: var(--text-base);
  }
}

.dc-w-full {
  width: 100%;
}

.dc-preview {
  display: flex;
  gap: 6px;
  align-items: center;
  margin-top: 6px;
  color: var(--ink-faint);
  font-size: var(--text-sm);
}

.dc-drawer-foot {
  display: flex;
  gap: 10px;
  justify-content: flex-end;
}

@media (max-width: 640px) {
  .dc-filters-2,
  .dc-search {
    width: 100%;
  }

  .dc-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
