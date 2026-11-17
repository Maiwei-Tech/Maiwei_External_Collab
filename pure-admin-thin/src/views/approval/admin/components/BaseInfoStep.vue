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
  <el-form label-position="top" class="step-form">
    <el-form-item label="名称">
      <el-input
        :model-value="modelValue.name"
        @update:model-value="value => update('name', value)"
      />
    </el-form-item>
    <el-form-item label="说明">
      <el-input
        type="textarea"
        :rows="3"
        :model-value="modelValue.description"
        @update:model-value="value => update('description', value)"
      />
    </el-form-item>
    <el-form-item label="图标">
      <el-input
        :model-value="modelValue.icon"
        placeholder="ri/truck-line"
        @update:model-value="value => update('icon', value)"
      />
    </el-form-item>
    <el-form-item label="工作台展示分组">
      <el-input
        :model-value="modelValue.workbench_group"
        placeholder="项目管理"
        @update:model-value="value => update('workbench_group', value)"
      />
    </el-form-item>
  </el-form>
</template>

<style scoped>
.step-form {
  max-width: 680px;
}
</style>
