<script setup lang="ts">
import "./clearance-ui.scss";
import { onMounted, ref, watch } from "vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import {
  clearanceLedger,
  saveExtensionPeriod,
  clearanceError,
  type ClearanceResult,
  type LedgerRow
} from "@/api/procurement-clearance";
const props = defineProps<{ record: ClearanceResult }>();
const emit = defineEmits<{ changed: [] }>();
const date = ref(""),
  overrides = ref<Record<string, string>>({});
const rows = ref<LedgerRow[]>([]),
  total = ref(0),
  page = ref(1),
  busy = ref(false),
  error = ref("");
watch(
  () => props.record.summary.extensionPeriod,
  value => {
    date.value = value?.defaultDate || "";
    overrides.value = { ...value?.overrides };
  },
  { immediate: true }
);
async function load() {
  busy.value = true;
  try {
    const data = await clearanceLedger(props.record.id, {
      page: page.value,
      outcome: "extension"
    });
    rows.value = data.items;
    total.value = data.total;
  } catch (e) {
    error.value = clearanceError(e);
  } finally {
    busy.value = false;
  }
}
async function save() {
  busy.value = true;
  error.value = "";
  try {
    const selected = Object.fromEntries(
      Object.entries(overrides.value).filter(([, value]) => value)
    );
    await saveExtensionPeriod(props.record.id, {
      generation: props.record.summary.disposal!.id,
      defaultDate: date.value,
      overrides: selected
    });
    emit("changed");
  } catch (e) {
    error.value = clearanceError(e);
  } finally {
    busy.value = false;
  }
}
onMounted(load);
</script>
<template>
  <SectionCard
    title="延长在仓期限"
    subtitle="提交审批前填写；整批日期可逐条调整，保存后更新延长申请附件并保留上一版。"
  >
    <el-alert v-if="error" :title="error" type="error" :closable="false" />
    <div class="period-tools">
      <span>整批截止日期</span
      ><el-date-picker
        v-model="date"
        type="date"
        value-format="YYYY-MM-DD"
        :disabled="busy"
        aria-label="整批延长截止日期"
      />
      <el-button class="studio-primary" :disabled="busy || !date" @click="save"
        >保存期限并更新附件</el-button
      >
    </div>
    <p v-if="record.summary.extensionPeriod">
      已保存：{{
        record.summary.extensionPeriod.defaultDate
      }}。请重新下载并核对延长在仓附件。
    </p>
    <el-table
      :data="rows"
      class="clearance-data-table studio-table"
      :inert="busy || undefined"
    >
      <el-table-column prop="sku" label="SKU" min-width="150" /><el-table-column
        prop="warehouse"
        label="仓库"
        min-width="140"
      />
      <el-table-column prop="plan" label="运营方案" min-width="180" />
      <el-table-column label="单条截止日期（空白使用整批日期）" min-width="270"
        ><template #default="{ row }"
          ><el-date-picker
            v-model="overrides[row.id]"
            type="date"
            value-format="YYYY-MM-DD"
            :disabled="busy"
            clearable /></template
      ></el-table-column>
    </el-table>
    <el-pagination
      v-model:current-page="page"
      :page-size="20"
      :total="total"
      layout="total, prev, pager, next"
      :disabled="busy"
      @current-change="load"
    />
  </SectionCard>
</template>
<style scoped>
.period-tools {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px;
  margin-bottom: 16px;
}
</style>
