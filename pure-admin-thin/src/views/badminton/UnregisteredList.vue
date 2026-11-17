<script setup lang="ts">
import { computed, ref } from "vue";
import { Refresh } from "@element-plus/icons-vue";
import type { UnregisteredEmployee } from "@/api/badminton";
import EmptyState from "@/components/portal/EmptyState.vue";

const props = defineProps<{
  employees?: UnregisteredEmployee[];
  loading?: boolean;
}>();
defineEmits<{ refresh: [] }>();
const search = ref("");
const visibleEmployees = computed(() => {
  const query = search.value.trim().toLocaleLowerCase();
  return (props.employees ?? []).filter(person =>
    [person.name, ...person.departments].some(value =>
      value.toLocaleLowerCase().includes(query)
    )
  );
});
</script>

<template>
  <section class="unregistered-list" aria-label="未报名员工名单">
    <div class="list-heading">
      <div>
        <h2>未报名员工</h2>
        <p>
          在职且有部门的员工，排除仓库及下属部门；参赛、后勤、小裁判均未报名。
        </p>
      </div>
      <el-button :icon="Refresh" :loading="loading" @click="$emit('refresh')"
        >刷新名单</el-button
      >
    </div>
    <template v-if="employees !== undefined">
      <div class="list-filters">
        <el-input
          v-model="search"
          placeholder="搜索姓名 / 部门"
          aria-label="搜索未报名员工"
          clearable
        />
        <span role="status">
          共 {{ employees.length }} 人<span v-if="search.trim()"
            >，匹配 {{ visibleEmployees.length }} 人</span
          >
        </span>
      </div>
      <el-table
        v-if="visibleEmployees.length"
        :data="visibleEmployees"
        row-key="id"
      >
        <el-table-column prop="name" label="姓名" min-width="120" />
        <el-table-column label="性别" width="90">
          <template #default="{ row }">{{
            row.sex === "male" ? "男" : row.sex === "female" ? "女" : "未填写"
          }}</template>
        </el-table-column>
        <el-table-column label="部门" min-width="180">
          <template #default="{ row }">{{
            row.departments.join(" / ")
          }}</template>
        </el-table-column>
      </el-table>
      <EmptyState
        v-else
        :title="
          employees.length
            ? '没有匹配的未报名员工'
            : '除仓库外，所有在职且有部门的员工均已报名'
        "
      />
    </template>
    <EmptyState v-else title="未报名名单暂未加载，请刷新重试" />
  </section>
</template>

<style scoped lang="scss">
.list-heading,
.list-filters {
  display: flex;
  gap: 16px;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 24px;
}

h2 {
  margin: 0 0 8px;
  font-size: var(--event-title);
  font-weight: 650;
  color: var(--event-ink);
}

p,
.list-filters {
  font-size: var(--event-text);
  color: var(--event-muted);
}

p {
  margin: 0;
  line-height: 1.6;
}

.list-heading .el-button {
  flex-shrink: 0;
}

.list-filters {
  justify-content: flex-start;
  margin-bottom: 16px;

  .el-input {
    width: min(100%, 320px);
  }
}

@media (width <= 640px) {
  .list-heading,
  .list-filters {
    flex-wrap: wrap;
  }

  .list-filters .el-input {
    width: 100%;
  }
}
</style>
