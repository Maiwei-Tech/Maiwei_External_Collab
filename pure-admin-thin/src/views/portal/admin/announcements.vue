<template>
  <div class="ann-page">
    <SectionCard title="公告列表" flush>
      <template #extra>
        <el-button class="studio-primary" :icon="IconPlus" @click="openCreate">
          新建公告
        </el-button>
      </template>

      <!-- 首次加载:同形状占位行(动效件 ⑥) -->
      <div
        v-if="loading && !rows.length"
        class="tbl-skeleton"
        aria-hidden="true"
      >
        <div v-for="i in 5" :key="i" class="sk-row">
          <span class="motion-skeleton sk-cell" style="width: 60px" />
          <span
            class="motion-skeleton sk-cell sk-grow"
            :style="{ maxWidth: `${36 + ((i * 17) % 30)}%` }"
          />
          <span class="motion-skeleton sk-cell" style="width: 56px" />
          <span class="motion-skeleton sk-cell" style="width: 120px" />
        </div>
      </div>
      <!-- 保存 / 删除后重新取数:旧表格置灰 + inert,等新数据 -->
      <div
        v-else
        :class="['tbl-wrap', { 'is-loading': loading }]"
        :inert="loading"
      >
        <el-table :data="rows" class="studio-table" style="width: 100%">
          <el-table-column prop="version" label="版本" width="120">
            <template #default="{ row }">
              <span v-if="row.version" class="cell-mono">{{
                row.version
              }}</span>
              <span v-else class="cell-dim">—</span>
            </template>
          </el-table-column>
          <el-table-column
            prop="title"
            label="标题"
            min-width="220"
            show-overflow-tooltip
          />
          <el-table-column label="状态" width="110">
            <template #default="{ row }">
              <StatusBadge :tone="STATUS_TONE[annStatus(row).type]">
                {{ annStatus(row).label }}
              </StatusBadge>
            </template>
          </el-table-column>
          <el-table-column label="定时发布" width="170">
            <template #default="{ row }">
              <span v-if="row.publish_at" class="cell-mono">
                {{ fmtTime(row.publish_at) }}
              </span>
              <span v-else class="cell-dim">立即</span>
            </template>
          </el-table-column>
          <el-table-column label="创建时间" width="170">
            <template #default="{ row }">
              <span class="cell-mono">{{ fmtTime(row.created_at) }}</span>
            </template>
          </el-table-column>
          <el-table-column label="操作" width="270" fixed="right">
            <template #default="{ row }">
              <span class="op-cell">
                <button
                  type="button"
                  class="link-btn"
                  @click="openPreview(row)"
                >
                  预览
                </button>
                <button type="button" class="link-btn" @click="openDetail(row)">
                  阅读情况
                </button>
                <button type="button" class="link-btn" @click="openEdit(row)">
                  编辑
                </button>
                <button
                  type="button"
                  class="link-btn is-danger"
                  @click="remove(row)"
                >
                  删除
                </button>
              </span>
            </template>
          </el-table-column>
          <template #empty>
            <EmptyState
              size="compact"
              icon="ri/notification-3-line"
              title="还没有公告"
              description="点右上角「新建公告」发布第一条。"
            />
          </template>
        </el-table>
      </div>
    </SectionCard>

    <!-- 新建 / 编辑(浮动面板,一页两段) -->
    <el-drawer
      v-model="dialogVisible"
      class="studio-drawer announcement-editor-drawer"
      size="1040px"
      append-to-body
      destroy-on-close
      @close="resetForm"
    >
      <template #header>
        <div class="panel-head">
          <h2>{{ form.id ? "编辑公告" : "新建公告" }}</h2>
        </div>
      </template>
      <el-form
        ref="formRef"
        :model="form"
        :rules="rules"
        label-position="top"
        class="edit-form"
      >
        <section class="form-sec">
          <h3 class="form-sec-title">内容</h3>
          <el-form-item label="标题" prop="title">
            <el-input
              v-model="form.title"
              maxlength="100"
              placeholder="如：6 月更新 / 新增毛利计算器"
            />
          </el-form-item>
          <el-form-item label="版本">
            <el-input
              v-model="form.version"
              maxlength="40"
              placeholder="可选，如 v1.4"
            />
          </el-form-item>
          <el-form-item
            label="公告正文 · Markdown"
            prop="content"
            class="markdown-field"
            @dragover.prevent
          >
            <div class="markdown-actions">
              <input
                ref="imageInput"
                type="file"
                accept="image/png,image/jpeg,image/gif,image/webp"
                multiple
                hidden
                @change="selectImages"
              />
              <el-button
                class="studio-ghost"
                :loading="uploading > 0"
                @click="imageInput?.click()"
              >
                上传图片
              </el-button>
              <el-button
                v-if="!form.content.trim()"
                class="studio-ghost"
                @click="form.content = announcementTemplate"
              >
                插入更新模板
              </el-button>
            </div>
            <MdEditor
              v-if="dialogVisible"
              :id="`announcement-editor-${editorSession}`"
              ref="editor"
              v-model="form.content"
              class="announcement-editor"
              :sanitize="localMarkdownImageHtml"
              :theme="isDark ? 'dark' : 'light'"
              :toolbars="announcementToolbars"
              :preview="!isNarrow"
              placeholder="先写更新摘要，再按新增、优化、修复分段；可粘贴或拖入截图。"
              no-highlight
              no-mermaid
              no-katex
              no-echarts
              no-prettier
              no-upload-img
              @on-upload-img="handleUploadImage"
              @drop="dropImages"
            />
            <div class="form-hint">
              支持标题、列表、链接、表格和图片；可直接粘贴或拖入截图，单张不超过
              10MB。
            </div>
          </el-form-item>
        </section>

        <section class="form-sec">
          <h3 class="form-sec-title">发布设置</h3>
          <el-form-item label="发布">
            <el-switch v-model="form.is_active" aria-label="发布" />
            <span class="form-hint inline"
              >关闭则保存为草稿，不会弹给用户。</span
            >
          </el-form-item>
          <el-form-item label="定时">
            <el-date-picker
              v-model="form.publish_at"
              type="datetime"
              placeholder="留空 = 立即发布"
              value-format="YYYY-MM-DDTHH:mm:ss"
              format="YYYY-MM-DD HH:mm"
              :clearable="true"
              class="full-width"
            />
            <div class="form-hint">
              留空则立即发布；设为将来时间则到点前用户看不到。可随时改或清空。
            </div>
          </el-form-item>
        </section>
      </el-form>
      <template #footer>
        <el-button
          class="studio-ghost"
          :disabled="!form.content.trim() || uploading > 0"
          @click="openPreview(form)"
        >
          预览公告
        </el-button>
        <el-button class="studio-ghost" @click="dialogVisible = false">
          取消
        </el-button>
        <el-button
          class="studio-primary"
          :loading="saving"
          :disabled="uploading > 0"
          @click="submit"
        >
          {{ form.id ? "保存" : form.is_active ? "发布" : "保存草稿" }}
        </el-button>
      </template>
    </el-drawer>

    <AnnouncementDialog
      v-if="previewAnnouncement"
      v-model="previewVisible"
      :announcement="previewAnnouncement"
      preview
    />

    <!-- 阅读情况(只读浮动面板) -->
    <el-drawer
      v-model="detailVisible"
      class="studio-drawer"
      size="560px"
      append-to-body
    >
      <template #header>
        <div class="panel-head">
          <h2>阅读情况</h2>
          <p>{{ detailTitle }}</p>
        </div>
      </template>
      <div v-if="detailLoading || !detail" class="rd" aria-hidden="true">
        <span class="motion-skeleton sk-metrics" />
        <span class="motion-skeleton sk-seg" />
        <span
          v-for="i in 5"
          :key="i"
          class="motion-skeleton sk-line"
          :style="{ width: `${50 + ((i * 13) % 40)}%` }"
        />
      </div>
      <div v-else class="rd">
        <MetricGrid plain>
          <MetricCard label="应读" :value="detail.total" />
          <MetricCard label="已读" :value="detail.read_count" />
          <MetricCard
            label="未读"
            :value="detail.unread_count"
            :tone="detail.unread_count ? 'warning' : 'default'"
          />
        </MetricGrid>

        <SegmentedControl
          v-model="detailTab"
          :options="[
            { label: '未读', value: 'unread', count: detail.unread_count },
            { label: '已读', value: 'read', count: detail.read_count }
          ]"
          aria-label="阅读状态"
        />

        <Transition name="motion-swap" mode="out-in">
          <div v-if="detailTab === 'unread'" key="unread">
            <EmptyState
              v-if="!detail.unread.length"
              size="compact"
              icon="ph/check-circle"
              title="全部已读"
            />
            <el-table v-else :data="detail.unread" class="studio-table">
              <el-table-column type="index" label="#" width="50" />
              <el-table-column prop="full_name" label="姓名" min-width="140">
                <template #default="{ row }">
                  {{ row.full_name || row.username }}
                </template>
              </el-table-column>
              <el-table-column prop="username" label="账号" min-width="120">
                <template #default="{ row }">
                  <span class="cell-mono">{{ row.username }}</span>
                </template>
              </el-table-column>
            </el-table>
          </div>
          <div v-else key="read">
            <EmptyState
              v-if="!detail.read.length"
              size="compact"
              icon="ri/eye-line"
              title="还没有人阅读"
            />
            <el-table v-else :data="detail.read" class="studio-table">
              <el-table-column type="index" label="#" width="50" />
              <el-table-column prop="full_name" label="姓名" min-width="120">
                <template #default="{ row }">
                  {{ row.full_name || row.username }}
                </template>
              </el-table-column>
              <el-table-column prop="username" label="账号" min-width="110">
                <template #default="{ row }">
                  <span class="cell-mono">{{ row.username }}</span>
                </template>
              </el-table-column>
              <el-table-column label="阅读时间" width="170">
                <template #default="{ row }">
                  <span class="cell-mono">{{ fmtTime(row.read_at) }}</span>
                </template>
              </el-table-column>
            </el-table>
          </div>
        </Transition>
      </div>
    </el-drawer>
  </div>
