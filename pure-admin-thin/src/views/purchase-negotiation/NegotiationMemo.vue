<script setup lang="ts">
import { businessNumber } from "../../utils/business-number.mjs";
import { computed, ref } from "vue";
import { ElMessage } from "element-plus";
import SectionCard from "@/components/portal/SectionCard.vue";
import type { AdviceItem, BuyerAngle } from "@/api/purchase-negotiation";
const props = defineProps<{ item: AdviceItem }>();
const expanded = ref<Record<string, boolean>>({});
const memo = computed(() => props.item.playbook);
const expert = computed(() => props.item.ai_plan?.negotiation);
const qualityWarnings = computed(() =>
  (props.item.warnings || [])
    .filter(w => /质量来源|异常记录/.test(w))
    .map(w => w.replace(/[；。]\s*$/, ""))
);
const angleAI = (id: string) => expert.value?.angles.find(a => a.id === id);
const money = (n: string | number | null | undefined) =>
  n == null
    ? "—"
    : Number.isFinite(Number(n))
      ? businessNumber(Number(n))
      : String(n);
function records(angle: BuyerAngle) {
  const ids = new Set(angle.evidence_ids);
  return (props.item.evidence || []).filter(e => ids.has(e.id));
}
function shown(angle: BuyerAngle) {
  const rows = records(angle);
  return expanded.value[angle.id] ? rows : rows.slice(0, 3);
}
async function copy() {
  try {
    await navigator.clipboard.writeText(
      expert.value?.opening_script || memo.value?.opening_script || ""
    );
    ElMessage.success("开场话术已复制，可按实际条件修改后使用");
  } catch {
    ElMessage.error("复制失败，请选择话术文字手动复制");
  }
}
</script>
<template>
  <div v-if="memo" class="buyer-memo">
    <SectionCard
      title="采购判断：为什么现在要谈"
      :subtitle="expert ? 'AI采购行动方案' : '按采购事实生成的行动方案'"
    >
      <strong class="buyer-title">{{ memo.title }}</strong>
      <p>{{ expert?.position || memo.brief }}</p>
      <p v-if="qualityWarnings.length" class="quiet">
        {{ qualityWarnings.join("；") }}。
      </p>
      <p v-if="expert" class="quiet">
        原单供方与当前合作范围：{{ memo.brief }}
      </p>
      <p v-else-if="item.ai_plan" class="quiet">
        当前AI结果为旧版摘要；以下已按原批次证据展开具体方案，新建批次可生成新版AI分析。
      </p>
    </SectionCard>
    <SectionCard
      v-if="memo.proposal"
      title="参考开价与商务条件"
      subtitle="拟向供应商提出的条件，需对方正式核价"
    >
      <div class="price-proposal">
        <div>
          <span>当前同条件成交单价</span
          ><strong
            >{{ money(Number(item.metrics.latest_price?.value)) }}
            {{ item.currency }}</strong
          >
        </div>
        <div>
          <span
            >建议起谈价 · 折让{{ memo.proposal.opening_discount_low }}%～{{
              memo.proposal.opening_discount_high
            }}%</span
          ><strong
            >{{ money(memo.proposal.opening_low) }}～{{
              money(memo.proposal.opening_high)
            }}
            {{ item.currency }}</strong
          >
        </div>
        <div>
          <span>争取成交的试探区间</span
          ><strong
            >{{ money(memo.proposal.target_low) }}～{{
              money(memo.proposal.target_high)
            }}
            {{ item.currency }}</strong
          >
        </div>
      </div>
      <p>{{ memo.proposal.basis }}。</p>
      <p class="quiet">{{ memo.proposal.condition }}</p>
      <p>
        可结合价格、正常配送费用、锁价、返利及后续检验服务一起比较，按实际筹码灵活沟通。原单应有的换补与责任费用单独处理，不作为单价不降时换取的优惠。
      </p>
    </SectionCard>
    <SectionCard
      title="逐项谈判方案"
      subtitle="结合价格、采购规模和供货表现，选择适合本轮的沟通重点"
    >
      <section
        v-for="(a, index) in memo.angles"
        :key="a.id"
        class="buyer-angle"
      >
        <h3>{{ index + 1 }}. {{ a.title }}</h3>
        <p class="angle-subject">谈判对象：{{ a.subject }}</p>
        <dl class="angle-plan">
          <div>
            <dt>为什么值得谈</dt>
            <dd>{{ angleAI(a.id)?.diagnosis || a.why }}</dd>
          </div>
          <div>
            <dt>具体开口要求</dt>
            <dd>{{ angleAI(a.id)?.request || a.request }}</dd>
          </div>
          <div>
            <dt>希望取得的结果</dt>
            <dd>{{ angleAI(a.id)?.target || a.target }}</dd>
          </div>
          <div>
            <dt>对方不同意时</dt>
            <dd>{{ angleAI(a.id)?.fallback || a.fallback }}</dd>
          </div>
          <div>
            <dt>我方可交换条件</dt>
            <dd>{{ angleAI(a.id)?.exchange || a.exchange }}</dd>
          </div>
          <div>
            <dt>可能的反驳与回应</dt>
            <dd v-if="angleAI(a.id)">
              {{ angleAI(a.id)?.objection_response }}
            </dd>
            <dd v-else>{{ a.objection }}<br />采购回应：{{ a.response }}</dd>
          </div>
        </dl>
        <div class="angle-facts">
          <span
            v-for="key in a.refs.filter(k => item.metrics[k]?.value != null)"
            :key="key"
            >{{ item.metrics[key].label }}：{{ money(item.metrics[key].value)
            }}{{ item.metrics[key].unit }}</span
          >
        </div>
        <p v-if="records(a).length" class="evidence-caption">
          原单依据 · {{ records(a).length }}条关联记录
        </p>
        <el-table
          v-if="records(a).length"
          :data="shown(a)"
          class="studio-table"
          max-height="280"
        >
          <el-table-column label="采购单 / 证据" min-width="170"
            ><template #default="{ row }"
              >{{ row.order_sn || row.purchase_order }}
              <div class="quiet">{{ row.id }}</div></template
            ></el-table-column
          >
          <el-table-column prop="supplier" label="原单供方" min-width="200" />
          <el-table-column label="采购量 / 单价" min-width="140" align="right"
            ><template #default="{ row }"
              >{{ money(row.quantity) }}
              <div>{{ money(row.price) }} {{ item.currency }}</div></template
            ></el-table-column
          >
          <el-table-column label="异常原文 / 处理记录" min-width="280"
            ><template #default="{ row }"
              >{{ row.detail || "采购记录" }}
              <div class="quiet">
                {{ row.handling_result }} {{ row.replenishment }}
              </div></template
            ></el-table-column
          >
        </el-table>
        <el-button
          v-if="records(a).length > 3"
          class="studio-ghost negotiation-action"
          @click="expanded[a.id] = !expanded[a.id]"
          >{{
            expanded[a.id] ? "收起依据" : `展开全部${records(a).length}条依据`
          }}</el-button
        >
      </section>
    </SectionCard>
    <SectionCard
      title="采购可直接使用的开场话术"
      subtitle="建议草稿，按已确认条件调整后使用"
      ><template #extra><el-button @click="copy">复制话术</el-button></template>
      <p class="opening-script">
        {{ expert?.opening_script || memo.opening_script }}
      </p></SectionCard
    >
    <SectionCard title="接受前提与下一步"
      ><ul>
        <li v-for="c in memo.checks" :key="c">{{ c }}</li>
      </ul>
      <p>{{ expert?.stop_conditions || memo.stop_conditions }}</p></SectionCard
    >
  </div>
