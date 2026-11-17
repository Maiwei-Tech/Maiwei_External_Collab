<script setup lang="ts">
import EmptyState from "@/components/portal/EmptyState.vue";
import { useRouter } from "vue-router";
const router = useRouter();
</script>

<template>
  <EmptyState title="当前版本尚未接入此页面">
    <p class="unavailable-note">菜单已配置，但页面组件未部署。请联系数字化部门核对版本。</p>
    <el-button @click="router.push('/welcome')">返回首页</el-button>
  </EmptyState>
</template>

<style scoped>
.unavailable-note {
  font-size: var(--text-base);
  color: var(--ink-body);
  margin-bottom: 16px;
}
</style>
