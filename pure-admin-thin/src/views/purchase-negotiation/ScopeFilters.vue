<script setup lang="ts">
import { computed, ref } from "vue";
import { useMediaQuery } from "@vueuse/core";
import SectionCard from "@/components/portal/SectionCard.vue";
import { purchaseDateShortcuts } from "./date-shortcuts";

const props = defineProps<{
  title: string;
  placeholder: string;
  loading: boolean;
  start?: string;
  end?: string;
  watermark?: string | null;
  hideQuery?: boolean;
}>();
const range = defineModel<string[]>("range", { required: true });
const basis = defineModel<string>("basis", { required: true });
const keyword = defineModel<string>("keyword", { required: true });
const emit = defineEmits<{ query: []; reset: [] }>();
const compact = useMediaQuery("(max-width: 640px)");
const expanded = ref(false);
const period = computed(() =>
  props.start && props.end
    ? `${props.start} 至 ${props.end}`
    : range.value.length === 2
      ? `${range.value[0]} 至 ${range.value[1]}`
      : "最近三个完整月"
);
const stamp = computed(
  () =>
    props.watermark?.slice(0, 19).replace("T", " ") ||
    (props.loading ? "正在读取" : "未提供同步时间")
);
</script>
<template>
  <SectionCard :title="title" class="scope-panel">
    <template #extra>
      <span class="scope-period">{{ period }}</span>
      <el-button
        v-if="compact"
        :aria-expanded="expanded"
        @click="expanded = !expanded"
        >{{ expanded ? "收起筛选" : "展开筛选" }}</el-button
      >
    </template>
    <div v-show="!compact || expanded" class="scope-fields">
      <label class="scope-field"
        ><span>采购统计日期</span
        ><el-date-picker
          v-model="range"
          type="daterange"
          value-format="YYYY-MM-DD"
          :clearable="false"
          :shortcuts="purchaseDateShortcuts"
          start-placeholder="开始日期"
          end-placeholder="结束日期"
          aria-label="采购统计日期"
      /></label>
      <label class="scope-field"
        ><span>日期口径</span
        ><el-select v-model="basis" aria-label="日期口径"
          ><el-option label="按创建时间选单" value="create_time" /><el-option
            label="按实际下单时间选单"
            value="order_time" /></el-select
      ></label>
      <label class="scope-field"
        ><span>关键词</span
        ><el-input
          v-model="keyword"
          :placeholder="placeholder"
          aria-label="采购关键词"
          clearable
          @keyup.enter="emit('query')"
      /></label>
      <div class="scope-actions">
        <el-button
          v-if="!hideQuery"
          class="studio-primary"
          :loading="loading"
          @click="emit('query')"
          >查询</el-button
        ><el-button :disabled="loading" @click="emit('reset')"
          >最近三个完整月</el-button
        >
      </div>
    </div>
    <div class="scope-footer">
      <div class="scope-warehouses"><slot /></div>
      <div class="scope-status">
        <span class="scope-note">已排除已作废单据 · 其他状态保留</span
        ><span class="scope-watermark">采购同步 {{ stamp }}</span>
      </div>
    </div>
  </SectionCard>
</template>
<style scoped>
.scope-period,
.scope-note,
.scope-watermark {
  color: var(--ink-muted);
  font-size: var(--text-reading);
  line-height: 1.6;
}
.scope-fields {
  display: grid;
  grid-template-columns:
    minmax(260px, 1.6fr) minmax(170px, 1.1fr)
    minmax(180px, 1.6fr) auto;
  gap: 12px;
  align-items: end;
}
.scope-field {
  display: grid;
  gap: 6px;
  min-width: 0;
  color: var(--ink-muted);
  font-size: var(--text-reading);
}
.scope-field :deep(.el-date-editor) {
  width: 100%;
}
.scope-actions,
.scope-footer {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12px;
}
.scope-actions :deep(.el-button + .el-button) {
  margin-left: 0;
}
.scope-actions {
  flex-wrap: nowrap;
}
.scope-footer {
  justify-content: space-between;
  margin-top: 12px;
}
.scope-warehouses {
  min-width: 0;
}
.scope-status {
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  column-gap: 16px;
}
@media (max-width: 1100px) {
  .scope-fields {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .scope-actions {
    grid-column: 1 / -1;
  }
}
@media (max-width: 640px) {
  .scope-fields {
    grid-template-columns: minmax(0, 1fr);
  }
  .scope-warehouses {
    width: 100%;
  }
  .scope-warehouses :deep(.portal-segmented) {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .scope-warehouses :deep(.pseg-item),
  .scope-actions :deep(.el-button),
  .scope-field :deep(.el-input__wrapper),
  .scope-field :deep(.el-select__wrapper) {
    min-height: 44px;
  }
  .scope-note {
    display: block;
  }
}
</style>
