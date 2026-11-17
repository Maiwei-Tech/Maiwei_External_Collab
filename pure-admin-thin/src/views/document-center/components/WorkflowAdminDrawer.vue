<script setup lang="ts">
import { computed, reactive, ref, watch } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { MdEditor, type ExposeParam, type ToolbarNames } from "md-editor-v3";
import { usePublicMarkdownImages } from "@/composables/usePublicMarkdownImages";
import "md-editor-v3/lib/style.css";
import { useDark } from "@pureadmin/utils";
import {
  createWorkflowNode,
  createWorkflowNodeDocument,
  createWorkflowNodeLink,
  deleteWorkflowNode,
  deleteWorkflowNodeDocument,
  deleteWorkflowNodeLink,
  reorderWorkflowNodes,
  updateWorkflowNode,
  updateWorkflowNodeLink,
  uploadWorkflowImage,
  type DocumentItem,
  type WorkflowGuideType,
  type WorkflowLinkType,
  type WorkflowNode,
  type WorkflowNodeLink,
  type WorkflowNodeLinkPayload,
  type WorkflowNodePayload
} from "@/api/documents";
import {
  LINK_TYPE_META,
  buildWorkflowNodeOrderIds,
  isWorkflowNodeDraftDirty,
  normalizeInternalRouteInput
} from "../logic/workflow";
import type { WorkflowMapTabKey } from "../logic/workflow";

defineOptions({ name: "WorkflowAdminDrawer" });

const props = defineProps<{
  modelValue: boolean;
  nodes: WorkflowNode[];
  documents: DocumentItem[];
  initialGuideType: WorkflowMapTabKey;
  initialNodeId?: number | null;
}>();

const emit = defineEmits<{
  "update:modelValue": [value: boolean];
  saved: [];
}>();

const drawerVisible = computed({
  get: () => props.modelValue,
  set: (value: boolean) => emit("update:modelValue", value)
});

const { isDark } = useDark();

// 内网:prettier/mermaid/katex/代码高亮/浏览器全屏(screenfull)默认从 unpkg CDN
// 运行时加载,必挂 —— 工具栏裁掉对应项,配合 noHighlight/noMermaid/noKatex 关闭加载。
const markdownToolbars: ToolbarNames[] = [
  "bold",
  "italic",
  "strikeThrough",
  "title",
  "quote",
  "unorderedList",
  "orderedList",
  "task",
  "-",
  "codeRow",
  "code",
  "link",
  "image",
  "table",
  "-",
  "revoke",
  "next",
  "=",
  "preview",
  "pageFullscreen"
];

async function handleUploadImage(
  files: File[],
  callback: (urls: string[]) => void
) {
  const urls: string[] = [];
  for (const file of files) {
    try {
      const res = await uploadWorkflowImage(file);
      urls.push(res.url);
    } catch (error: any) {
      ElMessage.error(
        `图片上传失败:${error?.response?.data?.detail ?? error?.message ?? "未知错误"}`
      );
    }
  }
  callback(urls);
}

const activeAdminTab = ref<WorkflowGuideType | "documents">(
  props.initialGuideType
);
const selectedNodeId = ref<number | null>(null);
const preferredNodeId = ref<number | null>(props.initialNodeId ?? null);
const nodeSaving = ref(false);
const linkSaving = ref(false);
const documentSaving = ref(false);
const reordering = ref(false);

const linkTypeOptions: WorkflowLinkType[] = [
  "internal_route",
  "feishu",
  "erp",
  "external",
  "note"
];

const internalRouteOptions = [
  { label: "AI 选品池", value: "/listing-app/index.html#ai-sourcing" },
  { label: "Listing 工作台", value: "/listing-app/index.html" },
  { label: "美工工作台", value: "/listing-app/artwork.html" },
  { label: "全流程指南", value: "/document-center/index" }
];

const nodeForm = reactive({
  id: null as number | null,
  slug: "",
  guide_type: "ops" as WorkflowGuideType,
  title: "",
  content_markdown: "",
  sort: 0,
  is_active: true
});
const editor = ref<ExposeParam>();
const localMarkdownImageHtml = usePublicMarkdownImages(() => nodeForm.content_markdown, () => editor.value?.rerender());

const linkForm = reactive({
  id: null as number | null,
  node_id: null as number | null,
  label: "",
  url: "",
  link_type: "external" as WorkflowLinkType,
  description: "",
  sort: 0,
  is_primary: false
});

const selectedInternalRoute = ref("");

const documentAssocForm = reactive({
  node_id: null as number | null,
  document_id: null as number | null,
  sort: 0
});

const activeGuideType = computed<WorkflowGuideType>(() =>
  activeAdminTab.value === "artwork" ? "artwork" : "ops"
);

const activeGuideLabel = computed(() =>
  activeGuideType.value === "artwork" ? "美工" : "运营"
);

function nodeGuideType(node: WorkflowNode): WorkflowGuideType {
  return node.guide_type === "artwork" ? "artwork" : "ops";
}

const sortedNodes = computed(() =>
  props.nodes
    .filter(node => nodeGuideType(node) === activeGuideType.value)
    .sort((a, b) => (a.sort ?? 0) - (b.sort ?? 0) || a.id - b.id)
);

const sortedDocuments = computed(() =>
  [...props.documents].sort(
    (a, b) => (a.sort ?? 0) - (b.sort ?? 0) || a.id - b.id
  )
);

