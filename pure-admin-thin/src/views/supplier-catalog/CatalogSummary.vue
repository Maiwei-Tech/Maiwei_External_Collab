<script setup lang="ts">
import { onMounted, ref } from "vue";
import { useRouter } from "vue-router";
import SectionCard from "@/components/portal/SectionCard.vue";
import { catalogSummary, type CatalogSummary } from "@/api/supplier-catalog";
const router = useRouter();
const report = ref<CatalogSummary>();
const error = ref("");
onMounted(async () => {
  try {
    report.value = await catalogSummary();
  } catch {
    error.value = "供应商分类快照暂不可用，可进入分类库查看或构建。";
  }
});
</script>
<template>
  <SectionCard
    title="供应商分类与管理关联"
    subtitle="全仓、完整可用历史快照，独立于上方当前仓Top分析范围"
  >
    <template #extra
      ><el-button
        class="studio-ghost"
        @click="router.push('/supplier-catalog/index')"
        >查看全部供应商分类</el-button
      ></template
    >
    <p v-if="error" class="hint">{{ error }}</p>
    <template v-if="report">
      <p class="facts">
        供应商 {{ report.total.toLocaleString("zh-CN") }} 个 · 已有下单
        {{ report.summary.purchased.toLocaleString("zh-CN") }} 个 · 品类高置信度
        {{ report.summary.high_confidence.toLocaleString("zh-CN") }} 个 · 待核对
        {{ report.summary.needs_review.toLocaleString("zh-CN") }} 个
      </p>
      <p class="hint">
        按供应品类、合作活跃度、各币种采购金额ABC、品类集中度和议价/异常标签分类；可以查看具体产品及采购依据、档案阶梯价，下载分类结果和完整数据库。快照
        {{ report.metadata.generated_at }}。
      </p>
      <p v-if="report.metadata.management" class="hint">
        近90天单源
        {{ report.metadata.management.stats.recent_single_source }} 组；
        历史备选线索
        {{ report.metadata.management.stats.actions.history_backup || 0 }} 组，
        报价备选线索
        {{ report.metadata.management.stats.actions.quote_backup || 0 }} 组。
        各类线索可能重叠，均需准入与供货能力核查。
      </p>
    </template>
    <p v-else-if="!error" class="hint">读取供应商分类快照…</p>
  </SectionCard>
</template>
<style scoped>
.facts {
  font-size: var(--text-reading);
  line-height: 1.8;
  color: var(--ink-body);
}
.hint {
  font-size: var(--text-reading);
  line-height: 1.7;
  color: var(--ink-muted);
  margin-top: 8px;
}
</style>
