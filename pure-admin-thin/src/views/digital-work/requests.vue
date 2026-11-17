<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import PageHeader from "@/components/portal/PageHeader.vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import { getMeta, type Meta } from "@/api/digital-work";
import DemandSubmission from "./DemandSubmission.vue";
import DemandDrawer from "./DemandDrawer.vue";
import TeamProgress from "./TeamProgress.vue";
import SopDrawer from "./SopDrawer.vue";
import { errorText } from "./constants";

defineOptions({ name: "DigitalRequests" });
const route = useRoute();
const router = useRouter();
const meta = ref<Meta | null>(null);
const loading = ref(false);
const error = ref("");
const drawer = ref(false);
const selectedId = ref<number | null>(null);
const sopOpen = ref(false);
const refreshKey = ref(0);
const formKey = ref(0);
const listView = computed(
  () => route.query.view === "list" || !!route.query.demand
);
// 同一需求详情和原需求人进度视图继续复用；此工具不承载内部开发负荷。
const requesterMeta = computed(
  () => meta.value && { ...meta.value, workspace_role: "requester" as const }
);

function openDemand(id: number) {
  selectedId.value = id;
  drawer.value = true;
}
function openLinkedDemand() {
  const id = Number(route.query.demand);
  if (meta.value && Number.isInteger(id) && id > 0) openDemand(id);
}
function showList() {
  void router.push({
    path: "/digital-requests/index",
    query: { view: "list" }
  });
}
async function load() {
  loading.value = true;
  error.value = "";
  try {
    meta.value = await getMeta();
    refreshKey.value++;
    openLinkedDemand();
  } catch (e) {
    meta.value = null;
    error.value = errorText(e);
  } finally {
    loading.value = false;
  }
}
function submitted() {
  formKey.value++;
  refreshKey.value++;
  showList();
}
watch(() => route.query.demand, openLinkedDemand);
onMounted(load);
</script>

<template>
  <div class="digital-requests-page">
    <PageHeader
      :title="listView ? '我的数字化需求' : '提交数字化需求'"
      :subtitle="
        listView
          ? '查看本人需求的进展，补充资料或验收交付结果。'
          : '向数字化部门提出需求，说明你希望解决的业务问题。'
      "
      icon="ep/notebook"
    >
      <el-button @click="sopOpen = true">流程说明</el-button>
      <el-button
        v-if="listView"
        type="primary"
        @click="router.push('/digital-requests/index')"
        >提交新需求</el-button
      >
      <el-button v-else @click="showList">我的需求</el-button>
    </PageHeader>
    <NoticeBar
      v-if="error"
      tone="danger"
      title="需求工具加载失败"
      :description="error"
    >
      <template #actions
        ><el-button :loading="loading" @click="load">重试</el-button></template
      >
    </NoticeBar>
    <div v-loading="loading" class="request-content" :inert="loading">
      <template v-if="meta">
        <div v-show="!listView" class="submission-layout">
          <SectionCard title="需求内容">
            <template #extra
              ><span class="help">带 * 的为必填项</span></template
            >
            <DemandSubmission
              :key="`${meta.user_id}:${formKey}`"
              :meta="meta"
              @created="submitted"
            />
          </SectionCard>
          <aside class="submission-process" aria-label="需求提交后的流程">
            <h3>提交后会怎样</h3>
            <ol>
              <li
                v-for="(step, index) in [
                  ['提交需求', '提出需求的业务同事'],
                  ['受理 / 分配', meta.coordinator_name],
                  ['对接 / 开发', '指定开发人'],
                  ['验收 / 归档', '提出需求的业务同事']
                ]"
                :key="step[0]"
              >
                <span class="step-number">{{ index + 1 }}</span>
                <div>
                  <strong>{{ step[0] }}</strong
                  ><span>{{ step[1] }}</span>
                </div>
              </li>
            </ol>
            <p>提交后，可在“我的需求”查看进度、补充资料和验收结果。</p>
          </aside>
        </div>
        <TeamProgress
          v-if="listView && requesterMeta"
          :meta="requesterMeta"
          :refresh-key="refreshKey"
          fixed-perspective="requester"
          @handle="openDemand"
        />
        <DemandDrawer
          :id="selectedId"
          v-model:open="drawer"
          :meta="meta"
          @changed="refreshKey++"
        />
      </template>
    </div>
    <SopDrawer v-model:open="sopOpen" />
  </div>
</template>

<style scoped lang="scss">
.digital-requests-page {
  min-width: 0;
  color: var(--ink-body);
  font: var(--text-base) var(--font-sans);
  line-height: 1.7;
}
.request-content {
  min-height: 240px;
}
.submission-layout {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 250px;
  align-items: start;
  gap: 24px;
}
.help {
  color: var(--ink-muted);
  font-size: var(--text-reading);
}
.submission-process {
  padding: 16px 0;
  h3 {
    margin: 0;
    color: var(--ink-strong);
    font-size: var(--text-base);
    font-weight: 600;
  }
  ol {
    display: grid;
    gap: 20px;
    margin: 16px 0 24px;
    padding: 0;
    list-style: none;
  }
  li {
    display: flex;
    align-items: flex-start;
    gap: 12px;
  }
  li div {
    display: grid;
    gap: 3px;
  }
  strong {
    color: var(--ink-body);
    font-size: var(--text-base);
    font-weight: 500;
  }
  li div span,
  p {
    margin: 0;
    color: var(--ink-muted);
    font-size: var(--text-reading);
  }
}
.step-number {
  display: grid;
  flex: none;
  place-items: center;
  width: 24px;
  height: 24px;
  border: 1px solid var(--line-strong);
  border-radius: var(--radius-pill);
  color: var(--ink-muted);
  font: var(--text-reading) var(--font-mono);
}
@media (max-width: 900px) {
  .submission-layout {
    grid-template-columns: minmax(0, 1fr);
    gap: 16px;
  }
  .submission-process ol {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
@media (max-width: 480px) {
  .submission-process ol {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
