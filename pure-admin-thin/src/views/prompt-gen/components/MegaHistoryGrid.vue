<script setup lang="ts">
/**
 * 套图提示词历史卡片网格 —— HistoryGrid 的 mega 版(独立组件,不动「卖点分析」侧)。
 * 每卡:缩略图(走 /api/prompt-gen/mega-history/{id}/image 鉴权拉 blob) + 产品名 +
 * 尺寸 + 上传人 + 时间。点击卡片 emit("open", row)。
 */
import { useHistoryThumbnails } from "@/composables/useHistoryThumbnails";
import type { MegaHistoryRow } from "@/api/prompt-gen";
import { loadMegaImageBlob } from "@/api/prompt-gen";

const props = defineProps<{ rows: MegaHistoryRow[] }>();
defineEmits<{ open: [row: MegaHistoryRow] }>();

// 缩略图缓存:id → blobUrl
const { thumbs, observeThumb } = useHistoryThumbnails(
  () => props.rows,
  (id, signal) => loadMegaImageBlob(id, true, signal)
);

function fmtTime(s: string): string {
  if (!s) return "—";
  const d = new Date(s);
  if (isNaN(d.getTime())) return s;
  const now = new Date();
  const diffMs = now.getTime() - d.getTime();
  const diffMin = Math.floor(diffMs / 60000);
  if (diffMin < 1) return "刚刚";
  if (diffMin < 60) return `${diffMin} 分钟前`;
  const diffH = Math.floor(diffMin / 60);
  if (diffH < 24) return `${diffH} 小时前`;
  const diffD = Math.floor(diffH / 24);
  if (diffD < 7) return `${diffD} 天前`;
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}
</script>

<template>
  <div v-if="!rows.length" class="hg-empty mono">
    暂无历史记录 — 在「套图提示词」里生成第一条
  </div>
  <div v-else class="hg">
    <article
      v-for="r in rows"
      :key="r.id"
      :ref="el => observeThumb(r.id, el)"
      class="hg-card"
      tabindex="0"
      @click="$emit('open', r)"
      @keydown.enter="$emit('open', r)"
    >
      <div class="hg-thumb">
        <img v-if="thumbs[r.id]" :src="thumbs[r.id]" :alt="r.product_name" />
        <span v-else class="hg-thumb-placeholder mono">IMG</span>
      </div>
      <div class="hg-body">
        <div class="hg-name">{{ r.product_name }}</div>
        <div v-if="r.dimensions" class="hg-dim mono">{{ r.dimensions }}</div>
        <div class="hg-meta">
          <span class="hg-uploader">{{ r.uploader_name || "—" }}</span>
          <span class="hg-dot">·</span>
          <span class="hg-time mono">{{ fmtTime(r.created_at) }}</span>
        </div>
      </div>
    </article>
  </div>
</template>

<style scoped lang="scss">
.hg-empty {
  padding: 64px 24px;
  text-align: center;
  color: var(--ink-muted);
  font-size: 13.5px;
  letter-spacing: 0.04em;
  border: 1px dashed var(--line);
  border-radius: var(--radius-md);
}
.hg {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(260px, 1fr));
  gap: 14px;
}
.hg-card {
  display: flex;
  gap: 12px;
  padding: 12px;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
  cursor: pointer;
  transition:
    border-color 0.15s,
    transform 0.15s,
    box-shadow 0.15s;
  outline: none;

  &:hover,
  &:focus-visible {
    border-color: var(--brand-600);
    transform: translateY(-1px);
    box-shadow: var(--shadow-2);
  }
}
.hg-thumb {
  flex-shrink: 0;
  width: 80px;
  height: 80px;
  background: var(--surface-base);
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  display: flex;
  align-items: center;
  justify-content: center;
  overflow: hidden;
  img {
    width: 100%;
    height: 100%;
    object-fit: cover;
  }
}
.hg-thumb-placeholder {
  font-size: 11px;
  letter-spacing: 0.2em;
  color: var(--ink-faint);
  font-weight: 600;
}
.hg-body {
  flex: 1;
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
}
.hg-name {
  font-size: 14px;
  font-weight: 600;
  color: var(--ink-strong);
  letter-spacing: -0.005em;
  line-height: 1.4;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  word-break: break-word;
}
.hg-dim {
  font-size: 11.5px;
  color: var(--ink-muted);
  letter-spacing: 0.02em;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.hg-meta {
  display: flex;
  align-items: baseline;
  gap: 6px;
  font-size: 12.5px;
  color: var(--ink-muted);
  margin-top: auto;
}
.hg-uploader {
  font-weight: 500;
}
.hg-dot {
  color: var(--ink-faint);
}
.hg-time {
  font-family: var(--font-mono);
  letter-spacing: 0.02em;
  color: var(--ink-faint);
}
</style>
