<script setup lang="ts">
import { onMounted, onBeforeUnmount, ref, watch } from "vue";
import { getMyDigitalTasks } from "@/api/digital-work";
import { getToken, userKey } from "@/utils/auth";
import { useUserStoreHook } from "@/store/modules/user";
import { emitter } from "@/utils/mitt";

defineProps<{ inline?: boolean }>();

const count = ref(0);
let revision = 0;
let timer: ReturnType<typeof setInterval>;

async function refresh() {
  const request = ++revision;
  const token = getToken()?.accessToken;
  if (!token) {
    count.value = 0;
    return;
  }
  try {
    // 使用服务端当前处理人查询的总数，不使用页面筛选或当前分页条数。
    const result = await getMyDigitalTasks({ page: 1, page_size: 1 });
    if (request === revision && token === getToken()?.accessToken) {
      count.value = result.available ? result.total : 0;
    }
  } catch {
    if (request === revision) count.value = 0;
  }
}

function reset() {
  count.value = 0;
  void refresh();
}

function onStorage(event: StorageEvent) {
  if (event.key === userKey || event.key === null) reset();
}

function onVisible() {
  if (!document.hidden) void refresh();
}

watch(() => useUserStoreHook().username, reset);
onMounted(() => {
  void refresh();
  timer = setInterval(onVisible, 30000);
  window.addEventListener("focus", onVisible);
  window.addEventListener("storage", onStorage);
  document.addEventListener("visibilitychange", onVisible);
  emitter.on("digitalWorkChanged", refresh);
});
onBeforeUnmount(() => {
  ++revision;
  clearInterval(timer);
  window.removeEventListener("focus", onVisible);
  window.removeEventListener("storage", onStorage);
  document.removeEventListener("visibilitychange", onVisible);
  emitter.off("digitalWorkChanged", refresh);
});
</script>

<template>
  <el-badge
    v-if="count > 0"
    class="digital-work-badge"
    :class="{ 'is-inline': inline }"
    :value="count"
    :max="99"
    :title="`数字化待办 ${count} 条`"
    :aria-label="`数字化待办 ${count} 条`"
  />
</template>

<style scoped>
.digital-work-badge {
  position: absolute;
  top: -8px;
  left: 12px;
  line-height: 1;
  pointer-events: none;
}

.digital-work-badge.is-inline {
  position: static;
  margin-left: 6px;
}

.digital-work-badge :deep(.el-badge__content) {
  font-family: var(--font-mono);
  font-size: var(--text-xs);
  background: var(--danger);
}
</style>
