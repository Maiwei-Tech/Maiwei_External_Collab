<script setup lang="ts">
/**
 * 补货链路:目标可售日倒推最晚下单 / 发货日(后端每天 12:30 计算,这里只展示和纠正)。
 * 已错过一律中性灰 —— 系统推算的日期不算任何人的逾期(用户原则:系统建议不能让运营背锅)。
 */
import { computed, ref } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import SectionCard from "@/components/portal/SectionCard.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import {
  saveProductEvent,
  savePurchaseCycle,
  type ChainEvent,
  type ChainView
} from "@/api/restock-chain";
import {
  basisText,
  md,
  purchaseSourceText,
  summaryTone,
  windowText
} from "../restock-chain";

defineOptions({ name: "RestockChain" });

const props = defineProps<{
  view: ChainView | null;
  identity: { sid: string; asin: string; sellerSku: string };
  /** 读取失败的说明;有值时不显示「还没算出来」,避免把失败说成没数据 */
  error?: string;
}>();
const emit = defineEmits<{ changed: [] }>();

// 与 backend/restock_chain/calc.py 的 DOMESTIC_DAYS 同值,改一处要同步另一处
const DOMESTIC_DAYS = 2;
const saving = ref(false);
const manualDays = ref<number | null>(null);
const rec = computed(() => props.view?.recommended ?? null);
const verdictTone = computed(() => {
  if (!props.view || !rec.value) return "neutral";
  const tone = summaryTone({
    status: props.view.status,
    daysLeft: rec.value.daysLeft
  });
  return tone === "info" ? "brand" : tone;
});

const dayDiff = (from: string, to: string) =>
  Math.round(
    (Date.parse(to.slice(0, 10)) - Date.parse(from.slice(0, 10))) / 86400000
  );

const steps = computed(() => {
  const v = props.view;
  const r = rec.value;
  if (!v || !r) return [];
  const list: Array<{ label: string; value: string; tip: string }> = [];
  let used = DOMESTIC_DAYS + r.transitDays;
  if (v.kind === "order") {
    used += v.purchaseDays ?? 0;
    list.push({
      label: "采购",
      value: `${v.purchaseDays} 天`,
      tip: v.purchase ? purchaseSourceText(v.purchase) : ""
    });
  }
  list.push({
    label: "国内仓",
    value: `${DOMESTIC_DAYS} 天`,
    tip: "打包、交货代"
  });
  list.push({
    label: `运输 · ${r.label}`,
    value: `${r.transitDays} 天`,
    tip: windowText(r)
  });
  // 旺季入仓缓冲、春节停发 / 工厂停工前移由后端算进最晚日,这里按差额补一格,天数才对得上
  const extra = v.target?.date ? dayDiff(r.latest, v.target.date) - used : 0;
  if (extra > 0)
    list.push({
      label: "缓冲",
      value: `${extra} 天`,
      tip: "旺季入仓缓冲或停发 / 停工前移"
    });
  list.push({
    label: "可售",
    value: md(v.target?.date),
    tip: v.target?.reason === "event" ? `赶 ${v.target.name}` : "预计断货前"
  });
  return list;
});

const failure = (e: any) => {
  const detail = e?.response?.data?.detail;
  return typeof detail === "string" && detail ? detail : "保存失败,请稍后重试";
};

async function run(task: () => Promise<unknown>) {
  saving.value = true;
  try {
    await task();
    emit("changed");
    return true;
  } catch (e) {
    ElMessage.error(failure(e));
    return false;
  } finally {
    saving.value = false;
  }
}

function adopt() {
  const sku = props.view?.purchase?.sku;
  if (!sku) return;
  run(() => savePurchaseCycle({ sku, adopt: true }));
}

async function saveManual(days: number | null) {
  const sku = props.view?.purchase?.sku;
  if (!sku) return;
  if (await run(() => savePurchaseCycle({ sku, days })))
    manualDays.value = null;
}

async function toggleEvent(e: ChainEvent, join: boolean | null) {
  // 改回与系统判定相同的值 = 撤销纠正,不另存一条和系统一样的纠正
  if (join === e.autoJoin) join = null;
  let reason = "";
  if (join !== null) {
    try {
      const { value } = await ElMessageBox.prompt(
        "写一句原因,方便之后核对:",
        `${join ? "参加" : "不参加"}「${e.name}」`,
        {
          confirmButtonText: "保存",
          cancelButtonText: "取消",
          inputValidator: v =>
            Boolean((v || "").trim()) || "纠正节日需要写一句原因"
        }
      );
      reason = (value || "").trim();
    } catch {
      return;
    }
  }
  run(() =>
    saveProductEvent({
      sid: props.identity.sid,
      asin: props.identity.asin,
      seller_sku: props.identity.sellerSku,
      event_id: e.eventId,
      join,
      reason
    })
  );
}
</script>

