<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { getShop, listShops, type Shop } from "@/api/store-lifecycle";
import { errorText } from "./shared";
const props = defineProps<{ stage?: string; disabled?: boolean }>();
const model = defineModel<string>({ default: "" });
const emit = defineEmits<{ select: [shop: Shop] }>();
const items = ref<Shop[]>([]);
const selected = ref<Shop>();
const loading = ref(false);
const error = ref("");
let sequence = 0;
const groups = computed(() => {
  const all =
    selected.value && !items.value.some(x => x.id === selected.value.id)
      ? [selected.value, ...items.value]
      : items.value;
  const groups = new Map<string, Shop[]>();
  all.forEach(x => {
    const key = x.marketplace_label || "站点待核";
    groups.set(key, [...(groups.get(key) || []), x]);
  });
  return [...groups].map(([name, shops]) => ({ name, shops }));
});
async function search(q = "") {
  const seq = ++sequence;
  loading.value = true;
  error.value = "";
  try {
    const result = await listShops({
      q,
      stage: props.stage || undefined,
      page: 1,
      size: 50
    });
    if (seq === sequence) items.value = result.items;
  } catch (e) {
    if (seq === sequence) {
      items.value = [];
      error.value = errorText(e);
    }
  } finally {
    if (seq === sequence) loading.value = false;
  }
}
function select(id: string) {
  const shop = items.value.find(x => x.id === id) || selected.value;
  if (shop && shop.id === id) {
    selected.value = shop;
    emit("select", shop);
  }
}
watch(
  model,
  async id => {
    if (!id) {
      selected.value = undefined;
      return;
    }
    const existing = items.value.find(x => x.id === id);
    if (existing) {
      selected.value = existing;
      return;
    }
    try {
      const shop = await getShop(id);
      if (model.value === id) selected.value = shop;
    } catch {
      if (model.value === id) selected.value = undefined;
    }
  },
  { immediate: true }
);
watch(
  () => props.stage,
  () => search()
);
onMounted(() => search());
</script>
<template>
  <div class="sl-picker">
    <el-select
      v-model="model"
      filterable
      remote
      clearable
      :remote-method="search"
      :loading="loading"
      :disabled="disabled"
      placeholder="选择授权店铺，可输入店名搜索"
      aria-label="选择店铺"
      @change="select"
    >
      <el-option-group
        v-for="group in groups"
        :key="group.name"
        :label="`${group.name} (${group.shops.length})`"
      >
        <el-option
          v-for="shop in group.shops"
          :key="shop.id"
          :value="shop.id"
          :label="shop.name"
        />
      </el-option-group>
    </el-select>
    <span v-if="error" class="sl-error" role="alert">{{ error }}</span>
  </div>
</template>
