<script setup lang="ts">
/**
 * 后端模块视角 —— 一个 include_router 一行,反过来看「这个模块被哪些页面用」。
 * 端点清单默认折叠:1061 条全摊开没人看得下去,但要能点开,不能只给个数字。
 */
import { computed, ref } from "vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import FactList from "@/components/portal/FactList.vue";
import FactItem from "@/components/portal/FactItem.vue";
import type { ModuleEntry } from "./model";

const props = defineProps<{ modules: ModuleEntry[]; query: string }>();
const open = ref("");

const filtered = computed(() => {
  const q = props.query.trim().toLowerCase();
  if (!q) return props.modules;
  return props.modules.filter(m =>
    [
      m.var,
      m.prefix,
      m.module,
      m.duty,
      ...m.tables.map(t => t.table),
      ...m.endpoints.map(e => e.path)
    ]
      .join(" ")
      .toLowerCase()
      .includes(q)
  );
});
</script>

<template>
  <div>
    <p class="sm-note">
      共 {{ filtered.length }} 个 router（以
      <span class="mono">backend/main.py</span> 的 include_router
      为准）。「一句话职责 / 文档」来自
      <span class="mono">PROJECT_DOCUMENTATION.md</span> §四
      速查表，那张表缺的行在「体检」里列了出来。
    </p>

    <EmptyState
      v-if="!filtered.length"
      icon="ph/magnifying-glass"
      title="没有匹配的模块"
    />

    <SectionCard v-else flush>
      <ul class="rows">
        <li
          v-for="m in filtered"
          :key="m.var"
          class="row"
          :class="{ open: open === m.var }"
        >
          <button
            type="button"
            class="head"
            :aria-expanded="open === m.var"
            @click="open = open === m.var ? '' : m.var"
          >
            <IconifyIconOffline
              class="caret"
              :icon="open === m.var ? 'ph/caret-down' : 'ph/caret-right'"
            />
            <span class="prefix">{{ m.prefix || "（根级）" }}</span>
            <span class="var">{{ m.var }}</span>
            <span class="duty">{{ m.duty }}</span>
            <span class="spacer" />
            <span class="tag">{{ m.endpoints.length }} 端点</span>
            <span v-if="m.tables.length" class="tag"
              >{{ m.tables.length }} 表</span
            >
            <span v-if="m.usedBy.length" class="tag"
              >{{ m.usedBy.length }} 页在用</span
            >
            <span v-else class="tag is-dim">前端未调用</span>
          </button>

          <div v-if="open === m.var" class="detail">
            <FactList>
              <FactItem label="定义">
                <span class="mono">{{ m.file }}:{{ m.line }}</span>
              </FactItem>
              <FactItem v-if="m.docs.length" label="文档">
                <span v-for="d in m.docs" :key="d.href" class="mono doc">{{
                  d.href
                }}</span>
              </FactItem>
              <FactItem v-if="m.tables.length" label="表">
                <span class="mono">{{
                  m.tables.map(t => t.table).join("、")
                }}</span>
              </FactItem>
            </FactList>

            <h4 v-if="m.usedBy.length" class="sub-h">被这些页面调用</h4>
            <p v-if="m.usedBy.length" class="line mono">
              {{ m.usedBy.join("  ") }}
            </p>
            <p v-else class="line">
              门户前端没有调用它。不等于死代码 —— legacy
              HTML（/listing-app、/mwkj2-app、云仓 H5）
              和外部系统也会打这些端点，扫描器看不到它们。
            </p>

            <h4 class="sub-h">端点 · {{ m.endpoints.length }}</h4>
            <div class="eps-wrap">
              <table class="eps">
                <tbody>
                  <tr v-for="e in m.endpoints" :key="e.file + e.line">
                    <td class="m mono">{{ e.method }}</td>
                    <td class="mono">{{ e.path }}</td>
                    <td class="mono dim">{{ e.fn }}</td>
                    <td class="mono dim">{{ e.file }}:{{ e.line }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </div>
        </li>
      </ul>
    </SectionCard>
  </div>
</template>

<style scoped lang="scss">
/* 同 PageList:可展开的细线行(STYLE.md §5.3) */
.sm-note {
  margin: 0 0 10px;
  font-size: var(--text-reading);
  color: var(--ink-muted);
}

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
  min-height: 44px;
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

.prefix {
  flex-shrink: 0;
  font-family: var(--font-mono);
  font-size: var(--text-reading);
  color: var(--ink-strong);
}

.var {
  flex-shrink: 0;
  font-family: var(--font-mono);
  font-size: var(--text-xs);
  color: var(--ink-muted);
}

.duty {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  font-size: var(--text-reading);
  color: var(--ink-muted);
  white-space: nowrap;
}

.spacer {
  flex: 1;
}

/* 计数标签中性色;「前端未调用」只是事实,不一定要改,所以只淡化、不上状态色 */
.tag {
  flex: none;
  padding: 1px 8px;
  font-family: var(--font-sans);
  font-size: var(--text-sm);
  color: var(--ink-body);
  white-space: nowrap;
  background: var(--surface-panel);
  border: 1px solid color-mix(in srgb, var(--line) 90%, transparent);
  border-radius: var(--radius-control);

  &.is-dim {
    color: var(--ink-muted);
    background: transparent;
  }
}

.detail {
  padding: 4px 16px 16px 40px;
}

.line {
  margin: 4px 0;
  font-size: var(--text-reading);
  color: var(--ink-muted);
  overflow-wrap: anywhere;
}

.mono {
  font-family: var(--font-mono);
  font-size: var(--text-sm);
  color: var(--ink-body);
}

.dim {
  color: var(--ink-muted);
}

.doc + .doc {
  margin-left: 10px;
}

.sub-h {
  margin: 16px 0 6px;
  font-size: var(--text-reading);
  font-weight: 600;
  color: var(--ink-strong);
}

.eps-wrap {
  overflow-x: auto;
}

.eps {
  width: 100%;
  border-collapse: collapse;

  td {
    padding: 5px 8px 5px 0;
    font-size: var(--text-sm);
    vertical-align: top;
    border-bottom: 1px solid color-mix(in srgb, var(--line) 60%, transparent);
  }

  .m {
    width: 62px;
    color: var(--ink-muted);
  }
}

@media (width <= 720px) {
  .head {
    flex-wrap: wrap;
  }

  .duty,
  .var,
  .spacer {
    display: none;
  }

  .detail {
    padding-left: 16px;
  }
}
</style>
