<script setup lang="ts">
import type { ImportNotification } from "@/api/supply-chain";
import { uploadTime } from "./logic";

defineProps<{ notices: ImportNotification[]; disabled: boolean }>();
const emit = defineEmits<{ retry: [id: number]; refresh: [] }>();
</script>

<template>
  <section v-if="notices.length" aria-label="飞书分配提醒">
    <el-alert
      v-for="notice in notices"
      :key="notice.id"
      class="sc-feedback"
      :title="`飞书分配提醒 · ${notice.recipient_name || '供应链主管'}${notice.count ? ` · ${notice.count} 个 SKU` : ''}`"
      :type="
        notice.status === 'sent'
          ? 'success'
          : ['not_sent', 'unknown', 'sending'].includes(notice.status)
            ? 'warning'
            : 'info'
      "
      :closable="false"
      show-icon
    >
      <p>{{ notice.message }}</p>
      <div class="sc-actions">
        <span v-if="notice.sent_at"
          >发送时间 {{ uploadTime(notice.sent_at) }}</span
        >
        <el-button
          v-if="notice.can_retry"
          text
          :disabled="disabled"
          @click="emit('retry', notice.id)"
          >重试通知</el-button
        >
        <el-button text :disabled="disabled" @click="emit('refresh')"
          >刷新通知状态</el-button
        >
      </div>
    </el-alert>
  </section>
</template>
