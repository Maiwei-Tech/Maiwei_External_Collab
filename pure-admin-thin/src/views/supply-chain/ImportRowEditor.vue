<script setup lang="ts">
import { ref, computed, watch, nextTick, onBeforeUnmount } from "vue";
import {
  editImportRow,
  lookupImportComponent,
  type ImportComponentReference,
  type ImportPreview,
  type ImportRow,
  type Requirements,
  type ImportIssue,
  type ImportComposition
} from "@/api/supply-chain";
import { errorMessage, requirementName, skuKey } from "./logic";
import FreightForwarderSelect from "./FreightForwarderSelect.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";

const props = defineProps<{
  batchId: number;
  row: ImportRow;
  rows?: ImportRow[];
  categories?: string[];
  issues?: ImportIssue[];
}>();
const emit = defineEmits<{
  saved: [result: ImportPreview];
  cancel: [];
  busy: [value: boolean];
  dirty: [value: boolean];
}>();
const fields = [
  "selection_date",
  "供应商名称",
  "供应商链接1",
  "供应商起订量",
  "产品成本（¥）",
  "采购物流费",
  "长(cm)",
  "宽(cm)",
  "高(cm)",
  "实重(kg)",
  "所属品类",
  "country",
  "sale_price",
  "shipping_mode",
  "头程货代",
  "头程单价（元/kg）",
  "佣金比例%",
  "采购注意事项"
];
const numeric = new Set([
  "供应商起订量",
  "产品成本（¥）",
  "采购物流费",
  "长(cm)",
  "宽(cm)",
  "高(cm)",
  "实重(kg)",
  "sale_price"
]);
const name = ref(props.row.product_name);
const sku = ref("");
const values = ref<Requirements>(
  Object.fromEntries(
    fields.map(key => [key, props.row.requirements[key] ?? ""])
  )
);
const saving = ref(false);
const error = ref("");
const uncertain = ref(false);
const formRef = ref<{ $el: HTMLElement }>();
const productType = ref<"single" | "combo">(
  String(props.row.requirements["产品类型"] || "").startsWith("组合") ||
    props.row.direct_role === "combo"
    ? "combo"
    : "single"
);
const components = ref<{ sku: string; quantity: number; existing?: boolean }[]>(
  String(props.row.requirements["组合明细"] || "")
    .split(";")
    .filter(Boolean)
    .map(item => {
      const [sku, quantity] = item.split("*");
      return {
        sku,
        quantity: Number(quantity) || 1,
        existing:
          props.row.component_references?.some(
            item => skuKey(item.sku) === skuKey(sku)
          ) || false
      };
    })
);
const composition = computed<ImportComposition>(() => ({
  product_type: productType.value,
  components: productType.value === "combo" ? components.value : []
}));
const originalComposition = JSON.stringify(composition.value);
const existingSku = ref("");
const lookingUp = ref(false);
const lookupError = ref("");
const references = ref<ImportComponentReference[]>([
  ...(props.row.component_references || [])
]);
const lookupGate = new AbortController();
const componentOptions = computed(() => {
  const result = new Map<string, { sku: string; label: string }>();
  for (const row of props.rows || []) {
    if (
      row.sku &&
      skuKey(row.sku) !== skuKey(props.row.sku) &&
      row.result?.status !== "skipped" &&
      row.direct_role !== "combo"
    ) {
      result.set(skuKey(row.sku), {
        sku: row.sku,
        label: `${row.sku} · ${row.product_name}${row.reference ? " · 引用已有" : " · 本批子品"}`
      });
    }
  }
  for (const item of references.value)
    result.set(skuKey(item.sku), {
      sku: item.sku,
      label: `${item.sku} · ${item.product_name} · 引用已有`
    });
  return [...result.values()];
});
async function addExisting() {
  const value = existingSku.value.trim();
  if (!value || lookingUp.value || components.value.length >= 50) return;
  lookupError.value = "";
  if (
    skuKey(value) === skuKey(props.row.sku) ||
    components.value.some(item => skuKey(item.sku) === skuKey(value))
  ) {
    lookupError.value = "不能引用自身或重复添加同一个子SKU";
    return;
  }
  lookingUp.value = true;
  emit("busy", true);
  try {
    const found = await lookupImportComponent(
      props.batchId,
      value,
      lookupGate.signal
    );
    if (lookupGate.signal.aborted) return;
    references.value = [
      ...references.value.filter(
        item => skuKey(item.sku) !== skuKey(found.sku)
      ),
      found
    ];
    components.value.push({ sku: found.sku, quantity: 1, existing: true });
    existingSku.value = "";
  } catch (e) {
    if (!lookupGate.signal.aborted) lookupError.value = errorMessage(e);
  } finally {
    if (!lookupGate.signal.aborted) {
      lookingUp.value = false;
      emit("busy", false);
    }
  }
}
onBeforeUnmount(() => lookupGate.abort());
const measurements = new Set(["长(cm)", "宽(cm)", "高(cm)", "实重(kg)"]);
function label(key: string) {
  const title = requirementName(key);
  return measurements.has(key) &&
    (props.row.direct_role === "component" || props.row.jingpu_api_direct === 1)
    ? `${title}（选填）`
    : measurements.has(key) && productType.value === "combo"
      ? `整套${title}`
      : title;
}
const originalValues = JSON.stringify(values.value);
watch(
  [name, sku, values, composition],
  () =>
    emit(
      "dirty",
      name.value !== props.row.product_name ||
        !!sku.value ||
        JSON.stringify(values.value) !== originalValues ||
        JSON.stringify(composition.value) !== originalComposition
    ),
  { deep: true }
);
const fieldError = (key: string) =>
  (props.issues || [])
    .filter(issue => issue.fields.includes(key))
    .map(issue => issue.message)
    .join("；");
