<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { MdPreview, type ExposePreviewParam } from "md-editor-v3";
import { usePublicMarkdownImages } from "@/composables/usePublicMarkdownImages";
import "md-editor-v3/lib/preview.css";
import { useDark } from "@pureadmin/utils";
import EmptyState from "@/components/portal/EmptyState.vue";
import type {
  WorkflowDocumentRef,
  WorkflowNode,
  WorkflowNodeLink
} from "@/api/documents";
import { docTypeMeta } from "../logic/docType";
import { linkTypeMeta, openGuideLink } from "../logic/workflow";

defineOptions({ name: "WorkflowMap" });

const props = defineProps<{
  nodes: WorkflowNode[];
  loading: boolean;
}>();

const emit = defineEmits<{
  "active-node-change": [node: WorkflowNode | null];
}>();

const activeNodeId = ref<number | null>(null);

const sortedNodes = computed(() =>
  [...props.nodes].sort((a, b) => (a.sort ?? 0) - (b.sort ?? 0) || a.id - b.id)
);

watch(
  sortedNodes,
  nodes => {
    if (!nodes.length) {
      activeNodeId.value = null;
      return;
    }
    if (!nodes.some(node => node.id === activeNodeId.value)) {
      activeNodeId.value = nodes[0].id;
    }
  },
  { immediate: true }
);

const activeNode = computed(
  () =>
    sortedNodes.value.find(node => node.id === activeNodeId.value) ??
    sortedNodes.value[0] ??
    null
);

watch(
  activeNode,
  node => {
    emit("active-node-change", node);
  },
  { immediate: true }
);

const activeNodeIndex = computed(() => {
  const index = sortedNodes.value.findIndex(
    node => node.id === activeNode.value?.id
  );
  return index >= 0 ? index + 1 : 0;
});

const activeLinks = computed(() => sortLinks(activeNode.value?.links ?? []));

const activeDocuments = computed(() =>
  sortDocuments(activeNode.value?.documents ?? [])
);

const { isDark } = useDark();

const activeMarkdown = computed(
  () => activeNode.value?.content_markdown?.trim() ?? ""
);
const preview = ref<ExposePreviewParam>();
const localMarkdownImageHtml = usePublicMarkdownImages(() => activeMarkdown.value, () => preview.value?.rerender());

function sortLinks(links: WorkflowNodeLink[]): WorkflowNodeLink[] {
  return [...links].sort(
    (a, b) =>
      Number(b.is_primary) - Number(a.is_primary) ||
      (a.sort ?? 0) - (b.sort ?? 0) ||
      a.id - b.id
  );
}

function sortDocuments(
  documents: WorkflowDocumentRef[]
): WorkflowDocumentRef[] {
  return [...documents].sort(
    (a, b) => (a.sort ?? 0) - (b.sort ?? 0) || a.id - b.id
  );
}
</script>

<template>
  <div v-loading="loading" class="workflow-map">
    <EmptyState
      v-if="!loading && sortedNodes.length === 0"
      icon="ph/info"
      title="暂无流程节点"
      description="管理员配置流程后，这里会显示自动化全链路说明"
    />

    <template v-else-if="sortedNodes.length">
      <div class="workflow-shell">
        <nav class="workflow-track" aria-label="自动化流程节点">
          <div class="track-sticky">
            <button
              v-for="(node, index) in sortedNodes"
              :key="node.id"
              type="button"
              class="track-step"
              :class="{ active: activeNode?.id === node.id }"
              @click="activeNodeId = node.id"
            >
              <span class="track-index">{{ index + 1 }}</span>
              <span class="track-main">
                <strong>{{ node.title }}</strong>
              </span>
            </button>
          </div>
        </nav>

        <section v-if="activeNode" class="workflow-reader">
          <header class="reader-head">
            <span class="reader-index">{{ activeNodeIndex }}</span>
            <h3>{{ activeNode.title }}</h3>
          </header>

          <MdPreview
            ref="preview"
            v-if="activeMarkdown"
            :model-value="activeMarkdown"
            :sanitize="localMarkdownImageHtml"
            :theme="isDark ? 'dark' : 'light'"
            class="markdown-content"
            no-highlight
            no-mermaid
            no-katex
          />
          <p v-else class="detail-empty">暂无节点说明</p>
        </section>

        <aside v-if="activeNode" class="workflow-sidecar">
          <div class="sidecar-sticky">
            <section class="detail-section">
              <div class="section-title">
                <IconifyIconOffline icon="ph/link" />
                <span>入口链接</span>
              </div>
              <div v-if="activeLinks.length" class="link-list">
                <button
                  v-for="link in activeLinks"
                  :key="link.id"
                  type="button"
                  class="link-row"
                  :disabled="!link.url"
                  @click="openGuideLink(link.url)"
                >
                  <IconifyIconOffline
                    :icon="linkTypeMeta(link.link_type).icon"
                  />
                  <span class="link-main">
                    <strong>{{ link.label }}</strong>
                    <small v-if="link.description">{{
                      link.description
                    }}</small>
                  </span>
                  <span class="link-kind">
                    {{ linkTypeMeta(link.link_type).label }}
                  </span>
                  <IconifyIconOffline icon="ph/arrow-square-out" />
                </button>
              </div>
              <p v-else class="detail-empty">暂无入口链接</p>
            </section>

            <section class="detail-section">
              <div class="section-title">
                <IconifyIconOffline icon="ph/file-doc" />
                <span>相关资料</span>
              </div>
              <div v-if="activeDocuments.length" class="doc-list">
                <button
                  v-for="document in activeDocuments"
                  :key="document.id"
                  type="button"
                  class="doc-row"
                  @click="openGuideLink(document.url)"
                >
                  <IconifyIconOffline
                    :icon="docTypeMeta(document.doc_type).icon"
                  />
                  <span>{{ document.title }}</span>
                  <small>{{ docTypeMeta(document.doc_type).label }}</small>
                </button>
              </div>
              <p v-else class="detail-empty">暂无关联资料</p>
            </section>
          </div>
        </aside>
      </div>
    </template>
  </div>
