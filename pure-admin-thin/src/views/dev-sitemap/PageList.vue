<script setup lang="ts">
/**
 * 页面视角 —— hairline 行列表(STYLE.md §4.2:表格/列表优先,不做卡片墙)。
 * 行 = 一个可达地址;点开就地展开全栈链路,不用 drawer(链路是只读事实,没有编辑动作)。
 */
import { computed, ref } from "vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import FactList from "@/components/portal/FactList.vue";
import FactItem from "@/components/portal/FactItem.vue";
import { scan, type PageEntry } from "./model";

const props = defineProps<{ pages: PageEntry[]; query: string }>();

const open = ref<string>("");

const filtered = computed(() => {
  const q = props.query.trim().toLowerCase();
  if (!q) return props.pages;
  return props.pages.filter(p =>
    [
      p.path,
      p.title,
      p.view,
      p.menuKey,
      p.target,
      ...p.modules,
      ...p.calls.map(c => c.url)
    ]
      .join(" ")
      .toLowerCase()
      .includes(q)
  );
});

/** 某个后端模块的一句话职责 + 文档链接,展开时顺手带出来 */
function moduleInfo(mod: string) {
  const router = scan.backend.routers.find(r => r.moduleDir === mod);
  const row = router
    ? (scan.docs.rows.find(x => x.tokens.includes(router.var)) ??
      scan.docs.rows.find(x => x.prefix === router.prefix))
    : null;
  return {
    prefix: router?.prefix ?? "",
    duty: row?.duty ?? "",
    docs: row?.links ?? [],
    tables: scan.backend.tables.filter(t => t.module === mod).map(t => t.table)
  };
}
</script>

<template>
  <div>
    <p class="sm-note">
      共 {{ filtered.length }} 个地址。「后端下发 / 工具表」这两类是
      <b>按当前账号权限</b>拿到的，换个账号看到的不是同一份。
    </p>

    <EmptyState
      v-if="!filtered.length"
      icon="ph/magnifying-glass"
      title="没有匹配的地址"
      description="换个关键词试试：路径、页面文件、接口地址、后端模块名都能搜"
    />

    <SectionCard v-else flush>
      <ul class="rows">
        <li
          v-for="p in filtered"
          :key="p.path"
          class="row"
          :class="{ open: open === p.path }"
        >
          <button
            type="button"
            class="head"
            :aria-expanded="open === p.path"
            @click="open = open === p.path ? '' : p.path"
          >
            <IconifyIconOffline
              class="caret"
              :icon="open === p.path ? 'ph/caret-down' : 'ph/caret-right'"
            />
            <span class="path">{{ p.path }}</span>
            <span class="title">{{ p.title }}</span>
            <span class="spacer" />
            <StatusBadge v-if="p.missingView" tone="danger" :dot="false">
              页面文件缺失
            </StatusBadge>
            <StatusBadge v-if="p.devOnly" tone="warning" :dot="false">
              仅开发环境
            </StatusBadge>
            <span v-if="p.hidden" class="tag">不在菜单</span>
            <span class="tag">{{ p.source }}</span>
            <span class="tag">{{ p.kind }}</span>
            <span v-if="p.menuKey" class="tag is-code">{{ p.menuKey }}</span>
          </button>

          <div v-if="open === p.path" class="detail">
            <FactList
              v-if="p.view || p.file || p.target || p.group || p.name"
              class="facts"
            >
              <FactItem v-if="p.view" label="页面文件">
                <span class="mono">src/views/{{ p.view }}.vue</span>
              </FactItem>
              <FactItem v-if="p.file" label="路由声明">
                <span class="mono">{{ p.file }}</span>
              </FactItem>
              <FactItem
                v-if="p.target"
                :label="p.kind === 'iframe' ? 'iframe 目标' : '跳转目标'"
              >
                <span class="mono">{{ p.target }}</span>
              </FactItem>
              <FactItem v-if="p.group" label="所属分组">
                <span class="mono">{{ p.group }}</span>
              </FactItem>
              <FactItem v-if="p.name" label="路由 name">
                <span class="mono">{{ p.name }}</span>
              </FactItem>
            </FactList>

            <p v-if="p.kind === 'iframe' || p.kind === '外链'" class="sub-note">
              这是{{
                p.kind === "iframe" ? "嵌在门户里的独立页面" : "跳出门户的外链"
              }}，接口调用在它自己的 HTML/JS 里，不在门户前端源码内 ——
              扫不到，这里也不假装能画出来。
            </p>

            <template v-else>
              <h4 class="sub-h">接口调用 · {{ p.calls.length }}</h4>
              <p v-if="!p.calls.length" class="sub-note">
                这页不打任何后端接口（纯前端页 / 只用父页数据）。
              </p>
              <div v-else class="calls-wrap">
                <table class="calls">
                  <thead>
                    <tr>
                      <th>方法</th>
                      <th>地址</th>
                      <th>后端 router</th>
                      <th>来源</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr v-for="c in p.calls" :key="c.from + c.method + c.url">
                      <td class="m mono">{{ c.method }}</td>
                      <td>
                        <span class="mono">{{ c.url }}</span>
                        <StatusBadge
                          v-if="!c.matched"
                          tone="danger"
                          :dot="false"
                          class="calls-bad"
                        >
                          后端无此端点
                        </StatusBadge>
                      </td>
                      <td class="mono dim">{{ c.router || "—" }}</td>
                      <td class="dim">{{ c.from }}</td>
                    </tr>
                  </tbody>
                </table>
              </div>

              <h4 v-if="p.modules.length" class="sub-h">
                涉及后端模块 · {{ p.modules.length }}
              </h4>
              <div v-for="m in p.modules" :key="m" class="mod">
                <div class="mod-h">
                  <span class="mono strong">{{ m }}</span>
                  <span class="mono dim">{{ moduleInfo(m).prefix }}</span>
                </div>
                <p v-if="moduleInfo(m).duty" class="mod-duty">
                  {{ moduleInfo(m).duty }}
                </p>
                <p v-if="moduleInfo(m).tables.length" class="mod-line">
                  表：<span class="mono">{{
                    moduleInfo(m).tables.join("、")
                  }}</span>
                </p>
                <p v-if="moduleInfo(m).docs.length" class="mod-line">
                  文档：<span
                    v-for="d in moduleInfo(m).docs"
                    :key="d.href"
                    class="mono doc"
                    >{{ d.href }}</span
                  >
                </p>
              </div>
            </template>
          </div>
        </li>
      </ul>
    </SectionCard>
  </div>
