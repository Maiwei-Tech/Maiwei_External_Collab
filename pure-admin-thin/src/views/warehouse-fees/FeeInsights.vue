<script setup lang="ts">
import {
  computed,
  nextTick,
  onBeforeUnmount,
  onMounted,
  ref,
  watch
} from "vue";
import { http } from "@/utils/http";
import echarts from "@/plugins/echarts";
import SectionCard from "@/components/portal/SectionCard.vue";
import SegmentedControl from "@/components/portal/SegmentedControl.vue";
import FeeAttention from "./FeeAttention.vue";
import {
  ownerOptions,
  ownerMatches,
  ownerScopeLabel,
  type OwnerScope
} from "./ownerScope";

type Row = Record<string, any>;
type Drill = Record<string, string | boolean>;
interface Insights {
  ownerScope?: OwnerScope;
  scopeNote?: string;
  ownerTotals: {
    items: {
      owner: string;
      total: string | null;
      inbound: string | null;
      outbound: string | null;
      storage: string | null;
    }[];
    warning: string;
  };
  attention: {
    items: Row[];
    owners: Row[];
    counts: Record<string, number>;
    warning: string;
    note: string;
  };
  month: string;
  feeName: string;
  feeType: string;
  condition: string;
  conditions: { key: string; label: string }[];
  groups: Row[];
  units: Row[];
  trend: Row[];
  warnings: string[];
  activityCount: number;
  note: string;
  suggestions: {
    title: string;
    basis: string;
    action: string;
    category: string;
    drill: Drill;
  }[];
}
const props = defineProps<{
  filters: { month?: string; project?: string; batch_id?: string };
}>();
const emit = defineEmits<{
  drill: [filters: Drill];
  summary: [
    value: {
      owner: string;
      total: string | null;
      inbound: string | null;
      outbound: string | null;
      storage: string | null;
      note: string;
    } | null
  ];
}>();
const data = ref<Insights>();
const fee = ref("qc");
const condition = ref("");
const mode = ref("groups");
const owner = defineModel<string>("owner", { default: "" });
const group = ref("");
const page = ref(1);
const people = computed(() =>
  ownerOptions(
    data.value?.ownerScope,
    [
      ...(data.value?.groups || []),
      ...(data.value?.ownerTotals?.items || []),
      ...(data.value?.attention?.items || [])
    ].flatMap(r =>
      [
        String(r.owner || ""),
        ...String(r.owner || "").split(/[、,，;；]+/)
      ].filter(Boolean)
    )
  )
);
const allOwnerLabel = computed(() => ownerScopeLabel(data.value?.ownerScope));
watch(
  () => [owner.value, data.value?.ownerTotals] as const,
  () => {
    if (!owner.value) {
      emit("summary", null);
      return;
    }
    const found = data.value?.ownerTotals?.items.find(
      row => row.owner === owner.value
    );
    emit("summary", {
      owner: owner.value,
      total: found?.total ?? null,
      inbound: found?.inbound ?? null,
      outbound: found?.outbound ?? null,
      storage: found?.storage ?? null,
      note:
        data.value?.ownerTotals?.warning ||
        (found
          ? "按原表组别/负责人汇总；共同负责记录完整计入，不拆分。"
          : "原表未提供该负责人费用归属，不按问题商品估算。")
    });
  },
  { immediate: true }
);
const groupOptions = computed(() =>
  [...new Set((data.value?.groups || []).map(r => r.group))].sort()
);
const visibleRows = computed(() =>
  (data.value?.groups || []).filter(
    r =>
      ownerMatches(r, owner.value) && (!group.value || r.group === group.value)
  )
);
const pageRows = computed(() =>
  visibleRows.value.slice((page.value - 1) * 8, page.value * 8)
);
const median = computed(() => {
  const rates = (data.value?.units || [])
    .map(r => Number(r.amount) / Number(r.quantity))
    .sort((a, b) => a - b);
  const i = Math.floor(rates.length / 2);
  return rates.length
    ? rates.length % 2
      ? rates[i]
      : (rates[i - 1] + rates[i]) / 2
    : null;
});
function advice(row: Row) {
  if (row.amount == null || row.quantity == null || !Number(row.quantity))
    return "先补齐费用或计费数量，暂不判断单位成本。";
  const rate = Number(row.amount) / Number(row.quantity);
  return median.value != null && rate > median.value
    ? "单位费用高于同条件中位数，先核对商品结构、包装工序及固定单费。"
    : "可作为同条件参照；结合商品结构核对，不直接认定收费高低。";
}
watch([owner, group], () => {
  if (owner.value && mode.value === "months") mode.value = "groups";
  page.value = 1;
  nextTick(render);
});
const busy = ref(false);
const error = ref("");
const comparison = ref<HTMLElement>();
const units = ref<HTMLElement>();
const types: Record<string, string> = {
  qc: "质检入库",
  shipping: "发货出库",
  storage: "延长在仓",
  abnormal: "来货异常",
  unpack: "拆货",
  borrow: "借货",
  sample: "寄样出库",
  disposal: "弃置出库"
};
const money = (n: unknown) =>
  n == null
    ? "未提供"
    : Number(n).toLocaleString("zh-CN", {
        minimumFractionDigits: 2,
        maximumFractionDigits: 2
      });
