<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, shallowRef, watch } from "vue";
import Sortable from "sortablejs";
import { ArrowUp, ArrowDown, Close, Lock, Rank } from "@element-plus/icons-vue";
import type { Song } from "@/api/jukebox";
import SongCover from "./SongCover.vue";
import SongTitle from "./SongTitle.vue";
import { reorderIds } from "./oneSeat";

const props = defineProps<{
  items: {
    id: string;
    song: Song;
    badge?: string;
    tone?: string;
    meta?: string;
    fresh?: boolean;
  }[];
  revision: number;
  lockedId?: string | null;
  disabled: boolean;
  label: string;
}>();
const emit = defineEmits<{
  reorder: [ids: string[], revision: number];
  remove: [id: string];
}>();
const root = ref<HTMLOListElement>();
const displayed = shallowRef(props.items);
let sortable: Sortable | undefined;
let dragging = false;
let dragIds: string[] = [];
let dragRevision = 0;

watch(
  () => props.items,
  items => {
    if (!dragging) displayed.value = items;
  }
);
watch(
  () => props.disabled,
  value => sortable?.option("disabled", value)
);

function orderAt(index: number, offset: number) {
  return reorderIds(
    displayed.value.map(item => item.id),
    index,
    index + offset,
    props.lockedId
  );
}

function move(index: number, offset: number) {
  if (props.disabled || dragging) return;
  const order = orderAt(index, offset);
  if (order) emit("reorder", order, props.revision);
}

onMounted(() => {
  sortable = Sortable.create(root.value!, {
    handle: ".drag-handle",
    draggable: ".ordered-row",
    filter: ".locked-row",
    preventOnFilter: false,
    dataIdAttr: "data-entry-id",
    disabled: props.disabled,
    animation: 150,
    ghostClass: "drag-ghost",
    onStart() {
      dragging = true;
      dragIds = displayed.value.map(item => item.id);
      dragRevision = props.revision;
    },
    onMove(event) {
      return (
        !props.disabled && event.related.dataset.entryId !== props.lockedId
      );
    },
    onEnd(event) {
      // Vue owns the authoritative order; undo Sortable's DOM move before emitting.
      sortable?.sort(dragIds, false);
      dragging = false;
      displayed.value = props.items;
      if (props.disabled) return;
      const order = reorderIds(
        dragIds,
        event.oldIndex!,
        event.newIndex!,
        props.lockedId
      );
      if (order) emit("reorder", order, dragRevision);
    }
  });
});
onBeforeUnmount(() => sortable?.destroy());
</script>

<template>
  <ol ref="root" class="ordered-list" :aria-label="label">
    <li
      v-for="(item, index) in displayed"
      :key="item.id"
      :data-entry-id="item.id"
      class="ordered-row"
      :class="{ 'locked-row': item.id === lockedId, 'is-fresh': item.fresh }"
    >
      <span
        class="drag-handle"
        aria-hidden="true"
        :class="{ 'is-locked': disabled || item.id === lockedId }"
        :title="
          item.id === lockedId
            ? '当前歌曲已锁定'
            : `拖动调整${item.song.title}顺序`
        "
      >
        <el-icon
          ><component :is="item.id === lockedId ? Lock : Rank"
        /></el-icon>
      </span>
      <SongCover :src="item.song.cover" :title="item.song.title" />
      <div class="ordered-song">
        <strong><SongTitle :song="item.song" /></strong>
        <span>{{ item.song.artist }}</span>
      </div>
      <div class="row-right">
        <div class="row-meta">
          <span
            v-if="item.badge"
            class="entry-badge"
            :class="item.tone ? `tone-${item.tone}` : undefined"
            >{{ item.badge }}</span
          >
          <span v-if="item.meta" class="entry-meta">{{ item.meta }}</span>
        </div>
        <div class="row-actions">
          <el-button
            :icon="ArrowUp"
            :disabled="disabled || !orderAt(index, -1)"
            :title="`上移${item.song.title}`"
            :aria-label="`上移${item.song.title}`"
            @click="move(index, -1)"
          />
          <el-button
            :icon="ArrowDown"
            :disabled="disabled || !orderAt(index, 1)"
            :title="`下移${item.song.title}`"
            :aria-label="`下移${item.song.title}`"
            @click="move(index, 1)"
          />
          <el-button
            :icon="Close"
            :disabled="disabled || item.id === lockedId"
            :title="`移除${item.song.title}`"
            :aria-label="`移除${item.song.title}`"
            @click="emit('remove', item.id)"
          />
        </div>
      </div>
    </li>
  </ol>
</template>

<style scoped>
/* 视觉语言跟随 ApiJukebox 的 Apple Music 版:分隔线从封面右边缘才起、
 * 操作键是无边框 ghost、徽章是安静的文字而不是实心药丸。 */
.ordered-list {
  min-width: 0;
  padding: 0;
  margin: 0;
  list-style: none;
}

