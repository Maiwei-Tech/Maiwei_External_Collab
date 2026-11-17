<script setup lang="ts">
import { onMounted, onActivated, onUnmounted, ref } from "vue";
import { emitter } from "@/utils/mitt";
import { useRouter } from "vue-router";
import { getMyDigitalTasks, type Demand } from "@/api/digital-work";
import { errorText } from "./constants";
const router = useRouter();
const items = ref<Demand[]>([]),
  total = ref(0),
  available = ref(false),
  loading = ref(false),
  error = ref("");
async function refresh() {
  if (loading.value) return;
  loading.value = true;
  error.value = "";
  try {
    const result = await getMyDigitalTasks({
      page_size: 8,
      unlinked_only: true
    });
    items.value = result.items;
    total.value = result.total;
    available.value = result.available;
  } catch (e) {
    error.value = errorText(e);
  } finally {
    loading.value = false;
  }
}
function open(id?: number) {
  void router.push({
    path: "/digital-work/index",
    query: id ? { view: "inbox", demand: String(id) } : { view: "inbox" }
  });
}
onMounted(refresh);
onActivated(refresh);
emitter.on("digitalWorkChanged", refresh);
onUnmounted(() => emitter.off("digitalWorkChanged", refresh));
</script>

<template>
  <section
    v-if="(available && total > 0) || error"
    v-loading="loading"
    class="digital-tasks"
    aria-label="数字化流程待办"
  >
    <header>
      <strong>存量流程待办 · {{ total }}</strong
      ><span>尚未接入下方统一列表的数字化任务</span
      ><el-button @click="refresh">刷新</el-button
      ><el-button @click="open()">查看全部</el-button>
    </header>
    <el-alert v-if="error" :title="error" type="error" :closable="false" />
    <p v-else-if="!items.length">暂无待你处理的数字化任务。</p>
    <ul v-else>
      <li v-for="item in items" :key="item.id">
        <div>
          <strong>{{ item.personal_task_stage || item.task_stage }}</strong
          ><span>DW-{{ item.id }} · {{ item.title }}</span
          ><small
            >{{ item.personal_task_action || item.task_action }} · 计划完成
            {{ item.due_date || "待安排" }}</small
          >
        </div>
        <el-button @click="open(item.id)">处理任务</el-button>
      </li>
    </ul>
    <p v-if="total > items.length">
      显示最近 {{ items.length }} 条，共
      {{ total }} 条，点击「查看全部」继续处理。
    </p>
  </section>
</template>

<style scoped lang="scss">
.digital-tasks {
  padding: 16px;
  margin-bottom: 20px;
  border-bottom: 1px solid var(--line);
  font: var(--text-base) var(--font-sans);
  color: var(--ink-body);
}
header {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px;
  span {
    flex: 1;
    min-width: 180px;
    color: var(--ink-muted);
  }
}
strong {
  color: var(--ink-strong);
}
ul {
  list-style: none;
  padding: 0;
  margin: 8px 0 0;
}
li {
  display: flex;
  gap: 16px;
  align-items: center;
  padding: 12px 0;
  border-top: 1px solid var(--line);
  div {
    display: grid;
    gap: 6px;
    min-width: 0;
    flex: 1;
  }
  span {
    overflow-wrap: anywhere;
  }
}
small,
p {
  color: var(--ink-muted);
  font-size: var(--text-base);
  line-height: 1.6;
}
</style>
