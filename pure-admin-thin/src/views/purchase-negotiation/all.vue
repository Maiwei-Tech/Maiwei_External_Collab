<script setup lang="ts">
import { onMounted } from "vue";
import { useRoute, useRouter } from "vue-router";

defineOptions({ name: "PurchaseNegotiationAll" });
const route = useRoute();
const router = useRouter();
onMounted(() =>
  router.replace({
    path: "/purchase-negotiation/index",
    query: { ...route.query, view: "all" }
  })
);
</script>
<template><div aria-live="polite">正在打开全部采购数据…</div></template>
