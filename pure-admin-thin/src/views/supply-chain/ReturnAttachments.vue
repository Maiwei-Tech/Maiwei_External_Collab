<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from "vue";
import type { Asset, TaskEvent } from "@/api/supply-chain";
import AssetImage from "./AssetImage.vue";
import { returnAttachments } from "./return-images";
const props = defineProps<{ event: TaskEvent; assets: Asset[] }>();
const images = computed(() => returnAttachments(props.event, props.assets));
const container = ref<HTMLElement>();
const visible = ref(false);
let observer: IntersectionObserver | undefined;
watch(container, element => {
  observer?.disconnect();
  visible.value = false;
  if (!element) return;
  observer = new IntersectionObserver(
    entries => {
      if (entries.some(entry => entry.isIntersecting)) {
        visible.value = true;
        observer?.disconnect();
      }
    },
    { rootMargin: "200px" }
  );
  observer.observe(element);
});
onBeforeUnmount(() => observer?.disconnect());
</script>

<template>
  <div
    v-if="images.length"
    ref="container"
    class="return-attachments"
    aria-label="退回附图"
  >
    <template v-if="visible"
      ><AssetImage
        v-for="asset in images"
        :key="asset.id"
        :asset-id="asset.id"
        :alt="asset.filename"
    /></template>
  </div>
</template>

<style scoped>
.return-attachments {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-block: 12px;
  min-height: 96px;
}
.return-attachments :deep(.sc-image) {
  width: 96px;
  height: 96px;
}
</style>
