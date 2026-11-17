<script setup lang="ts">
/**
 * 决定面板 —— 异常处理台整页唯一的重块(设计 2026-09-17 §4.1 ③)。
 *
 * 四象限(退不退货 × 补不补货)做成 4 个带一句后果的大选项,选完才展开 1–3 个补充字段。
 * 此前是 8 行问卷,「退货只能退回供应商 / 不退才能让步」这类规则靠下拉框静默联动表达,
 * 人不知道自己在做哪个决定。后果文案照原设计 2026-08-12 §5.3 的表 —— 有 contract 守卫钉着,别改说法。
 *
 * 只负责收集 + 校验,提交交给父级(它知道异常单 id、也负责刷新)。
 */
import { computed, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import type {
  GoodsDisposition,
  Resolution,
  ResolutionPayload,
  ReturnMethod
} from "@/api/warehouse-exception";
import type { ExceptionProcessingSource } from "@/api/warehouse-exception";

defineOptions({ name: "ExceptionDecisionPanel" });

const props = defineProps<{
  /** 还没定的件数 —— 本次数量默认等于它 */
  remaining: number;
  submitting: boolean;
  /** 复用原决定字段修改，采购原分配数量只读。 */
  initial?: Resolution | null;
  scopeQuantity?: number | null;
  disabled?: boolean;
  sources?: ExceptionProcessingSource[];
}>();
const emit = defineEmits<{
  (e: "submit", payload: ResolutionPayload): void;
}>();

type QuadKey = "rr" | "rn" | "nr" | "nn";
/** 四象限。顺序、标题、后果一句话都别改:文案与原设计 2026-08-12 §5.3 表逐字对应。 */
const QUADS: {
  key: QuadKey;
  ret: boolean;
  sup: boolean;
  title: string;
  desc: string;
}[] = [
  {
    key: "rr",
    ret: true,
    sup: true,
    title: "退货 · 补货",
    desc: "寄回供应商，不入库不确认收货；等补发件到货走正常流程入库"
  },
  {
    key: "rn",
    ret: true,
    sup: false,
    title: "退货 · 不补",
    desc: "寄回供应商；采购单留缺口，采购在领星侧处理退款"
  },
  {
    key: "nr",
    ret: false,
    sup: true,
    title: "不退 · 补货",
    desc: "这批让步入库或报废；补发件另算一批"
  },
  {
    key: "nn",
    ret: false,
    sup: false,
    title: "不退 · 不补",
    desc: "这批让步入库或报废，没有第二批；可记扣款"
  }
];
/* 「不退货」必须再分让步接收与报废 —— 二者对库存的影响正好相反(原设计 §5.3)。 */
const NO_RETURN_DISPOSITIONS: GoodsDisposition[] = [
  "让步接收入库",
  "报废",
  "留仓待定"
];

const quad = ref<QuadKey | "">("");
const picked = computed(() => QUADS.find(q => q.key === quad.value) ?? null);
const qty = ref(Math.max(1, props.remaining));
const sourceId = ref<number>();
const requireSourceSelection = ref(false);
const sourceChoices = computed(() =>
  (props.sources || []).filter(s => s.available_quantity > 0)
);
const sourceChoice = computed(
  () =>
    sourceChoices.value.find(s => s.qc_item_id === sourceId.value) ||
    (!requireSourceSelection.value &&
    sourceId.value === undefined &&
    sourceChoices.value.length === 1
      ? sourceChoices.value[0]
      : undefined)
);
const quantityLimit = computed(() =>
  sourceChoice.value
    ? Math.min(props.remaining, sourceChoice.value.available_quantity)
    : props.remaining
);
watch(sourceChoices, choices => {
  if (
    sourceId.value !== undefined &&
    !choices.some(s => s.qc_item_id === sourceId.value)
  ) {
    requireSourceSelection.value = true;
    sourceId.value = undefined;
  }
});
watch(sourceId, value => {
  if (value !== undefined) requireSourceSelection.value = false;
});
watch(
  () => props.remaining,
  v => {
    if (qty.value > v) qty.value = Math.max(1, v);
  }
);

const method = ref<ReturnMethod | "">("");
const shipTo = ref("");
const pickupCode = ref("");
const disposition = ref<GoodsDisposition | "">("");
const refund = ref<number | undefined>(undefined);
const deduction = ref<number | undefined>(undefined);
const instruction = ref("");
watch(
  () => props.initial,
  value => {
    if (!value) return;
    quad.value = value.return_decision
      ? value.resupply_decision
        ? "rr"
        : "rn"
      : value.resupply_decision
        ? "nr"
        : "nn";
    qty.value = value.quantity;
    method.value = value.return_method || "";
    shipTo.value = value.return_ship_to || "";
    pickupCode.value = value.pickup_code || "";
    disposition.value = value.goods_disposition || "";
    refund.value = value.refund_amount ?? undefined;
    deduction.value = value.deduction_amount ?? undefined;
    instruction.value = value.warehouse_instruction || "";
  },
  { immediate: true }
);

/** 🔴 12:00 闸门(用户 2026-08-31 订正):过点是**不许填**,不是顺延到明天。
 *  每次现算不缓存 —— computed 没有响应式时钟依赖,缓住了就会跨中午说旧话。
 *  前端只是提前拦一道少跑一趟,**真正的闸在后端** service.past_pickup_cutoff。 */
function pastPickupCutoff() {
  return new Date().getHours() >= 12;
}
const pickupHint = computed(() => {
  const typed = pickupCode.value.trim();
  if (props.initial?.pickup_code && pastPickupCutoff())
    return "原退货码已安排，可以核对更正；原取件日由后台保留";
  if (pastPickupCutoff())
    return "已过 12:00，今天不能再提交退货码；方式先存下，明天上午回来补";
  if (!typed) return "码批下来记得回来填，填完才会通知退货员";
  return "现在填，今天就来取";
});

function pick(k: QuadKey) {
  quad.value = k;
  const q = QUADS.find(x => x.key === k)!;
  if (!q.ret) {
    method.value = "";
    shipTo.value = "";
    pickupCode.value = "";
    refund.value = undefined;
  } else {
    disposition.value = "";
    deduction.value = undefined;
  }
}

/** 主按钮旁那句「记录后会发生什么」—— 照选项分岔说,不许一句通用话糊过去。 */
const afterHint = computed(() => {
  if (props.initial)
    return "只调整尚未办完的部分，原现场结果保留；不改变原分配数量";
  const q = picked.value;
  if (!q) return "先选这批货怎么处理，下面会展开要补的信息";
  const parts: string[] = [];
  if (q.ret)
    parts.push(
      method.value === "上门取件" && !pickupCode.value.trim()
        ? "退货码填了才会通知退货员"
        : "仓库退货员会收到飞书卡去寄"
    );
  if (q.sup) parts.push("保存意见后，在本条补发物流补录单号或说明");
  if (!q.ret)
    parts.push(
      disposition.value === "让步接收入库"
        ? "这批货照常上架"
        : disposition.value === "报废"
          ? "这批货不入库、不确认收货"
          : "去向定了这批才算有了结论"
    );
  return parts.join("；");
});

function submit() {
  if (props.submitting || props.disabled) return;
  const q = picked.value;
  if (!q) return ElMessage.warning("先选这批货怎么处理");
  if (qty.value < 1) return ElMessage.warning("处理数量必须大于 0");
  if (!props.initial && qty.value > props.remaining)
    return ElMessage.warning(`最多还能分配 ${props.remaining} 件`);
  if (!props.initial && props.sources?.length && !sourceChoice.value)
    return ElMessage.warning(
      "请先选本条意见对应的来货；范围不明时先在原单核对"
    );
  if (!props.initial && qty.value > quantityLimit.value)
    return ElMessage.warning(`这批最多还能分配 ${quantityLimit.value} 件`);
  let goods: GoodsDisposition;
  if (q.ret) {
    // 实物去向按「退不退货」联动:退货了实物只能回供应商
    goods = "退回供应商";
    if (!method.value) return ElMessage.warning("请选择退货方式");
    if (method.value === "自寄" && !shipTo.value.trim())
      return ElMessage.warning("自寄必须填寄件信息（收件人 / 电话 / 地址）");
    // 拦的只是**码**:下午拍的上门取件决策照样能存,明天上午回来补码。
    if (
      method.value === "上门取件" &&
      pickupCode.value.trim() &&
      pastPickupCutoff() &&
      !props.initial?.pickup_code
    )
      return ElMessage.warning(
        "已过 12:00，今天不能再提交退货码；清空码先存方式，明天上午回来补"
      );
  } else {
    if (!disposition.value) return ElMessage.warning("请选择这批货的去向");
    goods = disposition.value as GoodsDisposition;
  }
  emit("submit", {
    quantity: qty.value,
    return_decision: q.ret,
    resupply_decision: q.sup,
    goods_disposition: goods,
    warehouse_instruction: instruction.value.trim() || null,
    ...(!props.initial && sourceChoice.value
      ? {
          source_allocations: [
            { qc_item_id: sourceChoice.value.qc_item_id, quantity: qty.value }
          ]
        }
      : {}),
    refund_amount:
      q.ret && !q.sup
        ? (refund.value ?? (props.initial ? null : undefined))
        : props.initial
          ? null
          : undefined,
    deduction_amount:
      !q.ret && !q.sup
        ? (deduction.value ?? (props.initial ? null : undefined))
        : props.initial
          ? null
          : undefined,
    return_method: q.ret
      ? (method.value as ReturnMethod)
      : props.initial
        ? null
        : undefined,
    pickup_code:
      q.ret && method.value === "上门取件"
        ? pickupCode.value.trim() || (props.initial ? null : undefined)
        : props.initial
          ? null
          : undefined,
    return_ship_to:
      q.ret && method.value === "自寄"
        ? shipTo.value.trim() || (props.initial ? null : undefined)
        : props.initial
          ? null
          : undefined
  });
}
</script>

<template>
  <section class="dp" aria-label="决定这批货怎么处理">
    <fieldset class="dp-fields" :disabled="submitting || disabled">
      <div class="dp-head">
        <h4>
          <template v-if="initial">修改处理意见</template>
          <template v-else
            >这 <b>{{ remaining }}</b> 件怎么处理</template
          >
        </h4>
        <div v-if="initial" class="dp-qty">
          原分配 {{ initial.quantity }} 件（不改）
        </div>
        <div v-else class="dp-qty">
          本次
          <el-input-number
            v-model="qty"
            :min="1"
            :max="Math.max(1, quantityLimit)"
            :precision="0"
            size="small"
            controls-position="right"
          />
          件<span v-if="qty < remaining" class="muted"
            >（剩下 {{ remaining - qty }} 件可以再定一次）</span
          >
        </div>
      </div>
      <div v-if="!initial && sources?.length" class="f wide">
        <label>本条意见对应的来货</label>
        <el-select
          v-if="sourceChoices.length > 1 || requireSourceSelection"
          v-model="sourceId"
          placeholder="按箱和货品选择本次处理范围"
        >
          <el-option
            v-for="s in sourceChoices"
            :key="s.qc_item_id"
            :value="s.qc_item_id"
            :label="`${s.logistics_no || '包裹未记录'} · ${s.sku} · 尚可分配 ${s.available_quantity} 件`"
          />
        </el-select>
        <p v-else class="hint">
          {{ sourceChoice?.logistics_no || "来货范围待核对" }} ·
          {{ sourceChoice?.sku || "" }}
          <template v-if="sourceChoice">
            · 尚可分配 {{ sourceChoice.available_quantity }} 件</template
          >
        </p>
      </div>
      <p v-if="initial" class="hint">
        只改尚未办完的部分，原现场结果保留。
        <template v-if="scopeQuantity === null"
          >未办余量未确认，不以原分配数充当实点数。</template
        >
        <template v-else-if="scopeQuantity !== undefined"
          >当前已记录未办范围 {{ scopeQuantity }} 个采购单位。</template
        >
      </p>

      <div class="dp-quad" role="radiogroup" aria-label="退不退货 × 补不补货">
        <button
          v-for="q in QUADS"
          :key="q.key"
          type="button"
          role="radio"
          class="dp-opt"
          :class="{ on: quad === q.key }"
          :aria-checked="quad === q.key"
          @click="pick(q.key)"
        >
          <span class="t">{{ q.title }}</span>
          <span class="c">{{ q.desc }}</span>
        </button>
      </div>

      <div v-if="picked" class="dp-follow">
        <template v-if="picked.ret">
          <div class="f">
            <label>退货方式</label>
            <el-radio-group v-model="method">
              <el-radio-button value="自寄">自寄</el-radio-button>
              <el-radio-button value="上门取件">上门取件</el-radio-button>
            </el-radio-group>
          </div>
          <div v-if="method === '自寄'" class="f wide">
            <label>寄件信息</label>
            <el-input v-model="shipTo" placeholder="收件人 / 电话 / 地址" />
          </div>
          <div v-if="method === '上门取件'" class="f">
            <label>退货码（可晚补，批下来再回来填）</label>
            <el-input v-model="pickupCode" placeholder="平台批下来的取件码" />
            <p class="hint">{{ pickupHint }}</p>
          </div>
        </template>
        <div v-else class="f">
          <label>这批货的去向</label>
          <el-radio-group v-model="disposition">
            <el-radio-button
              v-for="d in NO_RETURN_DISPOSITIONS"
              :key="d"
              :value="d"
              >{{ d }}</el-radio-button
            >
          </el-radio-group>
        </div>
        <p v-if="picked.sup" class="hint">
          保存意见后，在本条“补发物流”补录真实单号或说明；不需要重做处理决定。
        </p>
        <div v-if="picked.ret && !picked.sup" class="f">
          <label>退款金额（选填）</label>
          <el-input-number
            v-model="refund"
            :min="0"
            :precision="2"
            controls-position="right"
          />
        </div>
        <div v-if="!picked.ret && !picked.sup" class="f">
          <label>扣款金额（选填）</label>
          <el-input-number
            v-model="deduction"
            :min="0"
            :precision="2"
            controls-position="right"
          />
        </div>
      </div>

      <div class="f wide">
        <label>现场办理说明（选填）</label>
        <el-input
          v-model="instruction"
          type="textarea"
          :rows="2"
          :maxlength="2000"
          placeholder="例如先隔离哪箱、怎样筛选或返工、要核对什么"
        />
      </div>

      <div class="dp-act">
        <el-button
          type="primary"
          size="large"
          :loading="submitting"
          :disabled="!picked || disabled"
          @click="submit"
          >{{
            initial ? "保存修改后的意见" : `记录这 ${qty} 件的决定`
          }}</el-button
        >
        <span class="hint">{{ afterHint }}</span>
      </div>
    </fieldset>
  </section>
</template>

<style scoped lang="scss">
.dp-fields {
  min-width: 0;
  margin: 0;
  padding: 0;
  border: 0;
}
/* 整页唯一用 brand 染底的块 —— 4% 的浅底 + 35% 的描边,足够「重」,不至于刺眼 */
.dp {
  padding: 14px 16px 16px;
  margin-top: 18px;
  background: color-mix(in srgb, var(--brand-600) 4%, var(--surface-panel));
  border: 1px solid color-mix(in srgb, var(--brand-600) 35%, var(--line));
  border-radius: 12px;
}
.dp-head {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 12px;
  align-items: baseline;
  justify-content: space-between;
  h4 {
    margin: 0;
    font-size: 16px;
    font-weight: 700;
    color: var(--ink-strong);
    b {
      color: var(--brand-600);
    }
  }
}
.dp-qty {
  display: inline-flex;
  gap: 8px;
  align-items: center;
  font-size: 13.5px;
  color: var(--ink-muted);
  .el-input-number {
    width: 110px;
  }
  .muted {
    color: var(--ink-faint);
  }
}
.dp-quad {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
  margin-top: 12px;
}
.dp-opt {
  padding: 12px 14px;
  font: inherit;
  text-align: left;
  cursor: pointer;
  background: var(--surface-panel);
  border: 1px solid var(--line-strong);
  border-radius: 12px;
  .t {
    display: block;
    font-size: 15px;
    font-weight: 700;
    color: var(--ink-strong);
  }
  .c {
    display: block;
    margin-top: 4px;
    font-size: 13.5px;
    line-height: 1.5;
    color: var(--ink-muted);
  }
  &:hover {
    border-color: color-mix(in srgb, var(--brand-600) 55%, var(--line-strong));
  }
  &.on {
    background: color-mix(in srgb, var(--brand-600) 9%, var(--surface-panel));
    border-color: var(--brand-600);
    box-shadow: inset 0 0 0 1px var(--brand-600);
    .c {
      color: var(--ink-body);
    }
  }
  &:focus-visible {
    outline: 2px solid var(--brand-600);
    outline-offset: 2px;
  }
}
.dp-follow {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(240px, 1fr));
  gap: 10px 16px;
  margin-top: 12px;
}
.f {
  min-width: 0;
  &.wide {
    grid-column: 1 / -1;
  }
  label {
    display: block;
    margin-bottom: 5px;
    font-size: 13.5px;
    color: var(--ink-muted);
  }
  .hint {
    margin: 6px 0 0;
    font-size: 13px;
    color: var(--ink-faint);
  }
}
.dp-act {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  align-items: center;
  margin-top: 14px;
  .hint {
    font-size: 13.5px;
    color: var(--ink-muted);
  }
}
@media (max-width: 520px) {
  .dp-quad {
    grid-template-columns: 1fr;
  }
}
</style>