</template>

<script setup lang="ts">
import { defineAsyncComponent, ref, reactive, onMounted } from "vue";
import { ElMessage, ElMessageBox, type FormInstance } from "element-plus";
import { MdEditor, type ExposeParam } from "md-editor-v3";
import { usePublicMarkdownImages } from "@/composables/usePublicMarkdownImages";
import "md-editor-v3/lib/style.css";
import { useDark } from "@pureadmin/utils";
import { useMediaQuery } from "@vueuse/core";
import {
  announcementTemplate,
  announcementToolbars
} from "@/components/ReleaseAnnouncement/markdown";
import {
  listAnnouncements,
  createAnnouncement,
  updateAnnouncement,
  deleteAnnouncement,
  getAnnouncementReads,
  uploadAnnouncementImage,
  type Announcement,
  type AnnouncementReads
} from "@/api/portal";
import { useRenderIcon } from "@/components/ReIcon/src/hooks";
import SectionCard from "@/components/portal/SectionCard.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import MetricGrid from "@/components/portal/MetricGrid.vue";
import MetricCard from "@/components/portal/MetricCard.vue";
import SegmentedControl from "@/components/portal/SegmentedControl.vue";

defineOptions({ name: "PortalAdminAnnouncements" });

const AnnouncementDialog = defineAsyncComponent(
  () => import("@/components/ReleaseAnnouncement/AnnouncementDialog.vue")
);
const { isDark } = useDark();
const isNarrow = useMediaQuery("(max-width: 768px)");
const editor = ref<ExposeParam>();
const imageInput = ref<HTMLInputElement>();
const editorSession = ref(0);
const uploading = ref(0);
const previewVisible = ref(false);
const previewAnnouncement = ref<Partial<Announcement> | null>(null);

