<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from "vue";
import {
  previewCancelledProduct,
  saveCancelledProduct,
  type CancelledProductData,
  type ProfitEstimate,
  type Requirements,
  type TaskDetail
} from "@/api/supply-chain";
import CandidateForm from "./CandidateForm.vue";
import FreightForwarderSelect from "./FreightForwarderSelect.vue";
import {
  candidateInput,
  editableRequirements,
  errorMessage,
  profitText,
  freightBasisText,
  commissionBasisText,
  requirementLabels,
  requirementName,
  validateCandidate
} from "./logic";

const props = defineProps<{
  task: TaskDetail;
  disabled: boolean;
  readOnly: boolean;
}>();
const emit = defineEmits<{
  dirty: [value: boolean];
  busy: [value: boolean];
  saved: [value: TaskDetail];
  invalid: [message: string];
  cancel: [];
}>();
const productName = ref(props.task.product_name);
const requirements = ref<Requirements>(
  editableRequirements(JSON.parse(JSON.stringify(props.task.requirements)))
);
const originalRequirements = { ...requirements.value };
const selected =
  props.task.candidates.find(
    item => item.id === props.task.selected_candidate_id
  ) || props.task.candidates[0];
const candidate = ref(candidateInput(selected || { currency: "CNY" }));
const fingerprint = computed(() =>
  JSON.stringify([productName.value, requirements.value, candidate.value])
);
const baseline = fingerprint.value;
const dirty = computed(() => fingerprint.value !== baseline);
const busy = ref(false);
const saving = ref(false);
const invalid = ref(false);
const error = ref("");
const profit = ref<ProfitEstimate | null>(null);
const previewFingerprint = ref("");
const stale = ref(false);
const allowed = computed(
  () =>
    !props.readOnly &&
    !props.task.read_only &&
    props.task.status === "cancelled" &&
    props.task.can_edit_cancelled_product === true
);
const locked = computed(
  () => props.disabled || busy.value || invalid.value || !allowed.value
);
const categoryOptions = computed(() => {
  const options = props.task.requirement_category_options || [];
  const current = requirements.value["所属品类"];
  return typeof current === "string" && current && !options.includes(current)
    ? [current, ...options]
    : options;
});
const feeFields = [
  { key: "头程单价（元/kg）", label: "头程单价（元/kg，留空使用空运均价）" },
  { key: "佣金比例%", label: "佣金比例（%，留空使用站点默认）" },
  { key: "sale_price", label: "站点售价" },
  { key: "尾程", label: "尾程（站点币/件）" },
  {
    key:
      "汇率（人民币/站点币）" in requirements.value
        ? "汇率（人民币/站点币）"
        : "汇率",
    label: "汇率（人民币/站点币，未填沿用市场默认）"
  },
  {
    key: "打包费（¥）" in requirements.value ? "打包费（¥）" : "打包费",
    label: "打包费（元/件，未填沿用系统默认）"
  },
  ...["佣金", "VAT", "GST", "税费", "数字服务费", "配送费税费", "额外附加费"]
    .filter(key => {
      const value = requirements.value[key];
      return (
        value != null &&
        String(value).trim() !== "" &&
        !String(value).trim().startsWith("=")
      );
    })
    .map(key => ({ key, label: `${key}（站点币/件）` }))
];
const otherFields = [
  ...requirementLabels,
  "shipping_mode",
  "产品分析及竞争力说明",
  "风险说明",
  "Amazon参考链接1",
  "Amazon参考链接2",
  "Amazon参考链接3"
].filter(
  key =>
    key in requirements.value &&
    (requirements.value[key] == null ||
      typeof requirements.value[key] !== "object")
);
let epoch = 0;
let alive = true;
let previewController: AbortController | null = null;
watch(dirty, value => emit("dirty", value), { immediate: true });
watch(
  fingerprint,
  () => {
    if (previewFingerprint.value) stale.value = true;
    previewFingerprint.value = "";
    profit.value = null;
  },
  { flush: "sync" }
);
watch(
  () => [props.task.id, props.task.version, allowed.value],
  () => {
    epoch++;
    previewController?.abort();
    invalid.value = true;
    busy.value = false;
    emit("busy", false);
  },
  { flush: "sync" }
);
onBeforeUnmount(() => {
  alive = false;
  epoch++;
  previewController?.abort();
});
function data(): CancelledProductData | null {
  error.value = "";
  if (!productName.value.trim()) {
    error.value = "请填写产品名称";
    return null;
  }
  for (const { key, label } of feeFields) {
    const raw = requirements.value[key];
    const text = String(raw ?? "").trim();
    if (!text || (text.startsWith("=") && raw === originalRequirements[key]))
      continue;
    const match = text
      .replaceAll(",", "")
      .match(/^[¥￥$£€]?\s*(-?\d+(?:\.\d+)?)\s*%?$/);
    const value = match ? Number(match[1]) : NaN;
    const positive = key === "sale_price" || key.startsWith("汇率");
    if (
      !Number.isFinite(value) ||
      value > (key === "佣金比例%" ? 100 : 10000000) ||
      (positive ? value <= 0 : value < 0)
    ) {
      error.value = `${label}请填写${positive ? "大于 0" : "大于等于 0"}且不超过 ${key === "佣金比例%" ? 100 : 10000000} 的${key === "佣金比例%" ? "有效比例" : "有效金额"}，不填写公式。`;
      return null;
    }
  }
  if (props.task.selected_candidate_id && !selected) {
    error.value = "当前已选候选不存在，请刷新详情核对后再操作。";
    return null;
  }
  if (candidate.value.currency && candidate.value.currency !== "CNY") {
    error.value =
      "利润测算仅支持 CNY 人民币。请核对商品单价和采购物流费，再明确选择 CNY；系统不会自动换汇。";
    return null;
  }
  const problems = validateCandidate(candidate.value, false, true);
  if (Object.keys(problems).length) {
    error.value = Object.values(problems).join("；");
    return null;
  }
  return {
    version: props.task.version,
    product_name: productName.value.trim(),
    requirements: JSON.parse(JSON.stringify(requirements.value)),
    candidate: candidateInput(candidate.value)
  };
}
function current(token: number) {
  return alive && token === epoch && allowed.value;
}
function failure(value: unknown, isSave: boolean) {
  const status = (value as { response?: { status?: number } })?.response
    ?.status;
  const mustRefresh =
    [401, 403, 404, 409].includes(status) ||
    (isSave && (!status || status === 408 || status >= 500));
  error.value = mustRefresh
    ? isSave && (!status || status === 408 || status >= 500)
      ? "保存结果尚未确认，请刷新详情核对后再操作，勿重复保存。"
      : `${errorMessage(value)}。请刷新详情后再操作。`
    : errorMessage(value);
  if (mustRefresh) {
    invalid.value = true;
    emit("invalid", error.value);
  }
}
async function preview() {
  if (locked.value) return;
  const payload = data();
  if (!payload) return;
  const token = ++epoch;
  const snapshot = fingerprint.value;
  busy.value = true;
  emit("busy", true);
  profit.value = null;
  previewFingerprint.value = "";
  previewController = new AbortController();
  try {
    const result = await previewCancelledProduct(
      props.task.id,
      payload,
      previewController.signal
    );
    if (!current(token) || snapshot !== fingerprint.value) return;
    if (
      !result?.profit ||
      typeof result.profit.supported !== "boolean" ||
      !Array.isArray(result.profit.missing)
    ) {
      throw new Error("试算结果无法核对，请重新试算");
    }
    profit.value = result.profit;
    previewFingerprint.value = snapshot;
    stale.value = false;
  } catch (value) {
    if (current(token)) failure(value, false);
  } finally {
    if (current(token)) {
      busy.value = false;
      emit("busy", false);
    }
  }
}
async function save() {
  if (
    locked.value ||
    !dirty.value ||
    previewFingerprint.value !== fingerprint.value
  )
    return;
  const payload = data();
  if (!payload) return;
  const token = ++epoch;
  busy.value = true;
  saving.value = true;
  emit("busy", true);
  try {
    const result = await saveCancelledProduct(props.task.id, payload);
    if (!current(token)) return;
    if (
      !result ||
      result.id !== props.task.id ||
      result.status !== "cancelled" ||
      !Number.isInteger(result.version) ||
      result.version <= props.task.version
    ) {
      failure(new Error("保存响应无法核对"), true);
      return;
    }
    emit("dirty", false);
    emit("saved", result);
  } catch (value) {
    if (current(token)) failure(value, true);
  } finally {
    if (current(token)) {
      busy.value = false;
      saving.value = false;
      emit("busy", false);
    }
  }
}
</script>

