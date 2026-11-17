<script setup lang="ts">
import PriceInput from "./PriceInput.vue";
import { computed, onBeforeUnmount, reactive, ref, watch } from "vue";
import type { UploadFile, UploadInstance } from "element-plus";
import type {
  NegotiationTask,
  NegotiationResultDraft,
  BenefitType
} from "@/api/purchase-collaboration";
import NegotiationResultSummary from "./NegotiationResultSummary.vue";
const props = defineProps<{
  task: NegotiationTask;
  readonly: boolean;
  busy: boolean;
  imageParams?: object;
}>();
const emit = defineEmits<{ submit: [value: NegotiationResultDraft] }>();
const form = reactive({
  types: [] as BenefitType[],
  before: undefined as number | undefined,
  after: undefined as number | undefined,
  scope: "",
  freight: "",
  other: "",
  quantityMin: undefined as number | undefined,
  quantityMax: undefined as number | undefined
});
const images = ref<{ id: number; file: File; url: string }[]>([]);
const picker = ref<UploadInstance>();
const validation = ref("");
let nextId = 0;
const baseline = ref("");
const dirty = computed(
  () =>
    canEdit.value &&
    (images.value.length > 0 || JSON.stringify(form) !== baseline.value)
);
const latest = computed(() =>
  props.task.events?.find(
    event =>
      event.action === "follow" &&
      event.payload.result_kind === "supplier_agreement"
  )
);
const canEdit = computed(
  () =>
    !props.readonly &&
    !props.task.deleted &&
    !["closed", "unassigned"].includes(props.task.status)
);
function clearImages() {
  images.value.forEach(image => URL.revokeObjectURL(image.url));
  images.value = [];
}
watch(
  () => props.task.id,
  () => {
    clearImages();
    form.before = props.task.snapshot.latest_price ?? undefined;
    form.types = [];
    form.after = undefined;
    form.scope = "";
    form.freight = "";
    form.other = "";
    form.quantityMin = undefined;
    form.quantityMax = undefined;
    validation.value = "";
    baseline.value = JSON.stringify(form);
  },
  { immediate: true }
);
onBeforeUnmount(clearImages);
function add(files: File[]) {
  if (!canEdit.value || props.busy) return;
  if (
    images.value.length + files.length > 3 ||
    files.some(
      file =>
        !["image/png", "image/jpeg", "image/webp"].includes(file.type) ||
        file.size > 5 * 1024 * 1024
    ) ||
    [...images.value.map(image => image.file), ...files].reduce(
      (sum, file) => sum + file.size,
      0
    ) >
      10 * 1024 * 1024
  ) {
    validation.value =
      "最多3张PNG、JPG或WebP截图，每张不超过5MB，合计不超过10MB";
    return;
  }
  images.value.push(
    ...files.map(file => ({
      id: ++nextId,
      file,
      url: URL.createObjectURL(file)
    }))
  );
  validation.value = "";
}
function select(file: UploadFile) {
  if (file.raw) add([file.raw]);
  picker.value?.clearFiles();
}
function paste(event: ClipboardEvent) {
  const files = Array.from(event.clipboardData?.files || []);
  if (!files.length) return;
  event.preventDefault();
  add(files);
}
function remove(id: number) {
  if (props.busy) return;
  const image = images.value.find(image => image.id === id);
  if (image) URL.revokeObjectURL(image.url);
  images.value = images.value.filter(image => image.id !== id);
}
function submit() {
  if (!canEdit.value || props.busy) return;
  if (!form.types.length) {
    validation.value = "请选择优惠类型，可多选";
    return;
  }
  if (
    form.types.includes("unit_price") &&
    [form.before, form.after].some(
      value =>
        value == null || !Number.isFinite(value) || value <= 0 || value > 1e9
    )
  ) {
    validation.value = "选择单价优惠后，请填写有效的议价前后单价";
    return;
  }
  if (form.types.includes("freight") && !form.freight.trim()) {
    validation.value = "请填写运费优惠内容，例如包邮或运费减免条件";
    return;
  }
  if (form.types.includes("other") && !form.other.trim()) {
    validation.value = "请填写其他优惠的具体情况";
    return;
  }
  if (
    [form.quantityMin, form.quantityMax].some(
      value =>
        value != null && (!Number.isInteger(value) || value < 0 || value > 1e9)
    )
  ) {
    validation.value = "数量边界请填写0至10亿的整数，也可留空";
    return;
  }
  if (
    form.quantityMin != null &&
    form.quantityMax != null &&
    form.quantityMin > form.quantityMax
  ) {
    validation.value = "起始数量不能大于结束数量";
    return;
  }
  if (!images.value.length) {
    validation.value = "请添加议价聊天截图";
    return;
  }
  validation.value = "";
  emit("submit", {
    benefit_types: [...form.types],
    before_price: form.types.includes("unit_price") ? form.before : undefined,
    after_price: form.types.includes("unit_price") ? form.after : undefined,
    freight_terms: form.types.includes("freight") ? form.freight.trim() : "",
    other_terms: form.types.includes("other") ? form.other.trim() : "",
    quantity_min: form.quantityMin ?? undefined,
    quantity_max: form.quantityMax ?? undefined,
    price_scope: form.scope.trim(),
    files: images.value.map(image => image.file)
  });
}
function openImage(event: KeyboardEvent) {
  (event.currentTarget as HTMLElement).querySelector("img")?.click();
}
defineExpose({ submit, dirty });
</script>
<template>
  <section class="negotiation-result" @paste="paste">
    <template v-if="latest">
      <strong>已保存的议价结果</strong>
      <NegotiationResultSummary
        :result="latest.payload"
        :task-id="task.id"
        :currency="task.currency"
        :image-params="imageParams"
      />
    </template>
    <el-form
      v-else-if="canEdit"
      label-position="top"
      :disabled="busy"
      @submit.prevent="submit"
    >
      <el-form-item label="优惠类型（可多选）" required>
        <el-checkbox-group
          v-model="form.types"
          aria-label="优惠类型"
          @change="validation = ''"
        >
          <el-checkbox value="unit_price" border>单价优惠</el-checkbox>
          <el-checkbox value="freight" border>运费优惠</el-checkbox>
          <el-checkbox value="other" border>其他优惠</el-checkbox>
        </el-checkbox-group>
      </el-form-item>
      <div v-if="form.types.includes('unit_price')" class="result-prices">
        <el-form-item :label="`议价前单价（${task.currency}）`" required>
          <PriceInput
            v-model="form.before"
            aria-label="议价前单价"
            :min="0.000001"
            :max="1e9"
          />
        </el-form-item>
        <el-form-item :label="`议价后单价（${task.currency}）`" required>
          <PriceInput
            v-model="form.after"
            aria-label="议价后单价"
            :min="0.000001"
            :max="1e9"
          />
        </el-form-item>
      </div>
      <el-form-item
        v-if="form.types.includes('freight')"
        label="运费优惠内容"
        required
      >
        <el-input
          v-model="form.freight"
          aria-label="运费优惠内容"
          type="textarea"
          :rows="2"
          maxlength="1000"
          placeholder="例如：运费由20元减到10元；或每单满300件包邮。"
        />
      </el-form-item>
      <el-form-item
        v-if="form.types.includes('other')"
        label="其他优惠情况"
        required
      >
        <el-input
          v-model="form.other"
          aria-label="其他优惠情况"
          type="textarea"
          :rows="2"
          maxlength="1000"
          placeholder="填写与供应商谈好的优惠，例如赠品、返利或账期等具体条件。"
        />
      </el-form-item>
      <el-form-item label="数量范围（采购单位，选填）">
        <div class="quantity-range" role="group" aria-label="数量范围">
          <el-input-number
            v-model="form.quantityMin"
            aria-label="起始数量"
            placeholder="起始数量"
            :min="0"
            :max="1e9"
            :precision="0"
            :controls="false"
          />
          <span aria-hidden="true">—</span>
          <el-input-number
            v-model="form.quantityMax"
            aria-label="结束数量"
            placeholder="结束数量"
            :min="0"
            :max="1e9"
            :precision="0"
            :controls="false"
          />
        </div>
        <span class="muted"
          >包含左右边界；可只填一侧，两项留空表示未填写。</span
        >
      </el-form-item>
      <el-form-item label="适用说明（选填）">
        <el-input
          v-model="form.scope"
          aria-label="适用说明"
          type="textarea"
          :rows="2"
          maxlength="1000"
          placeholder="如有指定规格、有效期、是否含税等约定，可在这里补充。"
        />
      </el-form-item>
      <el-form-item label="聊天截图" required>
        <div
          class="screenshot-editor"
          @dragover.prevent
          @drop.prevent="add(Array.from($event.dataTransfer?.files || []))"
        >
          <el-upload
            ref="picker"
            :auto-upload="false"
            :show-file-list="false"
            accept="image/png,image/jpeg,image/webp"
            :on-change="select"
            :disabled="busy"
          >
            <el-button class="studio-ghost" :disabled="busy"
              >添加聊天截图</el-button
            >
          </el-upload>
          <span class="muted">可粘贴或拖入截图，最多3张</span>
          <div v-if="images.length" class="draft-images">
            <div v-for="image in images" :key="image.id" class="draft-image">
              <el-image
                :src="image.url"
                :alt="image.file.name"
                fit="contain"
                :preview-src-list="images.map(image => image.url)"
                preview-teleported
                tabindex="0"
                role="button"
                :aria-label="`放大待保存截图 ${image.file.name}`"
                @keydown.enter.prevent="openImage"
                @keydown.space.prevent="openImage"
              />
              <el-button
                class="studio-ghost"
                :disabled="busy"
                @click="remove(image.id)"
                >移除截图</el-button
              >
            </div>
          </div>
        </div>
      </el-form-item>
      <el-alert
        v-if="validation"
        type="warning"
        :closable="false"
        :title="validation"
      />
      <p class="muted">保存后本轮议价完成；记录谈好的优惠，不改领星数据。</p>
    </el-form>
    <p v-else class="muted">
      {{
        task.status === "closed"
          ? "本轮已结束，未登记上述格式的议价结果，可展开历史记录查看。"
          : "当前为只读查看，尚未保存议价结果。"
      }}
    </p>
  </section>
</template>
<style scoped>
.negotiation-result {
  border-top: 1px solid var(--line-strong);
  padding-top: 14px;
  font-size: var(--text-reading);
}
.result-prices {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
  margin: 8px 0;
}
.result-prices :deep(.el-input-number) {
  width: 100%;
}
.quantity-range {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto minmax(0, 1fr);
  gap: 8px;
  align-items: center;
  width: 100%;
}
.quantity-range :deep(.el-input-number) {
  width: 100%;
  min-width: 0;
}
.negotiation-result :deep(.el-checkbox-group) {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.negotiation-result :deep(.el-checkbox.is-bordered) {
  margin: 0;
}
.screenshot-editor {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  width: 100%;
}
.draft-images {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  width: 100%;
}
.draft-image {
  display: flex;
  flex-direction: column;
  gap: 6px;
  width: 110px;
}
.draft-image :deep(.el-image) {
  width: 110px;
  height: 80px;
  border: 1px solid var(--line-strong);
  border-radius: var(--radius-control);
  cursor: zoom-in;
}
.muted {
  color: var(--ink-muted);
  line-height: 1.6;
}
@media (max-width: 420px) {
  .result-prices {
    grid-template-columns: 1fr;
    gap: 0;
  }
}
</style>
