<script setup lang="ts">
import { onBeforeUnmount, ref, watch } from "vue";
import {
  getPersonalSummary,
  type PersonalWorkSummary
} from "@/api/supply-chain";
import WorkbenchStat from "./WorkbenchStat.vue";
import { errorMessage, RequestGate } from "./logic";

const props = defineProps<{ previewUserId?: number; revision: number }>();
const data = ref<PersonalWorkSummary | null>(null);
const loading = ref(false);
const error = ref("");
const gate = new RequestGate();
async function load() {
  const request = gate.begin();
  data.value = null;
  error.value = "";
  loading.value = true;
  try {
    const result = await getPersonalSummary(
      props.previewUserId,
      request.signal
    );
    if (request.current()) data.value = result;
  } catch (e) {
    if (request.current()) error.value = errorMessage(e);
  } finally {
    if (request.current()) loading.value = false;
  }
}
watch(() => [props.previewUserId, props.revision], load, { immediate: true });
onBeforeUnmount(() => gate.cancel());
</script>

<template>
  <section
    class="sc-personal-summary"
    aria-label="个人工作概览"
    :aria-busy="loading"
  >
    <el-alert
      v-if="error"
      title="个人概览暂不可用"
      :description="error"
      type="error"
      :closable="false"
    >
      <el-button text @click="load">重试</el-button>
    </el-alert>
    <div class="sc-personal-metrics">
      <WorkbenchStat label="待开始" :value="data?.counts.assigned ?? '--'" />
      <WorkbenchStat label="寻源中" :value="data?.counts.sourcing ?? '--'" />
      <WorkbenchStat
        label="退回修改"
        :value="data?.counts.returned ?? '--'"
        tone="warning"
      />
      <WorkbenchStat
        label="待审核"
        :value="data?.counts.pending_review ?? '--'"
      />
      <WorkbenchStat
        label="今日审核通过"
        :value="data?.approved_today ?? '--'"
        tone="success"
        :caption="data?.today"
      />
      <WorkbenchStat
        label="本月审核通过"
        :value="data?.approved_month ?? '--'"
        tone="success"
        :caption="data?.month"
      />
    </div>
  </section>
</template>