const selectedNode = computed(
  () => sortedNodes.value.find(node => node.id === selectedNodeId.value) ?? null
);

const savedNodeSnapshot = ref<Pick<
  WorkflowNode,
  "id" | "title" | "content_markdown" | "is_active"
> | null>(null);

const nodeDraftSource = computed(() => {
  if (selectedNode.value) return selectedNode.value;
  if (savedNodeSnapshot.value?.id === nodeForm.id)
    return savedNodeSnapshot.value;
  return null;
});

const selectedNodeLinks = computed(() =>
  [...(selectedNode.value?.links ?? [])].sort(
    (a, b) =>
      Number(b.is_primary) - Number(a.is_primary) ||
      (a.sort ?? 0) - (b.sort ?? 0) ||
      a.id - b.id
  )
);

const selectedNodeDocuments = computed(() =>
  [...(selectedNode.value?.documents ?? [])].sort(
    (a, b) => (a.sort ?? 0) - (b.sort ?? 0) || a.id - b.id
  )
);

const nextNodeSort = computed(() => {
  const maxSort = sortedNodes.value.reduce(
    (max, node) => Math.max(max, node.sort ?? 0),
    0
  );
  return maxSort + 10;
});

const nodeDraftDirty = computed(() =>
  isWorkflowNodeDraftDirty(nodeForm, nodeDraftSource.value)
);

const activeLinkSource = computed(
  () => selectedNodeLinks.value.find(link => link.id === linkForm.id) ?? null
);

const linkDraftDirty = computed(() => {
  if (activeLinkSource.value) {
    return (
      linkForm.label.trim() !== activeLinkSource.value.label ||
      linkForm.url.trim() !== activeLinkSource.value.url ||
      linkForm.link_type !== activeLinkSource.value.link_type ||
      linkForm.description.trim() !==
        (activeLinkSource.value.description ?? "").trim() ||
      Number(linkForm.sort || 0) !== Number(activeLinkSource.value.sort || 0) ||
      Boolean(linkForm.is_primary) !==
        Boolean(activeLinkSource.value.is_primary)
    );
  }

  return (
    linkForm.label.trim() !== "" ||
    linkForm.url.trim() !== "" ||
    linkForm.description.trim() !== "" ||
    linkForm.link_type !== "external" ||
    Number(linkForm.sort || 0) !== 0 ||
    Boolean(linkForm.is_primary)
  );
});

const documentDraftDirty = computed(
  () =>
    documentAssocForm.document_id != null ||
    Number(documentAssocForm.sort || 0) !== 0
);

const hasUnsavedChanges = computed(
  () => nodeDraftDirty.value || linkDraftDirty.value || documentDraftDirty.value
);

watch(
  sortedNodes,
  nodes => {
    if (!nodes.length) {
      selectedNodeId.value = null;
      resetLinkForm();
      resetDocumentAssociationForm();
      return;
    }
    if (preferredNodeId.value != null) {
      const preferred = nodes.find(node => node.id === preferredNodeId.value);
      preferredNodeId.value = null;
      if (preferred) {
        editNode(preferred);
        return;
      }
    }
    if (!nodes.some(node => node.id === selectedNodeId.value)) {
      editNode(nodes[0]);
    }
  },
  { immediate: true }
);

watch(
  () => props.modelValue,
  visible => {
    if (visible) {
      preferredNodeId.value = props.initialNodeId ?? null;
      activeAdminTab.value = props.initialGuideType;
    }
  }
);

watch(
  selectedNode,
  node => {
    if (linkForm.id == null) linkForm.node_id = node?.id ?? null;
    documentAssocForm.node_id = node?.id ?? null;
  },
  { immediate: true }
);

watch(activeGuideType, guideType => {
  if (nodeForm.id == null) {
    nodeForm.guide_type = guideType;
    nodeForm.sort = nextNodeSort.value;
  }
  resetLinkForm();
  resetDocumentAssociationForm();
});

function unwrapResponse<T>(response: unknown): T {
  return ((response as any)?.data ?? response) as T;
}

function errorMessage(error: unknown, fallback: string): string {
  const detail = (error as any)?.response?.data?.detail;
  if (typeof detail === "string") return detail;
  return fallback;
}

function linkTypeLabel(type: WorkflowLinkType | string): string {
  return LINK_TYPE_META[type as WorkflowLinkType]?.label ?? "外部系统";
}

function nodeStatusLabel(row: WorkflowNode): string {
  return row.is_active ? "启用" : "停用";
}

function generateHiddenSlug(prefix: string): string {
  return `${prefix}-${Date.now().toString(36)}`;
}

function resetNodeForm() {
  selectedNodeId.value = null;
  savedNodeSnapshot.value = null;
  Object.assign(nodeForm, {
    id: null,
    slug: "",
    guide_type: activeGuideType.value,
    title: "",
    content_markdown: "",
    sort: nextNodeSort.value,
    is_active: true
  });
  resetLinkForm();
  resetDocumentAssociationForm();
}

function resetLinkForm() {
  selectedInternalRoute.value = "";
  Object.assign(linkForm, {
    id: null,
    node_id: selectedNode.value?.id ?? null,
    label: "",
    url: "",
    link_type: "external" as WorkflowLinkType,
    description: "",
    sort: 0,
    is_primary: false
  });
}

