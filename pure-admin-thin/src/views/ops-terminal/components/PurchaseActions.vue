<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from "vue";
import {
  executePurchaseAction,
  previewPurchasePlan,
  previewPurchaseTrace,
  purchasePlanOptions,
  purchaseSource,
  readPurchaseAction,
  type PurchaseAction,
  type PurchaseIdentity,
  type PurchaseSource,
  type TraceResult
} from "@/api/purchase-actions";

import PurchaseTraceHistory from "./PurchaseTraceHistory.vue";

const emit = defineEmits<{ updated: [] }>();
const props = defineProps<{
  identity: PurchaseIdentity;
  traceOnly?: boolean;
  traceLabel?: string;
  traceTitle?: string;
  confirmTrace?: boolean;
}>();
const drawer = ref(false);
const mode = ref<"trace" | "plan">("trace");
const busy = ref(false);
const receiverTel = ref("");
const error = ref("");
const source = ref<PurchaseSource>();
const selected = ref<string[]>([]);
const planFilter = ref("");
const visibleOrders = computed(() =>
  (source.value?.orders || []).filter(
    order =>
      !planFilter.value ||
      order.items.some(item => item.plan_sns?.includes(planFilter.value))
  )
);
const action = ref<PurchaseAction>();
const options = ref<{
  sku: string;
  sid: string;
  shops: { sid: string; name: string }[];
  warehouses: { wid: number; name: string }[];
}>();
const planSid = ref("");
const quantity = ref<number>();
const wid = ref<number>();
const expectDate = ref("");
const remark = ref("");
let generation = 0;
const identityKey = computed(() => JSON.stringify(props.identity));
const storageKey = () =>
  `purchase-action:${identityKey.value}:${mode.value}${planFilter.value ? `:${planFilter.value}` : ""}`;
const enabled = computed(() => Object.values(props.identity).every(Boolean));
const tracks = computed(() => action.value?.payload.tracks || []);
const requestRow = computed(() => action.value?.payload.request?.data[0]);
const terminal = computed(() =>
  ["success", "running", "unknown"].includes(action.value?.status || "")
);
const confirmLabel = computed(() =>
  mode.value === "plan"
    ? "确认创建待采购计划"
    : `查询 ${action.value?.payload.query_count || 0} 个运单，其余复用已有记录`
);

function reset() {
  receiverTel.value = "";
  generation++;
  drawer.value = false;
  busy.value = false;
  error.value = "";
  action.value = undefined;
  source.value = undefined;
  options.value = undefined;
  planSid.value = "";
  selected.value = [];
  planFilter.value = "";
  quantity.value = undefined;
  wid.value = undefined;
  expectDate.value = "";
  remark.value = "";
}
watch(identityKey, reset);
onBeforeUnmount(() => {
  generation++;
});

function message(e: unknown) {
  const detail = (e as any)?.response?.data?.detail;
  return typeof detail === "string"
    ? detail
    : "操作未完成，请重试读取结果；提交超时不要重复创建计划。";
}
function remember(value: PurchaseAction) {
  action.value = value;
  if (mode.value === "trace") return;
  try {
    sessionStorage.setItem(storageKey(), value.id);
  } catch {
    /* ID only; optional recovery */
  }
}

async function open(next: "trace" | "plan", planSn = "") {
  reset();
  planFilter.value = planSn;
  mode.value = next;
  drawer.value = true;
  busy.value = true;
  const version = generation;
  try {
    let saved = "";
    try {
      saved = next === "plan" ? sessionStorage.getItem(storageKey()) || "" : "";
    } catch {
      /* optional recovery */
    }
    if (saved) {
      try {
        const old = await readPurchaseAction(saved);
        if (version !== generation) return;
        action.value = old;
        return;
      } catch (e) {
        if ((e as any)?.response?.status !== 404) throw e;
      }
    }
    await loadForm(version);
  } catch (e) {
    if (version === generation) error.value = message(e);
  } finally {
    if (version === generation) busy.value = false;
  }
}

async function loadForm(version: number) {
  if (mode.value === "trace") {
    const data = await purchaseSource(props.identity);
    if (version === generation) {
      source.value = data;
      if (planFilter.value)
        selected.value = visibleOrders.value
          .filter(order => order.logistics.some(log => log.tracking?.trim()))
          .slice(0, 20)
          .map(order => order.order_sn);
    }
  } else {
    const data = await purchasePlanOptions(props.identity);
    if (version === generation) {
      if (
        !Array.isArray(data.shops) ||
        !data.shops.some(shop => shop.sid === data.default_plan_sid) ||
        data.default_plan_sid !== props.identity.sid
      )
        throw new Error("采购店铺选项未就绪，请刷新后重试。");
      options.value = data;
      planSid.value = data.default_plan_sid;
      wid.value = data.default_wid ?? undefined;
    }
  }
}

