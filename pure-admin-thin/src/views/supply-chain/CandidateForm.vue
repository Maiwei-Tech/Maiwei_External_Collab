<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from "vue";
import { Delete, Upload } from "@element-plus/icons-vue";
import {
  ElMessage,
  type FormInstance,
  type UploadFile,
  type UploadUserFile
} from "element-plus";
import type {
  Asset,
  Candidate,
  ProcurementComponent
} from "@/api/supply-chain";
import {
  BlobSlot,
  componentTotals,
  dimensionFields,
  validateCandidate,
  validateEvidence,
  validateEvidenceQuota
} from "./logic";
import AssetImage from "./AssetImage.vue";
const props = defineProps<{
  modelValue: Candidate;
  assets: Asset[];
  disabled: boolean;
  saving: boolean;
  uploading: boolean;
  splitCost?: boolean;
  registrationCorrection?: boolean;
  supplierIdentityLocked?: boolean;
  draftOnly?: boolean;
  parentSku?: string;
  procurementComponent?: boolean;
}>();
const emit = defineEmits<{
  "update:modelValue": [value: Candidate];
  save: [];
  upload: [files: File[]];
  remove: [asset: Asset];
}>();
const errors = ref<Record<string, string>>({});
const form = ref<FormInstance>();
const localFiles = ref<UploadUserFile[]>([]);
const previewFile = ref<UploadFile | null>(null);
const previewUrl = ref("");
const previewSlot = new BlobSlot();
function closePreview() {
  previewFile.value = null;
  previewUrl.value = "";
  previewSlot.clear();
}
function previewLocalFile(file: UploadFile) {
  if (!file.raw) return;
  const problem = validateEvidence(file.raw);
  if (problem) return void ElMessage.warning(problem);
  previewUrl.value = previewSlot.replace(file.raw);
  previewFile.value = file;
}
watch(localFiles, files => {
  if (
    previewFile.value &&
    !files.some(file => file.uid === previewFile.value.uid)
  )
    closePreview();
});
onBeforeUnmount(closePreview);
const evidence = computed(() => props.modelValue.evidence_asset_ids || []);
const photos = computed(() => props.modelValue.photo_asset_ids || []);
const bundle = computed(() => Boolean(props.modelValue.components?.length));
const partTextFields = {
  product_name: "子品名称",
  supplier_name: "供应商名称",
  platform: "采购平台",
  url: "采购链接",
  sku_spec: "采购商品规格"
};
const partNumberFields = {
  quantity: "每套用量（件）",
  product_price: "子品单价（元／件）",
  moq: "供应商起订量（件）",
  lead_days: "交期（天，选填）"
};
function changeParts(parts: ProcurementComponent[]) {
  update("components", parts);
}
function addPart() {
  changeParts([
    ...(props.modelValue.components || []),
    { product_name: "", quantity: 1 }
  ]);
}
function updatePart(index: number, key: string, value: unknown) {
  changeParts(
    props.modelValue.components.map((part, i) =>
      i === index ? { ...part, [key]: value } : part
    )
  );
}
function update(key: keyof Candidate, value: unknown) {
  if (props.disabled || props.saving || props.uploading) return;
  const next = { ...props.modelValue, [key]: value };
  if (props.splitCost && ["product_price", "purchase_freight"].includes(key)) {
    next.price =
      next.product_price == null || next.purchase_freight == null
        ? null
        : Math.round((next.product_price + next.purchase_freight) * 10000) /
          10000;
  }
  emit("update:modelValue", componentTotals(next));
  if (errors.value[key]) errors.value = { ...errors.value, [key]: "" };
}
async function showValidationErrors() {
  const fallback = Object.values(errors.value).find(Boolean);
  if (!fallback) return;
  await nextTick();
  const field = form.value?.$el.querySelector(
    ".el-form-item.is-error"
  ) as HTMLElement | null;
  const label = field
    ?.querySelector(".el-form-item__label")
    ?.textContent?.trim();
  const message =
    field?.querySelector(".el-form-item__error")?.textContent?.trim() ||
    fallback;
  ElMessage.warning(label ? `${label}：${message}` : message);
  field?.scrollIntoView({ block: "center" });
  field?.querySelector<HTMLInputElement>("input, textarea, button")?.focus({
    preventScroll: true
  });
}
async function save() {
  if (props.draftOnly || props.disabled || props.saving || props.uploading)
    return;
  errors.value = validateCandidate(
    props.modelValue,
    false,
    props.splitCost,
    props.procurementComponent
  );
  if (Object.keys(errors.value).length) {
    await showValidationErrors();
    return;
  }
  emit("save");
}
function upload() {
  if (props.draftOnly || props.disabled || props.saving || props.uploading)
    return;
  const files = localFiles.value
    .map(file => file.raw)
    .filter(Boolean) as File[];
  if (!files.length) return;
  const problem = files.map(validateEvidence).find(Boolean);
  if (problem) return void ElMessage.warning(problem);
  const quotaProblem = validateEvidenceQuota(files, props.assets);
  if (quotaProblem) return void ElMessage.warning(quotaProblem);
  emit("upload", files);
}
function toggleEvidence(id: number, checked: unknown) {
  update(
    "evidence_asset_ids",
    checked
      ? [...new Set([...evidence.value, id])]
      : evidence.value.filter(value => value !== id)
  );
}
function togglePhoto(id: number, checked: unknown) {
  if (checked && photos.value.length >= 6)
    return void ElMessage.warning("最多选择6张实拍图");
  update(
    "photo_asset_ids",
    checked
      ? [...new Set([...photos.value, id])]
      : photos.value.filter(value => value !== id)
  );
}
defineExpose({
  clearFiles: () => {
    localFiles.value = [];
  },
  validateComplete: () => {
    errors.value = validateCandidate(
      props.modelValue,
      true,
      props.splitCost,
      props.procurementComponent
    );
    if (Object.keys(errors.value).length) void showValidationErrors();
    return !Object.keys(errors.value).length;
  }
});
</script>

