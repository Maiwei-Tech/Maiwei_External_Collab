<script setup lang="ts">
import type { Candidate } from "@/api/purchase-collaboration";
defineProps<{
  profile?: Candidate["product_profile"];
  selectionPeriod?: boolean;
}>();
</script>
<template>
  <div class="product-contacts">
    <span v-if="!profile" class="muted">商品人员资料暂未读取</span>
    <template v-else>
      <div v-if="profile.status === 'unavailable'" class="muted">
        产品档案暂未读取
      </div>
      <div v-else-if="profile.matched === false" class="muted">
        产品档案未匹配 · 人员待核
      </div>
      <template v-else>
        <div :title="profile.source">
          开发人：{{ profile.developer || "未登记" }}
        </div>
      </template>
      <div
        :title="
          [
            profile.responsibility?.source,
            profile.responsibility?.basis,
            profile.responsibility?.reason,
            profile.responsibility?.queried_at
          ]
            .filter(Boolean)
            .join(' · ')
        "
      >
        采购负责人（清仓匹配）：{{
          profile.responsibility?.status === "ready"
            ? profile.responsibility.names.join("、")
            : profile.responsibility?.status === "unmatched"
              ? "待核对"
              : "暂未读取"
        }}
      </div>
      <div :title="profile.recent_order_sn || undefined">
        {{ selectionPeriod ? "选品期最近经办" : "最近采购经办" }}：{{
          profile.status === "unavailable"
            ? "暂未读取"
            : profile.recent_buyer || "未提供"
        }}
      </div>
    </template>
  </div>
</template>
<style scoped>
.product-contacts {
  margin-top: 6px;
  font-size: var(--text-reading);
  line-height: 1.6;
  color: var(--ink-body);
  overflow-wrap: anywhere;
}
.muted {
  color: var(--ink-muted);
}
</style>