function resetDocumentAssociationForm() {
  Object.assign(documentAssocForm, {
    node_id: selectedNode.value?.id ?? null,
    document_id: null,
    sort: 0
  });
}

function selectNode(row: WorkflowNode) {
  selectedNodeId.value = row.id;
  resetLinkForm();
  resetDocumentAssociationForm();
}

function editNode(row: WorkflowNode) {
  selectNode(row);
  savedNodeSnapshot.value = {
    id: row.id,
    title: row.title,
    content_markdown: row.content_markdown ?? "",
    is_active: row.is_active
  };
  Object.assign(nodeForm, {
    id: row.id,
    slug: row.slug,
    guide_type: nodeGuideType(row),
    title: row.title,
    content_markdown: row.content_markdown ?? "",
    sort: row.sort ?? 0,
    is_active: row.is_active
  });
}

function nodePayload(): WorkflowNodePayload {
  return {
    slug: nodeForm.slug.trim() || generateHiddenSlug(nodeForm.guide_type),
    guide_type: nodeForm.guide_type,
    title: nodeForm.title.trim(),
    content_markdown: nodeForm.content_markdown.trim(),
    sort: nodeForm.sort || nextNodeSort.value,
    is_active: nodeForm.is_active
  };
}

async function saveNode() {
  const payload = nodePayload();
  if (!payload.title) {
    ElMessage.warning("节点名称必填");
    return;
  }
  nodeSaving.value = true;
  try {
    const response =
      nodeForm.id == null
        ? await createWorkflowNode(payload)
        : await updateWorkflowNode(nodeForm.id, payload);
    const saved = unwrapResponse<WorkflowNode>(response);
    selectedNodeId.value = saved.id;
    editNode(saved);
    ElMessage.success("流程节点已保存");
    emit("saved");
  } catch (error) {
    ElMessage.error(errorMessage(error, "保存失败"));
  } finally {
    nodeSaving.value = false;
  }
}

async function confirmDiscardChanges(): Promise<boolean> {
  if (!hasUnsavedChanges.value) return true;
  try {
    await ElMessageBox.confirm(
      "当前编辑内容还没有保存，确定返回阅读页?",
      "放弃未保存修改",
      {
        type: "warning",
        confirmButtonText: "放弃并返回",
        cancelButtonText: "继续编辑"
      }
    );
    return true;
  } catch {
    return false;
  }
}

async function requestClose() {
  if (await confirmDiscardChanges()) drawerVisible.value = false;
}

async function switchAdminTab(tab: WorkflowGuideType | "documents") {
  if (activeAdminTab.value === tab) return;
  if (await confirmDiscardChanges()) activeAdminTab.value = tab;
}

async function requestEditNode(row: WorkflowNode) {
  if (await confirmDiscardChanges()) editNode(row);
}

async function requestResetNodeForm() {
  if (await confirmDiscardChanges()) resetNodeForm();
}

async function toggleNode(row: WorkflowNode) {
  try {
    await updateWorkflowNode(row.id, { is_active: !row.is_active });
    ElMessage.success(row.is_active ? "流程节点已停用" : "流程节点已启用");
    emit("saved");
  } catch (error) {
    ElMessage.error(errorMessage(error, "保存失败"));
  }
}

function nodeOrderIdsWithMove(row: WorkflowNode, direction: -1 | 1): number[] {
  const index = sortedNodes.value.findIndex(node => node.id === row.id);
  if (index < 0) return sortedNodes.value.map(node => node.id);
  return buildWorkflowNodeOrderIds(
    sortedNodes.value,
    row.id,
    index + direction
  );
}

async function saveNodeOrder(nodeIds: number[]) {
  if (nodeIds.length === 0) return;
  reordering.value = true;
  try {
    await reorderWorkflowNodes({
      guide_type: activeGuideType.value,
      node_ids: nodeIds
    });
    ElMessage.success("节点顺序已更新");
    emit("saved");
  } catch (error) {
    ElMessage.error(errorMessage(error, "排序保存失败"));
  } finally {
    reordering.value = false;
  }
}

async function moveNode(row: WorkflowNode, direction: -1 | 1) {
  await saveNodeOrder(nodeOrderIdsWithMove(row, direction));
}

async function moveNodeToIndex(row: WorkflowNode, targetIndex: number) {
  await saveNodeOrder(
    buildWorkflowNodeOrderIds(sortedNodes.value, row.id, targetIndex)
  );
}

async function promptMoveNode(row: WorkflowNode) {
  const max = sortedNodes.value.length;
  const current = sortedNodes.value.findIndex(node => node.id === row.id) + 1;
  try {
    const { value } = await ElMessageBox.prompt(
      `请输入 1-${max} 之间的位置`,
      "移动节点位置",
      {
        confirmButtonText: "移动",
        cancelButtonText: "取消",
        inputValue: String(current),
        inputPattern: /^[1-9]\d*$/,
        inputErrorMessage: `请输入 1-${max} 之间的整数`
      }
    );
    const position = Number(value);
    if (!Number.isInteger(position) || position < 1 || position > max) {
      ElMessage.warning(`请输入 1-${max} 之间的位置`);
      return;
    }
    await moveNodeToIndex(row, position - 1);
  } catch (error) {
    if (error !== "cancel" && error !== "close") {
      ElMessage.error(errorMessage(error, "移动节点失败"));
    }
  }
}