<template>
  <el-form
    ref="form"
    label-position="top"
    asterisk-position="left"
    :disabled="disabled || saving || uploading"
    class="sc-candidate-form"
  >
    <el-checkbox
      v-if="
        splitCost &&
        parentSku &&
        !registrationCorrection &&
        !draftOnly &&
        !procurementComponent
      "
      :model-value="bundle"
      @change="
        changeParts(
          $event
            ? [
                { product_name: '', quantity: 1 },
                { product_name: '', quantity: 1 }
              ]
            : []
        )
      "
    >
      整套需多家供应商采购（自动生成采购子 SKU）
    </el-checkbox>
    <template v-if="bundle">
      <p class="sc-muted">
        子SKU按 {{ parentSku }}-1、-2
        自动编号；子品分别填写供应商、单价及每套用量。整套填写尺寸、净重及每套采购物流费，子品沿用整套商品图作参考，不额外计绩效。
      </p>
      <p v-if="errors.components" class="sc-error">{{ errors.components }}</p>
      <section
        v-for="(part, index) in modelValue.components"
        :key="index"
        class="sc-result-evidence"
      >
        <div class="sc-actions">
          <h4>采购子品 {{ index + 1 }} · {{ parentSku }}-{{ index + 1 }}</h4>
          <el-button
            text
            type="danger"
            @click="
              changeParts(modelValue.components.filter((_, i) => i !== index))
            "
            >移除子品</el-button
          >
        </div>
        <div class="sc-form-grid">
          <el-form-item
            v-for="(label, key) in partTextFields"
            :key="key"
            :label="label"
            :error="errors[`components.${index}.${key}`]"
            required
          >
            <el-input
              :model-value="part[key]"
              :maxlength="
                key === 'url'
                  ? 2000
                  : key === 'sku_spec'
                    ? 1000
                    : key === 'product_name'
                      ? 300
                      : key === 'platform'
                        ? 60
                        : 200
              "
              @update:model-value="updatePart(index, key, $event)"
            />
          </el-form-item>
          <el-form-item
            v-for="(label, key) in partNumberFields"
            :key="key"
            :label="label"
            :required="key !== 'lead_days'"
            :error="errors[`components.${index}.${key}`]"
          >
            <el-input-number
              :model-value="part[key]"
              :controls="false"
              :precision="key === 'product_price' ? 4 : 0"
              :min="
                key === 'lead_days' ? 0 : key === 'product_price' ? 0.0001 : 1
              "
              :max="
                key === 'lead_days'
                  ? 3650
                  : key === 'quantity'
                    ? 999999
                    : 10000000
              "
              @update:model-value="updatePart(index, key, $event ?? null)"
            />
          </el-form-item>
        </div>
      </section>
      <el-button :disabled="modelValue.components.length >= 50" @click="addPart"
        >添加采购子品及供应商</el-button
      >
    </template>
    <h4>{{ bundle ? "整套成本与规格" : "供应商与报价" }}</h4>
    <div class="sc-form-grid">
      <template v-if="!bundle">
        <el-form-item
          label="供应商名称"
          :error="errors.supplier_name"
          :required="!draftOnly"
          ><el-input
            :model-value="modelValue.supplier_name"
            :disabled="supplierIdentityLocked"
            maxlength="200"
            @update:model-value="update('supplier_name', $event)"
        /></el-form-item>
        <el-form-item
          label="平台"
          :error="errors.platform"
          :required="!draftOnly"
          ><el-select
            :model-value="modelValue.platform"
            filterable
            allow-create
            default-first-option
            @update:model-value="update('platform', $event)"
            ><el-option label="1688" value="1688" /><el-option
              label="工厂直采"
              value="工厂直采" /><el-option
              label="其他"
              value="其他" /></el-select
        ></el-form-item>
        <el-form-item
          label="采购链接"
          :error="errors.url"
          class="sc-wide"
          :required="!draftOnly"
          ><el-input
            :model-value="modelValue.url"
            :disabled="supplierIdentityLocked"
            maxlength="2000"
            @update:model-value="update('url', $event)"
        /></el-form-item>
      </template>
      <el-form-item
        label="采购商品规格"
        :error="errors.sku_spec"
        class="sc-wide"
        :required="!draftOnly"
        ><el-input
          :model-value="modelValue.sku_spec"
          type="textarea"
          :rows="2"
          maxlength="1000"
          @update:model-value="update('sku_spec', $event)"
      /></el-form-item>
      <template v-if="splitCost">
        <el-form-item
          :label="
            bundle
              ? '整套商品成本（按子品单价×用量合计）'
              : '商品单价（每件，不含物流）'
          "
          :error="errors.product_price"
          :required="!draftOnly"
        >
          <el-input-number
            :model-value="modelValue.product_price"
            :disabled="bundle"
            :precision="4"
            :min="0.0001"
            :max="10000000"
            :controls="false"
            @update:model-value="update('product_price', $event ?? null)"
          />
        </el-form-item>
        <el-form-item
          :label="
            bundle
              ? '整套采购物流费（每套，无费用填0）'
              : '采购物流费（每件，无费用填0）'
          "
          :error="errors.purchase_freight"
          :required="!draftOnly"
        >
          <el-input-number
            :model-value="modelValue.purchase_freight"
            :disabled="procurementComponent"
            :precision="4"
            :min="0"
            :max="10000000"
            :controls="false"
            @update:model-value="update('purchase_freight', $event ?? null)"
          />
        </el-form-item>
      </template>
      <el-form-item
        v-if="splitCost"
        label="含物流成本（每件，自动计算）"
        :error="errors.price"
        ><span
          >{{ modelValue.price == null ? "未提供" : modelValue.price }}
          {{ modelValue.currency }}</span
        ></el-form-item
      >
      <el-form-item
        v-else
        label="含物流报价（每件）"
        :error="errors.price"
        :required="!draftOnly"
        ><el-input-number
          :model-value="modelValue.price"
          :precision="4"
          :min="0.0001"
          :controls="false"
          @update:model-value="update('price', $event ?? null)"
      /></el-form-item>
      <el-form-item
        :label="
          draftOnly
            ? '币种（利润测算仅支持 CNY 人民币）'
            : splitCost
              ? '币种（选填，默认 CNY）'
              : '币种'
        "
        :error="errors.currency"
        :required="!splitCost && !draftOnly"
        ><el-select
          :model-value="modelValue.currency"
          @update:model-value="update('currency', $event)"
          ><el-option
            v-for="code in ['CNY', 'USD', 'EUR', 'GBP', 'CAD', 'AUD']"
            :key="code"
            :label="code"
            :value="code" /></el-select
      ></el-form-item>
      <el-form-item
        v-if="!bundle"
        label="起订量（件）"
        :error="errors.moq"
        :required="!draftOnly"
        ><el-input-number
          :model-value="modelValue.moq"
          :min="1"
          :precision="0"
          :controls="false"
          @update:model-value="update('moq', $event ?? null)"
      /></el-form-item>
      <el-form-item
        :label="splitCost ? '交期（天，选填）' : '交期（天）'"
        :error="errors.lead_days"
        :required="!splitCost && !draftOnly"
        ><el-input-number
          :model-value="modelValue.lead_days"
          :min="0"
          :precision="0"
          :controls="false"
          @update:model-value="update('lead_days', $event ?? null)"
      /></el-form-item>
    </div>
    <template
      v-for="group in procurementComponent
        ? []
        : splitCost
          ? ['product']
          : ['product', 'package']"
      :key="group"
    >
      <h4>{{ group === "product" ? "产品尺寸与净重" : "包装尺寸与毛重" }}</h4>
      <div class="sc-form-grid">
        <el-form-item
          v-for="field in dimensionFields.filter(
            field => field.group === group
          )"
          :key="field.key"
          :label="field.label"
          :error="errors[field.key]"
          :required="!draftOnly"
          ><el-input-number
            :model-value="modelValue[field.key]"
            :min="0.001"
            :precision="3"
            :controls="false"
            @update:model-value="update(field.key, $event ?? null)"
        /></el-form-item>
      </div>
    </template>
    <el-form-item
      :label="splitCost ? '尺寸重量依据（选填）' : '尺寸重量依据'"
      :error="errors.measure_source"
      :required="!splitCost && !draftOnly"
      ><el-input
        :model-value="modelValue.measure_source"
        type="textarea"
        :rows="2"
        maxlength="200"
        @update:model-value="update('measure_source', $event)"
    /></el-form-item>
    <el-form-item label="补充备注（选填）" :error="errors.notes"
      ><el-input
        :model-value="modelValue.notes"
        type="textarea"
        :rows="3"
        maxlength="5000"
        @update:model-value="update('notes', $event)"
    /></el-form-item>
    <el-form-item
      v-if="!registrationCorrection && !draftOnly"
      :label="splitCost ? '报价 / 测量凭证及实拍图（选填）' : '报价 / 测量凭证'"
      :error="errors.evidence_asset_ids || errors.photo_asset_ids"
      :required="!splitCost && !draftOnly"
    >
      <div class="sc-wide">
        <div v-for="asset in assets" :key="asset.id" class="sc-evidence">
          <AssetImage
            v-if="asset.mime.startsWith('image/')"
            :asset-id="asset.id"
            :alt="asset.filename || '凭证'"
          />
          <el-checkbox
            :model-value="evidence.includes(asset.id)"
            @change="toggleEvidence(asset.id, $event)"
            >{{ asset.filename || `附件 ${asset.id}` }}</el-checkbox
          >
          <el-checkbox
            v-if="splitCost && asset.mime.startsWith('image/')"
            :model-value="photos.includes(asset.id)"
            :aria-label="`实拍图 ${asset.filename}`"
            @change="togglePhoto(asset.id, $event)"
            >作为实拍图</el-checkbox
          >
          <el-tooltip v-if="asset.can_delete" content="删除未使用的凭证">
            <el-button
              :icon="Delete"
              type="danger"
              text
              :aria-label="`删除凭证 ${asset.filename}`"
              @click="emit('remove', asset)"
            />
          </el-tooltip>
        </div>
        <el-upload
          v-model:file-list="localFiles"
          :auto-upload="false"
          accept=".png,.jpg,.jpeg,.webp,.pdf"
          multiple
          :limit="10"
          :on-preview="previewLocalFile"
          :on-exceed="() => ElMessage.warning('每次最多选择10份凭证')"
          class="sc-upload-list"
        >
          <el-button :icon="Upload">选择凭证</el-button>
          <template #tip
            ><p class="sc-muted">
              PNG / JPG / WEBP / PDF，单份最多
              5MB；当前轮次新增最多10份，合计30MB。
              已选文件可点击预览，点击“上传所选凭证”后才会保存。
            </p></template
          >
        </el-upload>
        <el-button
          :disabled="!localFiles.length"
          :loading="uploading"
          @click="upload"
          >上传所选凭证</el-button
        >
      </div>
    </el-form-item>
    <p v-if="registrationCorrection" class="sc-muted">
      沿用本次录入已有的凭证和产品图片。
    </p>
    <div v-else-if="!draftOnly" class="sc-actions">
      <el-button type="primary" :loading="saving" @click="save"
        >保存候选草稿</el-button
      >
    </div>
  </el-form>
  <el-image-viewer
    v-if="previewUrl && previewFile?.raw?.type !== 'application/pdf'"
    :url-list="[previewUrl]"
    teleported
    hide-on-click-modal
    @close="closePreview"
  />
  <el-dialog
    :model-value="!!previewUrl && previewFile?.raw?.type === 'application/pdf'"
    :title="previewFile?.name || '凭证预览'"
    width="min(900px, 96vw)"
    class="sc-dialog"
    append-to-body
    destroy-on-close
    @close="closePreview"
  >
    <object
      v-if="previewUrl"
      :data="previewUrl"
      type="application/pdf"
      class="sc-local-pdf"
      aria-label="PDF凭证预览"
    >
      当前浏览器无法预览 PDF，请下载查看。
    </object>
    <template #footer>
      <span class="sc-muted">如无法显示，请下载查看。</span>
      <a :href="previewUrl" :download="previewFile?.name" class="sc-download"
        >下载凭证</a
      >
    </template>
  </el-dialog>
</template>

<style scoped>
.sc-local-pdf {
  width: 100%;
  height: 65vh;
  border: 1px solid var(--line);
}
</style>
