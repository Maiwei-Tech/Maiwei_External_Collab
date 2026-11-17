<script setup lang="ts">
import {
  computed,
  onBeforeUnmount,
  onMounted,
  reactive,
  ref,
  watch
} from "vue";
import { Refresh } from "@element-plus/icons-vue";
import { getMeta, type Meta } from "@/api/supply-chain";
import PageHeader from "@/components/portal/PageHeader.vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import ImportPanel from "./ImportPanel.vue";
import TemplateDownload from "./TemplateDownload.vue";
import TaskDrawer from "./TaskDrawer.vue";
import { errorMessage, RequestGate } from "./logic";
import SegmentedControl from "@/components/portal/SegmentedControl.vue";

defineOptions({ name: "ListingLocalProducts" });
const meta = ref<Meta | null>(null);
const loading = ref(false);
const error = ref("");
const revision = ref(0);
const taskId = ref<number | null>(null);
const drawerOpen = ref(false);
const gate = new RequestGate();
const mode = ref<"jingpu" | "standard">("jingpu");
const visited = reactive(new Set(["jingpu"]));
const busy = reactive<Record<string, boolean>>({});
const modeOptions = computed(() => [
  {
    value: "jingpu" as const,
    label: "精铺直接录入",
    disabled: Object.values(busy).some(Boolean)
  },
  {
    value: "standard" as const,
    label: "标准模板录入",
    disabled: Object.values(busy).some(Boolean)
  }
]);
watch(mode, value => visited.add(value));
const workspaceMeta = computed(() =>
  meta.value ? { ...meta.value, can_manage: false, can_source: false } : null
);
async function initialize() {
  const request = gate.begin();
  loading.value = true;
  error.value = "";
  try {
    const result = await getMeta(request.signal);
    if (request.current()) meta.value = result;
  } catch (e) {
    if (request.current()) error.value = errorMessage(e);
  } finally {
    if (request.current()) loading.value = false;
  }
}
function openTask(id: number) {
  taskId.value = id;
  drawerOpen.value = true;
}
onMounted(initialize);
onBeforeUnmount(() => gate.cancel());
</script>

<template>
  <main class="supply-chain sc-operations sc-local-products">
    <PageHeader
      title="本地录入产品"
      :subtitle="
        mode === 'jingpu'
          ? '读取当前工作表，按已填写资料录入领星；共用子品只建一次。'
          : '上传模板，补充资料并预检后录入领星。'
      "
    >
      <template v-if="meta?.can_import">
        <SegmentedControl
          v-model="mode"
          :options="modeOptions"
          aria-label="产品录入方式"
        />
        <TemplateDownload mode="direct" business-line="jingpu" />
        <TemplateDownload mode="direct" business-line="puhuo" />
      </template>
      <el-button
        class="studio-ghost"
        :icon="Refresh"
        :loading="loading"
        aria-label="刷新录入记录"
        @click="meta ? revision++ : initialize()"
        >刷新</el-button
      >
    </PageHeader>
    <div
      v-if="loading"
      v-loading="loading"
      class="sc-loading"
      aria-label="加载录入页面"
    />
    <EmptyState v-else-if="error" title="录入页面加载失败" :description="error">
      <el-button @click="initialize">重试</el-button>
    </EmptyState>
    <template v-else-if="workspaceMeta?.can_import">
      <SectionCard
        v-for="option in modeOptions"
        v-show="mode === option.value"
        :key="option.value"
        :title="option.label"
      >
        <p class="sc-muted">
          模板中的“选品时间”用于开品归日，请填写实际选品日期（YYYY-MM-DD）；未填按领星创建日，实际上传时间保持不变。
        </p>
        <ImportPanel
          v-if="visited.has(option.value)"
          mode="direct"
          :direct-mode="option.value"
          :show-template="false"
          :revision="revision"
          @changed="revision++"
          @open="openTask"
          @busy="busy[option.value] = $event"
        />
      </SectionCard>
      <TaskDrawer
        v-model="drawerOpen"
        :task-id="taskId"
        :meta="workspaceMeta"
        @open-task="openTask"
        @changed="revision++"
      />
    </template>
    <EmptyState
      v-else-if="meta"
      title="暂无产品录入权限"
      description="请联系管理员核对运营权限。"
    />
  </main>
</template>

<style lang="scss" src="./supply-chain.scss" />
<style scoped>
.sc-local-products {
  display: flex;
  flex-direction: column;
  gap: 16px;
}
</style>
