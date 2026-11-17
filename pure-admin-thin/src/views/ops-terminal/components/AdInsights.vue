<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from "vue";
import { http } from "@/utils/http";
import type { AiDiagnosisStatus } from "@/api/ops-terminal";

const props = defineProps<{
  sid: string;
  asin: string;
  sellerSku: string;
  ai: AiDiagnosisStatus;
  busy: boolean;
}>();
defineEmits<{ analyze: [] }>();
interface Term {
  term: string;
  orders: number;
  clicks: number;
  cost: number;
  sales: number;
  acos: number | null;
  cvr: number | null;
}
interface TargetHit {
  campaignId: string;
  adGroupId: string;
  matchType: string;
  state: string;
  text: string;
  id: string;
}
interface TargetCheck {
  status: string;
  checkedAt: string;
  errors: string[];
  terms: Record<
    string,
    { positive: TargetHit[]; negative: TargetHit[]; complete: boolean }
  >;
}
interface Evidence {
  targetCheck?: TargetCheck | null;
  period: string | null;
  note: string;
  terms: Term[];
  market: {
    date: string | null;
    note: string;
    keywords: { keyword: string; monthlySearchVolume?: number }[];
  };
}
const data = ref<Evidence | null>(null);
const error = ref("");
const loading = ref(false);
const verifying = ref(false);
const verificationError = ref("");
let sequence = 0;
let controller: AbortController | undefined;
async function load(verifyTargets = false) {
  const request = ++sequence;
  controller?.abort();
  controller = new AbortController();
  verificationError.value = "";
  verifying.value = verifyTargets;
  if (!verifyTargets) {
    data.value = null;
    error.value = "";
    loading.value = true;
  }
  let autoVerify = false;
  try {
    const result = await http.request<Evidence>(
      "get",
      "/api/restock-board/ad-insights",
      {
        timeout: verifyTargets ? 90000 : 15000,
        signal: controller.signal,
        params: {
          sid: props.sid,
          asin: props.asin,
          seller_sku: props.sellerSku,
          verify_targets: verifyTargets
        }
      }
    );
    if (request === sequence) {
      data.value = (result as any).data ?? result;
      autoVerify =
        !verifyTargets &&
        Boolean(data.value?.terms.length) &&
        (data.value?.targetCheck?.status !== "available" ||
          data.value.terms.some(
            term => !data.value?.targetCheck?.terms[term.term]
          ));
    }
  } catch {
    if (request === sequence) {
      if (verifyTargets)
        verificationError.value =
          "定向与否定核验失败，请点击重新核验；不能据此判断未添加。";
      else error.value = "搜索词证据读取失败，请重试";
    }
  } finally {
    if (request === sequence) {
      loading.value = false;
      verifying.value = false;
    }
  }
  if (request === sequence && autoVerify) void load(true);
}
watch(
  () => [props.sid, props.asin, props.sellerSku],
  () => load(),
  { immediate: true }
);
onBeforeUnmount(() => {
  sequence++;
  controller?.abort();
});
function hits(term: string, kind: "positive" | "negative") {
  return data.value?.targetCheck?.terms[term]?.[kind] || [];
}
function checkLabel(term: string, kind: "positive" | "negative") {
  const rows = hits(term, kind);
  if (rows.some(r => r.state === "ENABLED"))
    return kind === "positive" ? "已有定向 · 已启用" : "已有否定 · 已启用";
  if (rows.length) return "已有配置 · 暂停或状态待核";
  if (verifying.value) return "正在核验…";
  if (data.value?.targetCheck?.terms[term]?.complete)
    return kind === "positive" ? "未发现已添加" : "未发现已否定";
  return verificationError.value || data.value?.targetCheck
    ? "核验未完成"
    : "待核验";
}
const groups = computed(() => [
  {
    title: "高出单词 · 按订单排序",
    rows: (data.value?.terms || []).filter(t => t.orders > 0).slice(0, 10)
  },
  {
    title: "花费无单词 · 待复核",
    rows: (data.value?.terms || [])
      .filter(t => t.orders === 0 && t.cost > 0)
      .sort((a, b) => b.cost - a.cost)
      .slice(0, 10)
  }
]);
const sections = computed(() =>
  [...(props.ai.result || "").matchAll(/【([^】]+)】([\s\S]*?)(?=【|$)/g)]
    .filter(m =>
      ["高出单词", "待优化词", "广告打法", "市场流量词"].includes(m[1])
    )
    .map(m => ({ title: m[1], body: m[2].trim() }))
);
const number = (value: number | null | undefined) =>
  value == null
    ? "—"
    : Number(value).toLocaleString("zh-CN", { maximumFractionDigits: 2 });