async function handleNodeOrderCommand(row: WorkflowNode, command: string) {
  if (command === "top") {
    await moveNodeToIndex(row, 0);
    return;
  }
  if (command === "bottom") {
    await moveNodeToIndex(row, sortedNodes.value.length - 1);
    return;
  }
  if (command === "position") await promptMoveNode(row);
}

async function removeNode(row: WorkflowNode) {
  try {
    await ElMessageBox.confirm(`确定删除「${row.title}」?`, "删除流程节点", {
      type: "warning"
    });
    await deleteWorkflowNode(row.id);
    if (selectedNodeId.value === row.id) {
      selectedNodeId.value = null;
      resetNodeForm();
      resetLinkForm();
      resetDocumentAssociationForm();
    }
    ElMessage.success("流程节点已删除");
    emit("saved");
  } catch (error) {
    if (error !== "cancel") ElMessage.error(errorMessage(error, "删除失败"));
  }
}

function editLink(row: WorkflowNodeLink) {
  selectedInternalRoute.value =
    row.link_type === "internal_route" &&
    internalRouteOptions.some(option => option.value === row.url)
      ? row.url
      : "";
  Object.assign(linkForm, {
    id: row.id,
    node_id: row.node_id,
    label: row.label,
    url: row.url,
    link_type: row.link_type,
    description: row.description ?? "",
    sort: row.sort ?? 0,
    is_primary: row.is_primary
  });
}

async function saveLink() {
  if (!linkForm.node_id) {
    ElMessage.warning("请先选择流程节点");
    return;
  }
  const normalizedInternalUrl =
    linkForm.link_type === "internal_route"
      ? normalizeInternalRouteInput(linkForm.url)
      : "";
  if (linkForm.link_type === "internal_route" && !normalizedInternalUrl) {
    ElMessage.warning("本网站链接请填写 / 开头的路由，或选择常用入口");
    return;
  }
  const payload: WorkflowNodeLinkPayload = {
    label: linkForm.label.trim(),
    url: normalizedInternalUrl || linkForm.url.trim(),
    link_type: linkForm.link_type,
    description: linkForm.description.trim() || null,
    sort: linkForm.sort || 0,
    is_primary: linkForm.is_primary
  };
  if (!payload.label || !payload.url) {
    ElMessage.warning("入口名称和链接必填");
    return;
  }
  linkSaving.value = true;
  try {
    if (linkForm.id == null)
      await createWorkflowNodeLink(linkForm.node_id, payload);
    else await updateWorkflowNodeLink(linkForm.id, payload);
    resetLinkForm();
    ElMessage.success("入口已保存");
    emit("saved");
  } catch (error) {
    ElMessage.error(errorMessage(error, "保存失败"));
  } finally {
    linkSaving.value = false;
  }
}

function applyInternalRouteOption(route: string) {
  const option = internalRouteOptions.find(item => item.value === route);
  if (!option) return;
  linkForm.link_type = "internal_route";
  linkForm.url = option.value;
  if (!linkForm.label.trim()) linkForm.label = option.label;
}

function normalizeInternalRouteField() {
  if (linkForm.link_type !== "internal_route") return;
  const normalized = normalizeInternalRouteInput(linkForm.url);
  if (normalized) linkForm.url = normalized;
}

async function removeLink(row: WorkflowNodeLink) {
  try {
    await ElMessageBox.confirm(`确定删除入口「${row.label}」?`, "删除入口", {
      type: "warning"
    });
    await deleteWorkflowNodeLink(row.id);
    if (linkForm.id === row.id) resetLinkForm();
    ElMessage.success("入口已删除");
    emit("saved");
  } catch (error) {
    if (error !== "cancel") ElMessage.error(errorMessage(error, "删除失败"));
  }
}

async function addDocumentAssociation() {
  if (!documentAssocForm.node_id || !documentAssocForm.document_id) {
    ElMessage.warning("请选择节点和文档");
    return;
  }
  documentSaving.value = true;
  try {
    await createWorkflowNodeDocument(documentAssocForm.node_id, {
      document_id: documentAssocForm.document_id,
      sort: documentAssocForm.sort || 0
    });
    resetDocumentAssociationForm();
    ElMessage.success("已关联文档");
    emit("saved");
  } catch (error) {
    ElMessage.error(errorMessage(error, "保存失败"));
  } finally {
    documentSaving.value = false;
  }
}

async function removeDocumentAssociation(associationId: number, title: string) {
  try {
    await ElMessageBox.confirm(`确定取消关联「${title}」?`, "取消文档关联", {
      type: "warning"
    });
    await deleteWorkflowNodeDocument(associationId);
    ElMessage.success("已取消关联");
    emit("saved");
  } catch (error) {
    if (error !== "cancel") ElMessage.error(errorMessage(error, "删除失败"));
  }
}
</script>

