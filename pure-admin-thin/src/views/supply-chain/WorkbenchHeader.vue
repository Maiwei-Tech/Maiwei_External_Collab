<script setup lang="ts">
defineProps<{ title: string; subtitle?: string }>();
</script>

<template>
  <header class="sc-artwork-header">
    <div class="sc-artwork-brand">
      <img
        src="/logo.svg"
        alt=""
        class="sc-artwork-logo"
        width="32"
        height="32"
      />
      <div>
        <h1>{{ title }}</h1>
        <p v-if="subtitle">{{ subtitle }}</p>
      </div>
    </div>
    <div class="sc-artwork-header-actions"><slot /></div>
  </header>
</template>
