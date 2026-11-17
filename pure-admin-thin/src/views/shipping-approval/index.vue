<script setup lang="ts">
import { computed } from "vue";
import { useRoute } from "vue-router";
import PageHeader from "@/components/portal/PageHeader.vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import ApprovalPanel from "./ApprovalPanel.vue";
const route = useRoute();
const batchId = computed(() =>
  typeof route.query.batch === "string" ? route.query.batch : ""
);
</script>
<template>
  <main class="shipping-approval-page">
    <PageHeader
      title="发货计划审批"
      subtitle="核对每张发货计划后，上传附件并发起飞书审批"
    />
    <SectionCard>
      <ApprovalPanel :batch-id="batchId" />
    </SectionCard>
  </main>
</template>
<style scoped>
.shipping-approval-page {
  padding: 20px;
  display: grid;
  gap: 16px;
}
</style>
