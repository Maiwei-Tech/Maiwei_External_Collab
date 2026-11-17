<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import {
  ArrowRight,
  Calendar,
  Clock,
  Download,
  Female,
  FirstAidKit,
  Grid,
  Male,
  Stopwatch,
  Trophy,
  User,
  UserFilled
} from "@element-plus/icons-vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import EventHero from "./EventHero.vue";
import "./glass.scss";
import {
  cancelTeam,
  createTournament,
  confirmTournamentRoster,
  exportTeams,
  getTournament,
  registerTeam,
  setRegistration,
  type Category,
  type Tournament
} from "@/api/badminton";
import { errorMessage, partnerProblem } from "./logic";
import BracketBoard from "./BracketBoard.vue";
import StaffSignup from "./StaffSignup.vue";
import PairingPanel from "./PairingPanel.vue";
import UnregisteredList from "./UnregisteredList.vue";
import EventPlan from "./EventPlan.vue";
import PhysicalDraw from "./PhysicalDraw.vue";
import MatchRules from "./MatchRules.vue";
import {
  PREVIOUS_GROUP_FORMAT,
  groupTeamSlot,
  isThreeTeamGroupFormat
} from "./group-stage";
import { staffRoles } from "./staff";
import type { StaffRole } from "@/api/badminton";
import {
  deadlineLabel,
  liveRegistration,
  matchDateLabel,
  remainingSeconds
} from "./timing";

defineOptions({ name: "BadmintonRegistration" });
const data = ref<Tournament>();
const finished = computed(() => data.value?.status === "finished");
const serverNow = ref(Number.NaN);
let clockAnchor = { server: Number.NaN, local: 0 };
function tick() {
  serverNow.value = clockAnchor.server + performance.now() - clockAnchor.local;
}
watch(
  () => data.value?.timing,
  timing => {
    clockAnchor = {
      server: Date.parse(timing?.server_time ?? ""),
      local: performance.now()
    };
    tick();
  },
  { flush: "sync" }
);
const secondsLeft = computed(() =>
  remainingSeconds(data.value?.timing?.registration_deadline, serverNow.value)
);
const deadlinePassed = computed(() => secondsLeft.value === 0);
const liveData = computed(() => liveRegistration(data.value, serverNow.value));
const registrationOpen = computed(() => !!liveData.value?.registration_open);
const loading = ref(false);
const busy = ref(false);
const error = ref("");
const tab = ref("registration");
const category = ref<Category>("mixed");
const signupKind = ref<"competition" | StaffRole>("competition");
const partnerId = ref<number>();
const requestId = ref(crypto.randomUUID());
const agreed = ref(false);
const search = ref("");
const teamCategory = ref("");
const editingResult = ref(false);
const editingDraw = ref(false);
const legacyDraw = computed(
  () => !!data.value?.draws?.some(d => !isThreeTeamGroupFormat(d.format))
);
const previousNumbering = computed(
  () => !!data.value?.draws?.some(d => d.format === PREVIOUS_GROUP_FORMAT)
);
const teamSlot = (id: number) =>
  data.value?.draws?.map(d => groupTeamSlot(d, id)).find(Boolean);
const participation = computed<Category | StaffRole>({
  get: () =>
    signupKind.value === "competition" ? category.value : signupKind.value,
  set: value => {
    if (value === "mixed" || value === "women") {
      signupKind.value = "competition";
      category.value = value;
    } else signupKind.value = value;
  }
});
const players = computed(() => data.value?.participants ?? []);
const teams = computed(() => liveData.value?.teams ?? []);
const self = computed(() =>
  players.value.find(p => p.id === data.value?.viewer_id)
);
const mine = computed(() =>
  teams.value.find(t => t.members.some(m => m.id === data.value?.viewer_id))
);
const myStaff = computed(() =>
  data.value?.staff?.find(s => s.user_id === data.value?.viewer_id)
);
const staffCount = (role: StaffRole) =>
  data.value?.staff?.filter(s => s.role === role).length ?? 0;
