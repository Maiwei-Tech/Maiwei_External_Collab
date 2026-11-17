<script setup lang="ts">
import { onMounted, ref } from "vue";
import { ElMessage } from "element-plus";
import { getWeeklySettings, setWeeklyJobEnabled } from "@/api/listing-weekly";
import {
  type SchedulerJobRow,
  type SchedulerSummary
} from "@/api/scheduler-admin";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import { formatTime, messageOf } from "./format";
const visible = defineModel<boolean>({ required: true });
const rows = ref<SchedulerJobRow[]>([]);
const scheduler = ref<SchedulerSummary>();
const loading = ref(false);
const busy = ref("");
const error = ref("");
async function load() {
  loading.value = true;
  try {
    const data = await getWeeklySettings();
    rows.value = data.jobs;
    scheduler.value = data.scheduler;
    error.value = "";
  } catch (e) {
    error.value = messageOf(e);
  } finally {
    loading.value = false;
  }
}
async function toggle(row: SchedulerJobRow, enabled: boolean) {
  busy.value = row.definition.job_id;
  try {
    await setWeeklyJobEnabled(row.definition.job_id, enabled);
    await load();
    ElMessage.success("任务开关已保存");
  } catch (e) {
    error.value = `${messageOf(e)}；请刷新核对开关状态。`;
  } finally {
    busy.value = "";
  }
}
function schedule(row: SchedulerJobRow) {
  const s = row.setting;
  if (s.trigger_type === "interval") return `每 ${s.interval_minutes} 分钟`;
  const day =
    (
      {
        mon: "周一",
        tue: "周二",
        wed: "周三",
        thu: "周四",
        fri: "周五",
        sat: "周六",
        sun: "周日"
      } as Record<string, string>
    )[s.cron_day_of_week || ""] ||
    s.cron_day_of_week ||
    "每天";
  return `${day} ${String(s.cron_hour ?? 0).padStart(2, "0")}:${String(s.cron_minute ?? 0).padStart(2, "0")}`;
}
onMounted(load);
</script>
<template>
  <el-drawer
    v-model="visible"
    title="周报任务配置"
    class="studio-drawer"
    size="min(760px, calc(100vw - 24px))"
    append-to-body
    :close-on-click-modal="!busy"
    :close-on-press-escape="!busy"
    :show-close="!busy"
  >
    <NoticeBar
      tone="info"
      title="周二发送，未齐先等，齐后只发一次"
      description="扫描和运营提醒开关共同控制后台缺数重试。单店试跑只执行管理员提交的请求，发送前必须确认预览。"
    />
    <NoticeBar v-if="error" tone="danger" :title="error" />
    <div class="settings-toolbar">
      <span v-if="scheduler" class="caption"
        >生产调度：{{
          scheduler.scheduler_alive ? "在线" : "未检测到有效心跳"
        }}
        · 时间为北京时间</span
      ><el-button
        class="studio-ghost"
        :loading="loading"
        :disabled="!!busy"
        @click="load"
        >刷新</el-button
      >
    </div>
    <div v-loading="loading" :inert="loading || !!error">
      <div v-for="row in rows" :key="row.definition.job_id" class="job-setting">
        <div class="setting-heading">
          <strong>{{ row.definition.name }}</strong
          ><el-switch
            :model-value="row.setting.enabled"
            :loading="busy === row.definition.job_id"
            :disabled="!!busy"
            :aria-label="`${row.definition.name}开关`"
            @change="value => toggle(row, Boolean(value))"
          />
        </div>
        <p>
          计划：{{ schedule(row) }} · 下次执行：{{
            formatTime(row.runtime.next_run_time || undefined)
          }}
        </p>
        <p class="caption">{{ row.definition.description }}</p>
      </div>
    </div>
    <p class="caption">
      店铺范围沿用「每日单量库存表」的启用清单；正式收件人读取店铺的实际负责运营，匹配正常飞书账号。团队名或无法唯一匹配的账号不会代发。
    </p>
    <template #footer>
      <router-link to="/amz-daily-sheet/index"
        ><el-button class="studio-ghost" :disabled="!!busy"
          >店铺清单</el-button
        ></router-link
      >
      <router-link to="/system/scheduler"
        ><el-button class="studio-ghost" :disabled="!!busy"
          >定时任务管理</el-button
        ></router-link
      >
      <el-button
        class="studio-primary"
        :disabled="!!busy"
        @click="visible = false"
        >完成</el-button
      >
    </template>
  </el-drawer>
</template>
<style scoped lang="scss">
.settings-toolbar,
.setting-heading {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
}
.settings-toolbar {
  margin: 20px 0;
}
.job-setting {
  padding: 16px 0;
  border-bottom: 1px solid var(--line);
  font-size: var(--text-base);
}
.job-setting p,
.caption {
  font-size: var(--text-reading);
  line-height: 1.7;
}
.caption {
  color: var(--ink-muted);
}
:deep(.el-drawer__footer) a {
  margin-right: 12px;
}
</style>
