<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from "vue";
import { listUrgencyPeople, type UrgencyPerson } from "@/api/warehouse-urgency";
import NoticeBar from "@/components/portal/NoticeBar.vue";

defineProps<{ disabled?: boolean }>();
const model = defineModel<number | null>({ default: null });
const rows = ref<UrgencyPerson[]>([]);
const chosen = ref<UrgencyPerson | null>(null);
const options = computed(() =>
  chosen.value && !rows.value.some(p => p.id === chosen.value.id)
    ? [chosen.value, ...rows.value]
    : rows.value
);
const loading = ref(false),
  error = ref(""),
  query = ref(""),
  offset = ref(0),
  more = ref(false);
let generation = 0;
function label(p: UrgencyPerson) {
  return `${p.name} · 待接手 ${p.pending} / 已接手 ${p.accepted}${p.feishu_ok === false ? " · 未绑定飞书" : p.feishu_ok === null ? " · 飞书绑定待核" : ""}`;
}
async function load(q = query.value) {
  if (q !== query.value) offset.value = 0;
  query.value = q;
  const ticket = ++generation;
  loading.value = true;
  error.value = "";
  try {
    const result = await listUrgencyPeople(q, offset.value);
    if (ticket !== generation) return;
    rows.value = result.rows;
    more.value = result.has_more;
  } catch (e: any) {
    if (ticket === generation)
      error.value =
        e?.response?.data?.detail || e?.message || "候选读取失败，请重试";
  } finally {
    if (ticket === generation) loading.value = false;
  }
}
function changed(id: number | null) {
  chosen.value = rows.value.find(p => p.id === id) || null;
}
onMounted(() => load());
onBeforeUnmount(() => ++generation);
</script>
<template>
  <div class="urgency-assignee-select">
    <el-select
      v-model="model"
      :disabled="disabled"
      :loading="loading"
      filterable
      remote
      clearable
      :remote-method="load"
      placeholder="暂不安排；也可搜索姓名或账号"
      @change="changed"
    >
      <el-option
        v-for="person in options"
        :key="person.id"
        :value="person.id"
        :label="label(person)"
      />
    </el-select>
    <NoticeBar v-if="error" tone="danger" :description="error"
      ><template #actions
        ><el-button text :disabled="disabled || loading" @click="load()"
          >重试</el-button
        ></template
      ></NoticeBar
    >
    <div v-if="offset || more" class="assignee-pages">
      <el-button
        text
        :disabled="disabled || loading || !offset"
        @click="
          offset = Math.max(0, offset - 50);
          load();
        "
        >上一页</el-button
      >
      <el-button
        text
        :disabled="disabled || loading || !more"
        @click="
          offset += 50;
          load();
        "
        >下一页</el-button
      >
    </div>
    <p>
      工作量按仍在跟进的加急条数计算；暂不安排会保留为“待安排”，本次不群发。
    </p>
  </div>
</template>
<style scoped>
.urgency-assignee-select {
  width: 100%;
  font-size: var(--text-reading);
}

.urgency-assignee-select p {
  margin: 8px 0 0;
  line-height: 1.6;
  color: var(--ink-muted);
}

.assignee-pages {
  display: flex;
  gap: 8px;
}
</style>
