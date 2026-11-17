<script setup lang="ts">
import { computed, ref, watch } from "vue";
import dayjs from "dayjs";
import { ElMessage } from "element-plus";
import SectionCard from "@/components/portal/SectionCard.vue";
import {
  getTimeBackfill,
  saveTimeBackfill,
  type TimeBackfillItem
} from "@/api/digital-work";
import { errorText } from "./constants";

const props = defineProps<{ refreshKey: number }>();
const emit = defineEmits<{ changed: [] }>();
type EditableItem = TimeBackfillItem & {
  key: string;
  selected: boolean;
  work_date: string;
  hours?: number;
};

const months = ref<string[]>([]);
const source = ref<TimeBackfillItem[]>([]);
const rows = ref<EditableItem[]>([]);
const loading = ref(false);
const saving = ref(false);
const open = ref(false);
const error = ref("");
const selected = computed(() => rows.value.filter(item => item.selected));
const monthLabel = computed(() => months.value.join("、"));

async function load() {
  loading.value = true;
  error.value = "";
  try {
    const result = await getTimeBackfill();
    months.value = result.months;
    source.value = result.items;
    if (open.value) prepare();
  } catch (e) {
    months.value = [];
    source.value = [];
    error.value = errorText(e);
  } finally {
    loading.value = false;
  }
}

function prepare() {
  rows.value = source.value.map(item => ({
    ...item,
    key: `${item.demand_id}-${item.month}`,
    selected: true,
    work_date: item.suggested_date,
    hours: undefined
  }));
}

function show() {
  prepare();
  open.value = true;
}

function disabledDate(value: Date, row: EditableItem) {
  const current = dayjs(value).format("YYYY-MM-DD");
  return current < row.min_date || current > row.max_date;
}

async function save() {
  if (!selected.value.length) {
    ElMessage.warning("请至少选择一条需要补录的需求");
    return;
  }
  if (selected.value.some(item => !item.work_date || !(item.hours! > 0))) {
    ElMessage.warning("请填写已选需求的工作日期和实际工时");
    return;
  }
  saving.value = true;
  try {
    const result = await saveTimeBackfill({
      items: selected.value.map(item => ({
        demand_id: item.demand_id,
        month: item.month,
        work_date: item.work_date,
        minutes: Math.round(item.hours! * 60)
      }))
    });
    ElMessage.success(`已补录 ${result.saved} 条实际工时`);
    open.value = false;
    await load();
    emit("changed");
  } catch (e) {
    ElMessage.error(errorText(e));
  } finally {
    saving.value = false;
  }
}

watch(() => props.refreshKey, load, { immediate: true });
</script>

<template>
  <SectionCard
    v-if="source.length || error"
    class="time-backfill"
    title="实际工时待补录"
    :subtitle="source.length ? `${monthLabel} · ${source.length} 项` : ''"
  >
    <template #extra>
      <el-button
        v-if="source.length"
        type="primary"
        :loading="loading"
        @click="show"
      >
        批量补录
      </el-button>
    </template>
    <el-alert
      v-if="error"
      :title="error"
      type="error"
      :closable="false"
      show-icon
    />
    <p v-else class="backfill-note">
      以下需求在对应月份已有开发节点，但还没有你的实际工时记录。请按实际投入补录，已登记的需求不会重复出现。
    </p>
  </SectionCard>

  <el-dialog
    v-model="open"
    title="批量补录实际工时"
    width="min(960px, 94vw)"
    append-to-body
    destroy-on-close
    class="time-backfill-dialog"
  >
    <p class="dialog-note">
      一行代表该需求在对应月份的合计投入，工时归入所选工作日期；需要按多天拆分时，请打开需求逐条记录。
    </p>
    <el-table :data="rows" row-key="key" class="studio-table">
      <el-table-column label="本次补录" width="96" align="center">
        <template #default="{ row }">
          <el-checkbox
            v-model="row.selected"
            :aria-label="`选择 DW-${row.demand_id}`"
          />
        </template>
      </el-table-column>
      <el-table-column label="需求" min-width="280">
        <template #default="{ row }">
          <strong>DW-{{ row.demand_id }} · {{ row.title }}</strong>
          <span class="row-month"
            >{{ row.month }} · {{ row.activity.join("、") }}</span
          >
        </template>
      </el-table-column>
      <el-table-column label="工作日期" width="176">
        <template #default="{ row }">
          <el-date-picker
            v-model="row.work_date"
            type="date"
            value-format="YYYY-MM-DD"
            :disabled="!row.selected"
            :disabled-date="value => disabledDate(value, row)"
            aria-label="工作日期"
          />
        </template>
      </el-table-column>
      <el-table-column label="实际工时（小时）" width="200" align="right">
        <template #default="{ row }">
          <el-input-number
            v-model="row.hours"
            :disabled="!row.selected"
            :min="0.1"
            :max="24"
            :step="0.5"
            :precision="1"
            aria-label="实际工时"
          />
        </template>
      </el-table-column>
    </el-table>
    <template #footer>
      <el-button @click="open = false">取消</el-button>
      <el-button type="primary" :loading="saving" @click="save">
        保存已选 {{ selected.length }} 项
      </el-button>
    </template>
  </el-dialog>
</template>

<style scoped>
.time-backfill {
  margin-top: 20px;
}
.backfill-note,
.dialog-note {
  margin: 0;
  color: var(--ink-muted);
  font-size: var(--text-reading);
  line-height: 1.7;
}
.dialog-note {
  margin-bottom: 14px;
}
.row-month {
  display: block;
  margin-top: 4px;
  color: var(--ink-muted);
  font-size: var(--text-reading);
}
:deep(.el-table),
:deep(.el-input__inner),
:deep(.el-input-number) {
  font-size: var(--text-base);
}
</style>