.ordered-row {
  position: relative;
  display: flex;
  gap: 10px;
  align-items: center;
  min-height: 64px;
  padding: 8px 6px;
  border-radius: 10px;
}

.ordered-row::after {
  position: absolute;
  right: 6px;
  bottom: 0;
  left: 106px;
  height: 1px;
  content: "";
  background: var(--line);
}

.ordered-row:last-child::after,
.ordered-row:hover::after {
  display: none;
}

.ordered-row:hover {
  background: var(--surface-sunken);
}

/* 刚点进来的那首:落下来,整行提亮一层,再慢慢褪回去。
   动画只在行挂载时播一次;父组件 1.6s 后撤掉 fresh,切页签回来不会重播。
   ⚠️ 用中性的「提亮」,别换成品牌蓝:舞台底色是从封面取的随机色,
   蓝 12% 叠在暖色封面上是一块发灰发浑的藕荷色,不像「亮了」(2026-09-23 并排实测)。 */
.ordered-row.is-fresh {
  --row-fresh: rgb(255 255 255 / 70%);

  animation: row-arrive 1.4s cubic-bezier(0.16, 1, 0.3, 1);
}

html.dark .ordered-row.is-fresh {
  --row-fresh: rgb(255 255 255 / 10%);
}

@keyframes row-arrive {
  0% {
    background-color: var(--row-fresh);
    opacity: 0;
    transform: translateY(-8px);
  }

  25% {
    background-color: var(--row-fresh);
    opacity: 1;
    transform: none;
  }
}

@keyframes row-arrive-still {
  0%,
  25% {
    background-color: var(--row-fresh);
  }
}

@media (prefers-reduced-motion: reduce) {
  .ordered-row.is-fresh {
    animation-name: row-arrive-still;
  }
}

.ordered-song {
  display: flex;
  flex: 1;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
  font-size: 13.5px;
  color: var(--ink-muted);
  overflow-wrap: anywhere;
}

.ordered-song strong {
  font-size: 15px;
  font-weight: 600;
  color: var(--ink-strong);
  letter-spacing: -0.01em;
}

.row-right {
  display: flex;
  flex-shrink: 0;
  gap: 10px;
  align-items: center;
  justify-content: flex-end;
  min-width: 176px;
}

.row-meta {
  display: flex;
  flex-direction: column;
  gap: 3px;
  align-items: flex-end;
}

.entry-meta {
  font-size: 12.5px;
  font-variant-numeric: tabular-nums;
  color: var(--ink-muted);
}

.entry-badge {
  font-size: 12.5px;
  color: var(--ink-muted);
}

.entry-badge.tone-live {
  font-weight: 600;
  color: var(--jb-accent, var(--brand-600));
}

/* 三个键常驻，不再悬停才出现：静止态下页面必须看起来是可操作的。
   ⚠️ 这条和「手柄不吃键盘」是绑死的一对 —— 改回悬停才出现，
   键盘用户就再也排不了序了，那是一次无障碍回归。 */
.row-actions {
  display: flex;
  flex-shrink: 0;
  gap: 2px;
}

@media (hover: none) {
  /* 两格拆开后，触屏不再需要藏掉状态 */
  .row-meta {
    display: flex;
  }
}

.ordered-list :deep(.el-button) {
  --el-button-text-color: var(--ink-muted);
  --el-button-bg-color: transparent;
  --el-button-border-color: transparent;
  --el-button-hover-text-color: var(--ink-strong);
  --el-button-hover-bg-color: var(--surface-inset);
  --el-button-hover-border-color: transparent;
  --el-button-active-text-color: var(--ink-strong);
  --el-button-active-bg-color: var(--surface-inset);
  --el-button-active-border-color: transparent;
  --el-button-disabled-text-color: var(--ink-ghost);
  --el-button-disabled-bg-color: transparent;
  --el-button-disabled-border-color: transparent;
  --el-button-outline-color: var(--jb-accent, var(--brand-600));

  flex-shrink: 0;
  width: 30px;
  height: 30px;
  padding: 0;
  margin: 0;
  border-radius: 8px;

  /* Theme cross-fades can briefly give the icon and background the same color. */
  transition: none;
}

.drag-handle:not(:disabled) {
  touch-action: none;
  cursor: grab;
}

.drag-ghost {
  background: var(--surface-sunken);
  opacity: 0.5;
}

/* 断点与 ApiJukebox 对齐成 640，中间那 40px 两边假设打架 */
@media (max-width: 640px) {
  .ordered-row {
    flex-wrap: wrap;
    gap: 8px;
  }

  .ordered-row::after {
    left: 6px;
  }

  .ordered-song {
    flex-basis: calc(100% - 100px);
  }

  .row-right {
    justify-items: stretch;
    width: 100%;
    min-width: 0;
  }

  .row-actions {
    justify-content: flex-end;
    width: 100%;
  }

  .ordered-list :deep(.el-button) {
    width: 44px;
    height: 44px;
  }
}
</style>
