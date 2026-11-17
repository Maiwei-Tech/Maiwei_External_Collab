<script setup lang="ts">
import ProductIdentity from "./ProductIdentity.vue";
import { ref, watch } from "vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import {
  advicePreview,
  type AdviceItem,
  type AdviceRun,
  type LinkedProduct
} from "@/api/purchase-negotiation";
const props = defineProps<{
  params: Record<string, string | number>;
  group: string;
  selected?: LinkedProduct;
}>();
defineEmits<{ open: [] }>();
const item = ref<AdviceItem>();
const run = ref<AdviceRun>();
const loading = ref(false);
const error = ref("");
let sequence = 0;
watch(
  () => [
    props.params,
    props.group,
    props.selected?.sku,
    props.selected?.currency
  ],
  async () => {
    const id = ++sequence;
    item.value = undefined;
    run.value = undefined;
    error.value = "";
    if (!props.selected || !props.params.start || !props.params.end) return;
    loading.value = true;
    try {
      const data = await advicePreview({
        ...props.params,
        group: props.group,
        sku: props.selected.sku,
        currency: props.selected.currency
      });
      if (id !== sequence) return;
      item.value = data.item || undefined;
      run.value = data.run || undefined;
    } catch {
      if (id === sequence)
        error.value = "方案摘要暂不可用，可到议价方案页查看生成状态。";
    } finally {
      if (id === sequence) loading.value = false;
    }
  },
  { immediate: true }
);
</script>
<template>
  <SectionCard
    title="所选商品议价建议"
    subtitle="结合采购规模、价格、供应关系与质量交付依据"
  >
    <template #extra
      ><el-button @click="$emit('open')">进入议价方案</el-button></template
    >
    <div v-loading="loading" class="preview-body">
      <template v-if="item">
        <ProductIdentity :product="item" link @open="$emit('open')" />
        <div class="preview-title">
          {{ item.ai_plan ? "AI综合建议" : "基础策略" }} ·
          {{ item.base.title }}
        </div>
        <p>
          {{
            item.playbook?.summary ||
            item.playbook?.brief ||
            item.ai_plan?.conclusion ||
            item.base.conclusion
          }}
        </p>
        <p class="hint">
          生成于
          {{
            run?.created_at
          }}；这是已保存版本，进入方案页重新取数后可核对变化。
        </p>
        <p v-if="item.playbook?.price_history" class="hint">
          历史价格：{{ item.playbook.price_history.text }}
        </p>
        <p class="hint">
          {{
            item.playbook?.angles[0]?.request ||
            item.base.constraints.slice(0, 2).join("；")
          }}
        </p>
      </template>
      <p v-else class="hint">
        {{
          error ||
          "当前商品与查询范围暂无已保存方案。进入议价方案后，可动态生成当前范围或指定商品的多维建议。"
        }}
      </p>
    </div>
  </SectionCard>
</template>
<style scoped>
.preview-body {
  min-height: 72px;
  color: var(--ink-body);
  font-size: var(--text-reading);
  line-height: 1.7;
}
.preview-title {
  color: var(--ink-strong);
  font-weight: 600;
}
.hint {
  color: var(--ink-muted);
  margin: 8px 0 0;
}
p {
  margin: 8px 0 0;
}
</style>
