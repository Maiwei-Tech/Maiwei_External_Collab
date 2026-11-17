<script setup lang="ts">
import { computed } from "vue";
import type { ArtworkCapacity, ArtworkCapacityWeek } from "@/api/ops-opening";
import SectionCard from "@/components/portal/SectionCard.vue";

const props = defineProps<{ capacity: ArtworkCapacity; asOf: string }>();
const data = computed(() =>
  props.capacity.status === "unavailable" ? null : props.capacity
);
const weeks = computed(() =>
  data.value
    ? [
        { label: "本周剩余", period: data.value.this_week },
        { label: "下周", period: data.value.next_week }
      ]
    : []
);
const number = (n: number) =>
  n.toLocaleString("zh-CN", { maximumFractionDigits: 2 });
const gapMaximum = computed(() =>
  Math.max(1, ...weeks.value.map(item => item.period.gap_sets_max ?? 0))
);
function quantity(value: number | null, unit: string, lower?: number | null) {
  if (value != null) return number(value) + " " + unit;
  return lower != null && lower > 0
    ? "至少 " + number(lower) + " " + unit
    : "待核实";
}
function interval(low: number | null, high: number | null, unit: string) {
  if (low == null)
    return high == null ? "待核实" : "最多 " + number(high) + " " + unit;
  if (high == null)
    return low > 0 ? "至少 " + number(low) + " " + unit : "待核实";
  return (
    (low === high ? number(low) : number(low) + "–" + number(high)) + " " + unit
  );
}
function gap(period: ArtworkCapacityWeek) {
  if (period.workdays_max === 0) return "没有计划工作日";
  if (period.gap_sets_min == null || period.gap_sets_max == null)
    return (period.gap_sets_at_least ?? 0) > 0
      ? "至少还要补 " + number(period.gap_sets_at_least!) + " 套"
      : "缺口暂算不出";
  if (period.gap_sets_max === 0) return "预计不缺任务";
  const low = period.gap_sets_min,
    high = period.gap_sets_max;
  if (
    high >= 1 &&
    (low === 0 || low >= 1) &&
    (!Number.isInteger(low) || !Number.isInteger(high))
  ) {
    return "预计要补约 " + interval(Math.round(low), Math.round(high), "套");
  }
  return "预计要补 " + interval(low, high, "套");
}
</script>
<template>
  <SectionCard
    class="art-capacity"
    variant="strong"
    title="铺货美工手上还有多少活"
    :subtitle="
      '全公司铺货 · 截至 ' +
      asOf +
      (data?.basis === 'regular' ? ' · 常规作图测算' : '')
    "
  >
    <p v-if="!data" class="capacity-note" role="status">{{ capacity.note }}</p>
    <template v-else>
      <dl class="capacity-metrics">
        <div>
          <dt>{{ data.basis === "regular" ? "常规已派待交" : "已派待交" }}</dt>
          <dd>
            {{ quantity(data.assigned_sets, "套", data.assigned_known_sets) }}
          </dd>
          <small
            >{{ quantity(data.assigned_jobs, "个任务") }}，含此前积压<template
              v-if="data.unknown_jobs > 0"
              >，{{ number(data.unknown_jobs) }} 个的套数待核</template
            ></small
          >
        </div>
        <div>
          <dt>参考人均日交付</dt>
          <dd>
            {{
              quantity(
                data.per_person_day_sets,
                "套",
                data.per_person_day_sets_min
              )
            }}
          </dd>
          <small
            >按当前 {{ quantity(data.artists, "人") }} 和公司工作日折算</small
          >
        </div>
        <div>
          <dt>
            {{ data.basis === "regular" ? "常规任务还能做" : "在手任务还能做" }}
          </dt>
          <dd>
            {{
              data.backlog_workdays != null
                ? quantity(data.backlog_workdays, "个工作日")
                : interval(
                    data.backlog_workdays_min,
                    data.backlog_workdays_max,
                    "个工作日"
                  )
            }}
          </dd>
          <small
            >团队日均交付
            {{
              quantity(data.team_day_sets, "套", data.team_day_sets_min)
            }}</small
          >
        </div>
      </dl>
      <p class="scope-note">
        以 {{ data.history_start }} 至 {{ data.history_end }} 的{{
          data.basis_label
        }}实际交付作参考。
      </p>
      <p v-if="data.status === 'partial'" class="capacity-note">
        {{ data.headline }}
      </p>
      <div class="capacity-weeks">
        <section
          v-for="item in weeks"
          :key="item.label"
          :aria-label="item.label + '美工任务缺口'"
        >
          <h4>
            {{ item.label }}
            <small
              >{{ item.period.start.slice(5) }} 至
              {{ item.period.end.slice(5) }}</small
            >
          </h4>
          <strong
            class="gap-value"
            :class="{
              shortage:
                (item.period.gap_sets_max ??
                  item.period.gap_sets_at_least ??
                  0) > 0
            }"
            >{{ gap(item.period) }}</strong
          >
          <div
            v-if="
              item.period.gap_sets_min != null &&
              item.period.gap_sets_max != null
            "
            class="gap-bar"
            role="img"
            :aria-label="
              item.label +
              '缺口 ' +
              interval(item.period.gap_sets_min, item.period.gap_sets_max, '套')
            "
          >
            <i
              :style="{
                width: (item.period.gap_sets_min / gapMaximum) * 100 + '%'
              }"
            />
            <i
              class="gap-range"
              :style="{
                width:
                  ((item.period.gap_sets_max - item.period.gap_sets_min) /
                    gapMaximum) *
                    100 +
                  '%'
              }"
            />
          </div>
          <p>
            参考工作日
            {{
              interval(
                item.period.workdays_min,
                item.period.workdays_max,
                "天"
              )
            }}，预计需
            {{
              interval(
                item.period.need_sets_min,
                item.period.need_sets_max,
                "套"
              )
            }}。
          </p>
        </section>
      </div>
      <p class="capacity-note">
        <template v-if="data.this_week.carry_sets_max === 0"
          >按现有任务，本周末预计没有可结转的套图。</template
        >
        <template
          v-else-if="
            data.this_week.carry_sets_min != null &&
            data.this_week.carry_sets_max != null
          "
          >本周末预计剩
          {{
            interval(
              data.this_week.carry_sets_min,
              data.this_week.carry_sets_max,
              "套"
            )
          }}，用于下周。</template
        >
        <template v-else>本周末可结转到下周的套数待核实。</template>
        待提 SKU 在主管估套并派单后计入。
      </p>
      <details class="capacity-details">
        <summary>查看全盘任务和计算依据</summary>
        <p>
          全部铺货共有
          {{ quantity(data.all_jobs, "个已派未交任务") }}，已核实待交
          {{ quantity(data.all_known_sets, "套")
          }}<template v-if="data.all_unknown_jobs > 0"
            >，另有
            {{ number(data.all_unknown_jobs) }} 个任务的套数待核</template
          >。
        </p>
        <p>
          {{ data.history_start }} 至 {{ data.history_end }}，{{
            data.basis_label
          }}历史交付 {{ quantity(data.history_sets, "套") }}，公司工作日
          {{ quantity(data.workdays, "天") }}，当前名册折算
          {{ quantity(data.person_days, "人日") }}。
        </p>
        <p v-for="item in weeks" :key="item.label">
          {{ item.label }}的套数缺口
          {{
            interval(item.period.gap_sets_min, item.period.gap_sets_max, "套")
          }}。<template v-if="(item.period.unconverted_skus ?? 0) > 0"
            >另有
            {{ quantity(item.period.unconverted_skus, "个待提 SKU") }}
            尚未折算套数。</template
          >
        </p>
        <p v-if="data.basis === 'regular'">
          <template v-if="data.all_history_unknown_jobs > 0"
            >全部铺货有
            {{ number(data.all_history_unknown_jobs) }}
            个历史交付任务的实际套数待核。</template
          >
          <template v-if="data.all_backlog_workdays_max != null"
            >按全盘已核交付速度，全部在手任务最多够
            {{ number(data.all_backlog_workdays_max) }} 个工作日。</template
          >
          <template v-if="(data.this_week.all_gap_sets_at_least ?? 0) > 0"
            >本周至少要补
            {{ number(data.this_week.all_gap_sets_at_least!) }} 套。</template
          >
          <template v-if="(data.next_week.all_gap_sets_at_least ?? 0) > 0"
            >下周至少要补
            {{ number(data.next_week.all_gap_sets_at_least!) }} 套。</template
          >
        </p>
        <p>{{ data.note }}</p>
      </details>
    </template>
  </SectionCard>
