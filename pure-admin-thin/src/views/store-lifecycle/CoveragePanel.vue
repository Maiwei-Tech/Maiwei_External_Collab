<script setup lang="ts">
import { computed, onBeforeUnmount, reactive, ref, watch } from "vue";
import {
  getCoverage,
  verifyCoverage,
  getShop,
  type CoveragePreview
} from "@/api/store-lifecycle";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import RecordAttachments from "./RecordAttachments.vue";
import { dateText, errorText, label } from "./shared";
const props = defineProps<{
  shopId: string;
  first: string;
  last: string;
  ads: boolean;
}>();
const emit = defineEmits<{ verified: [] }>();
const opened = ref(false),
  domain = ref<CoveragePreview["domain"]>("sales"),
  dates = ref<string[]>([]);
const data = ref<CoveragePreview>(),
  version = ref(0),
  busy = ref(false),
  uploading = ref(false),
  error = ref("");
let sequence = 0;
const success = ref("");
const isAdDomain = computed(() => domain.value !== "sales");
const form = reactive({
  timezone: "",
  currency: "",
  zero_dates: [] as string[],
  attribution_window_days: undefined as number | undefined,
  maturity_status: "PROVISIONAL",
  batch_reference: "",
  reason: "",
  evidence: [] as string[],
  confirmed: false
});
const zeroCandidates = computed(
  () =>
    data.value?.days.filter(day =>
      Object.values(day.metrics).every(v => v == null || Number(v) === 0)
    ) || []
);
const canSaveCoverage = computed(
  () =>
    data.value?.can_verify &&
    data.value.cached_days === data.value.expected_days &&
    form.confirmed &&
    form.evidence.length > 0 &&
    !uploading.value &&
    dates.value?.[0] === data.value.from &&
    dates.value?.[1] === data.value.to
);
const metricLabels: Record<string, string> = {
  units: "销量",
  revenue: "销售额",
  cost: "广告花费",
  attributed_sales: "归因销售额",
  orders: "归因订单",
  impressions: "曝光",
  clicks: "点击"
};
async function load() {
  if (dates.value?.length !== 2) return;
  const seq = ++sequence;
  busy.value = true;
  error.value = "";
  data.value = undefined;
  form.confirmed = false;
  form.zero_dates = [];
  form.evidence = [];
  try {
    const [result, shop] = await Promise.all([
      getCoverage(props.shopId, {
        domain: domain.value,
        from: dates.value[0],
        to: dates.value[1]
      }),
      getShop(props.shopId)
    ]);
    if (seq !== sequence) return;
    data.value = result;
    version.value = shop.version;
    form.timezone = result.timezone || "";
    form.currency = result.currency || "";
  } catch (e) {
    if (seq === sequence) error.value = errorText(e);
  } finally {
    if (seq === sequence) busy.value = false;
  }
}
async function save() {
  if (!data.value || busy.value || !canSaveCoverage.value) return;
  const seq = sequence;
  busy.value = true;
  error.value = "";
  success.value = "";
  try {
    await verifyCoverage(props.shopId, {
      ...form,
      domain: domain.value,
      from: data.value.from,
      to: data.value.to,
      fingerprint: data.value.fingerprint,
      attribution_window_days: isAdDomain.value
        ? form.attribution_window_days
        : null
    });
    if (seq !== sequence) return;
    const refresh = load();
    const refreshSequence = sequence;
    await refresh;
    if (refreshSequence !== sequence) return;
    success.value =
      "核验记录已保存，经营图表将按最新结果更新。";
    emit("verified");
  } catch (e) {
    if (seq === sequence) error.value = errorText(e);
  } finally {
    if (seq === sequence) busy.value = false;
  }
}
function toggle(event: Event) {
  opened.value = (event.target as HTMLDetailsElement).open;
  if (opened.value && !data.value && !busy.value) load();
}
function clearCoverageScope() {
  ++sequence;
  data.value = undefined;
  version.value = 0;
  busy.value = false;
  uploading.value = false;
  error.value = "";
  success.value = "";
  Object.assign(form, {
    timezone: "",
    currency: "",
    zero_dates: [],
    attribution_window_days: undefined,
    maturity_status: "PROVISIONAL",
    batch_reference: "",
    reason: "",
    evidence: [],
    confirmed: false
  });
}
function changeDomain() {
  clearCoverageScope();
  load();
}
watch(
  () => [props.shopId, props.first, props.last, props.ads],
  () => {
    clearCoverageScope();
    dates.value = [props.first, props.last];
    if (!props.ads) domain.value = "sales";
    if (opened.value) load();
  },
  { immediate: true }
);
onBeforeUnmount(() => {
  ++sequence;
});
</script>
<template>
  <details class="sl-coverage" @toggle="toggle">
    <summary>核验来源完整性</summary>
    <div class="sl-stack sl-pad">
      <NoticeBar
        v-if="success"
        tone="info"
        title="来源核验已保存"
        :description="success"
      />
      <p class="sl-muted">
        用于确认已结束日期的完整日结报表。核验凭证随记录保留，源数据变化会自动使原核验失效。
      </p>
      <div class="sl-actions">
        <el-select
          v-model="domain"
          aria-label="核验来源"
          :disabled="busy"
          @change="changeDomain"
          ><el-option label="销量日报" value="sales" /><el-option
            v-if="ads"
            label="商品推广日报（SP）"
            value="sp_ads" /><el-option
            v-if="ads"
            label="品牌推广日报（SB）"
            value="sb_ads" /><el-option
            v-if="ads"
            label="展示推广日报（SD）"
            value="sd_ads" /></el-select
        ><el-date-picker
          v-model="dates"
          type="daterange"
          value-format="YYYY-MM-DD"
          start-placeholder="开始日期"
          end-placeholder="结束日期"
          :disabled="busy"
          @change="clearCoverageScope"
        /><el-button class="studio-ghost" :loading="busy" @click="load"
          >读取待核数据</el-button
        >
      </div>
      <NoticeBar
        v-if="error"
        tone="danger"
        title="核验未完成"
        :description="error"
      />
      <template v-if="data"
        ><p>
          缓存 {{ data.cached_days }} / {{ data.expected_days }} 天。{{
            data.notice
          }}
        </p>
        <div class="sl-table-region">
          <table class="sl-data-table">
            <thead>
              <tr>
                <th>日期</th>
                <th>数据状态</th>
                <th>原始指标</th>
                <th>币种</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="day in data.days" :key="day.date">
                <td>{{ day.date }}</td>
                <td>{{ label(day.quality) }}</td>
                <td>
                  {{
                    Object.entries(day.metrics)
                      .map(([k, v]) => `${metricLabels[k] || k}: ${v ?? "—"}`)
                      .join(" / ")
                  }}
                </td>
                <td>{{ day.currency || "待核" }}</td>
              </tr>
            </tbody>
          </table>
        </div>
        <NoticeBar
          v-if="data.can_verify && data.cached_days < data.expected_days"
          tone="info"
          title="所选日期的数据尚未齐全"
          description="同步数据或缩小日期范围后，再核验来源。"
        />
        <el-form
          v-else-if="data.can_verify"
          label-position="top"
          :disabled="busy"
          class="sl-form-grid"
          @submit.prevent="save"
        >
          <el-form-item label="实际报表日切时区" required
            ><el-input
              v-model="form.timezone"
              placeholder="如 Asia/Shanghai，以实际报表为准"
          /></el-form-item>
          <el-form-item label="原始币种" required
            ><el-input
              v-model="form.currency"
              maxlength="3"
              placeholder="如 USD"
              @update:model-value="form.currency = $event.toUpperCase()"
          /></el-form-item>
          <el-form-item v-if="isAdDomain" label="真实广告归因天数" required
            ><el-input-number
              v-model="form.attribution_window_days"
              :min="1"
              :max="90"
          /></el-form-item>
          <el-form-item label="报表成熟度"
            ><el-select v-model="form.maturity_status"
              ><el-option
                label="暂定（仍可能回补）"
                value="PROVISIONAL" /><el-option
                label="已成熟（归因窗口结束）"
                value="FINAL" /></el-select
          ></el-form-item>
          <el-form-item label="有来源凭证的零业务日"
            ><el-select
              v-model="form.zero_dates"
              multiple
              placeholder="仅勾选已核实确实为零的日期"
              ><el-option
                v-for="day in zeroCandidates"
                :key="day.date"
                :label="day.date"
                :value="day.date" /></el-select
          ></el-form-item>
          <el-form-item label="报表 / 采集批次编号" required
            ><el-input v-model="form.batch_reference" maxlength="500"
          /></el-form-item>
          <el-form-item label="核验说明" required
            ><el-input v-model="form.reason" type="textarea" maxlength="1000"
          /></el-form-item>
          <el-form-item label="完整报表或批次凭证（至少1份）" required
            ><RecordAttachments
              :key="`${shopId}:${domain}:${data.fingerprint}`"
              v-model="form.evidence"
              object-type="profile"
              :object-id="shopId"
              :version="version"
              :disabled="busy"
              @busy="uploading = $event"
          /></el-form-item>
          <div class="sl-stack">
            <el-checkbox v-model="form.confirmed"
              >我已逐日核对全部记录、币种及日切口径</el-checkbox
            ><el-button
              class="studio-primary"
              :loading="busy"
              :disabled="!canSaveCoverage"
              @click="save"
              >保存核验记录</el-button
            >
          </div>
        </el-form>
        <details v-if="data.reviews.length">
          <summary>历史核验记录（以当前数据匹配结果为准）</summary>
          <div
            v-for="review in data.reviews"
            :key="review.id"
            class="sl-list-row"
          >
            <strong>{{ review.first }} 至 {{ review.last }}</strong>
            <p>
              {{ review.batch_reference }} · {{ dateText(review.created_at) }}
            </p>
            <p>{{ review.reason }}</p>
            <RecordAttachments
              :model-value="review.evidence"
              object-type="profile"
              :object-id="shopId"
              :version="version"
              read-only
            />
          </div>
        </details>
      </template>
    </div>
  </details>
</template>
<style scoped lang="scss">
.sl-coverage,
.sl-coverage .sl-stack {
  min-width: 0;
  max-width: 100%;
}
.sl-coverage .sl-stack {
  grid-template-columns: minmax(0, 1fr);
}
.sl-coverage .sl-stack > *,
.sl-coverage .sl-form-grid > * {
  min-width: 0;
  max-width: 100%;
}
.sl-coverage :deep(.el-date-editor),
.sl-coverage :deep(.el-select) {
  min-width: 0;
  max-width: 100%;
}
.sl-coverage :deep(.el-range-input) {
  min-width: 0;
}
.sl-coverage :deep(.el-checkbox) {
  height: auto;
  white-space: normal;
}
.sl-coverage :deep(.el-checkbox__label) {
  white-space: normal;
}
</style>
