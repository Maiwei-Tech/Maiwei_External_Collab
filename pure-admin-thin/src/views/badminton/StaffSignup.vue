<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import {
  cancelStaff,
  getTournament,
  registerStaff,
  type StaffRole,
  type Tournament
} from "@/api/badminton";
import { errorMessage } from "./logic";
import { staffRoles } from "./staff";

const props = defineProps<{
  role: StaffRole;
  data: Tournament;
  disabled: boolean;
}>();
const emit = defineEmits<{ updated: [Tournament]; busy: [boolean] }>();
const agreed = ref(false);
const pending = ref(false);
const error = ref("");
const requestId = ref(crypto.randomUUID());
const details = computed(() => staffRoles[props.role]);
const members = computed(() =>
  (props.data.staff ?? []).filter(s => s.role === props.role)
);
const mine = computed(() =>
  props.data.staff?.find(s => s.user_id === props.data.viewer_id)
);
const player = computed(() =>
  props.data.participants?.find(p => p.id === props.data.viewer_id)
);
const capacity = computed(() => props.data.staff_capacities?.[props.role]);
const full = computed(
  () => capacity.value !== undefined && members.value.length >= capacity.value
);
const blocked = computed(() => {
  if (mine.value)
    return `你已报名${staffRoles[mine.value.role].title}，不可兼任其他岗位或参赛。`;
  if (player.value?.team_id) return "你已报名参赛，不可兼任后勤或小裁判。";
  if (!props.data.registration_open) return "报名已关闭，工作人员名单已锁定。";
  if (!player.value) return "当前账号不在在职员工名单中，请联系管理员核对。";
  if (capacity.value === undefined) return "岗位名额尚未加载，请刷新核对。";
  if (full.value)
    return `${details.value.title}已满 ${capacity.value} 人，本岗位报名截止。`;
  return "";
});
watch(
  () => props.role,
  () => {
    agreed.value = false;
    error.value = "";
    requestId.value = crypto.randomUUID();
  }
);

async function mutate(operation: () => Promise<unknown>, success: string) {
  if (pending.value || props.disabled) return;
  pending.value = true;
  emit("busy", true);
  error.value = "";
  try {
    await operation();
    emit("updated", await getTournament());
    agreed.value = false;
    requestId.value = crypto.randomUUID();
    ElMessage.success(success);
  } catch (e) {
    error.value = errorMessage(e);
    try {
      emit("updated", await getTournament());
    } catch {
      /* Keep the original uncertain result visible. */
    }
  } finally {
    pending.value = false;
    emit("busy", false);
  }
}
async function submit() {
  if (blocked.value || !agreed.value) return;
  await mutate(
    () => registerStaff(props.role, requestId.value, agreed.value),
    "岗位报名成功"
  );
}
async function cancel(id: number) {
  try {
    await ElMessageBox.confirm(
      "取消后会释放此岗位名额。确认取消？",
      "取消岗位报名",
      {
        confirmButtonText: "确认取消",
        cancelButtonText: "保留报名",
        type: "warning"
      }
    );
  } catch {
    return;
  }
  await mutate(() => cancelStaff(id), "已取消岗位报名");
}
</script>

