<script setup lang="ts">
import { computed, ref, watch } from "vue";
import type {
  ApprovalField,
  ApprovalFieldType,
  ApprovalFormSchema
} from "../../types";

const props = defineProps<{ modelValue: ApprovalFormSchema }>();
const emit = defineEmits<{
  (e: "update:modelValue", value: ApprovalFormSchema): void;
}>();

const selectedKey = ref("");

const palette: Array<{ label: string; type: ApprovalFieldType }> = [
  { label: "单行文本", type: "text" },
  { label: "多行文本", type: "textarea" },
  { label: "说明", type: "description" },
  { label: "数字", type: "number" },
  { label: "金额", type: "amount" },
  { label: "单选", type: "radio" },
  { label: "多选", type: "checkbox" },
  { label: "下拉选择", type: "select" },
  { label: "日期", type: "date" },
  { label: "日期区间", type: "date_range" },
  { label: "明细/表格", type: "table" },
  { label: "图片/视频", type: "image" },
  { label: "附件", type: "attachment" },
  { label: "部门", type: "department" },
  { label: "联系人", type: "user" },
  { label: "关联审批", type: "approval_ref" },
  { label: "地址", type: "address" },
  { label: "电话", type: "phone" },
  { label: "流水号", type: "serial" }
];

const fields = computed(() => props.modelValue.fields || []);
const selectedField = computed(
  () => fields.value.find(field => field.key === selectedKey.value) || null
);

watch(
  () => fields.value.map(field => field.key).join(","),
  () => {
    if (!fields.value.length) {
      selectedKey.value = "";
      return;
    }
    if (!selectedField.value) selectedKey.value = fields.value[0].key;
  },
  { immediate: true }
);

function emitFields(next: ApprovalField[]) {
  emit("update:modelValue", { fields: next });
}

function defaultLabel(type: ApprovalFieldType, index: number) {
  const item = palette.find(entry => entry.type === type);
  return item ? item.label : `字段 ${index}`;
}

function normalizeKey(input: string, fallback: string) {
  const key = String(input || "")
    .trim()
    .replace(/\s+/g, "_")
    .replace(/[^A-Za-z0-9_]/g, "");
  return key || fallback;
}

function addField(type: ApprovalFieldType) {
  const idx = fields.value.length + 1;
  const key = `field_${idx}_${Date.now().toString(36).slice(-4)}`;
  const field: ApprovalField = {
    key,
    label: defaultLabel(type, idx),
    type,
    required: false
  };
  if (["radio", "checkbox", "select"].includes(type)) {
    field.options = [
      { label: "选项一", value: "option_1" },
      { label: "选项二", value: "option_2" }
    ];
  }
  if (type === "table") {
    field.columns = [
      { key: "sku", label: "SKU", type: "text", required: false },
      { key: "qty", label: "数量", type: "number", required: false }
    ];
  }
  emitFields([...fields.value, field]);
  selectedKey.value = key;
}

function updateField(key: string, patch: Partial<ApprovalField>) {
  emitFields(
    fields.value.map(field =>
      field.key === key ? { ...field, ...patch } : field
    )
  );
}

function changeFieldType(field: ApprovalField, value: unknown) {
  updateField(field.key, { type: String(value) as ApprovalFieldType });
}

function changeKey(oldKey: string, value: string) {
  const nextKey = normalizeKey(value, oldKey);
  if (nextKey !== oldKey && fields.value.some(field => field.key === nextKey))
    return;
  updateField(oldKey, { key: nextKey });
  selectedKey.value = nextKey;
}

function removeField(key: string) {
  const index = fields.value.findIndex(field => field.key === key);
  const next = fields.value.filter(field => field.key !== key);
  emitFields(next);
  selectedKey.value = next[Math.min(index, next.length - 1)]?.key || "";
}

function moveField(key: string, direction: -1 | 1) {
  const index = fields.value.findIndex(field => field.key === key);
  const target = index + direction;
  if (index < 0 || target < 0 || target >= fields.value.length) return;
  const next = [...fields.value];
  [next[index], next[target]] = [next[target], next[index]];
  emitFields(next);
}

function optionsText(field: ApprovalField) {
  return (field.options || [])
    .map(option => `${option.label}=${option.value}`)
    .join("\n");
}

function updateOptions(field: ApprovalField, raw: string) {
  const options = raw
    .split("\n")
    .map(line => line.trim())
    .filter(Boolean)
    .map((line, index) => {
      const [label, value] = line.split("=");
      return {
        label: (label || `选项${index + 1}`).trim(),
        value: (value || label || `option_${index + 1}`).trim()
      };
    });
  updateField(field.key, { options });
}

function columnsText(field: ApprovalField) {
  return (field.columns || [])
    .map(col => `${col.label}:${col.key}:${col.type}`)
    .join("\n");
}

function updateColumns(field: ApprovalField, raw: string) {
  const columns = raw
    .split("\n")
    .map(line => line.trim())
    .filter(Boolean)
    .map((line, index) => {
      const [label, key, type] = line.split(":");
      return {
        label: (label || `列${index + 1}`).trim(),
        key: normalizeKey(key || `col_${index + 1}`, `col_${index + 1}`),
        type: (type || "text").trim() as ApprovalFieldType,
        required: false
      };
    });
  updateField(field.key, { columns });
}
</script>

