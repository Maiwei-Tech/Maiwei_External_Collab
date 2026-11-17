<script setup lang="ts">
import { ElMessage } from "element-plus";
import { uploadApprovalFile } from "@/api/approval";
import type { ApprovalField, ApprovalFormSchema } from "../types";

const props = defineProps<{
  schema?: ApprovalFormSchema;
  modelValue: Record<string, any>;
  readonly?: boolean;
}>();

const emit = defineEmits<{
  (e: "update:modelValue", value: Record<string, any>): void;
}>();

function updateField(key: string, value: any) {
  emit("update:modelValue", { ...(props.modelValue || {}), [key]: value });
}

function valueOf(field: ApprovalField) {
  return props.modelValue?.[field.key];
}

function attachmentsOf(field: ApprovalField) {
  const value = valueOf(field);
  return Array.isArray(value) ? value : [];
}

async function uploadAttachment(field: ApprovalField, event: Event) {
  const input = event.target as HTMLInputElement;
  const files = Array.from(input.files || []);
  if (!files.length) return;
  try {
    const uploaded = [];
    for (const file of files) {
      uploaded.push(await uploadApprovalFile(file));
    }
    updateField(field.key, [...attachmentsOf(field), ...uploaded]);
  } catch (error: any) {
    ElMessage.error(error?.message || "附件上传失败");
  } finally {
    input.value = "";
  }
}

function removeAttachment(field: ApprovalField, index: number) {
  updateField(
    field.key,
    attachmentsOf(field).filter((_, idx) => idx !== index)
  );
}
</script>

<template>
  <el-form class="approval-form" label-position="top">
    <el-form-item
      v-for="field in schema?.fields || []"
      :key="field.key"
      :label="`${field.label}${field.required ? ' *' : ''}`"
    >
      <el-input
        v-if="
          [
            'text',
            'phone',
            'serial',
            'department',
            'user',
            'address',
            'location',
            'account'
          ].includes(field.type)
        "
        :model-value="valueOf(field)"
        :readonly="readonly"
        :placeholder="field.placeholder || '请输入'"
        @update:model-value="value => updateField(field.key, value)"
      />
      <el-input
        v-else-if="field.type === 'textarea' || field.type === 'description'"
        type="textarea"
        :rows="3"
        :model-value="valueOf(field)"
        :readonly="readonly"
        :placeholder="field.placeholder || '请输入'"
        @update:model-value="value => updateField(field.key, value)"
      />
      <el-input-number
        v-else-if="field.type === 'number' || field.type === 'amount'"
        :model-value="valueOf(field)"
        :disabled="readonly"
        controls-position="right"
        @update:model-value="value => updateField(field.key, value)"
      />
      <el-select
        v-else-if="field.type === 'select' || field.type === 'radio'"
        :model-value="valueOf(field)"
        :disabled="readonly"
        placeholder="请选择"
        @update:model-value="value => updateField(field.key, value)"
      >
        <el-option
          v-for="option in field.options || []"
          :key="option.value"
          :label="option.label"
          :value="option.value"
        />
      </el-select>
      <el-date-picker
        v-else-if="field.type === 'date'"
        :model-value="valueOf(field)"
        :disabled="readonly"
        type="date"
        value-format="YYYY-MM-DD"
        @update:model-value="value => updateField(field.key, value)"
      />
      <el-date-picker
        v-else-if="field.type === 'date_range'"
        :model-value="valueOf(field)"
        :disabled="readonly"
        type="daterange"
        value-format="YYYY-MM-DD"
        @update:model-value="value => updateField(field.key, value)"
      />
      <el-checkbox-group
        v-else-if="field.type === 'checkbox'"
        :model-value="valueOf(field) || []"
        :disabled="readonly"
        @update:model-value="value => updateField(field.key, value)"
      >
        <el-checkbox
          v-for="option in field.options || []"
          :key="option.value"
          :label="option.value"
        >
          {{ option.label }}
        </el-checkbox>
      </el-checkbox-group>
      <div
        v-else-if="field.type === 'attachment' || field.type === 'image'"
        class="attachment-field"
      >
        <div v-if="attachmentsOf(field).length" class="attachment-list">
          <div
            v-for="(file, index) in attachmentsOf(field)"
            :key="`${file.url || file.name}-${index}`"
            class="attachment-item"
          >
            <a :href="file.url" target="_blank" rel="noreferrer">{{
              file.name || file.url
            }}</a>
            <span v-if="file.size">{{ Math.ceil(file.size / 1024) }} KB</span>
            <el-button
              v-if="!readonly"
              link
              type="danger"
              @click="removeAttachment(field, index)"
              >删除</el-button
            >
          </div>
        </div>
        <label v-if="!readonly" class="upload-button">
          <input
            type="file"
            :accept="field.type === 'image' ? 'image/*' : undefined"
            multiple
            @change="event => uploadAttachment(field, event)"
          />
          选择文件
        </label>
        <span
          v-if="readonly && !attachmentsOf(field).length"
          class="empty-value"
          >—</span
        >
      </div>
      <el-input
        v-else
        :model-value="valueOf(field)"
        :readonly="readonly"
        placeholder="请输入"
        @update:model-value="value => updateField(field.key, value)"
      />
    </el-form-item>
  </el-form>
</template>

<style scoped>
.approval-form {
  width: 100%;
}
.attachment-field {
  display: grid;
  gap: 8px;
}
.attachment-list {
  display: grid;
  gap: 6px;
}
.attachment-item {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto auto;
  gap: 8px;
  align-items: center;
  min-height: 32px;
  padding: 0 8px;
  border: 1px solid var(--line);
  border-radius: 6px;
  font-size: 14px;
}
.attachment-item a {
  overflow: hidden;
  color: var(--brand-600);
  text-overflow: ellipsis;
  white-space: nowrap;
}
.attachment-item span,
.empty-value {
  color: var(--ink-muted);
  font-size: 13px;
}
.upload-button {
  width: fit-content;
  min-height: 32px;
  display: inline-flex;
  align-items: center;
  padding: 0 12px;
  border: 1px solid var(--line-strong);
  border-radius: 6px;
  color: var(--ink-body);
  cursor: pointer;
}
.upload-button input {
  display: none;
}
</style>
