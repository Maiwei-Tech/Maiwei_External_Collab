<script setup lang="ts">
import { onBeforeUnmount, ref, watch } from "vue";
import {
  negotiationResultImage,
  type ResultScreenshot
} from "@/api/purchase-collaboration";
const props = defineProps<{
  taskId: string;
  images: ResultScreenshot[];
  params?: object;
}>();
const rows = ref<{ image: ResultScreenshot; url: string; error: boolean }[]>(
  []
);
const loading = ref(false);
let generation = 0;
function clear() {
  rows.value.forEach(row => {
    if (row.url) URL.revokeObjectURL(row.url);
  });
  rows.value = [];
}
async function load() {
  const current = ++generation;
  clear();
  loading.value = true;
  const loaded = await Promise.all(
    props.images.map(async image => {
      try {
        const blob = await negotiationResultImage(
          props.taskId,
          image.id,
          props.params
        );
        if (!blob.size || !blob.type.startsWith("image/"))
          throw new Error("Invalid image response");
        return { image, url: URL.createObjectURL(blob), error: false };
      } catch {
        return { image, url: "", error: true };
      }
    })
  );
  if (generation !== current) {
    loaded.forEach(row => {
      if (row.url) URL.revokeObjectURL(row.url);
    });
    return;
  }
  rows.value = loaded;
  loading.value = false;
}
watch(() => [props.taskId, props.images, props.params], load, {
  immediate: true
});
onBeforeUnmount(() => {
  generation++;
  clear();
});
function openImage(event: KeyboardEvent) {
  (event.currentTarget as HTMLElement).querySelector("img")?.click();
}
</script>
<template>
  <div v-loading="loading" class="result-images" aria-label="议价聊天截图">
    <div v-for="row in rows" :key="row.image.id" class="result-image">
      <el-image
        v-if="row.url"
        :src="row.url"
        :alt="row.image.name"
        fit="contain"
        :preview-src-list="rows.filter(item => item.url).map(item => item.url)"
        :initial-index="
          rows
            .filter(item => item.url)
            .findIndex(item => item.image.id === row.image.id)
        "
        preview-teleported
        tabindex="0"
        role="button"
        :aria-label="`放大聊天截图 ${row.image.name}`"
        @keydown.enter.prevent="openImage"
        @keydown.space.prevent="openImage"
      />
      <span>{{ row.image.name }}</span>
      <el-button v-if="row.error" class="studio-ghost" @click="load"
        >截图未读取，重试</el-button
      >
    </div>
    <span v-if="loading">正在读取截图…</span>
  </div>
</template>
<style scoped>
.result-images {
  display: flex;
  gap: 12px;
  flex-wrap: wrap;
  min-height: 32px;
}
.result-image {
  display: flex;
  flex-direction: column;
  gap: 6px;
  width: 120px;
  font-size: var(--text-reading);
  overflow-wrap: anywhere;
}
.result-image :deep(.el-image) {
  height: 100px;
  border: 1px solid var(--line-strong);
  border-radius: var(--radius-control);
  cursor: zoom-in;
}
</style>