<template>
  <section class="sc-section" aria-label="编辑已取消产品并测算利润">
    <h3>编辑并测算利润</h3>
    <p class="sc-muted">
      先试算，再保存修改。任务仍保持已取消，原取消原因和记录保留。
    </p>
    <el-form label-position="top" :disabled="locked">
      <h4>产品与需求</h4>
      <el-form-item label="产品名称" required>
        <el-input v-model="productName" maxlength="300" />
      </el-form-item>
      <div class="sc-form-grid">
        <el-form-item label="所属品类">
          <el-select
            v-model="requirements['所属品类']"
            filterable
            clearable
            value-on-clear=""
          >
            <el-option
              v-for="option in categoryOptions"
              :key="option"
              :value="option"
              :label="option"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="目标国家">
          <el-input
            :model-value="String(requirements.country ?? '')"
            maxlength="40"
            @update:model-value="requirements.country = $event"
          />
        </el-form-item>
        <el-form-item label="寻源要求" class="sc-wide">
          <el-input
            :model-value="String(requirements['寻源要求'] ?? '')"
            type="textarea"
            :rows="3"
            maxlength="5000"
            @update:model-value="requirements['寻源要求'] = $event"
          />
        </el-form-item>
      </div>
      <h4>价格与费用</h4>
      <div class="sc-form-grid">
        <el-form-item label="头程货代">
          <FreightForwarderSelect v-model="requirements['头程货代']" />
        </el-form-item>
        <el-form-item
          v-for="field in feeFields"
          :key="field.key"
          :label="field.label"
        >
          <el-input
            :model-value="String(requirements[field.key] ?? '')"
            inputmode="decimal"
            maxlength="100"
            @update:model-value="requirements[field.key] = $event"
          />
        </el-form-item>
      </div>
      <el-collapse v-if="otherFields.length">
        <el-collapse-item title="其他已有需求" name="requirements">
          <el-form-item
            v-for="key in otherFields"
            :key="key"
            :label="requirementName(key)"
          >
            <el-input
              :model-value="String(requirements[key] ?? '')"
              type="textarea"
              :rows="2"
              maxlength="5000"
              @update:model-value="requirements[key] = $event"
            />
          </el-form-item>
        </el-collapse-item>
      </el-collapse>
    </el-form>
    <h4>候选产品</h4>
    <el-alert
      v-if="candidate.currency && candidate.currency !== 'CNY'"
      title="当前候选为外币报价。利润测算仅支持人民币，请核对价格后明确选择 CNY，系统不会自动换汇。"
      type="warning"
      :closable="false"
    />
    <p class="sc-muted">
      {{
        selected
          ? "修改当前用于测算的候选，其他候选保持原状。"
          : "尚无候选，可补充一份候选草稿。"
      }}资料可分次补齐，缺失值不会按 0 计算。
    </p>
    <CandidateForm
      v-model="candidate"
      :parent-sku="task.sku"
      :assets="[]"
      :disabled="locked"
      :saving="saving"
      :uploading="false"
      split-cost
      draft-only
    />
    <el-alert v-if="error" :title="error" type="error" :closable="false" />
    <el-alert
      v-if="stale"
      title="资料已修改，请重新试算利润后保存。"
      type="info"
      :closable="false"
    />
    <template v-if="profit">
      <h4>本次试算（尚未保存）</h4>
      <el-alert
        :title="profitText(profit)"
        :description="profit.basis_note"
        :type="
          profit.profit == null
            ? 'info'
            : profit.profit > 0
              ? 'success'
              : 'error'
        "
        :closable="false"
        show-icon
      />
      <p class="sc-muted">{{ freightBasisText(requirements, profit) }}</p>
      <p class="sc-muted">{{ commissionBasisText(profit) }}</p>
      <p v-if="profit.profit == null" class="sc-muted">
        当前资料无法算出利润，仍可保存已补充的资料。
      </p>
      <dl v-if="profit.total_cost != null" class="sc-profit">
        <dt>总成本(¥)</dt>
        <dd>{{ profit.total_cost }}</dd>
        <dt>头程(¥)</dt>
        <dd>{{ profit.first_leg_cny }}</dd>
        <dt>计费重(kg)</dt>
        <dd>{{ profit.chargeable_kg }}</dd>
        <dt>汇率</dt>
        <dd>{{ profit.rate }}</dd>
        <dt>投资回报率</dt>
        <dd>
          {{ profit.roi == null ? "--" : `${(profit.roi * 100).toFixed(1)}%` }}
        </dd>
        <template
          v-for="(value, label) in profit.deductions || {}"
          :key="label"
        >
          <dt>
            {{ label
            }}<span
              v-if="profit.deduction_sources?.[label] === '推算'"
              class="sc-profit-hint"
              >（按表格公式推算）</span
            >
          </dt>
          <dd>{{ value ?? "--" }}</dd>
        </template>
      </dl>
    </template>
    <div class="sc-actions">
      <el-button
        :disabled="locked"
        :loading="busy && !saving"
        :type="previewFingerprint === fingerprint ? 'default' : 'primary'"
        @click="preview"
        >先试算利润</el-button
      >
      <el-button
        :disabled="locked || !dirty || previewFingerprint !== fingerprint"
        :loading="saving"
        :type="previewFingerprint === fingerprint ? 'primary' : 'default'"
        @click="save"
        >保存修改（保持已取消）</el-button
      >
      <el-button :disabled="busy" @click="emit('cancel')">取消编辑</el-button>
    </div>
  </section>
</template>
