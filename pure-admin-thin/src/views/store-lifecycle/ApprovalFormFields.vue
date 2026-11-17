<script setup lang="ts">
import { reactive, ref, computed, toRaw } from "vue";
import {
  getApprovalPeople,
  type ApprovalPerson,
  type PortalApprovalField,
  type PortalApprovalSchema
} from "@/api/store-lifecycle";
import StorePicker from "./StorePicker.vue";
import SegmentedControl from "@/components/portal/SegmentedControl.vue";
import {
  formulaTotal,
  initialValues,
  type FormValues,
  type PaymentOwner
} from "./approval-form-values";
import { errorText } from "./shared";
const props = defineProps<{
  fields: PortalApprovalField[];
  values: FormValues;
  schema: PortalApprovalSchema;
  shopId?: string;
  shopName?: string;
  readonly?: boolean;
  loadingOptions?: boolean;
}>();
const emit = defineEmits<{
  change: [id: string, value: unknown];
  openOptions: [];
}>();
const people = reactive(
  new Map<number, string>([[props.schema.actor.id, props.schema.actor.name]])
);
const shopNames = reactive(new Map<string, string>());
const results = ref<ApprovalPerson[]>([]);
const lookupError = ref("");
const fileError = reactive<Record<string, string>>({});
const fileInputs: Record<string, HTMLInputElement | null> = {};
const searching = ref(false);
let searchId = 0;
const writable = computed(() => !props.readonly);
const maxRows = 20;
const rowKeys = new WeakMap<FormValues, number>();
let nextRowKey = 0;
function rows(f: PortalApprovalField) {
  return (props.values[f.id] || []) as FormValues[];
}
function rowKey(row: FormValues) {
  const raw = toRaw(row);
  const key = rowKeys.get(raw);
  if (key !== undefined) return key;
  const newKey = ++nextRowKey;
  rowKeys.set(raw, newKey);
  return newKey;
}
function canRemoveRow(f: PortalApprovalField) {
  return writable.value && rows(f).length > (f.required ? 1 : 0);
}
function removeRow(f: PortalApprovalField, index: number) {
  if (!canRemoveRow(f)) return;
  emit(
    "change",
    f.id,
    rows(f).filter((_, i) => i !== index)
  );
}
function addRow(f: PortalApprovalField) {
  const current = rows(f);
  if (!writable.value || current.length >= maxRows) return;
  emit("change", f.id, [
    ...current,
    initialValues(f.children || [], props.schema)
  ]);
}
function attached(f: PortalApprovalField) {
  return (props.values[f.id] || []) as File[];
}
function selectedOptions(f: PortalApprovalField) {
  const value = props.values[f.id];
  return f.type === "checkboxV2"
    ? Array.isArray(value)
      ? value.map(String)
      : []
    : String(value ?? "");
}
function contactOptions(f: PortalApprovalField) {
  const value = props.values[f.id];
  const current = (Array.isArray(value) ? value : [value]).map(Number);
  return [
    ...current
      .filter(id => people.has(id) && !results.value.some(x => x.id === id))
      .map(id => ({ id, name: people.get(id)! })),
    ...results.value
  ];
}
function owner(f: PortalApprovalField): PaymentOwner {
  return (
    (props.values[f.id] as PaymentOwner) || { kind: "SHOP", profile_id: "" }
  );
}
function ownerShop(f: PortalApprovalField) {
  const value = owner(f);
  return value.kind === "SHOP" ? value.profile_id : "";
}
function ownerLabel(f: PortalApprovalField) {
  const value = owner(f);
  return value.kind === "OTHER" ? value.label : "";
}
async function search(q: string) {
  const seq = ++searchId;
  lookupError.value = "";
  if (!q.trim()) {
    results.value = [];
    searching.value = false;
    return;
  }
  searching.value = true;
  try {
    const data = await getApprovalPeople(q.trim());
    if (seq === searchId) {
      results.value = data.items;
      data.items.forEach(p => people.set(p.id, p.name));
    }
  } catch (e) {
    if (seq === searchId) {
      results.value = [];
      lookupError.value = errorText(e);
    }
  } finally {
    if (seq === searchId) searching.value = false;
  }
}
function updateRow(
  f: PortalApprovalField,
  index: number,
  id: string,
  value: unknown
) {
  const current = rows(f);
  const original = current[index];
  if (!writable.value || !original) return;
  const updated = { ...original, [id]: value };
  rowKeys.set(updated, rowKey(original));
  emit(
    "change",
    f.id,
    current.map((row, i) => (i === index ? updated : row))
  );
}
function selectFiles(f: PortalApprovalField, event: Event) {
  const input = event.target as HTMLInputElement;
  const incoming = Array.from(input.files || []);
  input.value = "";
  fileError[f.id] = "";
  if (!incoming.length) return;
  const files = [...attached(f), ...incoming];
  const extensions =
    f.type === "image" ? /\.(png|jpe?g)$/i : /\.(pdf|png|jpe?g|xlsx)$/i;
  if (
    files.length > 5 ||
    incoming.some(
      file =>
        file.size <= 0 ||
        file.size > 10 * 1024 * 1024 ||
        !extensions.test(file.name)
    )
  ) {
    fileError[f.id] =
      f.type === "image"
        ? "请选择 PNG 或 JPEG 图片，最多 5 张，每张大于 0 且不超过 10 MB。"
        : "请选择 PDF、PNG、JPEG 或 XLSX 文件，最多 5 份，每份大于 0 且不超过 10 MB。";
    return;
  }
  emit("change", f.id, files);
}
function readText(f: PortalApprovalField) {
  const value = props.values[f.id];
  if (value == null || value === "") return "未填写";
  if (f.type === "department")
    return (
      props.schema.departments.find(d => d.id === value)?.name || "所选部门"
    );
  if (f.type === "contact")
    return (Array.isArray(value) ? value : [value])
      .map(id => people.get(Number(id)) || "所选员工")
      .join("、");
  if (f.type === "payment_owner") {
    const selection = owner(f);
    return selection.kind === "OTHER"
      ? selection.label || "未填写"
      : shopNames.get(selection.profile_id) ||
          (selection.profile_id === props.shopId && props.shopName) ||
          "所选店铺";
  }
  if (f.type === "amount") return `${value} ${f.currency || "CNY"}`;
  if (f.type === "shop")
    return (
      shopNames.get(String(value)) ||
      (value === props.shopId && props.shopName) ||
      String(value)
    );
  if (f.options)
    return (Array.isArray(value) ? value : [value])
      .map(v => f.options?.find(o => o.value === v)?.text || v)
      .join("、");
  return String(value);
}
</script>
<template>
  <template v-for="f in fields" :key="f.id">
    <p v-if="f.type === 'text'" class="sl-muted">
      {{ f.description || f.name }}
    </p>
    <section
      v-else-if="f.type === 'fieldList'"
      class="sl-detail-list"
      :aria-label="f.name"
    >
      <div class="sl-detail-heading">
        <div class="sl-actions">
          <strong>{{ f.name }}</strong>
          <span v-if="writable && f.required" class="sl-caption"
            >至少填写 1 行</span
          >
        </div>
        <el-button
          v-if="writable"
          class="studio-ghost"
          :disabled="rows(f).length >= maxRows"
          @click="addRow(f)"
          >新增一行</el-button
        >
      </div>
      <div v-for="(r, i) in rows(f)" :key="rowKey(r)" class="sl-detail-row">
        <div class="sl-detail-row-heading">
          <strong>第 {{ i + 1 }} 行</strong>
          <button
            v-if="canRemoveRow(f)"
            type="button"
            class="sl-row-action sl-detail-remove"
            :aria-label="`移除第 ${i + 1} 行`"
            @click="removeRow(f, i)"
          >
            移除此行
          </button>
        </div>
        <ApprovalFormFields
          :fields="f.children || []"
          :values="r"
          :schema="schema"
          :shop-id="shopId"
          :shop-name="shopName"
          :readonly="readonly"
          @change="(id, val) => updateRow(f, i, id, val)"
        />
      </div>
      <span v-if="!writable && !rows(f).length" class="sl-muted">未填写</span>
    </section>
    <el-form-item
      v-else
      :label="f.name"
      :required="writable && f.required && f.type !== 'formula'"
    >
      <template v-if="f.type === 'attachmentV2' || f.type === 'image'">
        <template v-if="writable">
          <input
            :ref="el => (fileInputs[f.id] = el as HTMLInputElement | null)"
            type="file"
            hidden
            multiple
            :aria-label="f.name"
            :accept="
              f.type === 'image'
                ? '.png,.jpg,.jpeg'
                : '.pdf,.png,.jpg,.jpeg,.xlsx'
            "
            @change="selectFiles(f, $event)"
          />
          <el-button
            class="studio-ghost"
            :disabled="attached(f).length >= 5"
            @click="fileInputs[f.id]?.click()"
            >选择附件</el-button
          >
        </template>
        <div v-for="(file, i) in attached(f)" :key="i" class="sl-actions">
          <span>{{ file.name }}</span
          ><button
            v-if="writable"
            type="button"
            class="sl-row-action"
            @click="
              emit(
                'change',
                f.id,
                attached(f).filter((_, j) => j !== i)
              )
            "
          >
            移除
          </button>
        </div>
        <p v-if="fileError[f.id]" class="sl-error" role="alert">
          {{ fileError[f.id] }}
        </p>
        <span v-else-if="!writable && !attached(f).length">未附文件</span>
      </template>
      <template v-else-if="f.type === 'formula'">
        <strong>{{ formulaTotal(f, values) }}</strong>
        <span class="sl-muted">（按业务明细自动合计）</span>
      </template>
      <span v-else-if="readonly" class="sl-prewrap">{{ readText(f) }}</span>
      <div v-else-if="f.type === 'payment_owner'" class="sl-stack">
        <SegmentedControl
          :model-value="owner(f).kind"
          :options="[
            { value: 'SHOP', label: '店铺' },
            { value: 'OTHER', label: '公司 / 项目 / 部门' }
          ]"
          aria-label="选择业务归属类型"
          @update:model-value="
            kind =>
              emit(
                'change',
                f.id,
                kind === 'SHOP' ? { kind, profile_id: '' } : { kind, label: '' }
              )
          "
        />
        <StorePicker
          v-if="owner(f).kind === 'SHOP'"
          :model-value="ownerShop(f)"
          @update:model-value="
            profile_id => emit('change', f.id, { kind: 'SHOP', profile_id })
          "
          @select="s => shopNames.set(s.id, s.name)"
        />
        <el-input
          v-else
          :model-value="ownerLabel(f)"
          placeholder="填写公司、项目或部门名称；共用可填「公司」或「公共」"
          maxlength="180"
          @update:model-value="
            label => emit('change', f.id, { kind: 'OTHER', label })
          "
        />
      </div>
      <el-select
        v-else-if="f.type === 'department'"
        :model-value="values[f.id] as string"
        placeholder="选择所属部门"
        @update:model-value="v => emit('change', f.id, v)"
      >
        <el-option
          v-for="d in schema.departments"
          :key="d.id"
          :value="d.id"
          :label="d.name"
        />
      </el-select>
      <template v-else-if="f.type === 'contact'">
        <el-select
          :model-value="values[f.id] as number | number[]"
          :multiple="f.multiple"
          filterable
          remote
          :remote-method="search"
          :loading="searching"
          placeholder="输入姓名搜索员工"
          @update:model-value="v => emit('change', f.id, v)"
        >
          <el-option
            v-for="p in contactOptions(f)"
            :key="p.id"
            :value="p.id"
            :label="p.name"
          />
        </el-select>
        <span v-if="lookupError" class="sl-error" role="alert">{{
          lookupError
        }}</span>
      </template>
      <StorePicker
        v-else-if="f.type === 'shop'"
        :model-value="String(values[f.id] || '')"
        @update:model-value="v => emit('change', f.id, v)"
        @select="s => shopNames.set(s.id, s.name)"
      />
      <el-select
        v-else-if="f.type === 'radioV2' || f.type === 'checkboxV2'"
        :model-value="selectedOptions(f)"
        :multiple="f.type === 'checkboxV2'"
        :placeholder="`请选择${f.name}`"
        :loading="loadingOptions"
        loading-text="正在加载选项…"
        @visible-change="open => open && emit('openOptions')"
        @update:model-value="v => emit('change', f.id, v)"
      >
        <el-option
          v-for="o in f.options || []"
          :key="o.value"
          :value="o.value"
          :label="o.text"
        />
      </el-select>
      <el-date-picker
        v-else-if="f.type === 'date'"
        :model-value="values[f.id] as string"
        type="date"
        value-format="YYYY-MM-DD"
        @update:model-value="v => emit('change', f.id, v || '')"
      />
      <el-input
        v-else
        :model-value="String(values[f.id] ?? '')"
        :type="f.type === 'textarea' ? 'textarea' : 'text'"
        :rows="f.type === 'textarea' ? 4 : undefined"
        :inputmode="
          f.type === 'amount'
            ? 'decimal'
            : f.type === 'number'
              ? 'numeric'
              : 'text'
        "
        :maxlength="
          f.type === 'amount'
            ? 17
            : f.type === 'number'
              ? 5
              : f.max_length || 2000
        "
        :placeholder="
          f.type === 'amount' ? '输入金额，最多 2 位小数' : undefined
        "
        @update:model-value="v => emit('change', f.id, v)"
        ><template v-if="f.type === 'amount'" #append
          >人民币（CNY）</template
        ></el-input
      >
    </el-form-item>
  </template>
</template>

<style scoped lang="scss">
.sl-detail-heading,
.sl-detail-row-heading {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
}

.sl-detail-heading {
  margin-block: 8px 12px;
  font-size: var(--text-base);
}

.sl-detail-row {
  padding-block-start: 10px;
  border-block-start: 1px solid var(--line);
}

.sl-detail-row-heading {
  min-height: 32px;
  margin-block-end: 6px;
  font-size: var(--text-reading);
}

.sl-detail-row-heading .sl-detail-remove:hover {
  color: var(--danger-ink);
  background: var(--danger-bg);
}
</style>
