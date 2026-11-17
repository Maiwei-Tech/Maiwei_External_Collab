<script setup lang="ts">
import { ref, watch } from "vue";
import { http } from "@/utils/http";
import { feeDownload } from "@/api/warehouse-fees";
const props = defineProps<{ filters: object }>();
const section = ref("汇总");
const page = ref(1);
const total = ref(0);
const loading = ref(false);
const error = ref("");
const columns = ref<{ key: string; label: string; description: string }[]>([]);
const rows = ref<Record<string, unknown>[]>([]);
const search = ref("");
const group = ref("");
const owner = ref("");
const dictionary = ref(false);
const warnings = ref<string[]>([]);
let requestVersion = 0;
const params = () => ({
  ...props.filters,
  section: section.value,
  page: page.value,
  q: search.value,
  group: group.value,
  owner: owner.value
});
async function load() {
  const version = ++requestVersion;
  loading.value = true;
  error.value = "";
  try {
    const data = await http.request<{
      columns: typeof columns.value;
      items: typeof rows.value;
      total: number;
      warnings?: string[];
    }>("get", "/api/warehouse-fees/source-rows", { params: params() });
    if (version !== requestVersion) return;
    columns.value = data.columns;
    rows.value = data.items;
    total.value = data.total;
    warnings.value = data.warnings || [];
  } catch (e) {
    if (version !== requestVersion) return;
    error.value = (e as { message?: string }).message || "读取失败，请重试";
    rows.value = [];
  } finally {
    if (version === requestVersion) loading.value = false;
  }
}
async function download() {
  try {
    const blob = await feeDownload("source-export", params());
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${section.value}.xlsx`;
    a.click();
    URL.revokeObjectURL(url);
  } catch (e) {
    error.value = (e as Error).message;
  }
}
function query() {
  page.value = 1;
  void load();
}
watch(() => JSON.stringify(props.filters), query, { immediate: true });
watch(section, () => {
  search.value = "";
  group.value = "";
  owner.value = "";
  query();
});
</script>

<template>
  <p>
    按当前数据权限展示原表行列；隐藏的金额不补零、不分摊。单个费用沿用原值，显示两位小数，原始精度保留。
  </p>
  <div class="fee-filters">
    <el-select v-model="section" aria-label="原工作表">
      <el-option
        v-for="name in ['汇总', '按sku打包费', '附件一']"
        :key="name"
        :label="name"
        :value="name"
      />
    </el-select>
    <el-input
      v-if="section === '按sku打包费'"
      v-model="search"
      placeholder="SKU，可粘贴多个"
      aria-label="原表SKU搜索"
      clearable
      @keyup.enter="query"
    />
    <template v-else>
      <el-input
        v-model="group"
        placeholder="组别（完整名称）"
        aria-label="原表组别"
        clearable
      />
      <el-input
        v-model="owner"
        placeholder="负责人（完整姓名）"
        aria-label="原表负责人"
        clearable
      />
    </template>
    <el-button class="studio-ghost" @click="query">查询原表</el-button>
    <el-button class="studio-ghost" @click="download">下载当前表</el-button>
    <el-button class="studio-ghost" @click="dictionary = true"
      >字段说明 / 存储位置</el-button
    >
  </div>
  <el-alert v-if="error" :title="error" type="error" :closable="false" />
  <el-alert
    v-for="warning in warnings"
    :key="warning"
    :title="warning"
    type="warning"
    :closable="false"
  />
  <el-table
    v-loading="loading"
    :data="rows"
    class="studio-table"
    height="520"
    border
  >
    <el-table-column prop="month" label="月份" width="100" fixed />
    <el-table-column
      v-for="(column, i) in columns"
      :key="column.key"
      :label="column.label"
      :prop="column.key"
      :fixed="i === 0"
      min-width="150"
      show-overflow-tooltip
    >
      <template #default="{ row }">{{
        row[column.key] == null
          ? ""
          : typeof row[column.key] === "number"
            ? Number(row[column.key]).toLocaleString("zh-CN", {
                maximumFractionDigits: 2,
                minimumFractionDigits: /费|总计/.test(column.label) ? 2 : 0
              })
            : row[column.key]
      }}</template>
    </el-table-column>
  </el-table>
  <el-pagination
    v-model:current-page="page"
    :total="total"
    :page-size="50"
    layout="total, prev, pager, next"
    @current-change="load"
  />
  <el-drawer
    v-model="dictionary"
    title="字段说明 / 存储位置"
    class="studio-drawer"
    size="70%"
  >
    <p>
      费用数据存储于 Portal PostgreSQL，表 warehouse_fee_lines。grain=source
      为原行，sheet 为原工作表，source_row 为 Excel 行号；payload.values
      保留各列原值（从0开始），payload.formulas 保留原公式（列号从1开始）。组别
      / 负责人存储在 group_name / owner_name。金额核算行 grain=sku 或
      group，不能与 source 行叠加。
    </p>
    <p>
      原始文件按批次保存于
      PORTAL_DATA/warehouse-fees/&lt;批次ID&gt;.xlsx；原文件下载在管理员导入记录中。汇总右侧附件一独立呈现，不与左侧同一行关联。
    </p>
    <el-table :data="columns" class="studio-table"
      ><el-table-column
        prop="label"
        label="字段"
        min-width="150" /><el-table-column
        prop="key"
        label="原列下标 / 字段"
        min-width="120" /><el-table-column
        prop="description"
        label="说明"
        min-width="300"
    /></el-table>
  </el-drawer>
</template>
<style scoped>
.fee-filters {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  align-items: center;
  margin-block: 12px;
}
.fee-filters > :deep(.el-input),
.fee-filters > :deep(.el-select) {
  width: 240px;
  max-width: 100%;
}
</style>
