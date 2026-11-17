<script setup lang="ts">
import type { QueueEntry } from "@/api/jukebox";
import SongCover from "./SongCover.vue";
import SongTitle from "./SongTitle.vue";

// 不显示数字序号：顺序由行的先后本身交代，再标一遍是废话。
// 认出自己的歌靠整行染色 + 「我点的」，后者不依赖颜色。
// ⚠️「我点的」与 ETA 并排，不是二选一。写成 v-else-if 链的时候，
// item.mine 抢在 meta 前面，于是**唯独自己点的那首**不显示「约 N 分钟后播放」——
// 而那正是来这一页的人最想知道的数字。「我的列表」里也没有这个数，
// 所以整站曾经没有任何一处回答「我的歌还有多久」。
// ⚠️ 这段说明刻意放在 script 里：写在 <template> 中会被 SSR 逐行渲染出来，
// 队列有几行就重复几遍（测试里数「我点的」一度数出 9 个就是这么来的）。
defineProps<{ item: QueueEntry; meta?: string }>();
</script>

<template>
  <div class="queue-row" :class="{ 'queue-mine': item.mine }">
    <SongCover :src="item.song.cover" :title="item.song.title" />
    <div class="song-info">
      <strong><SongTitle :song="item.song" /></strong>
      <span>{{ item.song.artist }}</span>
    </div>
    <div class="queue-meta">
      <span
        v-if="item.origin === 'fallback' || item.requestedByType === 'fallback'"
        class="pill pill-quiet"
        >垫场</span
      >
      <template v-else>
        <span v-if="item.mine" class="pill pill-mine">我点的</span>
        <span v-if="meta" class="queue-eta">{{ meta }}</span>
      </template>
    </div>
  </div>
</template>

<style scoped lang="scss">
.queue-row {
  display: grid;
  grid-template-columns: 40px minmax(0, 1fr) auto;
  gap: 12px;
  align-items: center;
  padding: 10px;
  border-radius: var(--jb-r-card, 14px);
}

/* ⚠️ 必须打到 SongCover 的 .cover 上(它 scoped 在那边,所以要 :deep)。
   不覆盖的话它是 48×48,塞进这条 40px 的列就被压成长方形。 */
.queue-row :deep(.cover) {
  flex-shrink: 0;
  width: 40px;
  height: 40px;
  border-radius: var(--jb-r-ctl, 12px);
}

.queue-mine {
  background: var(--jb-tint);
}

.song-info {
  min-width: 0;
}

.song-info strong {
  display: block;
  overflow: hidden;
  color: var(--ink-strong);
  font-weight: 500;
  font-size: 13.5px;
  white-space: nowrap;
  text-overflow: ellipsis;
}

.song-info span {
  display: block;
  overflow: hidden;
  color: var(--ink-muted);
  font-size: 12.5px;
  white-space: nowrap;
  text-overflow: ellipsis;
}

.queue-meta {
  display: flex;
  flex: none;
  gap: 8px;
  align-items: center;
}

.queue-eta {
  color: var(--ink-muted);
  font-size: 12.5px;
  white-space: nowrap;
}

.pill {
  padding: 2px 7px;
  font-size: 11.5px;
  white-space: nowrap;
  border-radius: var(--jb-r-pill, 999px);
}

.pill-mine {
  color: var(--jb-accent);
  background: var(--jb-accent-soft);
}

.pill-quiet {
  color: var(--ink-muted);
  background: var(--surface-inset, var(--jb-accent-soft));
}
</style>
