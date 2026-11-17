<script setup lang="ts">
const props = defineProps<{ modelValue: Record<string, any> }>();
const emit = defineEmits<{
  (e: "update:modelValue", value: Record<string, any>): void;
}>();

function update(key: string, value: any) {
  emit("update:modelValue", { ...(props.modelValue || {}), [key]: value });
}
</script>

<template>
  <div class="settings-grid">
    <el-checkbox
      :model-value="!!modelValue.withdraw_running"
      @update:model-value="value => update('withdraw_running', value)"
    >
      允许撤销审批中的申请
    </el-checkbox>
    <el-checkbox
      :model-value="!!modelValue.allow_batch_approve"
      @update:model-value="value => update('allow_batch_approve', value)"
    >
      允许审批人批量处理
    </el-checkbox>
    <el-checkbox
      :model-value="!!modelValue.allow_quick_approve"
      @update:model-value="value => update('allow_quick_approve', value)"
    >
      可在审批卡片上快捷审批
    </el-checkbox>
    <el-checkbox
      :model-value="!!modelValue.timeout_enabled"
      @update:model-value="value => update('timeout_enabled', value)"
    >
      开启审批超时配置
    </el-checkbox>
    <el-form label-position="top">
      <el-form-item label="审批人去重策略">
        <el-select
          :model-value="modelValue.dedupe_strategy || 'once'"
          @update:model-value="value => update('dedupe_strategy', value)"
        >
          <el-option label="仅审批一次" value="once" />
          <el-option label="仅连续节点自动同意" value="continuous" />
          <el-option label="每个节点都审批" value="none" />
        </el-select>
      </el-form-item>
    </el-form>
  </div>
</template>

<style scoped>
.settings-grid {
  display: grid;
  gap: 14px;
  max-width: 720px;
}
</style>