function openPreview(announcement: Partial<Announcement>) {
  previewAnnouncement.value = { ...announcement };
  previewVisible.value = true;
}

async function handleUploadImage(
  files: File[],
  callback: (urls: string[]) => void
) {
  const session = editorSession.value;
  const urls: string[] = [];
  uploading.value++;
  try {
    for (const file of files) {
      if (session !== editorSession.value) break;
      try {
        const res = await uploadAnnouncementImage(file);
        urls.push(res.url);
      } catch (error: any) {
        if (session === editorSession.value) {
          ElMessage.error(
            `图片上传失败：${error?.response?.data?.detail ?? error?.message ?? "请重试"}`
          );
        }
      }
    }
    if (session === editorSession.value) callback(urls);
  } finally {
    if (session === editorSession.value) uploading.value--;
  }
}

async function selectImages(event: Event) {
  const input = event.target as HTMLInputElement;
  const files = Array.from(input.files || []);
  input.value = "";
  if (!files.length) return;
  await handleUploadImage(files, insertImageUrls);
}

function dropImages(event: DragEvent) {
  const files = Array.from(event.dataTransfer?.files || []);
  if (!files.length) return;
  event.preventDefault();
  void handleUploadImage(files, insertImageUrls);
}

function insertImageUrls(urls: string[]) {
  if (!urls.length) return;
  editor.value?.insert(() => ({
    targetValue: `\n\n${urls.map(url => `![公告配图](${url})`).join("\n")}\n`,
    select: false,
    deviationStart: 0,
    deviationEnd: 0
  }));
}

