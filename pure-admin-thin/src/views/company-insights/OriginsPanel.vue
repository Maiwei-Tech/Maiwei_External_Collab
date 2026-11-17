<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from "vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import {
  fetchOrigins,
  type Origins,
  type OriginFamily
} from "@/api/company-insights";

const props = defineProps<{
  scope: { business: string; site: string; team: string };
  siteLabels: Record<string, string>;
}>();
defineEmits<{ inspect: [sku: string] }>();
const data = ref<Origins | null>(null);
const loading = ref(false);
const error = ref("");
const familyId = ref("storage");
const query = ref("");
const contextSite = ref("");
let requestId = 0;
const families = computed(
  () =>
    data.value?.families.filter(family =>
      `${family.category} ${family.seed} ${family.job}`.includes(
        query.value.trim()
      )
    ) ?? []
);
const selected = computed(
  () =>
    families.value.find(family => family.id === familyId.value) ??
    families.value[0]
);
const context = computed(() =>
  selected.value?.contexts.find(item => item.site === contextSite.value)
);
function chooseFamily(family: OriginFamily) {
  familyId.value = family.id;
}
async function load() {
  const request = ++requestId;
  loading.value = true;
  data.value = null;
  error.value = "";
  try {
    const result = await fetchOrigins(props.scope);
    if (request !== requestId) return;
    data.value = result;
    contextSite.value = result.families[0]?.contexts[0]?.site ?? "";
  } catch {
    if (request === requestId)
      error.value = "原点货盘读取失败，请重试；未保留旧模式的SKU和数量。";
  } finally {
    if (request === requestId) loading.value = false;
  }
}
watch(() => props.scope, load, { immediate: true });
onBeforeUnmount(() => {
  ++requestId;
});
</script>