<template>
  <section v-if="drawerVisible" class="workflow-admin-screen">
    <header class="admin-command-bar">
      <button type="button" class="command-back" @click="requestClose">
        <IconifyIconOffline icon="ph/arrow-left" />
        返回阅读
      </button>
      <div class="command-title">
        <h2>管理全流程指南</h2>
        <p>
          {{
            activeAdminTab === "documents"
              ? "资料文档"
              : activeGuideLabel + "节点"
          }}
        </p>
      </div>
      <div class="command-actions">
        <span v-if="hasUnsavedChanges" class="dirty-indicator">未保存</span>
        <el-button
          v-if="activeAdminTab !== 'documents'"
          type="primary"
          :loading="nodeSaving"
          @click="saveNode"
        >
          保存节点
        </el-button>
      </div>
    </header>

    <div class="workflow-admin">
      <div class="admin-tabs-bar" role="tablist" aria-label="流程指南管理">
        <button
          type="button"
          class="admin-tab-button"
          :class="{ active: activeAdminTab === 'ops' }"
          role="tab"
          :aria-selected="activeAdminTab === 'ops'"
          @click="switchAdminTab('ops')"
        >
          运营节点
        </button>
        <button
          type="button"
          class="admin-tab-button"
          :class="{ active: activeAdminTab === 'artwork' }"
          role="tab"
          :aria-selected="activeAdminTab === 'artwork'"
          @click="switchAdminTab('artwork')"
        >
          美工节点
        </button>
        <button
          type="button"
          class="admin-tab-button"
          :class="{ active: activeAdminTab === 'documents' }"
          role="tab"
          :aria-selected="activeAdminTab === 'documents'"
          @click="switchAdminTab('documents')"
        >
          资料文档
        </button>
      </div>

      <template v-if="activeAdminTab !== 'documents'">
        <div class="admin-workspace">
          <section class="workspace-pane node-rail">
            <div class="pane-head">
              <div>
                <h3>{{ activeGuideLabel }}节点</h3>
                <p>{{ sortedNodes.length }} 个节点</p>
              </div>
              <el-button
                type="primary"
                size="small"
                :loading="reordering"
                @click="requestResetNodeForm"
              >
                新建
              </el-button>
            </div>
            <div v-if="sortedNodes.length" class="node-order-list">
              <div
                v-for="(row, index) in sortedNodes"
                :key="row.id"
                class="node-order-row"
                :class="{ active: selectedNode?.id === row.id }"
                @click="requestEditNode(row)"
              >
                <span class="node-rank">{{ index + 1 }}</span>
                <span class="node-main">
                  <strong class="node-title">{{ row.title }}</strong>
                  <small>{{ nodeStatusLabel(row) }}</small>
                </span>
                <div class="node-order-actions" @click.stop>
                  <el-button
                    text
                    size="small"
                    :disabled="index === 0 || reordering"
                    title="上移"
                    @click="moveNode(row, -1)"
                  >
                    <IconifyIconOffline icon="ph/arrow-up" />
                  </el-button>
                  <el-button
                    text
                    size="small"
                    :disabled="index === sortedNodes.length - 1 || reordering"
                    title="下移"
                    @click="moveNode(row, 1)"
                  >
                    <IconifyIconOffline icon="ph/arrow-down" />
                  </el-button>
                  <el-dropdown
                    trigger="click"
                    :disabled="reordering"
                    @command="
                      command => handleNodeOrderCommand(row, String(command))
                    "
                  >
                    <el-button text size="small" title="快速排序">
                      <IconifyIconOffline icon="ph/caret-down" />
                    </el-button>
                    <template #dropdown>
                      <el-dropdown-menu>
                        <el-dropdown-item command="top" :disabled="index === 0">
                          置顶
                        </el-dropdown-item>
                        <el-dropdown-item
                          command="bottom"
                          :disabled="index === sortedNodes.length - 1"
                        >
                          置底
                        </el-dropdown-item>
                        <el-dropdown-item command="position">
                          移动到第 N 位
                        </el-dropdown-item>
                      </el-dropdown-menu>
                    </template>
                  </el-dropdown>
                </div>
              </div>
            </div>
            <p v-else class="admin-empty">暂无{{ activeGuideLabel }}节点</p>
          </section>

          <section class="workspace-pane editor-pane">
            <div class="pane-head">
              <div>
                <h3>{{ nodeForm.id == null ? "新建节点" : "编辑节点" }}</h3>
                <p>{{ nodeForm.title || activeGuideLabel + "流程节点" }}</p>
              </div>
              <div class="pane-actions">
                <el-button
                  v-if="nodeForm.id != null"
                  text
                  @click="requestResetNodeForm"
                >
                  新建
                </el-button>
                <el-button
                  v-if="selectedNode && nodeForm.id != null"
                  text
                  type="danger"
                  @click="removeNode(selectedNode)"
                >
                  删除
                </el-button>
              </div>
            </div>
            <el-form
              :model="nodeForm"
              label-position="top"
              class="admin-form editor-form"
            >
              <el-form-item label="节点名称" required>
                <el-input
                  v-model="nodeForm.title"
                  maxlength="120"
                  placeholder="开 Listing"
                />
              </el-form-item>
              <el-form-item
                label="节点说明 Markdown"
                class="markdown-form-item"
              >
                <MdEditor
                  ref="editor"
                  v-model="nodeForm.content_markdown"
                  :sanitize="localMarkdownImageHtml"
                  class="markdown-editor"
                  :theme="isDark ? 'dark' : 'light'"
                  :toolbars="markdownToolbars"
                  no-highlight
                  no-mermaid
                  no-katex
                  no-prettier
                  @on-upload-img="handleUploadImage"
                />
              </el-form-item>
              <div class="form-actions editor-actions">
                <div class="status-toggle">
                  <span>状态</span>
                  <el-switch v-model="nodeForm.is_active" />
                  <strong>{{ nodeForm.is_active ? "启用" : "停用" }}</strong>
                </div>
                <el-button
                  type="primary"
                  :loading="nodeSaving"
                  @click="saveNode"
                >
                  {{ nodeForm.id == null ? "新增节点" : "保存节点" }}
                </el-button>
              </div>
            </el-form>
          </section>

          <section class="workspace-pane resource-pane">
            <div class="pane-head">
              <div>
                <h3>入口与资料</h3>
                <p v-if="selectedNode">{{ selectedNode.title }}</p>
                <p v-else>暂无节点</p>
              </div>
            </div>

            <template v-if="selectedNode">
              <div class="subsection">
                <div class="subsection-head">
                  <h4>入口链接</h4>
                  <el-button text @click="resetLinkForm">新增入口</el-button>
                </div>
                <div v-if="selectedNodeLinks.length" class="resource-list">
                  <div
                    v-for="link in selectedNodeLinks"
                    :key="link.id"
                    class="resource-row"
                  >
                    <IconifyIconOffline
                      :icon="LINK_TYPE_META[link.link_type]?.icon ?? 'ph/link'"
                    />
                    <span class="resource-main">
                      <strong>{{ link.label }}</strong>
                      <small>{{ link.url }}</small>
                    </span>
                    <span class="resource-kind">{{
                      linkTypeLabel(link.link_type)
                    }}</span>
                    <div class="row-actions">
                      <el-button text size="small" @click="editLink(link)"
                        >编辑</el-button
                      >
                      <el-button
                        text
                        size="small"
                        type="danger"
                        @click="removeLink(link)"
                        >删除</el-button
                      >
                    </div>
                  </div>
                </div>
                <p v-else class="admin-empty compact">暂无入口</p>

                <el-form
                  :model="linkForm"
                  label-position="top"
                  class="admin-form mini-form"
                >
                  <div class="form-grid">
                    <el-form-item label="入口名称" required>
                      <el-input v-model="linkForm.label" maxlength="120" />
                    </el-form-item>
                    <el-form-item label="链接类型">
                      <el-select
                        v-model="linkForm.link_type"
                        class="full-width"
                        @change="normalizeInternalRouteField"
                      >
                        <el-option
                          v-for="type in linkTypeOptions"
                          :key="type"
                          :label="linkTypeLabel(type)"
                          :value="type"
                        />
                      </el-select>
                    </el-form-item>
                  </div>
                  <el-form-item
                    v-if="linkForm.link_type === 'internal_route'"
                    label="常用入口"
                  >
                    <el-select
                      v-model="selectedInternalRoute"
                      class="full-width"
                      clearable
                      placeholder="选择后自动填入 URL"
                      @change="applyInternalRouteOption"
                    >
                      <el-option
                        v-for="option in internalRouteOptions"
                        :key="option.value"
                        :label="option.label"
                        :value="option.value"
                      />
                    </el-select>
                  </el-form-item>
                  <el-form-item label="URL" required>
                    <el-input
                      v-model="linkForm.url"
                      type="textarea"
                      :rows="2"
                      :placeholder="
                        linkForm.link_type === 'internal_route'
                          ? '/document-center/index 或 /listing-app/index.html#ai-sourcing'
                          : 'https://...'
                      "
                      @blur="normalizeInternalRouteField"
                    />
                  </el-form-item>
                  <el-form-item label="说明">
                    <el-input
                      v-model="linkForm.description"
                      type="textarea"
                      :rows="2"
                    />
                  </el-form-item>
                  <div class="form-grid narrow">
                    <el-form-item label="排序">
                      <el-input-number
                        v-model="linkForm.sort"
                        :controls="false"
                        :step="1"
                      />
                    </el-form-item>
                    <el-form-item label="主入口">
                      <el-switch v-model="linkForm.is_primary" />
                    </el-form-item>
                  </div>
                  <div class="form-actions">
                    <el-button @click="resetLinkForm">重置</el-button>
                    <el-button
                      type="primary"
                      :loading="linkSaving"
                      @click="saveLink"
                    >
                      {{ linkForm.id == null ? "新增入口" : "保存入口" }}
                    </el-button>
                  </div>
                </el-form>
              </div>

              <div class="subsection">
                <div class="subsection-head">
                  <h4>关联文档</h4>
                  <span>{{ selectedNodeDocuments.length }} 篇</span>
                </div>
                <div v-if="selectedNodeDocuments.length" class="resource-list">
                  <div
                    v-for="document in selectedNodeDocuments"
                    :key="document.association_id"
                    class="resource-row"
                  >
                    <IconifyIconOffline icon="ph/file-doc" />
                    <span class="resource-main">
                      <strong>{{ document.title }}</strong>
                      <small>{{
                        document.category || document.doc_type
                      }}</small>
                    </span>
                    <div class="row-actions">
                      <el-button
                        text
                        size="small"
                        type="danger"
                        @click="
                          removeDocumentAssociation(
                            document.association_id,
                            document.title
                          )
                        "
                      >
                        删除
                      </el-button>
                    </div>
                  </div>
                </div>
                <p v-else class="admin-empty compact">暂无关联文档</p>
                <el-form
                  :model="documentAssocForm"
                  label-position="top"
                  class="admin-form mini-form"
                >
                  <el-form-item label="选择文档" required>
                    <el-select
                      v-model="documentAssocForm.document_id"
                      class="full-width"
                      filterable
                      placeholder="搜索资料库文档"
                    >
                      <el-option
                        v-for="document in sortedDocuments"
                        :key="document.id"
                        :label="document.title"
                        :value="document.id"
                      />
                    </el-select>
                  </el-form-item>
                  <el-form-item label="排序">
                    <el-input-number
                      v-model="documentAssocForm.sort"
                      :controls="false"
                      :step="1"
                    />
                  </el-form-item>
                  <div class="form-actions">
                    <el-button @click="resetDocumentAssociationForm"
                      >重置</el-button
                    >
                    <el-button
                      type="primary"
                      :loading="documentSaving"
                      @click="addDocumentAssociation"
                    >
                      新增关联
                    </el-button>
                  </div>
                </el-form>
              </div>
            </template>
          </section>
        </div>
      </template>

      <template v-else>
        <section class="admin-panel docs-note">
          <div class="panel-head">
            <h3>资料文档</h3>
            <p>{{ documents.length }} 篇已收录</p>
          </div>
          <p>
            文档收录/编辑请回到资料库 tab
            处理。这里仅用于查看收录数量，流程节点里可把现有文档关联到对应步骤。
          </p>
        </section>
      </template>
    </div>
  </section>