<template>
  <div class="form-design">
    <aside class="control-palette">
      <div class="panel-title">控件</div>
      <button
        v-for="item in palette"
        :key="item.type"
        class="control-button"
        type="button"
        @click="addField(item.type)"
      >
        {{ item.label }}
      </button>
    </aside>

    <main class="preview-wrap">
      <div class="phone-preview">
        <div class="phone-title">
          {{ modelValue.fields?.length ? "表单预览" : "表单预览" }}
        </div>
        <button
          v-for="(field, index) in fields"
          :key="field.key"
          class="field-row"
          :class="{ active: selectedKey === field.key }"
          type="button"
          @click="selectedKey = field.key"
        >
          <span>
            {{ field.label }}
            <i v-if="field.required">*</i>
          </span>
          <em>{{
            palette.find(item => item.type === field.type)?.label || field.type
          }}</em>
          <div class="row-actions">
            <el-button
              link
              :disabled="index === 0"
              @click.stop="moveField(field.key, -1)"
              >上移</el-button
            >
            <el-button
              link
              :disabled="index === fields.length - 1"
              @click.stop="moveField(field.key, 1)"
              >下移</el-button
            >
          </div>
        </button>
        <el-empty v-if="!fields.length" description="从左侧添加字段" />
      </div>
    </main>

    <aside class="field-inspector">
      <template v-if="selectedField">
        <div class="panel-title">字段属性</div>
        <el-form label-position="top">
          <el-form-item label="标题">
            <el-input
              :model-value="selectedField.label"
              @update:model-value="
                value => updateField(selectedField.key, { label: value })
              "
            />
          </el-form-item>
          <el-form-item label="字段 key">
            <el-input
              :model-value="selectedField.key"
              @change="value => changeKey(selectedField.key, String(value))"
            />
          </el-form-item>
          <el-form-item label="控件类型">
            <el-select
              :model-value="selectedField.type"
              @update:model-value="
                value => changeFieldType(selectedField, value)
              "
            >
              <el-option
                v-for="item in palette"
                :key="item.type"
                :label="item.label"
                :value="item.type"
              />
            </el-select>
          </el-form-item>
          <el-form-item label="占位提示">
            <el-input
              :model-value="selectedField.placeholder"
              @update:model-value="
                value => updateField(selectedField.key, { placeholder: value })
              "
            />
          </el-form-item>
          <el-checkbox
            :model-value="!!selectedField.required"
            @update:model-value="
              value =>
                updateField(selectedField.key, { required: Boolean(value) })
            "
          >
            必填
          </el-checkbox>
          <el-form-item
            v-if="['radio', 'checkbox', 'select'].includes(selectedField.type)"
            label="选项"
          >
            <el-input
              type="textarea"
              :rows="5"
              :model-value="optionsText(selectedField)"
              placeholder="选项一=option_1"
              @update:model-value="value => updateOptions(selectedField, value)"
            />
          </el-form-item>
          <el-form-item v-if="selectedField.type === 'table'" label="表格列">
            <el-input
              type="textarea"
              :rows="5"
              :model-value="columnsText(selectedField)"
              placeholder="SKU:sku:text"
              @update:model-value="value => updateColumns(selectedField, value)"
            />
          </el-form-item>
          <el-button type="danger" plain @click="removeField(selectedField.key)"
            >删除字段</el-button
          >
        </el-form>
      </template>
      <el-empty v-else description="选择一个字段" />
    </aside>
  </div>
</template>

<style scoped>
.form-design {
  display: grid;
  grid-template-columns: 180px minmax(320px, 1fr) 280px;
  gap: 16px;
  min-height: 560px;
}
.control-palette,
.phone-preview,
.field-inspector {
  border: 1px solid var(--line);
  border-radius: 8px;
  background: var(--surface-panel);
  padding: 12px;
}
.control-palette {
  display: grid;
  gap: 8px;
  align-content: start;
  max-height: 680px;
  overflow: auto;
}
.panel-title,
.phone-title {
  font-size: 15px;
  font-weight: 650;
  color: var(--ink-strong);
}
.control-button {
  min-height: 34px;
  padding: 0 10px;
  border: 1px solid var(--line);
  border-radius: 6px;
  background: transparent;
  color: var(--ink-body);
  text-align: left;
  cursor: pointer;
}
.control-button:hover {
  border-color: var(--brand-600);
  color: var(--brand-600);
}
.preview-wrap {
  display: grid;
  justify-items: center;
}
.phone-preview {
  width: min(360px, 100%);
  min-height: 520px;
}
.field-row {
  width: 100%;
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto auto;
  gap: 8px;
  align-items: center;
  min-height: 46px;
  padding: 0;
  border: 0;
  border-bottom: 1px solid var(--line);
  background: transparent;
  color: var(--ink-body);
  text-align: left;
  cursor: pointer;
}
.field-row.active {
  background: color-mix(in srgb, var(--brand-600) 8%, transparent);
}
.field-row span {
  min-width: 0;
  overflow: hidden;
  font-size: 14px;
  font-weight: 600;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.field-row i {
  color: var(--danger);
  font-style: normal;
}
.field-row em {
  color: var(--ink-muted);
  font-size: 13px;
  font-style: normal;
}
.row-actions {
  display: flex;
  gap: 2px;
}
.field-inspector {
  align-self: start;
}
@media (max-width: 1100px) {
  .form-design {
    grid-template-columns: 1fr;
  }
}
</style>
