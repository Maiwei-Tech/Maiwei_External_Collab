<script setup lang="ts">
/**
 * 歌名。能拼出来源平台(网易云 / QQ)的歌曲页就渲染成外链,否则纯文本。
 *
 * 判定与消毒全在 [`songLink.ts`](./songLink.ts) —— 这里只负责渲染,
 * 不要在模板里另起一套拼 URL 的逻辑。
 */
import { computed } from "vue";
import type { Song } from "@/api/jukebox";
import { songUrl, songLinkLabel } from "./songLink";

const props = defineProps<{ song: Song }>();
const href = computed(() => songUrl(props.song));
</script>

<template>
  <a
    v-if="href"
    class="song-link"
    :href="href"
    target="_blank"
    rel="noopener noreferrer"
    :title="songLinkLabel(song)"
    >{{ song.title }}</a
  >
  <span v-else>{{ song.title }}</span>
</template>

<style scoped>
/* 平时和普通标题一模一样,只有鼠标压上去才露出下划线 ——
 * 六处歌名全变成蓝色链接会把页面搞得很吵。 */
.song-link {
  color: inherit;
  text-decoration: none;
}

.song-link:hover,
.song-link:focus-visible {
  text-decoration: underline;
  text-underline-offset: 3px;
}
</style>