defineExpose({ openForPlan: (planSn: string) => open("trace", planSn) });

async function newForm() {
  const version = ++generation;
  error.value = "";
  action.value = undefined;
  busy.value = true;
  try {
    try {
      sessionStorage.removeItem(storageKey());
    } catch {
      /* optional recovery */
    }
    await loadForm(version);
  } catch (e) {
    if (version === generation) error.value = message(e);
  } finally {
    if (version === generation) busy.value = false;
  }
}

async function preview() {
  if (busy.value) return;
  if (
    mode.value === "plan" &&
    !options.value?.shops.some(shop => shop.sid === planSid.value)
  ) {
    error.value = "请选择有效店铺。";
    return;
  }
  const version = generation;
  busy.value = true;
  error.value = "";
  try {
    const result =
      mode.value === "trace"
        ? await previewPurchaseTrace({
            ...props.identity,
            order_sns: selected.value,
            fresh: true,
            request_id: crypto.randomUUID()
          })
        : await previewPurchasePlan({
            ...props.identity,
            plan_sid: planSid.value,
            quantity: quantity.value!,
            wid: wid.value || null,
            expect_date: expectDate.value || null,
            remark: remark.value
          });
    if (version === generation) {
      if (
        mode.value === "plan" &&
        (result.kind !== "plan" ||
          result.payload.request?.data[0]?.sku !== options.value?.sku ||
          String(result.payload.request?.data[0]?.sid) !== planSid.value)
      ) {
        error.value = "商品映射与所选店铺不一致，请重新核对。";
        return;
      }
      remember(result);
      if (mode.value === "trace" && !props.confirmTrace) {
        busy.value = false;
        await execute();
      }
    }
  } catch (e) {
    if (version === generation) error.value = message(e);
  } finally {
    if (version === generation) busy.value = false;
  }
}

async function execute() {
  if (mode.value === "trace" && props.confirmTrace &&
    (action.value?.status !== "prepared" ||
      (Boolean(action.value?.payload.query_count) && !action.value?.payload.enabled))) return;
  if (
    mode.value === "trace" &&
    receiverTel.value &&
    !/^(?:[0-9]{4}|1[0-9]{10})$/.test(receiverTel.value.trim())
  ) {
    error.value = "请输入11位收件手机号或后四位";
    return;
  }
  if (!action.value || busy.value) return;
  const version = generation;
  const id = action.value.id;
  busy.value = true;
  error.value = "";
  try {
    if (mode.value === "plan") {
      const result = await executePurchaseAction(id);
      if (version === generation) remember(result);
    } else {
      for (let index = 0; index < tracks.value.length; index++) {
        if (version !== generation || !drawer.value) break;
        if (String(index) in action.value!.result) continue;
        const result = await executePurchaseAction(
          id,
          index,
          receiverTel.value.trim() || undefined
        );
        if (version !== generation) break;
        remember(result);
        emit("updated");
      }
    }
  } catch (e) {
    if (version === generation) {
      error.value = message(e);
      try {
        const result = await readPurchaseAction(id);
        if (version === generation) remember(result);
      } catch {
        /* Preserve operation ID for a later read, never retry execution. */
      }
    }
  } finally {
    if (version === generation) busy.value = false;
  }
}

async function refreshResult() {
  if (!action.value) return;
  const version = generation;
  busy.value = true;
  error.value = "";
  try {
    const data = await readPurchaseAction(action.value.id);
    if (version === generation) remember(data);
  } catch (e) {
    if (version === generation) error.value = message(e);
  } finally {
    if (version === generation) busy.value = false;
  }
}
const resultAt = (index: number): TraceResult | null =>
  (action.value?.result[String(index)] as TraceResult) ||
  tracks.value[index]?.cached ||
  null;
const formatTime = (value?: string | null) =>
  value?.replace("T", " ").slice(0, 19) || "待核验";
const arrivalLabel = (value?: string) =>
  ({ normal: "正常到货", partial: "部分到货", damaged: "破损到货" })[
    value || ""
  ] || "状态待核验";
