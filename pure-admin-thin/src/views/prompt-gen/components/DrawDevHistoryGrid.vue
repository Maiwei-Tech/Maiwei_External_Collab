<script setup lang="ts">
/**
 * 套图直出历史卡片网格 —— MegaHistoryGrid 的 draw-dev 版(独立组件)。
 * 每卡:输入图缩略(走 /api/prompt-gen/drawdev-history/{id}/image 鉴权拉 blob)+ 产品名 +
 * 尺寸 + 「成功/总数 图」徽章 + 上传人 + 时间。点击卡片 emit("open", row)。
 */
import { useHistoryThumbnails } from "@/composables/useHistoryThumbnails";
import type { DrawDevHistoryRow } from "@/api/prompt-gen";
import { loadDrawDevImageBlob } from "@/api/prompt-gen";

const props = withDefaults(
  defineProps<{
    rows: DrawDevHistoryRow[];
    /** 空态引导去哪个 tab 生成;测试版的历史要指回测试版,别把人带到正式版 */
    tabLabel?: string;
  }>(),
  { tabLabel: "套图直出" }
);
defineEmits<{ open: [row: DrawDevHistoryRow] }>();

const { thumbs, observeThumb } = useHistoryThumbnails(
  () => props.rows,
  (id, signal) => loadDrawDevImageBlob(id, undefined, signal, true)
);

function fmtTime(s: string): string {
  if (!s) return "—";
  const d = new Date(s);
  if (isNaN(d.getTime())) return s;
  const now = new Date();
  const diffMin = Math.floor((now.getTime() - d.getTime()) / 60000);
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
    暂无历史记录 — 在「{{ tabLabel }}」tab 生成第一条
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
        <span
          class="hg-imgs mono"
          :data-tone="
            r.images_ok >= (r.images_total || r.images?.length || 0)
              ? 'ok'
              : r.images_ok > 0
                ? 'partial'
                : 'fail'
          "
          >{{ r.images_ok }}/{{ r.images_total || r.images?.length || 0 }}</span
        >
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
  position: relative;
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
.hg-imgs {
  position: absolute;
  left: 4px;
  bottom: 4px;
  padding: 1px 6px;
  font-size: 10.5px;
  letter-spacing: 0.06em;
  font-weight: 600;
  border-radius: var(--radius-sm);
  background: color-mix(in srgb, var(--surface-panel) 88%, transparent);
  border: 1px solid var(--line);
  backdrop-filter: blur(4px);
  font-feature-settings:
    "tnum" 1,
    "lnum" 1;
  &[data-tone="ok"] {
    color: var(--success);
    border-color: color-mix(in srgb, var(--success) 36%, var(--line));
  }
  &[data-tone="partial"] {
    color: var(--warning);
    border-color: color-mix(in srgb, var(--warning) 36%, var(--line));
  }
  &[data-tone="fail"] {
    color: var(--ink-faint);
  }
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
