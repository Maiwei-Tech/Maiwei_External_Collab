<script setup lang="ts">
import { watch } from "vue";
import { useRoute, useRouter } from "vue-router";

defineOptions({ name: "WarehouseLegacyRedirect" });
const route = useRoute();
const router = useRouter();

watch(
  () => route.fullPath,
  () => {
    const tab = route.meta.warehouseConfirmationTab;
    if (tab !== "product" && tab !== "exception") return;
    void router.replace({
      path: "/warehouse-confirmation/index",
      query: { ...route.query, tab },
      hash: route.hash
    });
  },
  { immediate: true }
);
</script>

<template>
  <div v-loading="true" aria-label="正在打开仓库确认" />
</template>