</template>

<style scoped lang="scss">
.workflow-admin-screen {
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: calc(100vh - 116px);
  overflow: hidden;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-lg);
}

.admin-command-bar {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr) auto;
  gap: 14px;
  align-items: center;
  min-height: 62px;
  padding: 10px 14px;
  background: var(--surface-panel);
  border-bottom: 1px solid var(--line);
}

.command-back {
  display: inline-flex;
  gap: 6px;
  align-items: center;
  min-height: 34px;
  padding: 6px 10px;
  color: var(--ink-body);
  font-size: var(--text-sm);
  font-weight: 650;
  cursor: pointer;
  background: transparent;
  border: 1px solid var(--line);
  border-radius: var(--radius-md);

  &:hover {
    color: var(--brand-600);
    border-color: color-mix(in srgb, var(--brand-600) 32%, var(--line));
  }
}

.command-title {
  min-width: 0;

  h2,
  p {
    margin: 0;
  }

  h2 {
    overflow: hidden;
    color: var(--ink-strong);
    font-size: var(--text-lg);
    line-height: 1.35;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  p {
    color: var(--ink-faint);
    font-size: var(--text-sm);
    line-height: 1.4;
  }
}

.command-actions {
  display: inline-flex;
  gap: 10px;
  align-items: center;
  justify-content: flex-end;
}

.dirty-indicator {
  color: var(--warning);
  font-size: var(--text-sm);
  font-weight: 650;
  white-space: nowrap;
}

.workflow-admin {
  display: flex;
  flex: 1 1 auto;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
}

.admin-tabs-bar {
  display: flex;
  gap: 4px;
  flex: 0 0 auto;
  min-width: 0;
  padding: 0 14px;
  border-bottom: 1px solid var(--line);
}

.admin-tab-button {
  position: relative;
  min-height: 36px;
  padding: 8px 12px;
  color: var(--ink-muted);
  font-size: var(--text-base);
  font-weight: 600;
  cursor: pointer;
  background: transparent;
  border: 0;

  &::after {
    position: absolute;
    right: 10px;
    bottom: -1px;
    left: 10px;
    height: 2px;
    content: "";
    background: transparent;
  }

  &:hover,
  &.active {
    color: var(--brand-600);
  }

  &.active::after {
    background: var(--brand-600);
  }
}

.admin-panel {
  min-width: 0;
  padding: 14px;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-lg);
}