const statusLabel = (status?: string) =>
  ({
    signed: "物流已签收",
    warehouse_received: "仓库已签收",
    not_confirmed: "尚未确认签收",
    unavailable: "查询失败",
    failed: "查询失败",
    error: "查询失败",
    running: "查询中或结果待核验",
    unknown: "结果待核",
    skipped: "未查询"
  })[status || ""] || (status ? "结果待核" : "待查询");
</script>

<template>
  <div class="purchase-actions">
    <el-button
      class="studio-ghost"
      :title="traceTitle || traceLabel"
      :aria-label="traceTitle || traceLabel"
      :disabled="!enabled"
      @click="open('trace')"
      >{{ traceLabel || (traceOnly ? "查询采购物流" : "查询采购到货") }}</el-button
    >
    <el-button
      v-if="!traceOnly"
      class="studio-ghost"
      :disabled="!enabled"
      @click="open('plan')"
      >创建领星采购计划</el-button
    >
  </div>
  <el-drawer
    v-model="drawer"
    append-to-body
    :title="mode === 'trace' ? '采购物流与到货状态' : '创建领星待采购计划'"
    size="min(920px, 100vw)"
    :close-on-click-modal="!busy"
    :close-on-press-escape="!busy"
    :show-close="!busy"
    @closed="receiverTel = ''"
  >
    <div v-loading="busy" class="purchase-content">
      <p v-if="error" class="purchase-error" role="alert">{{ error }}</p>
      <details v-if="mode === 'trace'">
        <summary>更换验证手机号（选填）</summary>
        <el-form label-position="top" @submit.prevent>
          <el-form-item label="本次查询使用其他号码">
            <el-input
              v-model="receiverTel"
              type="password"
              show-password
              maxlength="11"
              autocomplete="off"
              :disabled="busy"
              placeholder="留空使用后台默认号码"
            />
          </el-form-item>
          <p>填写收件手机号或后四位，仅替换本次所选运单的验证号码。</p>
        </el-form>
      </details>
      <template v-if="!action">
        <template v-if="mode === 'trace' && source">
          <p>{{ source.sku }} · {{ source.note }}</p>
          <p v-if="planFilter">
            当前采购计划：<strong>{{ planFilter }}</strong
            >，下方仅展示明确关联的采购单。
          </p>
          <p>
            {{
              confirmTrace
                ? "先核对查询次数，再确认查询物流；每批最多20单、20个去重运单。"
                : "勾选采购单后点击查询；每批最多20单、20个去重运单。"
            }}
          </p>
          <p>
            未签收结果全站共用两小时，到期后再次查询才刷新；已签收永久复用。
          </p>
          <p v-if="!source.public_allowed">
            公共采购未授权：仅展示当前店铺采购。请联系管理员核对商品开发人及公共采购权限。
          </p>
          <el-checkbox-group v-model="selected">
            <div
              v-for="order in visibleOrders"
              :key="order.order_sn"
              class="purchase-line"
            >
              <el-checkbox
                :value="order.order_sn"
                :disabled="!order.logistics.some(log => log.tracking?.trim())"
                >{{ order.order_sn }}</el-checkbox
              >
              <p>
                {{ order.purchase_status || "状态待核" }} ·
                {{ order.arrival_status || "到货待核" }} ·
                {{ order.logistics.length }} 个物流记录
              </p>
              <p>采购下单时间：{{ order.order_time ? formatTime(order.order_time) : "未提供" }}</p>
              <p v-for="(item, n) in order.items" :key="n">
                采购计划：{{ item.plan_sns?.join("、") || "关联待核实" }} →
                采购单：{{ order.order_sn }}<br />
                {{ item.sku }} · {{ item.warehouse || "仓库待核" }} · 采购
                {{ item.purchased ?? "待核" }} / 待到货
                {{ item.pending ?? "待核" }} / 已入库
                {{ item.entered ?? "待核" }}
              </p>
              <p v-for="log in order.logistics" :key="log.id">
                {{ log.company || "物流公司未提供" }} ·
                {{ log.tracking || "运单号未提供" }}<br />物流状态：{{
                  statusLabel(log.trace?.status)
                }}<span v-if="log.trace?.signed_at">
                  · 签收时间 {{ formatTime(log.trace.signed_at) }}</span
                ><span v-if="log.trace?.signed_detail"
                  ><br />签收详情：{{ log.trace.signed_detail }}</span
                ><PurchaseTraceHistory :trace="log.trace" />
              </p>
              <p v-if="!order.logistics.length">
                {{
                  order.purchase_status === "待下单"
                    ? "尚未下单，暂无物流信息。"
                    : "未同步物流记录，不代表未发货。"
                }}
              </p>
              <small>采购同步：{{ order.updated_at || "未知" }}</small>
            </div>
          </el-checkbox-group>
          <p v-if="!visibleOrders.length">
            {{
              !source.public_allowed
                ? "未取得本店关联采购单，公共采购需核对权限后查看。"
                : "未匹配明确关联的采购单，请核对计划关联或同步情况。"
            }}
          </p>
          <p v-if="source.truncated">
            仅展示最近50条计划、200条采购子项，本次不是全历史查询。
          </p>
        </template>
        <el-form v-if="mode === 'plan' && options" label-position="top">
          <p>{{ options.sku }}</p>
          <p>
            提交后在领星生成“待采购”计划，请核对数量。供应商、采购方及采购员可后续在领星流程中处理。
          </p>
          <el-form-item label="店铺" required>
            <el-select
              v-model="planSid"
              filterable
              :disabled="busy"
              placeholder="选择店铺"
              aria-label="采购店铺"
            >
              <el-option
                v-for="shop in options.shops"
                :key="shop.sid"
                :value="shop.sid"
                :label="shop.name"
              />
            </el-select>
          </el-form-item>
          <el-form-item label="计划采购量（件）" required>
            <el-input-number
              v-model="quantity"
              :min="1"
              :max="1000000"
              :precision="0"
            />
          </el-form-item>
          <el-form-item label="收货仓库（选填）">
            <el-select
              v-model="wid"
              clearable
              filterable
              placeholder="不指定仓库"
            >
              <el-option
                v-for="wh in options.warehouses"
                :key="wh.wid"
                :value="wh.wid"
                :label="`${wh.name} · ${wh.wid}`"
              />
            </el-select>
          </el-form-item>
          <el-form-item label="期望到货日期（选填）">
            <el-date-picker
              v-model="expectDate"
              type="date"
              value-format="YYYY-MM-DD"
            />
          </el-form-item>
          <el-form-item label="计划备注（选填）">
            <el-input
              v-model="remark"
              type="textarea"
              :maxlength="500"
              show-word-limit
            />
          </el-form-item>
        </el-form>
      </template>
      <template v-else>
        <template v-if="mode === 'trace'">
          <p>
            共 {{ tracks.length }} 个去重运单，本次最多
            {{ action.payload.query_count }} 次外部查询请求。
          </p>
          <p>
            已签收运单：{{
              tracks.filter((_, index) => resultAt(index)?.status === "signed")
                .length
            }}
            / {{ tracks.length }} 单。商品签收件数未提供，不能按采购量推算。
          </p>
          <p v-if="!action.payload.enabled && action.payload.query_count">
            付费查询未配置：请管理员配置Token与每日请求上限。已有记录仍可查看。
          </p>
          <p v-for="(skip, n) in action.payload.skipped" :key="n">
            {{ skip.order_sn }}：{{ skip.reason }}
          </p>
          <div
            v-for="(track, index) in tracks"
            :key="track.key"
            class="purchase-line"
          >
            <strong>{{ track.company }} {{ track.tracking }}</strong>
            <p>
              {{ track.order_sns.join("、") }} ·
              {{ statusLabel(resultAt(index)?.status) }}
            </p>
            <p
              v-if="resultAt(index)?.status === 'unavailable'"
              class="purchase-error"
              role="alert"
            >
              失败原因：{{
                resultAt(index)?.error_message ||
                "该记录未保存具体原因，无法追溯；请联系数字化部门核查。"
              }}
              <span v-if="resultAt(index)?.http_status">
                · HTTP {{ resultAt(index)?.http_status }}</span
              >
              <span v-if="resultAt(index)?.provider_code">
                · 接口错误码 {{ resultAt(index)?.provider_code }}</span
              >
            </p>
            <p v-if="resultAt(index)?.signed_at">
              签收时间：{{ formatTime(resultAt(index)?.signed_at) }}
            </p>
            <p v-if="resultAt(index)?.status === 'signed'">
              签收详情：{{
                resultAt(index)?.signed_detail ||
                "此结果未包含签收详情，可重新查询。"
              }}
            </p>
            <PurchaseTraceHistory :trace="resultAt(index)" />
            <p v-if="resultAt(index)?.received_at">
              仓库登记：{{ formatTime(resultAt(index)?.received_at) }} ·
              {{ arrivalLabel(resultAt(index)?.arrival_status) }}
            </p>
            <p v-if="resultAt(index)?.queried_at">
              核验时间：{{ resultAt(index)?.queried_at }}
            </p>
            <p v-if="track.reason">{{ track.reason }}</p>
          </div>
          <p v-if="!tracks.length">
            没有可查询的有效运单，本次不会消耗物流查询次数。
          </p>
        </template>
        <template v-else-if="requestRow">
          <dl class="purchase-preview">
            <dt>本地 SKU</dt>
            <dd>{{ requestRow.sku }}</dd>
            <dt>店铺</dt>
            <dd>{{ action.payload.shop }} · SID {{ requestRow.sid }}</dd>
            <dt>计划采购量</dt>
            <dd>{{ requestRow.quantity_plan }} 件</dd>
            <dt>仓库</dt>
            <dd>{{ action.payload.warehouse?.name || "未指定" }}</dd>
            <dt>期望到货</dt>
            <dd>{{ requestRow.expect_arrive_time || "未指定" }}</dd>
            <dt>计划备注</dt>
            <dd>{{ action.payload.request?.remark || "无" }}</dd>
            <dt>生成状态</dt>
            <dd>待采购</dd>
          </dl>
          <p v-if="action.result.note">{{ action.result.note }}</p>
          <p v-if="action.result.plan_sns?.length">
            采购计划号：{{ action.result.plan_sns.join("、") }}
          </p>
        </template>
        <p
          v-if="action.status === 'running' || action.status === 'unknown'"
          class="purchase-error"
        >
          操作执行中或结果待核验。请先读取结果；采购计划需到领星核对，勿重复创建。
        </p>
        <small>操作编号 {{ action.id }} · {{ action.created_at }}</small>
      </template>
    </div>
    <template #footer>
      <div class="purchase-footer">
        <el-button
          v-if="
            action &&
            (mode === 'plan' || ['running', 'unknown'].includes(action.status))
          "
          class="studio-ghost"
          :disabled="busy"
          @click="refreshResult"
          >读取已保存结果</el-button
        >
        <el-button
          v-if="action && !['running', 'unknown'].includes(action.status)"
          class="studio-ghost"
          :disabled="busy"
          @click="newForm"
          >{{
            mode === "trace" ? "重新选择采购单" : "填写另一份计划"
          }}</el-button
        >
        <el-button
          v-if="
            action &&
            mode === 'trace' &&
            !(confirmTrace && action.status === 'prepared') &&
            !['running', 'unknown'].includes(action.status)
          "
          class="studio-primary"
          :disabled="busy || !selected.length"
          @click="preview"
          >重新查询</el-button
        >
        <el-button
          v-if="!action"
          class="studio-primary"
          :loading="busy"
          :disabled="
            mode === 'trace' ? !selected.length : !quantity || !options
          "
          @click="preview"
          >{{ mode === "trace" ? confirmTrace ? "预览查询次数" : "查询" : "核对采购计划" }}</el-button
        >
        <el-button
          v-else-if="(mode === 'plan' && !terminal) || (mode === 'trace' && confirmTrace && action?.status === 'prepared')"
          class="studio-primary"
          :loading="busy"
          :disabled="busy || (mode === 'trace' && Boolean(action?.payload.query_count) && !action?.payload.enabled)"
          @click="execute"
          >{{ confirmLabel }}</el-button
        >
      </div>
    </template>
  </el-drawer>
