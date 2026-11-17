<script setup lang="ts">
import "./clearance-ui.scss";
import PageHeader from "@/components/portal/PageHeader.vue";
import { ref } from "vue";
import SegmentedControl from "@/components/portal/SegmentedControl.vue";
import Ledger from "./Ledger.vue";
import RetentionCosts from "./RetentionCosts.vue";
import RetentionLedger from "./RetentionLedger.vue";
defineOptions({ name: "ClearanceWarehouse" });
const view = ref("costs");
</script>
<template>
  <div class="clearance-home">
    <PageHeader
      title="仓库清仓工作台"
      subtitle="延长费用与预算 · 批准留仓核对 · 五仓明细下载"
      ><SegmentedControl
        v-model="view"
        :options="[
          { value: 'costs', label: '延长费用与预测' },
          { value: 'approved', label: '批准留仓核对' },
          { value: 'inventory', label: '库存与费用查询' }
        ]"
        aria-label="仓库工作区"
    /></PageHeader>
    <RetentionCosts v-if="view === 'costs'" role="warehouse" />
    <Ledger v-else-if="view === 'approved'" warehouse-only /><RetentionLedger
      v-else
      read-only
    />
  </div>
</template>