// el-button 的 :icon 要组件;在这里建一次,别在模板里每次渲染都新建
const IconPlus = useRenderIcon("ph/plus");

// annStatus 的 type(沿用 el-tag 的取值)→ StatusBadge 的 tone
const STATUS_TONE = {
  success: "success",
  warning: "warning",
  info: "neutral"
} as const;

const rows = ref<Announcement[]>([]);
const loading = ref(false);
const dialogVisible = ref(false);
const saving = ref(false);
const formRef = ref<FormInstance>();

const form = reactive({
  id: 0,
  title: "",
  version: "",
  content: "",
  is_active: true,
  publish_at: "" as string // 空=立即发布
});
const localMarkdownImageHtml = usePublicMarkdownImages(() => form.content, () => editor.value?.rerender());

const rules = {
  title: [{ required: true, message: "请输入标题", trigger: "blur" }],
  content: [{ required: true, message: "请输入内容", trigger: "blur" }]
};

function fmtTime(s?: string | null): string {
  if (!s) return "—";
  try {
    return new Date(s).toLocaleString("zh-CN", { hour12: false });
  } catch {
    return s;
  }
}

// 派生状态:草稿 / 待发布(定时未到) / 已发布
function annStatus(row: Announcement): {
  label: string;
  type: "success" | "info" | "warning";
  at?: string | null;
} {
  if (!row.is_active) return { label: "草稿", type: "info" };
  if (row.publish_at && new Date(row.publish_at).getTime() > Date.now())
    return { label: "待发布", type: "warning", at: row.publish_at };
  return { label: "已发布", type: "success" };
}

async function load() {
  loading.value = true;
  try {
    const res: any = await listAnnouncements();
    rows.value = res.data ?? res ?? [];
  } catch {
    ElMessage.error("加载公告失败");
  } finally {
    loading.value = false;
  }
}

function resetForm() {
  editorSession.value++;
  uploading.value = 0;
  form.id = 0;
  form.title = "";
  form.version = "";
  form.content = "";
  form.is_active = true;
  form.publish_at = "";
  formRef.value?.clearValidate();
}

function openCreate() {
  resetForm();
  dialogVisible.value = true;
}

function openEdit(row: Announcement) {
  resetForm();
  form.id = row.id;
  form.title = row.title;
  form.version = row.version || "";
  form.content = row.content;
  form.is_active = row.is_active;
  form.publish_at = row.publish_at ? row.publish_at.slice(0, 19) : "";
  dialogVisible.value = true;
}

async function submit() {
  if (!formRef.value || saving.value || uploading.value) return;
  if (!(await formRef.value.validate().catch(() => false))) return;
  saving.value = true;
  try {
    const payload = {
      title: form.title,
      version: form.version || null,
      content: form.content,
      is_active: form.is_active,
      publish_at: form.publish_at || null
    };
    if (form.id) {
      await updateAnnouncement(form.id, payload);
      ElMessage.success("已保存");
    } else {
      await createAnnouncement(payload);
      ElMessage.success(form.is_active ? "已发布" : "已保存草稿");
    }
    dialogVisible.value = false;
    await load();
  } catch (e: any) {
    ElMessage.error(e?.message || "保存失败");
  } finally {
    saving.value = false;
  }
}

// —— 阅读情况详情 ——
const detailVisible = ref(false);
const detailLoading = ref(false);
const detailTitle = ref("");
const detailTab = ref<"unread" | "read">("unread");
const detail = ref<AnnouncementReads | null>(null);