<template>
  <SectionCard
    title="原点产品探索 · 从需求出发拓展非电类目"
    subtitle="多个独立起点：代表产品 → 用户需求 → 产品价值 → 延伸方向。既看现有基础，也看新类目。"
  >
    <NoticeBar
      tone="info"
      title="研究假设，待验证"
      description="种子示例均为非电产品。需求切片以种子为例；相关SKU来自可见货盘的标题匹配，可能包含组合品配件，不等于类目归属、爆款或市场需求已验证。"
    />
    <EmptyState v-if="error" title="原点货盘读取失败" :description="error">
      <el-button @click="load">重试原点货盘</el-button>
    </EmptyState>
    <div v-else v-loading="loading" class="origin-content">
      <p class="note" v-if="data">
        本次核对 {{ data.catalogProducts }} 个已绑定SKU；显式电气词排除
        {{ data.screenedOut }} 个。 {{ data.asOf }} ·
        沿用页头精铺/铺货、站点与小组范围。
      </p>
      <NoticeBar
        v-if="data?.truncated"
        tone="warning"
        title="货盘超过本次20000条链接上限，仅展示样本线索；数量不可当全公司总数。"
      />
      <div class="origin-layout" v-if="data">
        <div class="origin-directory">
          <el-input
            v-model="query"
            placeholder="搜索类目、种子产品或需求"
            aria-label="搜索原点方向"
            clearable
          />
          <el-select
            class="origin-mobile-picker"
            :model-value="selected?.id"
            aria-label="选择原点方向"
            @change="id => (familyId = id)"
          >
            <el-option
              v-for="family in families"
              :key="family.id"
              :value="family.id"
              :label="`${family.category} · ${family.matchedProducts}个SKU线索`"
            />
          </el-select>
          <el-table
            :data="families"
            row-key="id"
            class="studio-table origin-desktop-directory"
            highlight-current-row
            :current-row-key="selected?.id"
            empty-text="未找到研究方向"
            @row-click="chooseFamily"
          >
            <el-table-column label="研究方向" min-width="150">
              <template #default="{ row }"
                ><el-button link @click="chooseFamily(row)">{{
                  row.category
                }}</el-button></template
              >
            </el-table-column>
            <el-table-column label="SKU线索" width="100">
              <template #default="{ row }"
                >{{ row.matchedProducts }} 个</template
              >
            </el-table-column>
          </el-table>
          <p class="note origin-desktop-directory">
            首批12个产品族；0表示当前范围未匹配。各族可能重叠，数量不可相加。点击方向查看切片。
          </p>
        </div>
        <article
          v-if="selected"
          class="origin-detail"
          :aria-label="`${selected.category}需求切片`"
        >
          <h3>{{ selected.category }} · {{ selected.seed }}</h3>
          <p class="note">{{ selected.status }}；以下为种子产品的需求假设。</p>
          <dl class="slices">
            <div>
              <dt>目标用户</dt>
              <dd>{{ selected.user }}</dd>
            </div>
            <div>
              <dt>发生场景</dt>
              <dd>{{ selected.scene }}</dd>
            </div>
            <div>
              <dt>用户要完成的事</dt>
              <dd>{{ selected.job }}</dd>
            </div>
            <div>
              <dt>现有痛点</dt>
              <dd>{{ selected.pain }}</dd>
            </div>
            <div class="wide">
              <dt>产品应提供的价值</dt>
              <dd>{{ selected.value }}</dd>
            </div>
          </dl>
          <h4>可以往哪里延伸</h4>
          <div
            v-for="item in selected.extensions"
            :key="item.product"
            class="extension"
          >
            <span class="relation">{{ item.relation }}</span>
            <div>
              <strong>{{ item.product }}</strong>
              <p>{{ item.reason }}</p>
            </div>
          </div>
          <p class="note">下一步核对：{{ selected.checks }}。</p>
          <p v-if="selected.references.length" class="note">
            外部形态参考：
            <a
              v-for="reference in selected.references"
              :key="reference.url"
              :href="reference.url"
              target="_blank"
              rel="noopener noreferrer"
              >{{ reference.title }}（{{ reference.reviewedOn }}）</a
            >
            仅证明产品形态存在，不是销量、需求或可复制利润的证据。
          </p>
          <h4>相关货盘线索 · 最多展示6个SKU</h4>
          <el-table
            :data="selected.anchors"
            class="studio-table"
            empty-text="当前范围未匹配，保留为新方向研究"
          >
            <el-table-column label="SKU / 品名" min-width="240">
              <template #default="{ row }">
                <el-button link @click="$emit('inspect', row.sku)"
                  >{{ row.sku }} · 查看跨店</el-button
                >
                <div class="product-name">{{ row.name }}</div>
                <div class="note">{{ row.powerStatus }}</div>
              </template>
            </el-table-column>
            <el-table-column prop="shops" label="可见店铺" width="95" />
          </el-table>
          <h4>目标市场与季节</h4>
          <p>{{ selected.season }}。</p>
          <el-select
            v-if="selected.contexts.length"
            v-model="contextSite"
            aria-label="原点目标市场"
          >
            <el-option
              v-for="item in selected.contexts"
              :key="item.site"
              :value="item.site"
              :label="siteLabels[item.site] ?? item.site"
            />
          </el-select>
          <p class="note" v-if="context">
            {{ context.hemisphere }} · {{ context.season }}。{{ context.note }}
          </p>
          <p class="note" v-if="!context?.events.length">
            当前已核对日历没有匹配节点；不能据此判断没有需求。开学、旅游和地方活动需另查。
          </p>
          <div
            v-for="event in context?.events ?? []"
            :key="event.title + event.date"
            class="context-event"
          >
            <strong>{{ event.title }} · {{ event.date }}</strong>
            <span
              >默认10天采购＋45天运输＋14天提前到仓：准备
              {{ event.prepareBy }}；{{ event.planningStatus }}。</span
            >
            <a :href="event.source" target="_blank" rel="noopener noreferrer"
              >日期依据</a
            >
          </div>
          <p class="note">
            以上默认情景仅供比较；需要调整时到“节日与备货”设置。不推算节日销量提升。
          </p>
          <h4>进入试销前补齐证据</h4>
          <ol class="notes">
            <li>用户：从目标国家评价/访谈验证任务、痛点和购买原因。</li>
            <li>
              市场：核对当地关键词、至少一个完整季节周期、价格与竞争，不只看热销榜。
            </li>
            <li>
              经营：核对非电规格、采购/物流成本、预计毛利、MOQ及退货风险。
            </li>
            <li>
              试销：小批量测试，记录销售机会与库存可用天数，再按毛利、退货和周转复盘。
            </li>
          </ol>
        </article>
      </div>
    </div>
    <details v-if="data" class="method-notes">
      <summary>方法与证据边界</summary>
      <ul class="notes">
        <li v-for="note in data.notes" :key="note">{{ note }}</li>
      </ul>
      <p>
        <a
          v-for="source in data.sources"
          :key="source.url"
          :href="source.url"
          target="_blank"
          rel="noopener noreferrer"
          >{{ source.title }}</a
        >
      </p>
    </details>
  </SectionCard>
