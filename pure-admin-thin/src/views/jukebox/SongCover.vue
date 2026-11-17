<script setup lang="ts">
import { ref, watch } from "vue";
import { Headset } from "@element-plus/icons-vue";

const props = defineProps<{
  src?: string | null;
  title: string;
  /** lg 用于「正在播放」的主视觉,默认 sm 用于列表行 */
  size?: "sm" | "lg" | "card";
}>();
const failed = ref(false);
watch(
  () => props.src,
  () => {
    failed.value = false;
  }
);
</script>

<template>
  <img
    v-if="src && !failed"
    :src="src"
    :alt="`${title}专辑封面`"
    class="cover"
    :class="[size === 'lg' && 'cover-lg', size === 'card' && 'cover-card']"
    loading="lazy"
    referrerpolicy="no-referrer"
    @error="failed = true"
  />
  <span
    v-else
    class="cover cover-fallback"
    :class="[size === 'lg' && 'cover-lg', size === 'card' && 'cover-card']"
    role="img"
    :aria-label="`${title}暂无可用封面`"
  >
    <el-icon><Headset /></el-icon>
  </span>
</template>

<style scoped>
.cover {
  flex-shrink: 0;
  width: 48px;
  height: 48px;
  object-fit: cover;
  border-radius: 7px;
}

.cover-fallback {
  display: grid;
  place-items: center;
  color: var(--ink-muted);
  background: var(--surface-sunken);
}

.cover-card {
  width: 100%;
  height: auto;
  aspect-ratio: 1;
  border-radius: 10px;
}

.cover-lg {
  width: 260px;
  height: 260px;
  border-radius: 14px;
  box-shadow: var(--jb-art-shadow, 0 10px 30px rgb(10 14 20 / 18%));
}

.cover-lg :deep(svg) {
  width: 30px;
  height: 30px;
}

@media (max-width: 640px) {
  .cover {
    width: 42px;
    height: 42px;
  }

  /* .cover 与 .cover-card 特异度相同、媒体查询不加权 —— 后写的 .cover 会赢。
   * 变体必须在这里重申,否则搜索网格的封面在手机上塌成 42px。 */
  .cover-card {
    width: 100%;
    height: auto;
  }

  .cover-lg {
    width: 120px;
    height: 120px;
    border-radius: 12px;
  }
}
</style>