async function openDetail(row: Announcement) {
  detailTitle.value = row.title;
  detailTab.value = "unread";
  detail.value = null;
  detailVisible.value = true;
  detailLoading.value = true;
  try {
    const res: any = await getAnnouncementReads(row.id);
    detail.value = (res.data ?? res) as AnnouncementReads;
  } catch {
    ElMessage.error("加载阅读情况失败");
    detailVisible.value = false;
  } finally {
    detailLoading.value = false;
  }
}

async function remove(row: Announcement) {
  try {
    await ElMessageBox.confirm(`确定删除公告「${row.title}」?`, "提示", {
      type: "warning"
    });
    await deleteAnnouncement(row.id);
    ElMessage.success("已删除");
    await load();
  } catch (e: any) {
    if (e !== "cancel") ElMessage.error(e?.message || "删除失败");
  }
}

onMounted(load);
</script>

<style scoped lang="scss">
@use "@/components/ReleaseAnnouncement/markdown" as announcement;
/* ============================================================
 * 发布公告 · 列表 / 管理页(STYLE.md §4.2),挂在「公告 / 消息」页的分段控件下
 *   SectionCard flush + studio-table → 新建 / 编辑、阅读情况都用浮动面板
 * ============================================================ */

/* ---------- 列表:SectionCard flush + studio-table ---------- */
.tbl-wrap {
  transition: opacity var(--motion-fast) var(--ease-out);

  &.is-loading {
    opacity: 0.55;
  }

  /* el-table 的空态容器默认 50% 宽 + 60px 行高,会把 EmptyState 挤窄、撑高 */
  :deep(.el-table__empty-text) {
    width: 100%;
    line-height: normal;
  }
}

.cell-mono {
  font-family: var(--font-mono);
  font-size: var(--text-sm);
  font-variant-numeric: tabular-nums;
  color: var(--ink-muted);
}

.cell-dim {
  color: var(--ink-muted);
}

.op-cell {
  display: inline-flex;
  flex-wrap: wrap;
  gap: 2px;
  align-items: center;
}

/* 行尾操作:中性文字按钮,和店铺 / 员工页一致;品牌蓝不给行内操作,删除只在悬停时变红 */
.link-btn {
  padding: 4px 6px;
  font-family: inherit;
  font-size: var(--text-sm);
  font-weight: 500;
  color: var(--ink-muted);
  white-space: nowrap;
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

/* 首次加载占位行 */
.tbl-skeleton {
  padding: 4px 0 8px;
  border-top: 1px solid color-mix(in srgb, var(--line) 72%, transparent);
}

.sk-row {
  display: flex;
  gap: 16px;
  align-items: center;
  padding: 14px 16px;

  & + & {
    border-top: 1px solid color-mix(in srgb, var(--line) 72%, transparent);
  }
}

.sk-cell {
  flex: none;
  height: 13px;
  border-radius: var(--radius-md);
}

.sk-grow {
  flex: 1 1 auto;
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
    overflow-wrap: anywhere;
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
  width: 100%;
  margin-top: 4px;
  font-size: var(--text-reading);
  line-height: 1.5;
  color: var(--ink-muted);

  &.inline {
    width: auto;
    margin: 0 0 0 10px;
  }

  code {
    padding: 0 4px;
    font-family: var(--font-mono);
    color: var(--ink-body);
    background: var(--surface-sunken);
    border-radius: var(--radius-md);
  }
}

.full-width {
  width: 100%;
}

.markdown-field :deep(.el-form-item__content) {
  min-width: 0;
}

.markdown-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  width: 100%;
  margin-bottom: 10px;

  .el-button + .el-button {
    margin-left: 0;
  }
}

.announcement-editor {
  --md-bk-color: var(--surface-panel);
  --md-color: var(--ink-body);
  --md-border-color: var(--line);

  width: 100%;
  height: clamp(360px, 48vh, 560px);
  font-family: var(--font-sans);
  border-radius: var(--radius-control);

  :deep(.cm-content) {
    font-size: var(--text-base);
    line-height: 1.7;
  }

  :deep(.md-editor-preview) {
    @include announcement.content;
  }

  :deep(.md-editor-toolbar-wrapper) {
    flex-wrap: wrap;
  }
}

/* 阅读情况 */
.rd {
  display: grid;
  gap: 16px;
}

.sk-metrics {
  height: 64px;
}

.sk-seg {
  width: 180px;
  height: 36px;
}

.sk-line {
  height: 13px;
  border-radius: var(--radius-md);
}
</style>
