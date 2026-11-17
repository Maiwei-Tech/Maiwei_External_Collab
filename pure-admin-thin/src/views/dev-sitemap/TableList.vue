<script setup lang="ts">
/**
 * 数据表视角 —— 扫的是 ORM 的 __tablename__ 字面量。
 *
 * 🔴 **不标「属于哪个库」**:同一个模块可能同时连主库 PG、业务库 mwkj、领星 PG 和 board_db,
 *    连接入口散在各自的 service 里,静态扫描给不出可靠答案。给不出就不给,别编一个让人照着用 ——
 *    库归属以 docs/modules/<模块>.md 为准。
 * 同理,用原生 SQL 读业务库的表(text("SELECT … FROM …"))不在这里,它们没有 ORM 定义。
 */
import { computed } from "vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import { scan } from "./model";

const props = defineProps<{ query: string }>();

const rows = computed(() => {
  const q = props.query.trim().toLowerCase();
  const all = [...scan.backend.tables].sort((a, b) =>
    a.table.localeCompare(b.table)
  );
  if (!q) return all;
  return all.filter(t =>
    [t.table, t.cls, t.module, t.file].join(" ").toLowerCase().includes(q)
  );
});

const rowKey = (t: SitemapData["backend"]["tables"][number]) => t.file + t.line;
</script>

<template>
  <div>
    <p class="sm-note">
      共 {{ rows.length }} 张表（ORM
      <span class="mono">__tablename__</span> 字面量）。<b>不含</b>用原生 SQL
      读的业务库表，也<b>不标库归属</b> —— 同一模块可能跨四个库，
      静态扫描判不准，以 <span class="mono">docs/modules/</span> 为准。
    </p>

    <EmptyState
      v-if="!rows.length"
      icon="ph/magnifying-glass"
      title="没有匹配的表"
    />

    <SectionCard v-else flush>
      <el-table :data="rows" :row-key="rowKey" class="studio-table tl-table">
        <el-table-column label="表名" min-width="220">
          <template #default="{ row }">
            <span class="mono strong">{{ row.table }}</span>
          </template>
        </el-table-column>
        <el-table-column label="ORM 类" min-width="200">
          <template #default="{ row }">
            <span class="mono">{{ row.cls }}</span>
          </template>
        </el-table-column>
        <el-table-column label="模块" min-width="140">
          <template #default="{ row }">
            <span class="mono dim">{{ row.module }}</span>
          </template>
        </el-table-column>
        <el-table-column label="定义位置" min-width="260">
          <template #default="{ row }">
            <span class="mono dim">{{ row.file }}:{{ row.line }}</span>
          </template>
        </el-table-column>
      </el-table>
    </SectionCard>
  </div>
</template>

<style scoped lang="scss">
.sm-note {
  margin: 0 0 10px;
  font-size: var(--text-reading);
  color: var(--ink-muted);
}

/* 代码名不折行,宽了就在表格自己的容器里横向滚动 */
.tl-table :deep(.cell) {
  white-space: nowrap;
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
</style>