let charts: (ReturnType<typeof echarts.init> | undefined)[] = [];
let resize: ResizeObserver;
let theme: MutationObserver;
let revision = 0;
let alive = true;
async function load(reset = false) {
  if (reset) condition.value = "";
  const request = ++revision;
  busy.value = true;
  error.value = "";
  try {
    const result = await http.request<Insights>(
      "get",
      "/api/warehouse-fees/insights",
      {
        params: {
          ...props.filters,
          fee_type: fee.value,
          condition: condition.value
        },
        timeout: 120000
      }
    );
    if (request !== revision || !alive) return;
    data.value = result;
    if (!people.value.includes(owner.value)) owner.value = "";
    if (result.ownerScope?.kind === "self") owner.value = people.value[0] || "";
    if (!groupOptions.value.includes(group.value)) group.value = "";
    page.value = 1;
    condition.value = result.condition;
    await nextTick();
    render();
  } catch (e: any) {
    if (request === revision) {
      data.value = undefined;
      error.value =
        e.response?.data?.detail || e.message || "分析读取失败，请重试";
      render();
    }
  } finally {
    if (request === revision) busy.value = false;
  }
}
function render() {
  if (!charts.length || !alive) return;
  const css = getComputedStyle(document.documentElement);
  const ink = css.getPropertyValue("--ink-muted").trim();
  const brand = css.getPropertyValue("--brand-600").trim();
  const fontSize = parseFloat(css.getPropertyValue("--text-reading")) || 14;
  const source =
    mode.value === "months"
      ? data.value?.trend || []
      : visibleRows.value.slice(0, 8);
  const label = (position: "top" | "right") => ({
    show: true,
    color: ink,
    fontSize,
    position,
    formatter: (p: { value: unknown }) => money(p.value)
  });
  const axis = { axisLabel: { color: ink, fontSize } };
  charts[0]?.setOption(
    {
      textStyle: { color: ink, fontSize },
      tooltip: {
        trigger: "axis",
        renderMode: "richText",
        valueFormatter: money
      },
      legend: { top: 0, textStyle: { color: ink, fontSize } },
      grid: { left: 80, right: 85, top: 65, bottom: 115 },
      xAxis: {
        type: "category",
        data: source.map(r => (mode.value === "months" ? r.month : r.label)),
        axisLabel: {
          color: ink,
          fontSize,
          rotate: 25,
          width: 125,
          overflow: "truncate",
          interval: 0
        }
      },
      yAxis: [
        { type: "value", name: "费用（元）", ...axis },
        { type: "value", name: "作业数量", ...axis }
      ],
      series: [
        {
          name: "费用（元）",
          type: "bar",
          barMaxWidth: 45,
          itemStyle: { color: brand },
          label: label("top"),
          labelLayout: { hideOverlap: true },
          data: source.map(r => (r.amount == null ? null : Number(r.amount)))
        },
        {
          name: "作业数量",
          type: "line",
          yAxisIndex: 1,
          symbolSize: 7,
          label: { show: false },
          itemStyle: { color: ink },
          lineStyle: { type: "dashed" },
          data: source.map(r =>
            r.quantity == null ? null : Number(r.quantity)
          )
        }
      ]
    },
    true
  );
  const peers = visibleRows.value
    .filter(r => r.unitAmount != null)
    .sort((a, b) => Number(b.unitAmount) - Number(a.unitAmount))
    .slice(0, 12)
    .reverse();
  charts[1]?.setOption(
    {
      textStyle: { color: ink, fontSize },
      tooltip: {
        trigger: "axis",
        renderMode: "richText",
        valueFormatter: money
      },
      grid: { left: 190, right: 95, top: 25, bottom: 45 },
      xAxis: { type: "value", name: "元/计费单位", ...axis },
      yAxis: {
        type: "category",
        data: peers.map(r => r.label),
        axisLabel: { color: ink, fontSize, width: 170, overflow: "truncate" }
      },
      series: [
        {
          name: "平均单位费用",
          type: "bar",
          itemStyle: { color: brand },
          label: label("right"),
          data: peers.map(r => Number(r.unitAmount))
        }
      ]
    },
    true
  );
  charts[0]?.off("click");
  charts[1]?.off("click");
  charts[0]?.on("click", p => {
    const row = source[p.dataIndex];
    if (row) emit("drill", row.drill);
  });
  charts[1]?.on("click", p => {
    const row = peers[p.dataIndex];
    if (row) emit("drill", row.drill);
  });
}
onMounted(() => {
  const elements = [comparison.value!, units.value!];
  const syncCharts = () => {
    if (!alive) return;
    elements.forEach((el, index) => {
      if (!el.clientWidth || !el.clientHeight) return;
      if (!charts[index]) charts[index] = echarts.init(el);
      else charts[index]?.resize();
    });
    render();
  };
  resize = new ResizeObserver(syncCharts);
  elements.forEach(el => resize.observe(el));
  syncCharts();
  theme = new MutationObserver(render);
  theme.observe(document.documentElement, {
    attributes: true,
    attributeFilter: ["class", "style"]
  });
  render();
});
watch(
  () =>
    JSON.stringify([
      props.filters.month,
      props.filters.project,
      props.filters.batch_id
    ]),
  () => load(true),
  { immediate: true }
);
watch(mode, () => {
  nextTick(() => {
    charts.forEach(c => {
      if (c?.getDom().clientWidth) c.resize();
    });
    render();
  });
});
onBeforeUnmount(() => {
  alive = false;
  revision++;
  resize?.disconnect();
  theme?.disconnect();
  charts.forEach(c => c?.dispose());
});
</script>