</script>

<template>
  <section class="ad-insights">
    <header>
      <h4>广告与流量挖掘</h4>
      <el-button
        class="studio-ghost"
        :loading="verifying"
        :disabled="loading || !data?.terms.length"
        @click="load(true)"
        >重新核验定向 / 否定</el-button
      >
      <el-button
        class="studio-ghost"
        :loading="busy || ai.status === 'running'"
        @click="$emit('analyze')"
        >{{
          ai.status === "done" ? "重新分析广告与流量" : "AI 分析广告与流量"
        }}</el-button
      >
    </header>
    <p>
      先看搜索词证据，再由 AI
      结合库存、利润与商品内容给出建议。复用今日产品诊断；仅建议，不执行广告修改。
    </p>
    <p v-if="loading">正在读取搜索词…</p>
    <p v-else-if="error">
      {{ error }} <el-button link @click="load()">重试</el-button>
    </p>
    <template v-else-if="data">
      <p>报表区间：{{ data.period || "尚无可用报表" }} · {{ data.note }}</p>
      <p v-if="verifying">正在核验已定向 / 已否定，搜索词数据可继续查看。</p>
      <p v-else-if="verificationError" role="alert">{{ verificationError }}</p>
      <p v-if="data.targetCheck">
        在线核验：{{ data.targetCheck.checkedAt }} ·
        {{
          data.targetCheck.errors.join("；") || "已读取当前商品关联 SP 广告配置"
        }}
      </p>
      <div v-for="group in groups" :key="group.title">
        <h4>{{ group.title }}（最多 10 个）</h4>
        <div v-if="group.rows.length" class="term-table">
          <table>
            <thead>
              <tr>
                <th>搜索词 / 商品定向</th>
                <th>订单</th>
                <th>点击</th>
                <th>花费</th>
                <th>销售额</th>
                <th>ACOS</th>
                <th>转化率</th>
                <th>定向核验</th>
                <th>否定核验</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="term in group.rows" :key="term.term">
                <td>{{ term.term }}</td>
                <td>{{ number(term.orders) }}</td>
                <td>{{ number(term.clicks) }}</td>
                <td>{{ number(term.cost) }}</td>
                <td>{{ number(term.sales) }}</td>
                <td>{{ term.acos == null ? "—" : number(term.acos) + "%" }}</td>
                <td>{{ term.cvr == null ? "—" : number(term.cvr) + "%" }}</td>
                <td
                  v-for="kind in ['positive', 'negative'] as const"
                  :key="kind"
                  class="target-check"
                >
                  <strong>{{ checkLabel(term.term, kind) }}</strong>
                  <details v-if="hits(term.term, kind).length">
                    <summary>查看匹配依据</summary>
                    <p
                      v-for="hit in hits(term.term, kind)"
                      :key="`${hit.campaignId}-${hit.adGroupId}-${hit.id}`"
                    >
                      {{ hit.text }} · {{ hit.matchType }} · {{ hit.state
                      }}<br />活动 {{ hit.campaignId }} /
                      {{ hit.adGroupId ? "广告组 " + hit.adGroupId : "活动级" }}
                    </p>
                  </details>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <p v-else>当前区间无符合条件的搜索词证据。</p>
      </div>
      <h4>市场流量词 · 已采集证据</h4>
      <details class="evidence-note">
        <summary>
          市场词来源与口径 · {{ data.market.date || "尚未采集" }}
        </summary>
        <p>{{ data.market.note }}</p>
      </details>
      <ul v-if="data.market.keywords.length">
        <li v-for="word in data.market.keywords" :key="word.keyword">
          {{ word.keyword }} · 月搜索量 {{ number(word.monthlySearchVolume) }}
        </li>
      </ul>
      <p v-else>
        当前商品暂无已采集市场词；AI 提出的候选词需另行验证搜索量与相关性。
      </p>
    </template>
    <details>
      <summary>定向与否定核验说明</summary>
      <p>
        只读查询 Amazon 当前商品的 SP 广告配置，结果保留 10
        分钟供本页及新诊断使用。已启用表示该定向或否定项本身启用，不等于活动正在投放。已有配置请查看匹配方式与范围，暂停项先复核，避免重复新建。
      </p>
      <p>
        关键词按同文本检查已有配置；否定词支持精确文本及完整短语命中，商品定向按
        ASIN
        精确核对。不会推断广泛匹配、近似变体、类目和品牌的覆盖。未匹配不等于完全未覆盖；既有
        AI 建议需以本次核验结果为准。
      </p>
    </details>
    <p v-if="ai.status === 'running'">AI 正在分析，可切换分区，完成后查看。</p>
    <p v-else-if="ai.status === 'error'">
      {{ ai.error || "分析未完成，请重试" }}
    </p>
    <template v-else-if="sections.length">
      <div class="analysis-heading">
        <h4>AI 广告建议</h4>
        <span>{{ ai.model }} · {{ ai.generatedAt }}</span>
      </div>
      <div class="analysis-sections">
        <details
          v-for="section in sections"
          :key="section.title"
          class="analysis-section"
          :open="section.title === '广告打法'"
        >
          <summary>
            <strong>{{ section.title }}</strong
            ><span>展开 / 收起</span>
          </summary>
          <p class="analysis-text">{{ section.body }}</p>
        </details>
      </div>
    </template>
  </section>