</template>

<style scoped lang="scss">
.workflow-map {
  min-height: 160px;
}

.workflow-shell {
  display: grid;
  grid-template-columns: minmax(220px, 260px) minmax(0, 1fr) minmax(
      280px,
      320px
    );
  align-items: stretch;
  min-width: 0;
  min-height: 560px;
  // clip(不是 hidden):裁掉圆角外的内容,但不把自己变成滚动容器,
  // 让下面 .track-sticky / .sidecar-sticky 的吸顶锚到布局的 .el-scrollbar__wrap。
  overflow: clip;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-lg);
}

.workflow-track {
  // 同理用 clip:左栏外壳撑满卡片高度(保住满高分隔线),但不拦截内层吸顶。
  overflow: clip;
  border-right: 1px solid var(--line);
}

// 左右栏外壳跟随 grid 撑满卡片高度;真正「悬浮固定」的是这层内容容器 ——
// 中间正文很长时,它吸顶停在视口 top:12px,自身超高再内部滚动。
.track-sticky,
.sidecar-sticky {
  position: sticky;
  top: 12px;
  max-height: calc(100vh - 24px);
  overflow-y: auto;
}

.sidecar-sticky {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.track-step {
  display: grid;
  grid-template-columns: 30px minmax(0, 1fr);
  gap: 9px;
  align-items: center;
  width: 100%;
  min-height: 50px;
  padding: 10px 12px;
  color: var(--ink-body);
  text-align: left;
  cursor: pointer;
  background: transparent;
  border: 0;
  border-bottom: 1px solid var(--line);
  transition:
    color 0.16s,
    background 0.16s;

  &:hover,
  &.active {
    color: var(--brand-600);
    background: color-mix(in srgb, var(--brand-600) 6%, transparent);
  }

  &.active {
    box-shadow: inset 3px 0 0 var(--brand-600);
  }

  &.active .track-index {
    color: var(--ink-0);
    background: var(--brand-600);
  }
}

.track-index,
.reader-index {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 28px;
  height: 28px;
  color: var(--brand-600);
  font-family: var(--font-mono);
  font-size: var(--text-sm);
  font-weight: 700;
  background: color-mix(in srgb, var(--brand-600) 10%, var(--surface-panel));
  border-radius: var(--radius-lg);
}

.track-main {
  display: flex;
  min-width: 0;

  strong {
    overflow: hidden;
    color: var(--ink-strong);
    font-size: var(--text-base);
    line-height: 1.35;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
}

.workflow-reader {
  display: flex;
  flex-direction: column;
  min-width: 0;
  padding: 22px 26px;
}

.reader-head {
  display: flex;
  gap: 10px;
  align-items: center;
  padding-bottom: 14px;
  margin-bottom: 16px;
  border-bottom: 1px solid var(--line);

  h3 {
    margin: 0;
    color: var(--ink-strong);
    font-size: var(--text-xl);
    line-height: 1.35;
  }
}

.reader-index {
  flex: 0 0 auto;
}

// MdPreview(md-editor-v3)根元素。压掉库自带主题的底色/字体,回到项目 tokens;
// 下方针对元素的 :deep 规则(class+元素)特异性高于库的 .md-editor-preview 元素规则。
.markdown-content {
  --md-bk-color: transparent;
  --md-color: var(--ink-body);

  color: var(--ink-body);
  font-family: inherit;
  font-size: var(--text-base);
  line-height: 1.7;
  overflow-wrap: anywhere;
  background: transparent;

  :deep(.md-editor-preview-wrapper) {
    padding: 0;
  }

  :deep(.md-editor-preview) {
    color: var(--ink-body);
    font-size: var(--text-base);
    word-break: normal;
    overflow-wrap: anywhere;
  }

  :deep(img) {
    max-width: 100%;
    border: 1px solid var(--line);
    border-radius: var(--radius-md);
  }

  :deep(h1),
  :deep(h2),
  :deep(h3),
  :deep(h4),
  :deep(h5),
  :deep(h6) {
    margin: 14px 0 8px;
    color: var(--ink-strong);
    font-weight: 700;
    line-height: 1.35;
  }

  :deep(h1) {
    font-size: var(--text-xl);
  }

  :deep(h2),
  :deep(h3) {
    font-size: var(--text-lg);
  }

  :deep(p),
  :deep(ul),
  :deep(ol),
  :deep(pre),
  :deep(table) {
    margin: 0 0 12px;
  }

  :deep(ul),
  :deep(ol) {
    padding-left: 22px;
  }

  :deep(a) {
    color: var(--brand-600);
    text-decoration: none;
  }

  :deep(code) {
    padding: 1px 4px;
    font-family: var(--font-mono);
    font-size: var(--text-sm);
    background: var(--surface-sunken);
    border-radius: var(--radius-sm);
  }

  :deep(pre) {
    padding: 10px;
    overflow-x: auto;
    background: var(--surface-sunken);
    border: 1px solid var(--line);
    border-radius: var(--radius-md);
  }

  :deep(pre code) {
    padding: 0;
    background: transparent;
  }

  :deep(table) {
    width: 100%;
    border-collapse: collapse;
  }

  :deep(th),
  :deep(td) {
    padding: 8px;
    text-align: left;
    border: 1px solid var(--line);
  }

  :deep(th) {
    color: var(--ink-strong);
    background: var(--surface-sunken);
  }
}

.workflow-sidecar {
  display: flex;
  flex-direction: column;
  gap: 16px;
  min-width: 0;
  padding: 18px 16px;
  border-left: 1px solid var(--line);
}

.detail-section {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.section-title {
  display: inline-flex;
  gap: 6px;
  align-items: center;
  color: var(--ink-strong);
  font-size: var(--text-base);
  font-weight: 700;
}

.link-list,
.doc-list {
  display: flex;
  flex-direction: column;
  border-top: 1px solid var(--line);
}

.link-row,
.doc-row {
  display: grid;
  grid-template-columns: 22px minmax(0, 1fr) auto 18px;
  gap: 8px;
  align-items: center;
  min-height: 42px;
  padding: 8px 0;
  color: var(--ink-body);
  text-align: left;
  cursor: pointer;
  background: transparent;
  border: 0;
  border-bottom: 1px solid var(--line);

  &:hover {
    color: var(--brand-600);
  }

  &:disabled {
    color: var(--ink-ghost);
    cursor: not-allowed;
  }
}

.doc-row {
  grid-template-columns: 22px minmax(0, 1fr) auto;
}

.link-main {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;

  strong,
  small {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  strong {
    font-size: var(--text-base);
  }

  small {
    color: var(--ink-faint);
    font-size: var(--text-sm);
  }
}

.link-kind,
.doc-row small {
  color: var(--ink-faint);
  font-size: var(--text-sm);
  white-space: nowrap;
}

.doc-row span {
  overflow: hidden;
  font-size: var(--text-base);
  text-overflow: ellipsis;
  white-space: nowrap;
}

.detail-empty {
  margin: 0;
  color: var(--ink-faint);
  font-size: var(--text-base);
}

@media (max-width: 1180px) {
  .workflow-shell {
    grid-template-columns: minmax(210px, 240px) minmax(0, 1fr);
  }

  .workflow-sidecar {
    position: static;
    grid-column: 2;
    border-top: 1px solid var(--line);
    border-left: 0;
  }

  // 右栏下沉到中间栏下方后,取消吸顶,自然随页面流。
  .sidecar-sticky {
    position: static;
    max-height: none;
    overflow: visible;
  }
}

@media (max-width: 760px) {
  .workflow-shell {
    grid-template-columns: minmax(0, 1fr);
  }

  .workflow-track,
  .workflow-sidecar {
    position: static;
  }

  .workflow-track {
    display: flex;
    overflow-x: auto;
    border-right: 0;
    border-bottom: 1px solid var(--line);
  }

  // 堆叠态左栏改横向步骤条:内层 display:contents 让步骤重新成为 nav 的直接
  // flex 子元素,横向滚动才成立;此态本就不吸顶。
  .track-sticky {
    display: contents;
  }

  .track-step {
    flex: 0 0 210px;
    border-right: 1px solid var(--line);
    border-bottom: 0;
  }

  .workflow-reader,
  .workflow-sidecar {
    padding: 14px;
  }

  .workflow-sidecar {
    grid-column: auto;
  }

  .link-row {
    grid-template-columns: 22px minmax(0, 1fr) 18px;
  }

  .link-kind {
    display: none;
  }
}
</style>