</template>

<style scoped>
.purchase-actions,
.purchase-footer {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.purchase-actions :deep(.el-button + .el-button),
.purchase-footer :deep(.el-button + .el-button) {
  margin-left: 0;
}
.purchase-content {
  color: var(--ink-body);
  font-size: var(--text-base);
  line-height: 1.65;
  overflow-wrap: anywhere;
}
.purchase-content p {
  margin: 8px 0;
}
.purchase-content small {
  font-size: var(--text-base);
  color: var(--ink-muted);
}
.purchase-content :deep(.el-checkbox__label) {
  font-size: var(--text-base);
}
.purchase-line {
  /* Element Plus checkbox-group sets font-size: 0; restore readable row text. */
  font-size: var(--text-base);
  line-height: 1.65;
  color: var(--ink-strong);
  padding: 12px 0;
  border-bottom: 1px solid var(--line);
}
.purchase-preview {
  display: grid;
  grid-template-columns: minmax(90px, auto) minmax(0, 1fr);
  gap: 12px;
}
.purchase-preview dt {
  color: var(--ink-muted);
}
.purchase-preview dd {
  margin: 0;
  white-space: pre-wrap;
}
.purchase-error {
  color: var(--danger-ink);
}
.purchase-footer {
  justify-content: flex-end;
}
</style>