.pane-head,
.panel-head,
.subsection-head,
.form-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 12px;
  align-items: center;
  justify-content: space-between;
}

.pane-head,
.panel-head {
  flex: 0 0 auto;
  min-height: 60px;
  padding: 14px;
  border-bottom: 1px solid var(--line);

  h3 {
    margin: 0;
    color: var(--ink-strong);
    font-size: var(--text-lg);
    line-height: 1.35;
  }

  p {
    margin: 2px 0 0;
    color: var(--ink-faint);
    font-size: var(--text-sm);
  }
}

.admin-workspace {
  display: grid;
  grid-template-columns: minmax(260px, 300px) minmax(420px, 1fr) minmax(
      330px,
      380px
    );
  flex: 1 1 auto;
  min-width: 0;
  min-height: 0;
  overflow: hidden;
  background: var(--surface-panel);
}

.workspace-pane {
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  max-height: 100%;
  overflow: hidden;
  background: transparent;
}

.node-rail,
.editor-pane {
  border-right: 1px solid var(--line);
}

.node-order-list {
  display: flex;
  flex-direction: column;
  min-width: 0;
  overflow-y: auto;
}

.node-order-row {
  display: grid;
  grid-template-columns: 30px minmax(0, 1fr) 92px;
  gap: 8px;
  align-items: start;
  min-height: 62px;
  padding: 10px 12px;
  cursor: pointer;
  border-bottom: 1px solid var(--line);

  &:hover,
  &.active {
    background: color-mix(in srgb, var(--brand-600) 6%, transparent);
  }
}

.node-order-row.active {
  box-shadow: inset 3px 0 0 var(--brand-600);
}