</template>

<style scoped lang="scss">
/* 可展开的细线行(STYLE.md §5.3 的样例):一行一个地址,整行是原生 button,
   点开原地展开只读链路,展开态整行换 --surface-sunken 底。只读事实不开浮动面板。 */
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

.path {
  font-family: var(--font-mono);
  font-size: var(--text-reading);
  color: var(--ink-strong);
}

.title {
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

/* 分类标签(来源、类型、菜单 key)一律中性色;只有「缺文件」「仅开发」这种状态才上色,用 StatusBadge */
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

  &.is-code {
    font-family: var(--font-mono);
    color: var(--ink-muted);
  }
}

.detail {
  padding: 4px 16px 16px 40px;
}

.facts {
  margin-bottom: 4px;
}

.mono {
  font-family: var(--font-mono);
  font-size: var(--text-sm);
  color: var(--ink-body);
}

.strong {
  font-weight: 600;
  color: var(--ink-strong);
}

.dim {
  color: var(--ink-muted);
}

.sub-h {
  margin: 16px 0 6px;
  font-size: var(--text-reading);
  font-weight: 600;
  color: var(--ink-strong);
}

.sub-note {
  margin: 12px 0 0;
  font-size: var(--text-reading);
  color: var(--ink-muted);
}

.calls-wrap {
  overflow-x: auto;
}

.calls {
  width: 100%;
  border-collapse: collapse;

  th {
    padding: 4px 8px 6px 0;
    font-size: var(--text-sm);
    font-weight: 600;
    color: var(--ink-muted);
    text-align: left;
    border-bottom: 1px solid var(--line);
  }

  td {
    padding: 6px 8px 6px 0;
    font-size: var(--text-sm);
    vertical-align: top;
    border-bottom: 1px solid color-mix(in srgb, var(--line) 60%, transparent);
  }

  .m {
    width: 62px;
    color: var(--ink-muted);
  }
}

.calls-bad {
  margin-left: 8px;
}

.mod {
  padding: 8px 0;
  border-bottom: 1px solid color-mix(in srgb, var(--line) 60%, transparent);
}

.mod-h {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 10px;
  align-items: baseline;
}

.mod-duty {
  margin: 4px 0 0;
  font-size: var(--text-reading);
  color: var(--ink-body);
}

.mod-line {
  margin: 4px 0 0;
  font-size: var(--text-reading);
  color: var(--ink-muted);
  overflow-wrap: anywhere;
}

.doc + .doc {
  margin-left: 10px;
}

@media (width <= 720px) {
  .head {
    flex-wrap: wrap;
  }

  .title,
  .spacer {
    display: none;
  }

  .detail {
    padding-left: 16px;
  }
}
</style>
