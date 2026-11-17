<script setup lang="ts">
defineProps<{
  label: string;
  value: number | string;
  caption?: string;
  tone?: "success" | "warning";
}>();
</script>

<template>
  <dl :class="['sc-workbench-stat', tone && `is-${tone}`]" :title="caption">
    <dt>
      {{ label }}
      <span v-if="caption" class="sc-visually-hidden">{{ caption }}</span>
    </dt>
    <dd>{{ value }}</dd>
  </dl>
</template>