</template>
<style scoped lang="scss">
.capacity-metrics,
.capacity-weeks {
  display: grid;
  gap: 12px 24px;
  min-width: 0;
}
.capacity-metrics {
  grid-template-columns: repeat(3, minmax(0, 1fr));
  margin: 0;
}
.capacity-metrics dt,
.capacity-weeks h4 {
  color: var(--ink-strong);
  font-size: var(--text-base);
}
.capacity-metrics dd {
  margin: 3px 0;
  color: var(--ink-strong);
  font-variant-numeric: tabular-nums;
  font-size: var(--text-xl);
  font-weight: 600;
}
.art-capacity small,
.capacity-note,
.scope-note,
.capacity-details {
  color: var(--ink-muted);
  font-size: var(--text-reading);
}
.scope-note,
.capacity-note,
.capacity-details p,
.capacity-weeks p {
  margin: 6px 0 0;
  line-height: 1.6;
}
.capacity-weeks {
  grid-template-columns: repeat(2, minmax(0, 1fr));
  margin: 12px 0 8px;
  padding-top: 10px;
  border-top: 1px solid var(--line);
}
.capacity-weeks h4 {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 4px 10px;
  margin: 0;
}
.capacity-weeks h4 small {
  font-weight: 400;
}
.gap-value {
  display: block;
  margin-top: 3px;
  color: var(--ink-strong);
  font-size: var(--text-xl);
  font-variant-numeric: tabular-nums;
}
.gap-bar {
  display: flex;
  height: 8px;
  overflow: hidden;
  margin: 7px 0;
  background: var(--line);
}
.gap-bar i {
  height: 100%;
  background: var(--warning);
}
.gap-bar .gap-range {
  background: color-mix(in srgb, var(--warning) 45%, transparent);
}
.gap-value.shortage {
  color: var(--warning-ink);
}
.capacity-details summary {
  margin-top: 8px;
  cursor: pointer;
  color: var(--ink-body);
}
@media (max-width: 760px) {
  .capacity-metrics {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .capacity-metrics > :first-child {
    grid-column: span 2;
  }
  .capacity-weeks {
    grid-template-columns: 1fr;
  }
}
</style>