<template>
  <div v-loading="busy" class="fee-insights">
    <el-alert v-if="error" :title="error" type="error" :closable="false" />
    <el-alert
      v-for="warning in data?.warnings"
      :key="warning"
      :title="warning"
      type="warning"
      :closable="false"
    />
    <el-alert
      v-if="data && !data.activityCount && data.warnings.length"
      title="作业分析数据不可用，不能判断是否存在费用问题。请在相同月份和项目下重新上传原文件补齐；原核算金额保持不变。"
      type="warning"
      :closable="false"
    />
    <FeeAttention
      v-if="data && (data.activityCount > 0 || !data.warnings.length)"
      v-model:owner="owner"
      :data="data?.attention"
      :owners="people"
      :owner-scope="data?.ownerScope"
      @drill="emit('drill', $event)"
    />
    <SectionCard
      :title="`同条件费用对比 · ${owner || allOwnerLabel}`"
      subtitle="按人查看费用、数量和核对建议；顶部总额保留原文件口径。"
    >
      <div class="insight-controls">
        <el-select
          v-model="group"
          clearable
          filterable
          placeholder="全部组别"
          aria-label="费用组别"
          ><el-option
            v-for="name in groupOptions"
            :key="name"
            :label="name"
            :value="name"
        /></el-select>
        <el-select v-model="fee" aria-label="首页费用类型" @change="load(true)"
          ><el-option
            v-for="(name, key) in types"
            :key="key"
            :value="key"
            :label="name"
        /></el-select>
        <el-button class="studio-ghost" :loading="busy" @click="load()"
          >刷新分析</el-button
        >
      </div>
      <div class="condition-line">
        <span>同条件范围</span
        ><el-select v-model="condition" aria-label="同条件范围" @change="load()"
          ><el-option
            v-for="option in data?.conditions"
            :key="option.key"
            :value="option.key"
            :label="option.label"
        /></el-select>
      </div>
      <p class="insight-note">
        {{ data?.month || "当前批次" }} · {{ types[fee] }} · 当前
        {{ visibleRows.length }} 项 · 同条件单位费用中位数
        {{ money(median) }} 元/计费单位
      </p>
      <el-table :data="pageRows" class="studio-table" row-key="label">
        <el-table-column label="组别 / 负责人" min-width="175"
          ><template #default="{ row }"
            ><strong>{{ row.group }}</strong>
            <div>{{ row.owner || "未提供负责人" }}</div>
            <el-tooltip
              v-if="row.ownerBasis && row.ownerBasis !== '原文件'"
              :content="row.ownerBasis"
              ><span class="insight-note">按组别补充</span></el-tooltip
            ></template
          ></el-table-column
        >
        <el-table-column label="费用 / 数量" min-width="145" align="right"
          ><template #default="{ row }"
            ><strong>{{ money(row.amount) }} 元</strong>
            <div class="insight-note">
              数量
              {{
                row.quantity == null
                  ? "未提供"
                  : Number(row.quantity).toLocaleString("zh-CN")
              }}
            </div></template
          ></el-table-column
        >
        <el-table-column
          label="单位费用 / 同条件参照"
          min-width="175"
          align="right"
          ><template #default="{ row }"
            ><strong>{{ money(row.unitAmount) }} 元</strong>
            <div class="insight-note">
              中位数 {{ money(median) }} 元
            </div></template
          ></el-table-column
        >
        <el-table-column label="核对依据与建议" min-width="260"
          ><template #default="{ row }"
            ><div>{{ advice(row) }}</div>
            <div class="insight-note">
              依据：{{ row.sheet }} · {{ row.warehouse || "未提供仓库" }} ·
              {{ row.newProduct || "未提供新老品" }} ·
              {{ row.grade || "未提供评级" }}
            </div></template
          ></el-table-column
        >
        <el-table-column label="操作" width="110" fixed="right"
          ><template #default="{ row }"
            ><el-button link @click="emit('drill', row.drill)"
              >查看明细</el-button
            ></template
          ></el-table-column
        >
      </el-table>
      <el-pagination
        v-if="visibleRows.length > 8"
        v-model:current-page="page"
        :page-size="8"
        :total="visibleRows.length"
        layout="total, prev, pager, next"
        class="insight-pagination"
      />
      <p v-if="owner" class="insight-note">
        多人共同负责的记录保留完整费用，人员视图之间不可相加。
      </p>
    </SectionCard>
    <SectionCard
      title="费用对比"
      subtitle="点击图形查看对应明细。费用与数量分别使用左右坐标轴，单位费用仅比较相同条件。"
    >
      <SegmentedControl
        v-model="mode"
        aria-label="费用数量对比维度"
        :options="[
          { label: '费用与数量', value: 'groups' },
          { label: '单位费用', value: 'units' },
          ...(!owner ? [{ label: '月度变化', value: 'months' }] : [])
        ]"
      />
      <div
        v-if="mode === 'months' && (data?.trend.length || 0) < 2"
        class="month-empty"
      >
        <strong>暂无跨月对比</strong>
        <p>
          当前仅有
          {{ data?.trend.length || 0 }} 个月的有效数据，导入更多月份后展示变化。
        </p>
        <p v-for="item in data?.trend" :key="item.month">
          {{ item.month }} · 费用 {{ money(item.amount) }} 元 · 数量
          {{
            item.quantity == null
              ? "未提供"
              : Number(item.quantity).toLocaleString("zh-CN")
          }}
        </p>
      </div>
      <div
        v-show="
          mode === 'groups' ||
          (mode === 'months' && (data?.trend.length || 0) >= 2)
        "
        ref="comparison"
        class="insight-chart"
        role="img"
        aria-label="费用与数量对比图"
      />
      <div
        v-show="mode === 'units'"
        ref="units"
        class="insight-chart"
        role="img"
        aria-label="同条件单位费用对比图"
      />
      <p class="insight-note">
        {{
          mode === "months"
            ? data?.scopeNote || "月度采用原核算表口径，不随负责人筛选变化。"
            : "采用当前人员和组别筛选；费用与数量展示前8项，单位费用展示前12项。数量在悬浮提示中查看。"
        }}
      </p>
    </SectionCard>
    <el-collapse v-if="!owner">
      <el-collapse-item
        :title="`待核对事项与口径说明（${data?.suggestions.length || 0}）`"
        name="notes"
      >
        <el-alert
          v-for="warning in data?.warnings"
          :key="warning"
          :title="warning"
          type="warning"
          :closable="false"
        />
        <div
          v-for="(item, i) in data?.suggestions"
          :key="i"
          class="insight-suggestion"
        >
          <div>
            <strong>{{ item.title }}</strong>
            <p>{{ item.basis }}</p>
            <p class="insight-note">建议：{{ item.action }}</p>
          </div>
          <el-button class="studio-ghost" @click="emit('drill', item.drill)"
            >查看对应明细</el-button
          >
        </div>
        <p class="insight-note">{{ data?.note }}</p>
        <p class="insight-note">
          负责人空白按数据库组别补充，多人名单全部保留；代表当前组别负责人，不代替历史经办人。原文件负责人不变。
        </p>
      </el-collapse-item>
    </el-collapse>
  </div>
</template>
<style scoped>
.fee-insights {
  display: grid;
  gap: 16px;
  min-width: 0;
}
.insight-controls {
  display: flex;
  gap: 12px;
  flex-wrap: wrap;
}
.insight-controls > .el-select {
  width: 180px;
}
.condition-line {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-top: 12px;
  font-size: var(--text-reading);
}
.condition-line > .el-select {
  width: min(100%, 660px);
}
.condition-line > span {
  flex-shrink: 0;
}
.insight-chart {
  height: 400px;
  width: 100%;
  min-width: 0;
}
.insight-note {
  color: var(--ink-muted);
  font-size: var(--text-reading);
  line-height: 1.7;
}
.insight-pagination {
  margin-top: 16px;
}
.month-empty {
  padding: 32px 16px;
  font-size: var(--text-reading);
  color: var(--ink-muted);
}
.insight-suggestion {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding: 16px;
  border-bottom: 1px solid var(--line);
  font-size: var(--text-base);
}
@media (max-width: 700px) {
  .insight-suggestion {
    align-items: flex-start;
    flex-direction: column;
  }
  .condition-line {
    align-items: flex-start;
    flex-direction: column;
  }
}
</style>