async function focusField(key: string) {
  await nextTick();
  const field = Array.from(
    formRef.value?.$el.querySelectorAll<HTMLElement>("[data-field]") || []
  ).find(el => el.dataset.field === key);
  field?.querySelector<HTMLElement>("input,textarea,select,button")?.focus();
}
defineExpose({ focusField });
async function save() {
  if (saving.value || uncertain.value) return;
  if (!name.value.trim()) {
    error.value = "请填写产品名称";
    return;
  }
  if (!props.row.sku && !sku.value.trim()) {
    error.value = "请填写产品SKU";
    return;
  }
  saving.value = true;
  emit("busy", true);
  error.value = "";
  try {
    const requirements = Object.fromEntries(
      fields
        .filter(
          key =>
            String(values.value[key] ?? "") !==
            String(props.row.requirements[key] ?? "")
        )
        .map(key => [
          key,
          key === "selection_date"
            ? String(values.value[key] ?? "").trim() || null
            : numeric.has(key)
              ? values.value[key] === "" || values.value[key] == null
                ? null
                : Number(values.value[key])
              : values.value[key]
        ])
    );
    if (
      Object.values(requirements).some(
        v => typeof v === "number" && !Number.isFinite(v)
      )
    ) {
      error.value = "数值字段请填写有效数字";
      return;
    }
    const result = await editImportRow(props.batchId, props.row.row_number, {
      version: props.row.edit_version || 1,
      ...(!props.row.sku ? { sku: sku.value.trim() } : {}),
      product_name: name.value.trim(),
      ...(props.rows &&
      JSON.stringify(composition.value) !== originalComposition
        ? { composition: composition.value }
        : {}),
      requirements
    });
    emit("saved", result);
  } catch (e) {
    const status = (e as { response?: { status?: number } })?.response?.status;
    if (status === 422) {
      error.value = errorMessage(e);
      return;
    }
    error.value = `${errorMessage(e)}；请关闭后刷新批次核对，未重复保存。`;
    uncertain.value = true;
  } finally {
    saving.value = false;
    emit("busy", false);
  }
}
</script>