const partner = computed(() =>
  players.value.find(p => p.id === partnerId.value)
);
const mixed = computed(
  () => teams.value.filter(t => t.category === "mixed").length
);
const women = computed(
  () => teams.value.filter(t => t.category === "women").length
);
const choices = computed(() =>
  players.value
    .filter(p => p.id !== self.value?.id)
    .map(p => ({
      ...p,
      reason: partnerProblem(self.value, p, category.value)
    }))
);
const valid = computed(
  () =>
    registrationOpen.value &&
    !!partner.value &&
    !partnerProblem(self.value, partner.value, category.value) &&
    agreed.value
);
const visibleTeams = computed(() =>
  teams.value.filter(
    t =>
      (!teamCategory.value || t.category === teamCategory.value) &&
      (!search.value.trim() ||
        t.members.some(m => m.name.includes(search.value.trim())) ||
        String(t.id).includes(search.value.trim()))
  )
);
watch([category, partnerId], () => {
  requestId.value = crypto.randomUUID();
  agreed.value = false;
});

async function load() {
  if (loading.value) return;
  loading.value = true;
  error.value = "";
  try {
    const hadDraw = data.value?.draw_locked;
    const wasFinished = finished.value;
    data.value = await getTournament();
    if (finished.value && !wasFinished) tab.value = "results";
    else if (!finished.value && !hadDraw && data.value.draw_locked)
      tab.value = "bracket";
  } catch (e) {
    error.value = errorMessage(e);
  } finally {
    loading.value = false;
  }
}
async function initialise() {
  busy.value = true;
  try {
    data.value = await createTournament();
  } catch (e) {
    error.value = errorMessage(e);
  } finally {
    busy.value = false;
  }
}
async function submit() {
  if (!valid.value || busy.value || partnerId.value === undefined) return;
  busy.value = true;
  error.value = "";
  try {
    await registerTeam(category.value, partnerId.value, requestId.value);
    ElMessage.success("报名成功");
    partnerId.value = undefined;
    await load();
  } catch (e) {
    const message = errorMessage(e);
    await load();
    error.value = message;
  } finally {
    busy.value = false;
  }
}
async function cancel(id: number) {
  try {
    await ElMessageBox.confirm(
      "确认取消整支队伍的报名？双方名额都会释放。",
      "取消报名",
      {
        type: "warning",
        confirmButtonText: "确认取消",
        cancelButtonText: "保留报名"
      }
    );
  } catch {
    return;
  }
  busy.value = true;
  try {
    await cancelTeam(id);
    await load();
    ElMessage.success("已取消报名");
  } catch (e) {
    error.value = errorMessage(e);
    await refreshKeepingError();
  } finally {
    busy.value = false;
  }
}
async function refreshKeepingError() {
  const message = error.value;
  await load();
  error.value = message;
}
async function toggleRegistration() {
  if (data.value?.version === undefined) return;
  if (deadlinePassed.value) {
    tab.value = "draw";
    return;
  }
  const open = !registrationOpen.value && !deadlinePassed.value;
  try {
    await ElMessageBox.confirm(
      open
        ? "重新开放员工报名？"
        : "提前关闭报名？不会提前配搭档或抽签对手，截止时间前仍可重新开放。",
      open ? "开放报名" : "关闭报名",
      { confirmButtonText: "确认", cancelButtonText: "返回" }
    );
  } catch {
    return;
  }
  busy.value = true;
  try {
    data.value = await setRegistration(open, data.value.version);
    if (data.value.draw_locked) tab.value = "bracket";
  } catch (e) {
    error.value = errorMessage(e);
    await refreshKeepingError();
  } finally {
    busy.value = false;
  }
}
async function download() {
  busy.value = true;
  try {
    const blob = await exportTeams();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "迈为科技第一届羽毛球赛报名名单.csv";
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  } catch (e) {
    error.value = errorMessage(e);
  } finally {
    busy.value = false;
  }
}
async function confirmRoster() {
  if (
    busy.value ||
    data.value?.version === undefined ||
    !data.value.roster_confirmation?.can_confirm
  )
    return;
  busy.value = true;
  try {
    await ElMessageBox.confirm(
      `将已确认的 ${data.value.roster_confirmation.names.join("、")} 同步到本赛事男生名单。仅调整本赛事快照，不修改人事档案，也不会自动报名或拆散队伍。`,
      "同步已确认男生名单",
      { confirmButtonText: "确认同步", cancelButtonText: "返回" }
    );
    try {
      data.value = await confirmTournamentRoster(data.value.version);
      ElMessage.success("本赛事已确认名单已同步");
    } catch (e) {
      error.value = errorMessage(e);
      await refreshKeepingError();
    }
  } catch {
    /* Dialog dismissed. */
  } finally {
    busy.value = false;
  }
}
let poll: ReturnType<typeof setInterval>;
let clock: ReturnType<typeof setInterval>;
function syncOnVisible() {
  if (
    document.visibilityState === "visible" &&
    !busy.value &&
    !editingResult.value &&
    !editingDraw.value
  )
    load();
}
onMounted(() => {
  load();
  clock = setInterval(tick, 1000);
  document.addEventListener("visibilitychange", syncOnVisible);
  poll = setInterval(() => {
    if (
      document.visibilityState === "visible" &&
      !busy.value &&
      !editingResult.value &&
      !editingDraw.value &&
      data.value?.configured
    )
      load();
  }, 15000);
});
onUnmounted(() => {
  clearInterval(poll);
  clearInterval(clock);
  document.removeEventListener("visibilitychange", syncOnVisible);
});
</script>