</template>
<style scoped>
.buyer-memo {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 16px;
  color: var(--ink-body);
  font-size: var(--text-reading);
  line-height: 1.8;
}
.buyer-title {
  color: var(--ink-strong);
  font-size: var(--text-base);
}
p {
  margin: 10px 0;
}
.quiet,
.angle-subject {
  color: var(--ink-muted);
  font-size: var(--text-reading);
}
.price-proposal {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 20px;
}
.price-proposal > div {
  display: grid;
  gap: 8px;
}
.price-proposal span {
  color: var(--ink-muted);
}
.price-proposal strong {
  font-variant-numeric: tabular-nums;
  color: var(--ink-strong);
  font-size: var(--text-base);
}
.buyer-angle {
  padding: 20px 0;
  border-top: 1px solid var(--line);
}
.buyer-angle:first-child {
  padding-top: 0;
  border-top: 0;
}
h3 {
  margin: 0;
  color: var(--ink-strong);
  font-size: var(--text-base);
  font-weight: 600;
}
.angle-plan {
  margin: 16px 0;
}
.angle-plan > div {
  display: grid;
  grid-template-columns: 130px minmax(0, 1fr);
  gap: 16px;
  padding: 9px 0;
}
dt {
  font-weight: 600;
  color: var(--ink-strong);
}
dd {
  margin: 0;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.angle-facts {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 24px;
  color: var(--ink-muted);
  font-variant-numeric: tabular-nums;
}
.evidence-caption {
  font-weight: 600;
}
.opening-script {
  white-space: pre-wrap;
  line-height: 1.9;
}
ul {
  padding-left: 20px;
}
li {
  margin: 8px 0;
}
@media (max-width: 720px) {
  .price-proposal {
    grid-template-columns: minmax(0, 1fr);
    gap: 16px;
  }
  .angle-plan > div {
    grid-template-columns: minmax(0, 1fr);
    gap: 4px;
  }
}
</style>