<template>
  <section class="staff-signup">
    <header class="staff-heading">
      <h3>{{ details.title }}报名</h3>
      <el-tag :type="full ? 'warning' : 'info'">
        已报名 {{ members.length }} / {{ capacity ?? "待核对" }} 人
      </el-tag>
      <el-tag v-if="full" type="warning">已满员 · 报名截止</el-tag>
    </header>
    <p class="purpose">{{ details.purpose }}</p>
    <el-alert
      v-if="error"
      :title="error"
      type="error"
      :closable="false"
      show-icon
    />
    <div class="staff-layout">
      <div class="duties">
        <section
          v-for="section in details.duties"
          :key="section.stage"
          class="duty-section"
        >
          <h4>{{ section.stage }}</h4>
          <ul>
            <li v-for="task in section.tasks" :key="task">{{ task }}</li>
          </ul>
        </section>
      </div>
      <aside class="staff-notice">
        <h4>报名须知</h4>
        <ul>
          <li>
            后勤固定 8 人、小裁判固定 4
            人，分别计额，男女不限，先报先得，报满即止。
          </li>
          <li>
            未满员岗位最晚于统一报名截止时间关闭；截止前取消报名会释放名额，允许补报。
          </li>
          <li>
            参赛、后勤、小裁判三选一；不能作为他人搭档重复报名，也不能同时报两个岗位。
          </li>
          <li>
            须能全程参加当天下午的活动，按组织者通知提前集合；具体开赛时间、地点及分工另行公布，暂定比赛日期见上方赛事安排。
          </li>
          <li>
            报名期间可取消后重新选择；取消队伍会释放两位队员名额，须先与搭档沟通。报名结束后不得自行变更，确有变动请联系组织者。
          </li>
          <li>
            服从现场分工，有事及时告知组织者，不擅自离岗。遇到安全问题先报告，不进行超出自身能力的处置。
          </li>
        </ul>
        <p v-if="blocked" class="signup-state" role="status">{{ blocked }}</p>
        <form v-else @submit.prevent="submit">
          <p>
            报名人：<strong>{{ player?.name }}</strong>
          </p>
          <el-checkbox
            v-model="agreed"
            class="notice-checkbox"
            :disabled="disabled || pending"
          >
            我已阅读岗位职责和报名须知，确认能全程参与且不兼任其他身份
          </el-checkbox>
          <el-button
            type="primary"
            native-type="submit"
            :loading="pending"
            :disabled="disabled || !agreed"
          >
            确认报名{{ details.title }}
          </el-button>
        </form>
        <el-button
          v-if="mine?.can_cancel"
          type="danger"
          plain
          :disabled="disabled || pending"
          @click="cancel(mine.id)"
        >
          取消我的{{ staffRoles[mine.role].title }}报名
        </el-button>
      </aside>
    </div>
    <section class="staff-roster">
      <h4>{{ details.title }}名单 · {{ members.length }} 人</h4>
      <p v-if="!members.length">暂未有人报名</p>
      <div v-for="member in members" :key="member.id" class="staff-row">
        <strong>{{ member.name }}</strong>
        <el-tag
          v-if="member.user_id === data.viewer_id"
          type="success"
          size="small"
          >我</el-tag
        >
        <time>{{ member.created_at.slice(0, 16).replace("T", " ") }}</time>
        <el-button
          v-if="member.can_cancel && member.user_id !== data.viewer_id"
          link
          type="danger"
          :disabled="disabled || pending"
          @click="cancel(member.id)"
          >取消报名</el-button
        >
      </div>
    </section>
  </section>
</template>

<style scoped lang="scss">
.staff-signup {
  padding: 20px 0;
  font-size: var(--text-base);
  color: var(--ink-strong);
}
.staff-heading {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px;
}
h3 {
  font-size: var(--text-lg);
  margin: 0;
}
h4 {
  font-size: var(--text-base);
  margin: 0 0 12px;
  font-weight: 600;
}
.purpose {
  margin: 12px 0 24px;
  color: var(--ink-body);
  line-height: 1.7;
}
.staff-layout {
  display: grid;
  grid-template-columns: minmax(0, 1.3fr) minmax(0, 1fr);
  gap: 40px;
  margin-top: 20px;
}
.duty-section {
  padding: 16px 0;
  border-top: 1px solid var(--line);
}
ul {
  margin: 0;
  padding-left: 22px;
  color: var(--ink-body);
}
li {
  margin-bottom: 10px;
  line-height: 1.8;
  overflow-wrap: anywhere;
}
.staff-notice {
  border-left: 1px solid var(--line);
  padding-left: 28px;
  min-width: 0;
}
.signup-state {
  padding: 16px 0;
  line-height: 1.7;
  font-weight: 600;
}
form {
  border-top: 1px solid var(--line);
  margin-top: 20px;
  padding-top: 16px;
}
.notice-checkbox {
  height: auto;
  align-items: flex-start;
  margin: 12px 0 20px;
}
.notice-checkbox :deep(.el-checkbox__label) {
  white-space: normal;
  line-height: 1.7;
  font-size: var(--text-base);
}
.notice-checkbox :deep(.el-checkbox__input) {
  margin-top: 4px;
}
.staff-roster {
  margin-top: 32px;
  border-top: 1px solid var(--line);
  padding-top: 20px;
}
.staff-row {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  padding: 14px 0;
  border-bottom: 1px solid var(--line);
}
.staff-row time {
  margin-left: auto;
  color: var(--ink-muted);
}
@media (max-width: 760px) {
  .staff-layout {
    grid-template-columns: minmax(0, 1fr);
    gap: 20px;
  }
  .staff-notice {
    padding: 20px 0 0;
    border-left: 0;
    border-top: 1px solid var(--line);
  }
}
</style>