<template>
  <main class="badminton-glass">
    <EventHero
      :timing="data?.timing"
      :configured="!!data?.configured"
      :finished="finished"
      :open="registrationOpen"
      :seconds-left="secondsLeft"
      :server-now="serverNow"
      :loading="loading"
      :busy="busy"
      @refresh="load"
    />
    <div id="badminton-content" class="event-content">
      <el-alert
        v-if="error"
        :title="error"
        type="error"
        :closable="false"
        show-icon
        class="status-message"
      />
      <div v-if="loading && !data" class="loading-state" role="status">
        正在加载赛事信息…
      </div>
      <EmptyState
        v-else-if="data && !data.configured"
        icon="ri/team-line"
        title="赛事尚未开放"
        description="管理员完成赛事初始化后开放报名。"
      >
        <el-button
          v-if="data.can_manage"
          type="primary"
          :loading="busy"
          @click="initialise"
          >创建第一届赛事</el-button
        >
      </EmptyState>

      <template v-if="data?.configured">
        <div class="event-summary" aria-label="赛事概况">
          <span class="summary-label">{{
            finished ? "圆满结束" : "球场见"
          }}</span>
          <span v-if="finished">女双、混双前三名已公布</span>
          <span v-if="!finished"
            >混双 <b>{{ mixed }}</b> 队</span
          >
          <span v-if="!finished"
            >女双 <b>{{ women }}</b> 队</span
          >
          <span v-if="!finished"
            >参赛 <b>{{ teams.length * 2 }}</b> 人</span
          >
          <span v-if="!finished && (mine || myStaff)" class="my-signup-label"
            ><el-icon><UserFilled /></el-icon>已报名 ·
            {{
              mine
                ? mine.category === "mixed"
                  ? "混双"
                  : "女双"
                : myStaff
                  ? staffRoles[myStaff.role].title
                  : ""
            }}</span
          >
        </div>
        <div v-if="data.can_manage && !finished" class="admin-bar">
          <span>赛事管理</span>
          <el-tag v-if="data.draw_locked" type="info"
            >签位已固定 · 名单已锁定</el-tag
          >
          <el-button
            v-else
            :disabled="
              busy ||
              loading ||
              !!error ||
              (deadlinePassed && data.pairing?.state !== 'completed')
            "
            @click="toggleRegistration"
            >{{
              deadlinePassed
                ? "现场抽签登记"
                : registrationOpen
                  ? "关闭报名"
                  : "开放报名"
            }}</el-button
          >
          <el-button :icon="User" @click="tab = 'unregistered'"
            >未报名员工<span v-if="data.unregistered !== undefined">
              · {{ data.unregistered.length }} 人</span
            ></el-button
          >
          <el-button
            :icon="Download"
            :disabled="busy || loading"
            @click="download"
            >导出名单</el-button
          >
        </div>
        <el-alert
          v-if="data.can_manage && data.roster_confirmation?.needed"
          type="warning"
          :closable="false"
          :title="data.roster_confirmation.message"
          class="roster-confirmation"
        >
          <el-button
            :disabled="busy || loading || !data.roster_confirmation.can_confirm"
            @click="confirmRoster"
            >同步已确认男生名单（{{
              data.roster_confirmation.names.join("、")
            }}）</el-button
          >
        </el-alert>
        <PairingPanel
          v-if="!finished && deadlinePassed && data.pairing"
          :data="data"
          :disabled="busy || loading || !!error"
          @updated="data = $event"
          @busy="busy = $event"
        />
        <el-tabs
          v-model="tab"
          class="event-tabs"
          :class="{ 'is-finished': finished }"
        >
          <el-tab-pane v-if="finished" label="赛事结果" name="results">
            <section class="event-results" aria-label="最终获奖名单">
              <div class="section-title">
                <h2>获奖名单</h2>
                <span>组织者确认</span>
              </div>
              <p class="results-note">
                报名、抽签及赛果录入通道已关闭。感谢所有参赛选手、裁判和后勤同事的参与。
              </p>
              <div class="podium-grid">
                <section
                  v-for="event in ['women', 'mixed'] as const"
                  :key="event"
                  class="podium-category"
                  :aria-label="
                    event === 'women' ? '女双获奖名单' : '混双获奖名单'
                  "
                >
                  <h3>{{ event === "women" ? "女双" : "混双" }}</h3>
                  <ol>
                    <li
                      v-for="entry in data.completion?.podium[event] ?? []"
                      :key="entry.rank"
                    >
                      <strong>{{
                        ["冠军", "亚军", "季军"][entry.rank - 1]
                      }}</strong>
                      <span>{{
                        entry.members.map(member => member.name).join("、")
                      }}</span>
                    </li>
                  </ol>
                </section>
              </div>
            </section>
          </el-tab-pane>
          <el-tab-pane v-if="!finished" label="我要报名" name="registration">
            <div class="registration-layout">
              <section class="registration-main">
                <div class="section-title">
                  <h2>选择你的参与方式</h2>
                  <span>每人限报一项</span>
                </div>
                <div
                  class="participation-options"
                  role="radiogroup"
                  aria-label="报名项目或岗位"
                >
                  <label
                    class="participation-option"
                    :class="{ selected: participation === 'mixed' }"
                  >
                    <input
                      v-model="participation"
                      type="radio"
                      value="mixed"
                      :disabled="busy"
                      name="participation"
                    />
                    <el-icon class="role-icon"><Male /></el-icon
                    ><strong>混双</strong><span>一男一女</span>
                  </label>
                  <label
                    class="participation-option"
                    :class="{
                      selected: participation === 'women',
                      unavailable: self?.sex === 'male'
                    }"
                  >
                    <input
                      v-model="participation"
                      type="radio"
                      value="women"
                      :disabled="busy || self?.sex === 'male'"
                      name="participation"
                    />
                    <el-icon class="role-icon"><Female /></el-icon
                    ><strong>女双</strong
                    ><span>{{
                      self?.sex === "male" ? "仅限女生" : "两名女生"
                    }}</span>
                  </label>
                  <label
                    v-for="role in ['logistics', 'referee'] as const"
                    :key="role"
                    class="participation-option"
                    :class="{ selected: participation === role }"
                  >
                    <input
                      v-model="participation"
                      type="radio"
                      :value="role"
                      :disabled="busy"
                      name="participation"
                    />
                    <el-icon class="role-icon"
                      ><FirstAidKit v-if="role === 'logistics'" /><Stopwatch
                        v-else /></el-icon
                    ><strong>{{ staffRoles[role].title }}</strong>
                    <span
                      >{{ staffCount(role) }}/{{
                        data.staff_capacities?.[role] ?? "-"
                      }}
                      人
                      <small
                        v-if="
                          data.staff_capacities?.[role] !== undefined &&
                          staffCount(role) >= data.staff_capacities[role]
                        "
                        >已满</small
                      ></span
                    >
                  </label>
                </div>
                <p class="participation-note">
                  自由选择搭档；参赛与工作人员不可兼任，岗位报满即止。
                </p>
                <StaffSignup
                  v-if="signupKind !== 'competition'"
                  :role="signupKind"
                  :data="liveData!"
                  :disabled="busy || loading || !!error"
                  @updated="data = $event"
                  @busy="busy = $event"
                />
                <div v-else class="competition-signup">
                  <div class="section-title">
                    <h3>组队报名</h3>
                    <span>{{
                      category === "mixed" ? "混合双打" : "女子双打"
                    }}</span>
                  </div>
                  <div v-if="myStaff" class="my-team">
                    <h3>已报名{{ staffRoles[myStaff.role].title }}</h3>
                    <p>工作人员不能兼任参赛，也不能被选为搭档。</p>
                    <el-button @click="signupKind = myStaff.role"
                      >查看我的岗位报名</el-button
                    >
                  </div>
                  <div v-else-if="mine" class="my-team">
                    <el-icon class="success-icon"><Trophy /></el-icon>
                    <h3>
                      已报名{{ mine.category === "mixed" ? "混双" : "女双" }}
                    </h3>
                    <div class="pair-names">
                      {{ mine.members.map(p => p.name).join(" / ") }}
                    </div>
                    <p>
                      {{
                        teamSlot(mine.id)
                          ? `固定队号 ${teamSlot(mine.id)}`
                          : `报名编号 ${mine.id}`
                      }}
                    </p>
                    <el-tag v-if="mine.source === 'automatic'" type="info"
                      >系统随机分配</el-tag
                    >
                    <el-button
                      :icon="ArrowRight"
                      type="primary"
                      @click="tab = 'bracket'"
                      >查看我的对阵</el-button
                    >
                    <el-button
                      v-if="mine.can_cancel"
                      type="danger"
                      plain
                      :disabled="busy || loading"
                      @click="cancel(mine.id)"
                      >取消本队报名</el-button
                    >
                  </div>
                  <EmptyState
                    v-else-if="!registrationOpen"
                    icon="ri/team-line"
                    :title="deadlinePassed ? '报名已截止' : '报名已关闭'"
                    description="请等待管理员公布对阵与赛程。"
                  />
                  <EmptyState
                    v-else-if="!self"
                    icon="ri/team-line"
                    title="当前账号不在员工名单中"
                    description="请联系管理员核对在职状态及部门。"
                  />
                  <el-form
                    v-else
                    label-position="top"
                    class="registration-form"
                    :disabled="busy || loading || !!error"
                    @submit.prevent="submit"
                  >
                    <el-form-item label="队员一 · 我">
                      <div class="player-line">
                        <el-icon><User /></el-icon
                        ><strong>{{ self.name }}</strong
                        ><span>{{ self.sex === "male" ? "男" : "女" }}</span>
                      </div>
                    </el-form-item>
                    <el-form-item label="队员二 · 搭档" required>
                      <el-select
                        v-model="partnerId"
                        placeholder="选择搭档"
                        aria-label="选择搭档"
                        popper-class="badminton-partner-menu"
                        filterable
                        clearable
                        size="large"
                      >
                        <el-option
                          v-for="p in choices"
                          :key="p.id"
                          :value="p.id"
                          :label="`${p.name} · ${p.sex === 'male' ? '男' : '女'}`"
                          :disabled="!!p.reason"
                        >
                          <span
                            >{{ p.name }} ·
                            {{ p.sex === "male" ? "男" : "女" }}</span
                          ><span class="option-note">{{ p.reason }}</span>
                        </el-option>
                      </el-select>
                    </el-form-item>
                    <el-checkbox v-model="agreed" class="agreement"
                      >我已与搭档确认参赛，双方仅报一个项目且不兼任后勤或小裁判</el-checkbox
                    >
                    <el-button
                      type="primary"
                      size="large"
                      native-type="submit"
                      :disabled="!valid"
                      :loading="busy"
                      class="submit-button"
                      >确认组队报名<el-icon><ArrowRight /></el-icon
                    ></el-button>
                  </el-form>
                </div>
              </section>
              <aside class="event-rules">
                <h2>赛事日程</h2>
                <ol class="event-timeline">
                  <li>
                    <span class="timeline-icon"
                      ><el-icon><Calendar /></el-icon
                    ></span>
                    <div>
                      <strong>报名截止</strong>
                      <p>
                        {{
                          data.timing
                            ? deadlineLabel(data.timing.registration_deadline)
                            : "时间待公布"
                        }}
                      </p>
                    </div>
                  </li>
                  <li>
                    <span class="timeline-icon"
                      ><el-icon><User /></el-icon
                    ></span>
                    <div>
                      <strong>搭档补配与现场抽签</strong>
                      <p>
                        截止后补配未报名员工，已组队不变；每队现场抽取一个固定队号，复核后发布。
                      </p>
                    </div>
                  </li>
                  <li>
                    <span class="timeline-icon"
                      ><el-icon><Trophy /></el-icon
                    ></span>
                    <div>
                      <strong
                        >{{
                          data.timing
                            ? matchDateLabel(data.timing.match_date)
                            : "日期待公布"
                        }}
                        · 比赛日（暂定）</strong
                      >
                      <p>请预留完整下午，具体时间与地点另行通知。</p>
                    </div>
                  </li>
                </ol>
                <MatchRules
                  v-if="legacyDraw"
                  legacy
                  :group-format="
                    data.draws?.find(d => !isThreeTeamGroupFormat(d.format))
                      ?.format
                  "
                />
                <div
                  v-else
                  class="scoring-overview"
                  aria-label="各轮比赛得分规则"
                >
                  <span><b>11</b>小组赛</span><span><b>15</b>八强赛</span
                  ><span><b>15</b>半决赛</span><span><b>21</b>总决赛</span>
                </div>
                <p v-if="!legacyDraw" class="scoring-note">
                  每组3队各打两场；混双前两名、女双六个第一和最佳两个第二进八强。季军15分，决赛21
                  分三局两胜，其余单局；决赛20平后领先2分，30分封顶。
                </p>
                <p v-if="!legacyDraw" class="scoring-note">
                  <template v-if="previousNumbering"
                    >旧签表保留女双A–F六组、混双A–D四组，报队号须带项目。</template
                  >
                  <template v-else
                    >混双A–D四组、女双E–J六组，全场30个队号不重复。</template
                  >
                  每组三队，共 46 场。
                  <el-button text type="primary" @click="tab = 'plan'"
                    >规则、裁判指引与打印</el-button
                  >
                </p>
                <div class="court-notes">
                  <span
                    ><el-icon><Grid /></el-icon>4 比赛场地＋第 5 片热身</span
                  ><span
                    ><el-icon><Clock /></el-icon>场间至少休息 15 分钟</span
                  >
                </div>
                <details class="registration-notice">
                  <summary>完整报名须知与赛制</summary>
                  <dl>
                    <dt>搭档与对手</dt>
                    <dd>
                      截止前自由选择搭档报名，已经报名的队伍不变。截止后，尚未报名参赛、后勤或小裁判的在职员工参与随机补配：男生与女生配混双，剩余女生两两配女双。人数不齐由管理员先协调，配齐后再抽签对手。
                    </dd>
                    <dt>混双</dt>
                    <dd>1 名男生 + 1 名女生</dd>
                    <dt>女双</dt>
                    <dd>2 名女生</dd>
                    <dt>报名限制</dt>
                    <dd>
                      每人限报一项，仅可加入一支队伍，不可跨项目重复报名；双方均不得兼任后勤或小裁判。
                    </dd>
                    <dt>现场安排</dt>
                    <dd>
                      请预留完整下午，按通知签到候场；两个项目共用四片场地，每队两场之间至少休息
                      15 分钟。服从现场安排，报名截止后名单锁定。
                    </dd>
                    <dt>赛制</dt>
                    <dd v-if="!legacyDraw">
                      女双六组、混双四组，每组3队循环。小组11分；八强、半决赛、季军15分；总决赛
                      21 分三局两胜。
                    </dd>
                    <dd v-else>
                      已发布旧签表沿用原赛制和原队号，详见上方原赛事规则，不覆盖重抽。
                    </dd>
                    <dt>得分规则</dt>
                    <dd v-if="!legacyDraw">
                      按公司活动自定规则，每球得分，先到指定分数即胜，不加分。10
                      平、14平下一分赢；决赛20平领先2分、29平先到30分。11/15/21
                      分局分别在任一方先到 6/8/11
                      分时交换场地；总决赛每局中途和局间都换边。两项目淘汰阶段均无轮空。
                    </dd>
                    <dd v-else>
                      每球得分，按该场原签表所列目标分数与局数执行，到分即胜，不加分。
                    </dd>
                    <dt v-if="!legacyDraw">小组循环别混淆</dt>
                    <dd v-if="!legacyDraw">
                      输一场还要继续，打完本组全部对手才排名；A1
                      是固定队号，不是 A
                      组第一名。按场次编号检录，禁止赢家留场自行续赛。
                    </dd>
                    <dt>比赛时间 / 地点</dt>
                    <dd>
                      {{
                        data.timing
                          ? `${matchDateLabel(data.timing.match_date)}（暂定）`
                          : "日期待公布"
                      }}，具体开赛时间和地点另行通知。
                    </dd>
                  </dl>
                </details>
              </aside>
            </div>
          </el-tab-pane>
          <el-tab-pane
            :label="`${finished ? '参赛队伍' : '已报名队伍'} · ${teams.length}`"
            name="teams"
          >
            <div class="team-filters">
              <el-input
                v-model="search"
                placeholder="搜索姓名 / 队伍编号"
                clearable
                aria-label="搜索队伍"
              />
              <el-select
                v-model="teamCategory"
                aria-label="筛选项目"
                placeholder="全部项目"
                ><el-option value="" label="全部项目" /><el-option
                  value="mixed"
                  label="混双" /><el-option value="women" label="女双"
              /></el-select>
            </div>
            <el-table
              v-if="visibleTeams.length"
              :data="visibleTeams"
              row-key="id"
            >
              <el-table-column prop="id" label="队伍" width="80" />
              <el-table-column label="固定队号" width="100"
                ><template #default="{ row }">{{
                  teamSlot(row.id) ?? "待抽签"
                }}</template></el-table-column
              >
              <el-table-column label="项目" width="90"
                ><template #default="{ row }">{{
                  row.category === "mixed" ? "混双" : "女双"
                }}</template></el-table-column
              >
              <el-table-column label="队员" min-width="210"
                ><template #default="{ row }"
                  ><strong>{{
                    row.members.map(p => p.name).join(" / ")
                  }}</strong
                  ><el-tag
                    v-if="row.id === mine?.id"
                    size="small"
                    class="mine-tag"
                    >我的队伍</el-tag
                  ></template
                ></el-table-column
              >
              <el-table-column label="组队方式" min-width="145"
                ><template #default="{ row }">{{
                  row.source === "automatic"
                    ? "系统随机分配"
                    : row.source === "organizer_confirmed"
                      ? "组织者确认（来宾）"
                      : "自行选择搭档"
                }}</template></el-table-column
              >
              <el-table-column label="报名时间" min-width="165"
                ><template #default="{ row }">{{
                  row.created_at.slice(0, 16).replace("T", " ")
                }}</template></el-table-column
              >
              <el-table-column label="操作" width="100"
                ><template #default="{ row }"
                  ><el-button
                    v-if="row.can_cancel"
                    link
                    type="danger"
                    :disabled="busy || loading"
                    @click="cancel(row.id)"
                    >取消报名</el-button
                  ></template
                ></el-table-column
              >
            </el-table>
            <EmptyState v-else icon="ri/team-line" title="暂无符合条件的队伍" />
          </el-tab-pane>
          <el-tab-pane
            v-if="data.can_manage && !finished"
            :label="
              data.unregistered
                ? `未报名 · ${data.unregistered.length}`
                : '未报名'
            "
            name="unregistered"
          >
            <UnregisteredList
              :employees="data.unregistered"
              :loading="loading"
              @refresh="load"
            />
          </el-tab-pane>
          <el-tab-pane v-if="!finished" label="现场抽签" name="draw">
            <PhysicalDraw
              :data="data"
              :disabled="busy || loading || !!error"
              :deadline-passed="deadlinePassed"
              @updated="
                data = $event;
                tab = 'bracket';
              "
              @editing="editingDraw = $event"
              @refresh="load"
            />
          </el-tab-pane>
          <el-tab-pane v-if="!finished" label="规则与打印" name="plan" lazy>
            <EventPlan :data="data" />
          </el-tab-pane>
          <el-tab-pane v-if="!finished" label="小组赛与淘汰赛" name="bracket">
            <BracketBoard
              :data="data"
              :stale="!!error"
              @updated="data = $event"
              @refresh="load"
              @editing="editingResult = $event"
            />
          </el-tab-pane>
        </el-tabs>
      </template>
      <footer class="event-footer">
        <span>演示公司</span><span>迈开阔步，顺势而为</span>
      </footer>
    </div>
  </main>
</template>
