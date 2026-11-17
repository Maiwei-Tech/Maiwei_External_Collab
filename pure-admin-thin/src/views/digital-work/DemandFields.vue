<script setup lang="ts">
import type { Demand, DemandInput, Meta } from "@/api/digital-work";
import { priorities, cycles } from "./constants";

const form = defineModel<DemandInput>({ required: true });
const progress = defineModel<number>("progress", { default: 0 });
const referenceOpen = defineModel<string[]>("references", {
  default: () => []
});
defineProps<{
  meta: Meta;
  row?: Demand | null;
  attemptedSave?: boolean;
  requireAcceptance?: boolean;
}>();
</script>

<template>
  <el-form-item
    label="需求名称"
    required
    :error="attemptedSave && !form.title.trim() ? '请填写需求名称' : ''"
    ><el-input v-model="form.title" maxlength="200"
  /></el-form-item>
  <el-form-item
    label="业务说明 / 当前流程 / 期望结果"
    required
    :error="
      attemptedSave && !form.description.trim()
        ? '请填写业务说明和期望结果'
        : ''
    "
    ><el-input
      v-model="form.description"
      type="textarea"
      :rows="4"
      maxlength="20000"
  /></el-form-item>
  <div class="fields">
    <el-form-item label="需求负责人">
      <el-select
        v-model="form.requester_id"
        filterable
        :disabled="(!!row && row.requester_id != null) || !meta.can_manage"
      >
        <el-option
          v-for="p in meta.people"
          :key="p.id"
          :label="p.name"
          :value="p.id"
        />
      </el-select>
    </el-form-item>
    <el-form-item label="优先级">
      <el-select v-model="form.priority"
        ><el-option
          v-for="(label, key) in priorities"
          :key="key"
          :label="label"
          :value="key"
      /></el-select>
    </el-form-item>
  </div>
  <el-form-item label="验收标准" :required="requireAcceptance">
    <el-input
      v-model="form.acceptance"
      type="textarea"
      :rows="3"
      maxlength="10000"
      placeholder="写明验收人可以实际核对的功能、结果和通过条件；交付前可补齐"
    />
  </el-form-item>
  <el-collapse v-model="referenceOpen" class="reference-sections">
    <el-collapse-item title="效率、周期与参考资料（选填）" name="reference">
      <p class="field-help">
        用于核算节省时间；暂未量化时可保持“暂不量化”，不影响需求提交。
      </p>
      <div class="fields">
        <el-form-item label="原流程单次耗时（小时）"
          ><el-input-number
            v-model="form.baseline_hours"
            :min="0"
            :max="100000"
            :precision="1"
            :disabled="form.baseline_unknown"
        /></el-form-item>
        <el-form-item label="耗时核算"
          ><el-checkbox v-model="form.baseline_unknown"
            >暂不量化</el-checkbox
          ></el-form-item
        >
        <el-form-item label="任务周期"
          ><el-select v-model="form.cycle"
            ><el-option
              v-for="(label, key) in cycles"
              :key="key"
              :label="label"
              :value="key" /></el-select
        ></el-form-item>
        <el-form-item label="每周期频次"
          ><el-input-number
            v-model="form.frequency"
            :min="0.1"
            :max="100000"
            :precision="1"
        /></el-form-item>
      </div>
      <el-form-item label="周期补充说明"
        ><el-input v-model="form.cycle_note" maxlength="500"
      /></el-form-item>
      <el-form-item label="SOP 文档链接"
        ><el-input
          v-model="form.sop_url"
          maxlength="2000"
          placeholder="https://…"
      /></el-form-item>
      <el-form-item label="录屏链接"
        ><el-input
          v-model="form.recording_url"
          maxlength="2000"
          placeholder="https://…"
      /></el-form-item>
    </el-collapse-item>
    <el-collapse-item v-if="row" title="开发安排与进度" name="planning">
      <p>
        开发人：{{ row.owner_name || "待分配" }} · 计划完成：{{
          row.due_date || "未排期"
        }}
        · 预计工时：{{ row.estimated_hours || "未填写" }}
      </p>
      <p class="field-help">开发人、排期和预计工时由负责人通过分配任务调整。</p>
      <el-form-item label="开发进度（%）"
        ><el-input-number v-model="progress" :min="0" :max="100"
      /></el-form-item>
    </el-collapse-item>
  </el-collapse>
</template>

<style scoped lang="scss">
.fields {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0 20px;
}
.field-help {
  margin: 0 0 12px;
  color: var(--ink-muted);
  font-size: var(--text-base);
  line-height: 1.7;
}
:deep(.el-select),
:deep(.el-date-editor),
:deep(.el-input-number) {
  width: 100%;
}
:deep(.el-form-item__label),
:deep(.el-input__inner),
:deep(.el-textarea__inner) {
  font-size: var(--text-base);
}
@media (max-width: 600px) {
  .fields {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
