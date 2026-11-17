<script setup lang="ts">
/**
 * 体检 —— 这页真正的价值所在:地图不只是「说明现状」,还当场指出**代码与文档对不上的地方**。
 *
 * 三档语义:
 *   danger 大概率是 bug(前端调了不存在的端点、路由指向的文件不存在)
 *   warn   文档欠账(router 没进速查表、模块没有文档)
 *   info   只是事实,不一定要改(端点没被门户前端调用 —— legacy HTML 也会打它)
 * 每一条都给**可以直接去改的具体项**,不给「有 27 处不一致」这种没法动手的数字。
 */
import { computed, ref } from "vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";

const props = defineProps<{
  health: Array<{
    kind: string;
    severity: string;
    title: string;
    count: number;
    items: string[];
  }>;
  query: string;
}>();

const open = ref<Record<string, boolean>>({});
const LIMIT = 40;
const more = ref<Record<string, boolean>>({});

const groups = computed(() => {
  const q = props.query.trim().toLowerCase();
  const rank = { danger: 0, warn: 1, info: 2 } as Record<string, number>;
  return props.health
    .map(h => ({
      ...h,
      items: q ? h.items.filter(i => i.toLowerCase().includes(q)) : h.items
    }))
    .filter(h => h.items.length)
    .sort((a, b) => (rank[a.severity] ?? 9) - (rank[b.severity] ?? 9));
});

const label = (s: string) =>
  s === "danger" ? "要修" : s === "warn" ? "欠账" : "留意";

/** 三档语义对到状态标签:要修 = 红,欠账 = 黄,留意 = 中性 */
const tone = (s: string) =>
  s === "danger" ? "danger" : s === "warn" ? "warning" : "neutral";
</script>

<template>
  <div>
    <EmptyState
      v-if="!groups.length"
      icon="ph/seal-check"
      title="没有查出不一致"
      description="代码、路由与文档在扫描器能覆盖的范围内是对上的"
    />

    <SectionCard v-else flush>
      <ul class="rows">
        <li
          v-for="g in groups"
          :key="g.title"
          class="row"
          :class="{ open: open[g.title] }"
        >
          <button
            type="button"
            class="head"
            :aria-expanded="!!open[g.title]"
            @click="open[g.title] = !open[g.title]"
          >
            <IconifyIconOffline
              class="caret"
              :icon="open[g.title] ? 'ph/caret-down' : 'ph/caret-right'"
            />
            <StatusBadge :tone="tone(g.severity)">
              {{ label(g.severity) }}
            </StatusBadge>
            <span class="title">{{ g.title }}</span>
            <span class="spacer" />
            <span class="count">{{ g.items.length }}</span>
          </button>
          <ul v-if="open[g.title]" class="items">
            <li
              v-for="i in more[g.title] ? g.items : g.items.slice(0, LIMIT)"
              :key="i"
              class="mono"
            >
              {{ i }}
            </li>
            <li v-if="g.items.length > LIMIT">
              <button
                type="button"
                class="link"
                @click="more[g.title] = !more[g.title]"
              >
                {{
                  more[g.title]
                    ? "收起"
                    : `还有 ${g.items.length - LIMIT} 条，全部展开`
                }}
              </button>
            </li>
          </ul>
        </li>
      </ul>
    </SectionCard>
  </div>
</template>

<style scoped lang="scss">
/* 一组一行,点开列出具体项(STYLE.md §5.3 可展开的细线行);
   严重程度用行首的状态标签表达,不再给每组卡片画彩色竖条 */
.rows {
  padding: 0;
  margin: 0;
  list-style: none;
}

.row + .row {
  border-top: 1px solid color-mix(in srgb, var(--line) 72%, transparent);
}

.row.open {
  background: var(--surface-sunken);
}

.head {
  display: flex;
  gap: 10px;
  align-items: center;
  width: 100%;
  min-height: 48px;
  padding: 8px 16px;
  font-family: var(--font-sans);
  text-align: left;
  cursor: pointer;
  background: transparent;
  border: 0;
  transition: background-color var(--motion-fast) var(--ease-out);

  &:hover {
    background: var(--surface-sunken);
  }

  &:focus-visible {
    outline: 2px solid var(--brand-600);
    outline-offset: -2px;
  }
}

.caret {
  flex: none;
  font-size: 14px;
  color: var(--ink-faint);
}

.title {
  min-width: 0;
  font-size: var(--text-base);
  color: var(--ink-strong);
}

.spacer {
  flex: 1;
}

.count {
  flex-shrink: 0;
  font-family: var(--font-mono);
  font-size: var(--text-sm);
  color: var(--ink-muted);
}

.items {
  padding: 4px 16px 14px 40px;
  margin: 0;
  list-style: none;

  li {
    padding: 3px 0;
    font-size: var(--text-sm);
    color: var(--ink-body);
    overflow-wrap: anywhere;
  }
}

.mono {
  font-family: var(--font-mono);
}

.link {
  padding: 4px 0;
  font-family: var(--font-sans);
  font-size: var(--text-sm);
  color: var(--brand-ink);
  cursor: pointer;
  background: none;
  border: 0;

  &:hover {
    text-decoration: underline;
    text-underline-offset: 3px;
  }

  &:focus-visible {
    outline: 2px solid var(--brand-600);
    outline-offset: 2px;
  }
}

@media (width <= 720px) {
  .items {
    padding-left: 16px;
  }
}
</style>
