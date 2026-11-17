<script setup lang="ts">
import { Refresh, RefreshRight } from "@element-plus/icons-vue";
import type { ArchiveState } from "@/api/supply-chain";
import { archiveLabels } from "./archive";

defineProps<{ archive: ArchiveState; disabled: boolean; readOnly?: boolean }>();
defineEmits<{ retry: []; refresh: [] }>();
const pathLabels = {
  workbook: "原表",
  working_images: "工作图片",
  daily_images: "每日图库",
  shared_images: "共享图库"
};
</script>

<template>
  <section class="sc-section" aria-label="共享盘归档">
    <el-alert
      :title="`共享盘：${archiveLabels[archive.status] || archive.status}`"
      :description="archive.message"
      :type="
        archive.status === 'completed'
          ? 'success'
          : ['queued', 'running'].includes(archive.status)
            ? 'info'
            : 'warning'
      "
      :closable="false"
      show-icon
    />
    <details>
      <summary>保存位置</summary>
      <dl>
        <template v-for="(label, key) in pathLabels" :key="key">
          <dt>{{ label }}</dt>
          <dd>{{ archive.paths[key] || "等待分配文件名" }}</dd>
        </template>
      </dl>
    </details>
    <div class="sc-actions">
      <el-button :icon="Refresh" :disabled="disabled" @click="$emit('refresh')"
        >刷新归档状态</el-button
      >
      <el-button
        v-if="archive.can_retry && !readOnly"
        :icon="RefreshRight"
        :disabled="disabled"
        @click="$emit('retry')"
        >重试归档</el-button
      >
    </div>
  </section>
</template>

<style scoped>
dl {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr);
  gap: 10px;
  font-size: var(--text-base);
}
dd {
  margin: 0;
  overflow-wrap: anywhere;
}
summary {
  margin-block: 12px;
  cursor: pointer;
  font-size: var(--text-base);
}
</style>