<template>
  <SectionCard
    v-loading="saving"
    variant="plain"
    title="补货链路"
    :subtitle="view?.snapshotDate ? `建议快照 ${view.snapshotDate}` : ''"
    class="restock-chain"
  >
    <p v-if="error" class="chain-muted">{{ error }}</p>
    <p v-else-if="!view || view.status === 'no_data'" class="chain-muted">
      今天的链路还没算出来(每天 12:30 计算),或这个产品不在铺货建议快照里。
    </p>
    <p v-else-if="view.status === 'no_target'" class="chain-muted">
      没有预计断货日,也没有参加的节日,暂时不用倒推。
    </p>
    <p v-else-if="view.status === 'no_transit'" class="chain-muted">
      站点 {{ view.site || "未知" }} 暂无物流时效参数。
    </p>

    <div v-else class="chain-body">
      <div class="chain-verdict">
        <StatusBadge :tone="verdictTone">{{ view.action }}</StatusBadge>
        <span v-if="rec && view.status === 'ok'">
          最晚 <b class="mono">{{ md(rec.latest) }}</b>
          {{ view.kind === "ship" ? "从国内仓发货" : "下采购单" }} · 走{{
            rec.label
          }}
          · 今天动手预计 <b class="mono">{{ md(rec.eta) }}</b> 可售
        </span>
        <span v-else-if="rec" class="chain-muted">
          各渠道都已来不及,今天走{{ rec.label }}最早
          <b class="mono">{{ md(rec.eta) }}</b> 可售,只能补自然流量
        </span>
      </div>

      <ol class="chain-steps">
        <li v-for="s in steps" :key="s.label" :title="s.tip">
          <span class="chain-muted">{{ s.label }}</span>
          <b class="mono">{{ s.value }}</b>
          <span class="chain-muted">{{ s.tip }}</span>
        </li>
      </ol>

      <NoticeBar
        v-if="view.coverageShort"
        tone="warning"
        title="建议量可能不够高峰"
        :description="`建议 + 库存 + 在途共 ${view.coverageQty} 件,去年同期高峰窗口卖了 ${view.lyPeakUnits} 件。数量请自行核对。`"
      />

      <p v-if="view.remedies?.length" class="chain-muted">
        补救:<span v-for="r in view.remedies" :key="r.channel"
          >{{ r.label }} 最晚 {{ md(r.latest) }};</span
        >
      </p>

      <div v-if="view.purchase" class="chain-row">
        <span>采购周期:{{ purchaseSourceText(view.purchase) }}</span>
        <span v-if="view.purchase.suggestion" class="chain-muted">
          统计建议 {{ view.purchase.suggestion.days }} 天({{
            view.purchase.suggestion.level === "sku"
              ? "本 SKU"
              : view.purchase.suggestion.level === "supplier"
                ? "同供应商"
                : "无样本"
          }}
          {{ view.purchase.suggestion.samples }} 单)
        </span>
        <template v-if="view.purchase.sku">
          <el-button
            v-if="
              view.purchase.suggestion &&
              view.purchase.suggestion.level !== 'default'
            "
            size="small"
            @click="adopt"
            >采纳建议</el-button
          >
          <el-input-number
            v-model="manualDays"
            size="small"
            :min="1"
            :max="120"
            placeholder="手填天数"
          />
          <el-button
            size="small"
            :disabled="!manualDays"
            @click="saveManual(manualDays)"
            >保存</el-button
          >
          <el-button
            v-if="view.purchase.source !== 'default'"
            size="small"
            text
            @click="saveManual(null)"
            >恢复默认</el-button
          >
        </template>
      </div>

      <table v-if="view.events?.length" class="chain-events">
        <thead>
          <tr>
            <th>节日</th>
            <th>窗口</th>
            <th>系统判定</th>
            <th>当前</th>
            <th />
          </tr>
        </thead>
        <tbody>
          <tr v-for="e in view.events" :key="e.eventId">
            <td>{{ e.name }}</td>
            <td class="mono">{{ md(e.start) }}–{{ md(e.end) }}</td>
            <td>{{ e.autoJoin ? "参加" : "不参加" }} · {{ basisText(e) }}</td>
            <td>
              {{ e.join ? "参加" : "不参加" }}
              <span v-if="e.override !== null" class="chain-muted"
                >(运营纠正:{{ e.overrideReason }})</span
              >
            </td>
            <td>
              <el-button size="small" text @click="toggleEvent(e, !e.join)"
                >改为{{ e.join ? "不参加" : "参加" }}</el-button
              >
              <el-button
                v-if="e.override !== null"
                size="small"
                text
                @click="toggleEvent(e, null)"
                >撤销纠正</el-button
              >
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </SectionCard>
</template>

<style scoped lang="scss">
.restock-chain {
  margin-bottom: 16px;
  font-size: var(--text-base);
  color: var(--ink-body);
}

.restock-chain p {
  margin: 0;
}

.chain-muted {
  font-size: var(--text-reading);
  color: var(--ink-muted);
}

.chain-body {
  display: grid;
  gap: 12px;
}

.chain-verdict {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 10px;
  align-items: center;
  line-height: 1.6;

  b {
    font-weight: 600;
    color: var(--ink-strong);
  }
}

/* 卡片里面是平的:各环节用细线分,不套小卡片 */
.chain-steps {
  display: flex;
  flex-wrap: wrap;
  padding: 0;
  margin: 0;
  list-style: none;
  border-top: 1px solid var(--line);
  border-left: 1px solid var(--line);

  li {
    display: grid;
    flex: 1 1 140px;
    gap: 2px;
    min-width: 0;
    padding: 8px 12px;
    border-right: 1px solid var(--line);
    border-bottom: 1px solid var(--line);
  }

  b {
    font-size: var(--text-md);
    font-weight: 600;
    color: var(--ink-strong);
  }
}

.chain-row {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
}

.chain-events {
  width: 100%;
  font-size: var(--text-reading);
  border-collapse: collapse;

  th,
  td {
    padding: 6px 8px;
    text-align: left;
    border-bottom: 1px solid var(--line);
  }

  th {
    font-weight: 600;
    color: var(--ink-muted);
    background: var(--surface-sunken);
  }
}
</style>