</template>

<style scoped>
.ad-insights {
  margin-block: 20px;
  padding-block: 16px;
  border-block: 1px solid var(--line);
  font-size: var(--text-base);
  color: var(--ink-strong);
}
header {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}
h4 {
  color: var(--ink-strong);
  font-size: var(--text-base);
  margin-block: 12px;
}
p {
  line-height: 1.65;
  margin-block: 10px;
}
.term-table {
  overflow-x: auto;
}
table {
  width: 100%;
  border-collapse: collapse;
}
th,
td {
  text-align: left;
  padding: 10px;
  border-bottom: 1px solid var(--line);
}
th {
  background: var(--surface-sunken);
}
td:first-child {
  overflow-wrap: anywhere;
  min-width: 160px;
}
.analysis-heading {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 8px 16px;
  margin-top: 16px;
}
.analysis-heading span {
  font-size: var(--text-base);
}
.analysis-sections {
  display: grid;
  gap: 8px;
}
.analysis-section {
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
  background: var(--surface-panel);
  overflow: hidden;
}
.analysis-section summary {
  padding: 10px 14px;
  color: var(--ink-strong);
  background: var(--surface-sunken);
}
.analysis-section summary span {
  float: right;
  font-size: var(--text-base);
  color: var(--brand-ink);
  margin-left: 12px;
}
.analysis-text {
  white-space: pre-wrap;
  margin: 0;
  padding: 12px 16px;
  line-height: 1.8;
  overflow-wrap: anywhere;
}
.evidence-note {
  margin-block: 10px;
}
.target-check {
  min-width: 170px;
  vertical-align: top;
}
.target-check p {
  overflow-wrap: anywhere;
}
summary {
  cursor: pointer;
  color: var(--brand-ink);
}
</style>