</template>

<style scoped lang="scss">
.origin-content {
  min-height: 160px;
}
.origin-layout {
  display: grid;
  grid-template-columns: minmax(250px, 1fr) minmax(0, 2fr);
  gap: 24px;
  align-items: start;
}
.origin-directory,
.origin-detail {
  min-width: 0;
}
.origin-mobile-picker {
  display: none;
}
.origin-directory :deep(.el-table) {
  --el-table-row-hover-bg-color: var(--surface-sunken);
  --el-table-current-row-bg-color: color-mix(
    in srgb,
    var(--brand-600) 8%,
    var(--surface-panel)
  );
}
.origin-detail {
  border-left: 1px solid var(--line);
  padding-left: 24px;
  overflow-wrap: anywhere;
}
h3,
h4 {
  color: var(--ink-strong);
  font-weight: bold;
  margin: 18px 0 12px;
  font-size: var(--text-base);
}
h3 {
  margin-top: 0;
}
p,
dd,
.context-event,
.product-name {
  font-size: var(--text-reading);
  line-height: 1.7;
}
.note,
dt,
.notes {
  color: var(--ink-muted);
  font-size: var(--text-reading);
  line-height: 1.7;
}
.note {
  margin: 10px 0;
}
.slices {
  display: grid;
  grid-template-columns: 1fr 1fr;
  margin: 0;
}
.slices > div {
  padding: 12px 10px 12px 0;
  border-bottom: 1px solid var(--line);
}
.slices .wide {
  grid-column: 1 / -1;
}
dd {
  margin: 4px 0 0;
}
.extension {
  display: flex;
  gap: 12px;
  padding: 12px 0;
  border-bottom: 1px solid var(--line);
}
.extension p {
  margin: 4px 0 0;
}
.relation {
  flex-shrink: 0;
  color: var(--ink-muted);
  font-size: var(--text-reading);
}
.context-event {
  display: grid;
  gap: 4px;
  padding: 12px 0;
  border-bottom: 1px solid var(--line);
}
.notes {
  padding-left: 20px;
}
.method-notes {
  border-top: 1px solid var(--line);
  padding-top: 14px;
  margin-top: 20px;
  font-size: var(--text-reading);
}
summary {
  cursor: pointer;
}
a {
  color: var(--ink-body);
  text-decoration: underline;
  margin-right: 16px;
}
:deep(.el-table) {
  font-size: var(--text-reading);
}
@media (max-width: 1000px) {
  .origin-layout {
    grid-template-columns: 1fr;
  }
  .origin-detail {
    border-left: 0;
    padding-left: 0;
    border-top: 1px solid var(--line);
    padding-top: 20px;
  }
}
@media (max-width: 640px) {
  .origin-mobile-picker {
    display: block;
    width: 100%;
    margin-top: 12px;
  }
  .origin-desktop-directory {
    display: none;
  }
  .slices {
    grid-template-columns: 1fr;
  }
}
</style>