.node-rank {
  padding-top: 2px;
  color: var(--ink-faint);
  font-family: var(--font-mono);
  font-size: var(--text-sm);
  text-align: right;
}

.node-main {
  display: flex;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
}

.node-title {
  min-width: 0;
  overflow: hidden;
  color: var(--ink-strong);
  font-size: var(--text-base);
  font-weight: 650;
  line-height: 1.35;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.node-main small {
  color: var(--ink-faint);
  font-size: var(--text-sm);
  line-height: 1.3;
}

.node-order-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 2px;
  align-items: center;
  justify-content: flex-end;

  :deep(.el-button) {
    width: 24px;
    height: 24px;
    padding: 0;
    margin-left: 0;
    color: var(--ink-muted);
  }

  :deep(.el-button:hover) {
    color: var(--brand-600);
  }
}

.admin-empty {
  margin: 0;
  padding: 16px 14px;
  color: var(--ink-faint);
  font-size: var(--text-base);
}

.admin-empty.compact {
  padding: 10px 0 12px;
  font-size: var(--text-sm);
  border-bottom: 1px solid var(--line);
}

.row-actions {
  display: inline-flex;
  flex-wrap: wrap;
  gap: 2px;
  align-items: center;
}

.pane-actions {
  display: inline-flex;
  flex-wrap: wrap;
  gap: 4px;
  align-items: center;
  justify-content: flex-end;
}

.admin-form {
  :deep(.el-form-item__label) {
    color: var(--ink-muted);
    font-weight: 600;
  }

  :deep(.el-input__inner),
  :deep(.el-textarea__inner) {
    font-size: var(--text-base);
  }
}

.editor-form {
  display: flex;
  flex: 1 1 auto;
  flex-direction: column;
  min-height: 0;
  padding: 14px;
  overflow: hidden;
}

.editor-pane {
  overflow: hidden;
}

.markdown-form-item {
  flex: 1 1 auto;
  min-height: 0;

  :deep(.el-form-item__content) {
    height: 100%;
  }
}

.form-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0 12px;
  min-width: 0;
}

.form-grid.narrow {
  grid-template-columns: minmax(0, 160px) minmax(0, 1fr);
}

.form-actions {
  padding-top: 4px;
}

.editor-actions {
  flex: 0 0 auto;
  position: sticky;
  bottom: 0;
  z-index: 1;
  margin: 0 -14px -14px;
  padding: 10px 14px 12px;
  background: var(--surface-panel);
  border-top: 1px solid var(--line);
}

.status-toggle {
  display: inline-flex;
  gap: 8px;
  align-items: center;
  min-height: 32px;
  color: var(--ink-muted);
  font-size: var(--text-sm);

  strong {
    color: var(--ink-strong);
    font-size: var(--text-sm);
  }
}

.subsection {
  min-width: 0;
  padding: 14px;

  & + & {
    border-top: 1px solid var(--line);
  }
}

.subsection-head {
  margin-bottom: 10px;

  h4 {
    margin: 0;
    color: var(--ink-strong);
    font-size: var(--text-base);
    line-height: 1.35;
  }

  span {
    color: var(--ink-faint);
    font-size: var(--text-sm);
  }
}

.mini-form {
  padding-top: 12px;
}

.markdown-editor {
  width: 100%;
  height: 100%;
  min-height: 320px;
  border-radius: var(--radius-md);
}

.resource-pane {
  overflow-y: auto;
}

.resource-list {
  display: flex;
  flex-direction: column;
  border-top: 1px solid var(--line);
}

.resource-row {
  display: grid;
  grid-template-columns: 20px minmax(0, 1fr) auto;
  gap: 8px;
  align-items: center;
  min-width: 0;
  padding: 10px 0;
  border-bottom: 1px solid var(--line);

  > svg {
    color: var(--ink-muted);
  }

  .row-actions {
    grid-column: 2 / -1;
    justify-content: flex-start;
  }
}

.resource-main {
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
    color: var(--ink-strong);
    font-size: var(--text-sm);
    line-height: 1.35;
  }

  small {
    color: var(--ink-faint);
    font-size: var(--text-sm);
  }
}

.resource-kind {
  color: var(--ink-muted);
  font-size: var(--text-sm);
}

.full-width {
  width: 100%;
}

.docs-note {
  p {
    margin: 0;
    color: var(--ink-body);
    font-size: var(--text-base);
    line-height: 1.6;
  }
}

@media (max-width: 900px) {
  .workflow-admin-screen {
    min-height: auto;
    overflow: visible;
  }

  .admin-command-bar {
    grid-template-columns: minmax(0, 1fr);
    align-items: start;
  }

  .command-actions {
    justify-content: flex-start;
  }

  .admin-workspace {
    grid-template-columns: minmax(0, 1fr);
    height: auto;
    min-height: auto;
    max-height: none;
  }

  .workspace-pane {
    min-height: auto;
    max-height: none;
  }

  .node-rail,
  .editor-pane {
    border-right: 0;
    border-bottom: 1px solid var(--line);
  }
}

@media (max-width: 640px) {
  .admin-panel {
    padding: 12px;
  }

  .node-order-row {
    grid-template-columns: 28px minmax(0, 1fr) 92px;
  }

  .node-order-actions {
    justify-content: flex-end;
  }

  .form-grid,
  .form-grid.narrow {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
