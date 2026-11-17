<script setup lang="ts">
import { onActivated, onBeforeUnmount, onDeactivated, ref, watch } from "vue";
import { Refresh } from "@element-plus/icons-vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import { useUserStore } from "@/store/modules/user";
import {
  checkJukeboxStatus,
  getJukeboxTicket,
  loadJukeboxSdk
} from "@/api/jukebox";
import { connectJukebox } from "./session";

defineOptions({ name: "LegacyJukebox" });
const user = useUserStore();
const element = ref<HTMLElement>();
const active = ref(true);
const error = ref("");
const loading = ref(false);
let connection: ReturnType<typeof connectJukebox> | undefined;

function cleanup() {
  connection?.destroy();
  connection = undefined;
}

function start() {
  cleanup();
  error.value = "";
  loading.value = false;
  if (!active.value || !element.value || !user.username) return;
  loading.value = true;
  const current = connectJukebox({
    element: element.value,
    checkStatus: checkJukeboxStatus,
    getTicket: getJukeboxTicket,
    loadSdk: loadJukeboxSdk,
    onError(issue) {
      const detail = (issue as any)?.response?.data?.detail;
      error.value =
        typeof detail === "string"
          ? detail
          : issue instanceof Error
            ? issue.message
            : "点歌台暂时不可用，请稍后重试";
    }
  });
  connection = current;
  current.ready.finally(() => {
    if (connection === current) loading.value = false;
  });
}

watch([element, active, () => user.username], start, { flush: "post" });
onActivated(() => {
  active.value = true;
});
onDeactivated(() => {
  active.value = false;
  cleanup();
});
onBeforeUnmount(cleanup);
</script>

<template>
  <section v-loading="loading" class="jukebox-page" aria-label="点歌台">
    <EmptyState v-if="error" title="点歌台暂未连接" :description="error">
      <el-button :icon="Refresh" @click="start">重新连接</el-button>
    </EmptyState>
    <div v-show="!error" ref="element" class="jukebox-host" />
  </section>
</template>

<style scoped lang="scss">
.jukebox-page {
  min-width: 0;
  min-height: 360px;
  color: var(--ink-body);
}

.jukebox-host {
  width: 100%;
  min-width: 0;
}

:deep(.pe-desc) {
  max-width: 640px;
  font-size: var(--text-sm);
  overflow-wrap: anywhere;
}
</style>
