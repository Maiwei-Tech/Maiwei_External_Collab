<script setup lang="ts">
import type { Shop } from "@/api/store-lifecycle";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import MonitoringAction from "./MonitoringAction.vue";
import {
  label,
  numberText,
  recordedAccountStatus,
  sourceText,
  todoLabel,
  tone
} from "./shared";
defineProps<{ items: Shop[]; canManage: boolean }>();
defineEmits<{
  navigate: [view: string, id: string];
  todo: [shop: Shop, todo: NonNullable<Shop["todos"]>[number]];
  refresh: [changed: boolean];
}>();
</script>
<template>
  <div class="sl-mobile-shops">
    <article v-for="shop in items" :key="shop.id" class="sl-mobile-shop">
      <div class="sl-actions sl-mobile-heading">
        <button
          class="sl-row-action sl-shop-entry"
          @click="$emit('navigate', 'detail', shop.id)"
        >
          <strong>{{ shop.name }}</strong>
          <span class="sl-muted"
            >{{ shop.marketplace_label || "站点待核" }} ·
            {{ shop.owner_name || "负责人未分配" }}</span
          >
        </button>
        <StatusBadge :tone="tone(shop.stage)">{{
          label(shop.stage)
        }}</StatusBadge>
      </div>
      <dl class="sl-mobile-metrics">
        <div>
          <dt>链接数</dt>
          <dd>{{ numberText(shop.snapshot?.listing_count?.value) }}</dd>
        </div>
        <div>
          <dt>FBA可售（件）</dt>
          <dd>{{ numberText(shop.snapshot?.fba_available?.value) }}</dd>
        </div>
      </dl>
      <div
        v-for="todo in shop.todos?.slice(0, 2)"
        :key="todo.id || todo.type"
        class="sl-mobile-todo"
      >
        <button class="sl-row-action" @click="$emit('todo', shop, todo)">
          {{ todoLabel(todo) }} →
        </button>
      </div>
      <details>
        <summary>
          账号与数据状态<template v-if="(shop.todos?.length || 0) > 2">
            · 还有 {{ shop.todos!.length - 2 }} 项待办</template
          >
        </summary>
        <p v-if="recordedAccountStatus(shop.account_status)">
          亚马逊账号：{{ recordedAccountStatus(shop.account_status) }}
        </p>
        <p>
          ERP：{{ shop.erp_authorization?.value || label(shop.sync_status) }} ·
          {{ label(shop.erp_authorization?.quality) }}
        </p>
        <p>链接数：{{ sourceText(shop.snapshot?.listing_count) }}</p>
        <p>FBA可售：{{ sourceText(shop.snapshot?.fba_available) }}</p>
        <button
          v-for="todo in shop.todos?.slice(2)"
          :key="todo.id || todo.type"
          class="sl-row-action"
          @click="$emit('todo', shop, todo)"
        >
          {{ todoLabel(todo) }} →
        </button>
      </details>
      <div class="sl-actions">
        <button
          v-if="shop.monitored !== false"
          class="sl-row-action"
          @click="$emit('navigate', 'cycle', shop.id)"
        >
          经营周期
        </button>
        <button
          class="sl-row-action"
          @click="$emit('navigate', 'detail', shop.id)"
        >
          店铺详情
        </button>
        <MonitoringAction
          v-if="canManage"
          :shop="shop"
          inline
          @refresh="changed => $emit('refresh', changed)"
        />
      </div>
    </article>
  </div>
</template>
<style scoped lang="scss">
.sl-mobile-shops {
  display: none;
}
.sl-mobile-shop {
  padding: 16px;
  border-bottom: 1px solid var(--line);
}
.sl-mobile-heading {
  justify-content: space-between;
}
.sl-mobile-metrics {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
  margin: 12px 0;
}
dt {
  color: var(--ink-muted);
  font-size: var(--text-reading);
}
dd {
  margin: 4px 0 0;
  color: var(--ink-strong);
  font-size: var(--text-lg);
  font-variant-numeric: tabular-nums;
}
summary {
  cursor: pointer;
  color: var(--ink-muted);
  padding: 10px 0;
}
.sl-mobile-todo .sl-row-action {
  padding-inline: 0;
  text-align: start;
}
@media (max-width: 760px) {
  .sl-mobile-shops {
    display: block;
  }
}
</style>
