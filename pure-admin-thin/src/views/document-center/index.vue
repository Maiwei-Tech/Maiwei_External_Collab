<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { ElMessage } from "element-plus";
import { useUserStoreHook } from "@/store/modules/user";
import PageHeader from "@/components/portal/PageHeader.vue";
import {
  listAdminWorkflowNodes,
  listDocuments,
  listWorkflows,
  type DocumentItem,
  type WorkflowNode
} from "@/api/documents";
import DocumentLibrary from "./components/DocumentLibrary.vue";
import WorkflowAdminDrawer from "./components/WorkflowAdminDrawer.vue";
import WorkflowMap from "./components/WorkflowMap.vue";
import {
  WORKFLOW_TABS,
  adminTabForGuideTab,
  filterWorkflowNodesForGuideTab,
  type WorkflowGuideTabKey
} from "./logic/workflow";

defineOptions({ name: "DocumentCenter" });

const isAdmin = computed(() =>
  (useUserStoreHook().roles ?? []).includes("admin")
);

const activeTab = ref<WorkflowGuideTabKey>("ops");
const adminVisible = ref(false);
const activeWorkflowNodeId = ref<number | null>(null);
const documents = ref<DocumentItem[]>([]);
const workflows = ref<WorkflowNode[]>([]);

const documentsLoading = ref(false);
const workflowsLoading = ref(false);

const visibleWorkflows = computed(() =>
  workflows.value.filter(node => node.is_active)
);

const activeWorkflowNodes = computed(() => {
  if (activeTab.value === "library") return [];
  return filterWorkflowNodesForGuideTab(
    visibleWorkflows.value,
    activeTab.value
  );
});

const adminGuideType = computed(() => adminTabForGuideTab(activeTab.value));

const adminInitialNodeId = computed(() =>
  activeTab.value === "library" ? null : activeWorkflowNodeId.value
);

function unwrapResponse<T>(response: unknown): T {
  return ((response as any)?.data ?? response) as T;
}

async function loadDocuments() {
  documentsLoading.value = true;
  try {
    const response = await listDocuments();
    documents.value = unwrapResponse<DocumentItem[]>(response);
  } catch (error) {
    ElMessage.error("资料库加载失败，请稍后重试");
    throw error;
  } finally {
    documentsLoading.value = false;
  }
}

async function loadWorkflowNodes() {
  workflowsLoading.value = true;
  try {
    const response = await (isAdmin.value
      ? listAdminWorkflowNodes()
      : listWorkflows());
    workflows.value = unwrapResponse<WorkflowNode[]>(response);
  } catch (error) {
    ElMessage.error("流程指南加载失败，请稍后重试");
    throw error;
  } finally {
    workflowsLoading.value = false;
  }
}

async function reloadDocuments() {
  try {
    await loadDocuments();
  } catch {
    // loadDocuments 已给出清晰提示，这里避免组件事件产生未处理异常。
  }
}

async function loadAll() {
  await Promise.allSettled([loadDocuments(), loadWorkflowNodes()]);
}

onMounted(loadAll);
</script>

<template>
  <div class="workflow-guide-page">
    <WorkflowAdminDrawer
      v-if="adminVisible && isAdmin"
      v-model="adminVisible"
      :nodes="workflows"
      :documents="documents"
      :initial-guide-type="adminGuideType"
      :initial-node-id="adminInitialNodeId"
      @saved="loadAll"
    />

    <template v-else>
      <PageHeader
        title="全流程指南"
        subtitle="运营和美工跨系统入口、自动化边界与资料索引"
      >
        <div class="workflow-head-actions">
          <div class="workflow-tabs" role="tablist" aria-label="全流程指南">
            <button
              v-for="tab in WORKFLOW_TABS"
              :key="tab.key"
              type="button"
              role="tab"
              class="workflow-tab"
              :class="{ active: activeTab === tab.key }"
              :aria-selected="activeTab === tab.key"
              @click="activeTab = tab.key"
            >
              {{ tab.label }}
            </button>
          </div>
          <button
            v-if="isAdmin"
            type="button"
            class="workflow-admin-btn"
            @click="adminVisible = true"
          >
            <IconifyIconOffline icon="ph/pencil-simple" />
            管理流程
          </button>
        </div>
      </PageHeader>

      <WorkflowMap
        v-if="activeTab !== 'library'"
        :nodes="activeWorkflowNodes"
        :loading="workflowsLoading"
        @active-node-change="node => (activeWorkflowNodeId = node?.id ?? null)"
      />
      <DocumentLibrary
        v-else
        :list="documents"
        :loading="documentsLoading"
        :is-admin="isAdmin"
        :nodes="visibleWorkflows"
        @reload="reloadDocuments"
      />
    </template>
  </div>
</template>

<style scoped lang="scss">
.workflow-guide-page {
  display: flex;
  flex-direction: column;
  min-width: 0;
}

.workflow-head-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
  justify-content: flex-end;
  min-width: 0;
}

.workflow-tabs {
  display: inline-flex;
  flex-wrap: wrap;
  gap: 6px;
  justify-content: flex-end;
}

.workflow-tab {
  min-height: 32px;
  padding: 5px 12px;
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
    color: var(--brand-600);
    border-color: color-mix(in srgb, var(--brand-600) 36%, var(--line));
  }

  &.active {
    color: var(--ink-0);
    background: var(--brand-600);
    border-color: var(--brand-600);
  }
}

.workflow-admin-btn {
  display: inline-flex;
  gap: 5px;
  align-items: center;
  min-height: 32px;
  padding: 5px 12px;
  color: var(--brand-600);
  font-size: var(--text-sm);
  font-weight: 600;
  cursor: pointer;
  background: color-mix(in srgb, var(--brand-600) 8%, var(--surface-panel));
  border: 1px solid color-mix(in srgb, var(--brand-600) 34%, var(--line));
  border-radius: var(--radius-lg);
  transition:
    color 0.16s,
    background 0.16s,
    border-color 0.16s;

  &:hover {
    color: var(--ink-0);
    background: var(--brand-600);
    border-color: var(--brand-600);
  }
}

@media (max-width: 640px) {
  .workflow-head-actions,
  .workflow-tabs {
    justify-content: flex-start;
    width: 100%;
  }

  .workflow-admin-btn {
    width: 100%;
    justify-content: center;
  }
}
</style>
