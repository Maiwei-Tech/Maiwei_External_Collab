<script setup lang="ts">
import { onActivated, onBeforeUnmount, onDeactivated, ref, watch } from "vue";
import { Refresh } from "@element-plus/icons-vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import { checkJukeboxStatus } from "@/api/jukebox";
import { useUserStore } from "@/store/modules/user";
import LegacyJukebox from "./LegacyJukebox.vue";
import ApiJukebox from "./ApiJukebox.vue";

defineOptions({ name: "Jukebox" });
const user = useUserStore();
const active = ref(true);
const mode = ref<"legacy" | "api">();
const admin = ref(false);
const error = ref("");
let scope: AbortController | undefined;

async function start() {
  scope?.abort();
  mode.value = undefined;
  error.value = "";
  admin.value = false;
  if (!active.value || !user.username) return;
  const current = new AbortController();
  scope = current;
  try {
    const result = await checkJukeboxStatus(current.signal);
    if (current.signal.aborted) return;
    mode.value = result.mode ?? "legacy";
    admin.value = result.can_view_records === true;
  } catch (issue) {
    if (!current.signal.aborted) {
      const detail = (issue as any)?.response?.data?.detail;
      error.value =
        typeof detail === "string" ? detail : "点歌台暂时不可用，请稍后重试";
    }
  }
}

watch([active, () => user.username], start, { immediate: true });
onActivated(() => {
  active.value = true;
});
onDeactivated(() => {
  active.value = false;
  scope?.abort();
});
onBeforeUnmount(() => scope?.abort());
</script>

<template>
  <section class="jukebox-page" aria-label="点歌台">
    <EmptyState v-if="error" title="点歌台暂未连接" :description="error">
      <el-button :icon="Refresh" @click="start">重新连接</el-button>
    </EmptyState>
    <template v-else-if="active && user.username">
      <ApiJukebox
        v-if="mode === 'api'"
        :key="user.username"
        :can-view-records="admin"
      />
      <LegacyJukebox v-else-if="mode === 'legacy'" />
      <div
        v-else
        v-loading="true"
        class="connecting"
        aria-label="正在连接点歌服务"
      />
    </template>
  </section>
</template>

<style scoped>
.jukebox-page.main-content {
  /* 外壳的 .main-content 给了 margin-top:16px。这是块占满屏的娱乐界面，
     顶上那截留白只会把它往下推。
     ⚠️ 必须带上 .main-content 一起写：两边都是 scoped，
     `.jukebox-page[data-v-A]` 与 `.main-content[data-v-B]` 特异性都是 (0,2,0)，
     同分时后写的赢，而外壳那条在后面。 */
  margin-top: 0;
  min-width: 0;
  color: var(--ink-body);
}

.connecting {
  min-height: 360px;
}
</style>