<template>
  <el-form
    ref="formRef"
    label-position="top"
    :disabled="saving || uncertain || lookingUp"
    @submit.prevent="save"
  >
    <div class="sc-import-row-fields">
      <NoticeBar
        v-if="row.jingpu_api_direct === 1"
        tone="info"
        title="精铺按表录入"
      >
        可选资料可留空；仅提交已填写的字段，不补造尺寸、重量或成本。供应商报价填写时须完整，组合按下方组成录入。
      </NoticeBar>
      <NoticeBar
        v-else-if="row.direct_role === 'component'"
        tone="info"
        title="采购子品尺寸及净重选填"
      >
        所属组合：{{
          row.parent_skus?.join("、") || "请核对子品关系"
        }}。留空不会写成 0；供应商、采购链接和产品单价仍需填写。
      </NoticeBar>
      <p v-else-if="productType === 'single'" class="sc-muted">
        当前按独立单品校验。若用于组合，请在组合父品中添加此
        SKU，再保存并核对子品关系。
      </p>
      <p v-if="row.sku" class="sc-mono">{{ row.sku }}</p>
      <el-form-item
        v-else
        label="产品SKU"
        data-field="SKU"
        :error="fieldError('SKU')"
        required
      >
        <el-input v-model="sku" maxlength="100" />
      </el-form-item>
      <el-alert v-if="error" :title="error" type="error" :closable="false" />
      <el-form-item
        label="产品名称"
        data-field="产品名称"
        :error="fieldError('产品名称')"
        required
        ><el-input v-model="name" maxlength="300"
      /></el-form-item>
      <template v-if="rows">
        <el-form-item
          label="商品关系"
          data-field="组合明细"
          :error="fieldError('组合明细')"
        >
          <el-select v-model="productType" aria-label="商品关系"
            ><el-option
              :label="
                row.direct_role === 'component'
                  ? '采购子品（由所属组合确定）'
                  : '独立单品'
              "
              value="single" /><el-option label="组合父品" value="combo"
          /></el-select>
        </el-form-item>
        <div v-if="productType === 'combo'" class="sc-component-editor">
          <p class="sc-muted">
            选择本批新子品，或输入任意已有子 SKU
            核验引用。旧子品只读，不重复创建。
          </p>
          <div
            v-for="(item, index) in components"
            :key="index"
            class="sc-actions"
          >
            <el-select
              v-model="item.sku"
              filterable
              placeholder="选择采购子SKU"
              :aria-label="`第${index + 1}项子SKU`"
              @change="
                item.existing =
                  references.some(r => r.sku === item.sku) ||
                  rows.some(r => r.sku === item.sku && !!r.reference)
              "
            >
              <el-option
                v-for="child in componentOptions"
                :key="child.sku"
                :label="child.label"
                :value="child.sku"
              />
            </el-select>
            <el-input-number
              v-model="item.quantity"
              :min="1"
              :max="10000000"
              :precision="0"
              :aria-label="`第${index + 1}项数量`"
            />
            <el-button text @click="components.splice(index, 1)"
              >移除</el-button
            >
          </div>
          <el-button
            class="studio-ghost"
            :disabled="components.length >= 50"
            @click="components.push({ sku: '', quantity: 1 })"
            >添加采购子SKU</el-button
          >
          <div class="sc-actions">
            <el-input
              v-model="existingSku"
              aria-label="领星已有子SKU"
              placeholder="输入完整的领星已有子SKU"
              maxlength="100"
              @keydown.enter.prevent="addExisting"
            />
            <el-button
              class="studio-ghost"
              :loading="lookingUp"
              :disabled="!existingSku.trim() || components.length >= 50"
              @click="addExisting"
              >核验并引用已有子品</el-button
            >
          </div>
          <p v-if="lookupError" class="sc-danger" role="alert">
            {{ lookupError }}
          </p>
          <p
            v-for="item in references.filter(r =>
              components.some(c => c.sku === r.sku)
            )"
            :key="item.sku"
            class="sc-muted"
          >
            引用已有：{{ item.sku }} · {{ item.product_name }} ·
            {{ item.cost_issue || `产品单价 ¥${item.product_price}` }}
          </p>
        </div>
      </template>
      <div class="sc-form-grid">
        <el-form-item
          v-for="key in fields"
          :key="key"
          :label="label(key)"
          :data-field="key"
          :error="fieldError(key)"
          :class="{ 'sc-wide': ['采购注意事项', '供应商链接1'].includes(key) }"
        >
          <FreightForwarderSelect
            v-if="key === '头程货代'"
            v-model="values[key]"
          />
          <el-select
            v-else-if="key === '所属品类' && categories?.length"
            v-model="values[key]"
            filterable
          >
            <el-option
              v-for="category in categories"
              :key="category"
              :label="category"
              :value="category"
            />
          </el-select>
          <el-input
            v-else
            :model-value="values[key] == null ? '' : String(values[key])"
            :type="
              key === 'selection_date'
                ? 'date'
                : key === '采购注意事项'
                  ? 'textarea'
                  : 'text'
            "
            :rows="3"
            :inputmode="numeric.has(key) ? 'decimal' : 'text'"
            :placeholder="
              key === '供应商起订量'
                ? '未填默认 1'
                : key === '头程单价（元/kg）'
                  ? '未填使用站点空运均价'
                  : key === '佣金比例%'
                    ? '填15代表15%，未填使用站点默认'
                    : key === '采购物流费'
                      ? '未填默认 0'
                      : undefined
            "
            :maxlength="key === '采购注意事项' ? 20000 : 5000"
            @update:model-value="values[key] = $event"
          />
          <p v-if="key === 'selection_date'" class="sc-muted">
            用于开品归日；未填按领星创建日，不改变实际上传时间。
          </p>
        </el-form-item>
      </div>
    </div>
    <div class="sc-actions">
      <el-button
        class="studio-primary"
        native-type="submit"
        :loading="saving"
        :disabled="uncertain"
        >保存资料</el-button
      >
      <el-button
        class="studio-ghost"
        :disabled="saving"
        @click="emit('cancel')"
        >{{ rows ? "取消本次修改" : "关闭" }}</el-button
      >
    </div>
  </el-form>
</template>

<style scoped>
.sc-import-row-fields {
  max-height: 65dvh;
  overflow-y: auto;
  overscroll-behavior: contain;
}
</style>
