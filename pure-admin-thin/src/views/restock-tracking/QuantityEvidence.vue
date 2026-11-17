<script setup lang="ts">
import type { TrackQuantityEvidence } from "@/api/restock-tracking";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import FactList from "@/components/portal/FactList.vue";
import FactItem from "@/components/portal/FactItem.vue";
import { quantitySummary } from "./copy";

defineProps<{
  evidence?: TrackQuantityEvidence;
  latest?: Record<string, any>;
}>();

function units(value: number | null) {
  return value == null ? "未记录" : value.toLocaleString("zh-CN");
}
function recommendedLocal(
  channel: string,
  value: number | null,
  latest?: Record<string, any>
) {
  if (value != null) return units(value);
  const key = (
    { 空派: "air", 卡航: "kahang", 海派: "sea" } as Record<string, string>
  )[channel];
  return latest?.local?.[key] === 0 ? "0（原记录为空）" : "未提供";
}
</script>

<template>
  <section class="quantity-evidence" aria-label="建议数量依据">
    <div class="quantity-heading">
      <h4>建议采购多少、怎么发货</h4>
      <StatusBadge
        :tone="evidence?.status === 'conflict' ? 'danger' : 'neutral'"
      >
        {{ evidence?.status === "conflict" ? "数据需核对" : "备货建议" }}
      </StatusBadge>
    </div>
    <p>
      {{
        evidence?.status === "partial"
          ? "以下是备货建议，不代表已经采购或发货。本次安排的数量和运输方式，请核对发货计划预览；实际是否发出，请查看发货进度。"
          : evidence?.note || "尚未取得建议数据，请刷新后重试。"
      }}
    </p>
    <template v-if="evidence?.source">
      <p v-if="latest">
        <strong>{{ quantitySummary(latest, "buy") }}</strong>
      </p>
      <p v-if="latest">
        <strong>{{ quantitySummary(latest, "local") }}</strong>
      </p>
      <p class="quantity-source">
        新采购：需要另外买的货，渠道是到货后的建议运输方式。<br />
        从本地仓发：建议用现有货安排发货，创建计划时还会核对实际可发库存。两个数量分开办理，不能合成一个发货量。
      </p>
      <p class="quantity-source">
        建议数据日期 {{ evidence.source.snapshotDate }} · 数据更新于
        {{ evidence.source.generatedAt || "未记录" }}
      </p>
      <div
        class="quantity-table-wrap"
        role="region"
        aria-label="建议数量按运输方式拆分，可横向滚动"
        tabindex="0"
      >
        <table>
          <caption>
            建议数量按运输方式拆分（件）
          </caption>
          <thead>
            <tr>
              <th scope="col">建议运输方式</th>
              <th scope="col">建议新采购</th>
              <th scope="col">建议从本地仓发</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="channel in evidence.channels" :key="channel.channel">
              <th scope="row">{{ channel.channel }}</th>
              <td>{{ units(channel.purchase) }}</td>
              <td>
                {{ recommendedLocal(channel.channel, channel.local, latest) }}
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <p class="quantity-source">
        总数由同一列的各渠道数量组成。本地发货原记录为空时，沿用现有建议记为0，并单独注明；“未提供”表示没有可对应的建议数量。合并发货时可能调整渠道，最终看发货计划预览。
      </p>
      <details>
        <summary>查看已有采购的渠道分配（参考数据）</summary>
        <div class="quantity-table-wrap">
          <table>
            <thead>
              <tr>
                <th>渠道</th>
                <th>采购中分配</th>
                <th>采购计划分配</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="channel in evidence.channels" :key="channel.channel">
                <th>{{ channel.channel }}</th>
                <td>{{ units(channel.pendingPurchase) }}</td>
                <td>{{ units(channel.pendingPlan) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
        <p class="quantity-source">
          这两列是已有采购的参考分配，不是本次新增采购或发货指令。
        </p>
      </details>
      <details>
        <summary>查看销速、库存和已提计划的原始数据</summary>
        <FactList>
          <FactItem
            v-for="fact in evidence.facts"
            :key="fact.label"
            :label="
              fact.label === '最终备货方式' ? '原建议策略描述' : fact.label
            "
          >
            {{ fact.value }}
          </FactItem>
        </FactList>
        <p class="quantity-source">
          “原建议策略描述”是来源系统的概括，具体件数看上方明细；它不代表已确定发货方式。库存等原始记录供核对，创建发货计划时会再次检查可发数量。
        </p>
      </details>
      <details v-if="evidence.actions.length">
        <summary>查看上游建议的跟进动作</summary>
        <ul>
          <li v-for="(action, index) in evidence.actions" :key="index">
            <strong>{{ action.ownerRole }}</strong
            >：{{ action.reason }}
          </li>
        </ul>
        <p class="quantity-source">
          跟进动作说明接下来核对什么，不是最终件数的计算理由。
        </p>
      </details>
    </template>
    <ul v-if="evidence?.issues.length" class="quantity-issues">
      <li v-for="(issue, index) in evidence.issues" :key="index">
        {{ issue }}
      </li>
    </ul>
  </section>
</template>

<style scoped lang="scss">
.quantity-evidence {
  padding-top: 16px;
  margin-top: 16px;
  font-size: var(--text-reading);
  line-height: 1.65;
  color: var(--ink-strong);
  border-top: 1px solid var(--line);

  h4 {
    margin: 0;
    font-size: var(--text-base);
    font-weight: 600;
  }

  p {
    margin: 8px 0;
  }

  details {
    margin-top: 12px;
  }

  summary {
    padding: 6px 0;
    font-weight: 600;
    cursor: pointer;
  }

  details[open] summary {
    margin-bottom: 8px;
  }

  ul {
    padding-left: 20px;
  }

  li + li {
    margin-top: 6px;
  }

  :deep(.pf-label) {
    font-size: var(--text-reading);
  }
}

.quantity-heading {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
}

.quantity-source {
  color: var(--ink-muted);
}

.quantity-table-wrap {
  overflow-x: auto;

  table {
    width: 100%;
    font: inherit;
    border-collapse: collapse;
  }

  caption {
    padding: 8px 0;
    font-weight: 600;
    text-align: left;
  }

  th,
  td {
    padding: 8px;
    font-variant-numeric: tabular-nums;
    text-align: right;
    white-space: nowrap;
    border-bottom: 1px solid var(--line);
  }

  thead {
    background: var(--surface-sunken);
  }

  th:first-child {
    text-align: left;
  }
}

.quantity-issues {
  color: var(--warning-ink);
}

@media (width <= 720px) {
  .quantity-evidence :deep(.portal-facts) {
    grid-template-columns: 1fr;
    gap: 4px;
  }

  .quantity-evidence :deep(.pf-value) {
    margin-bottom: 8px;
  }
}
</style>
