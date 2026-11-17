<script setup lang="ts">
// 「在线考试 → 性格测评」页签。门户 token 体系(STYLE.md §3/§5.6)。
//
// 两块:①我的测评(入口 + 结果 + 历史) ②团队 16 型分布(仅组长 / 管理员)。
// 作答本身跳到 /mbti/take/:id 全屏页 —— 与候选人共用同一套页面和端点。
import { ref, computed, onMounted } from "vue";
import { useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import EmptyState from "@/components/portal/EmptyState.vue";
import {
  mbtiMyApi,
  saveSession,
  type MbtiAttemptBrief,
  type MbtiResult,
  type MbtiTeamDistribution
} from "@/api/mbti";
import {
  DIMENSIONS,
  POLES,
  typeMeta,
  letterNames,
  functionStack,
  bridges
} from "@/views/mbti/interpretation";
import { renderShareCard, shareCardFilename } from "@/views/mbti/shareCard";

defineOptions({ name: "MbtiPanel" });

const router = useRouter();

const loading = ref(false);
const starting = ref(false);
const attempts = ref<MbtiAttemptBrief[]>([]);
const current = ref<MbtiResult | null>(null);
const loadError = ref("");

const inProgress = computed(() =>
  attempts.value.find(a => a.status === "in_progress")
);
const submitted = computed(() =>
  attempts.value.filter(a => a.status === "submitted")
);
const meta = computed(() => typeMeta(current.value?.type_code));
const letters = computed(() => letterNames(current.value?.type_code));
// 功能栈由四字母确定性推导(见 interpretation.ts),不需要额外题目或数据
const stack = computed(() => functionStack(current.value?.type_code));
const bridgeRows = computed(() => bridges(current.value?.type_code));

// ---------- 我的测评 ----------
async function loadMine() {
  loading.value = true;
  loadError.value = "";
  try {
    attempts.value = await mbtiMyApi.listAttempts();
    const latest = submitted.value[0];
    current.value = latest ? await mbtiMyApi.result(latest.attempt_id) : null;
  } catch (e: any) {
    // 失败只说失败 —— 画空态等于替服务端断言「你没测过」
    loadError.value =
      e?.response?.data?.detail || e?.message || "加载测评记录失败";
  } finally {
    loading.value = false;
  }
}

async function openAttempt(row: MbtiAttemptBrief) {
  if (row.status === "in_progress") return goTake();
  try {
    current.value = await mbtiMyApi.result(row.attempt_id);
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || "加载结果失败");
  }
}

/** 开始或继续 —— 后端有未交卷的记录时会把它连同 token 一起回发,不会重复建。 */
async function goTake() {
  if (starting.value) return;
  starting.value = true;
  try {
    const res = await mbtiMyApi.start();
    // 全屏作答页只认 X-Mbti-Token(与候选人共用),所以先把会话落到 localStorage
    saveSession({ attempt_id: res.attempt_id, token: res.token });
    router.push(`/mbti/take/${res.attempt_id}`);
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || "开始测评失败");
  } finally {
    starting.value = false;
  }
}

// ---------- 导出长图(与结果页共用 shareCard 渲染器)----------
const exporting = ref(false);

async function exportImage() {
  if (!current.value || exporting.value) return;
  exporting.value = true;
  try {
    const blob = await renderShareCard(current.value);
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = shareCardFilename(current.value);
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 2000);
    ElMessage.success("长图已保存");
  } catch (e: any) {
    ElMessage.error(e?.message || "导出失败");
  } finally {
    exporting.value = false;
  }
}

// ---------- 团队分布 ----------
const team = ref<MbtiTeamDistribution | null>(null);
const teamError = ref("");
const teamVisible = computed(
  () => !!team.value && team.value.scope_kind !== "none"
);
const maxCount = computed(() =>
  team.value ? Math.max(1, ...team.value.types.map(t => t.count)) : 1
);

async function loadTeam() {
  try {
    team.value = await mbtiMyApi.teamDistribution();
    teamError.value = "";
  } catch (e: any) {
    // 403 = 没有「在线考试」菜单权限,属预期,不打扰用户;其它错误留提示
    if (e?.response?.status !== 403) {
      teamError.value = e?.response?.data?.detail || "加载团队分布失败";
    }
    team.value = null;
  }
}

/** 人数密度 → 整格染色强度(0 人不染色) */
function cellTint(count: number): Record<string, string> {
  if (!count) return {};
  const pct = Math.round((count / maxCount.value) * 26) + 6;
  return {
    background: `color-mix(in srgb, var(--brand-600) ${pct}%, transparent)`,
    borderColor: `color-mix(in srgb, var(--brand-600) 40%, var(--line))`
  };
}

function fmtDateTime(iso: string | null): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (isNaN(d.getTime())) return "—";
  const p = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}

function highPct(dim: (typeof DIMENSIONS)[number]): number {
  return current.value?.percentages[dim.high] ?? 50;
}
function pickedLetter(dim: (typeof DIMENSIONS)[number]) {
  return current.value?.letters[dim.dim] ?? dim.low;
}

onMounted(() => {
  loadMine();
  loadTeam();
});
</script>

<template>
  <div v-loading="loading" class="mp">
    <!-- ================= 我的测评 ================= -->
    <section class="mp-block">
      <div class="mp-block-head">
        <span>我的性格类型</span>
        <span class="mp-head-actions">
          <el-button
            v-if="current?.type_code"
            size="small"
            :loading="exporting"
            @click="exportImage"
          >
            导出长图
          </el-button>
          <el-button v-if="current || inProgress" size="small" @click="goTake">
            {{ inProgress ? "继续作答" : "重新测评" }}
          </el-button>
        </span>
      </div>

      <div v-if="loadError" class="mp-error">
        <span>{{ loadError }}</span>
        <button type="button" class="mp-retry" @click="loadMine">重试</button>
      </div>

      <EmptyState
        v-else-if="!loading && !current && !inProgress"
        icon="ri/compass-3-line"
        title="还没有做过性格测评"
        description="32 题、约 5 分钟,看看你在四个偏好维度上分别偏向哪一边"
      >
        <el-button type="primary" :loading="starting" @click="goTake">
          开始测评
        </el-button>
      </EmptyState>

      <div v-else-if="!current && inProgress" class="mp-resume">
        你有一次<strong>未完成</strong>的测评,答完 32 题即可看到结果。
        <el-button
          type="primary"
          size="small"
          :loading="starting"
          @click="goTake"
        >
          继续作答
        </el-button>
      </div>

      <!-- ---- 结果 ---- -->
      <template v-if="current">
        <div class="mp-type">
          <div class="type-code mono">{{ current.type_code }}</div>
          <div class="type-text">
            <div v-if="meta" class="type-nick">
              {{ meta.nickname }} · {{ meta.tagline }}
            </div>
            <div class="type-letters">{{ letters }}</div>
            <div class="type-time mono">
              测于 {{ fmtDateTime(current.submitted_at) }}
            </div>
          </div>
        </div>

        <!-- 四条对立轴:纯 CSS 双极条。MBTI 是四条对立轴,不是四个可同时高的
             维度,所以不能用雷达图(DISC 用雷达是对的)。 -->
        <div class="mp-axes">
          <div v-for="d in DIMENSIONS" :key="d.dim" class="axis">
            <div
              class="axis-end left"
              :class="{ picked: pickedLetter(d) === d.low }"
            >
              <span class="end-letter mono">{{ d.low }}</span>
              <span class="end-name">{{ POLES[d.low].name }}</span>
            </div>
            <div class="axis-mid">
              <div class="axis-title">{{ d.title }}</div>
              <div class="axis-track">
                <i class="track-mid" aria-hidden="true" />
                <i class="track-pin" :style="{ left: highPct(d) + '%' }" />
              </div>
              <div class="axis-pcts mono">
                {{ current.percentages[d.low] }}% ·
                {{ current.percentages[d.high] }}%
              </div>
            </div>
            <div
              class="axis-end right"
              :class="{ picked: pickedLetter(d) === d.high }"
            >
              <span class="end-letter mono">{{ d.high }}</span>
              <span class="end-name">{{ POLES[d.high].name }}</span>
            </div>
            <div v-if="current.borderline[d.dim]" class="axis-warn">
              接近临界 · 重测可能变
            </div>
          </div>
        </div>

        <div v-if="meta" class="mp-meta-detail">
          <p class="md-summary">{{ meta.summary }}</p>
          <div class="md-cols">
            <div>
              <div class="md-head">可能的优势</div>
              <ul>
                <li v-for="s in meta.strengths" :key="s">{{ s }}</li>
              </ul>
            </div>
            <div>
              <div class="md-head">值得留意</div>
              <ul>
                <li v-for="w in meta.watchouts" :key="w">{{ w }}</li>
              </ul>
            </div>
          </div>
          <div class="md-collab">
            <span class="md-collab-tag">协作提示</span>{{ meta.collaboration }}
          </div>
        </div>

        <!-- 八维认知功能栈:由四字母确定性推导,不是另外测的 -->
        <div v-if="stack" class="mp-stack">
          <div class="mp-sub-head">
            <span>八维认知功能</span>
            <span class="mp-count mono">从最顺手排到最费劲</span>
          </div>
          <div
            v-for="s in stack"
            :key="s.fn.code"
            :class="['stack-row', s.role]"
          >
            <span class="sr-code mono">{{ s.fn.code }}</span>
            <div class="sr-body">
              <div class="sr-head">
                <span class="sr-role">{{ s.roleLabel }}</span>
                <span class="sr-name">{{ s.fn.name }}</span>
              </div>
              <div class="sr-blurb">{{ s.fn.blurb }}</div>
              <div class="sr-hint">{{ s.roleHint }}</div>
            </div>
          </div>
        </div>

        <!-- 和别人怎么配合:按四条轴给「另一极」的沟通建议 -->
        <div v-if="bridgeRows.length" class="mp-bridges">
          <div class="mp-sub-head">
            <span>和别人怎么配合</span>
            <span class="mp-count mono">按四条轴的差异</span>
          </div>
          <div v-for="b in bridgeRows" :key="b.dim" class="bridge-row">
            <span class="br-tag mono">
              {{ b.mine }} <span class="br-arrow">→</span>
              <span class="strong">{{ b.theirs }}</span>
            </span>
            <div class="br-body">
              <div class="br-head">对方偏「{{ b.theirName }}」时</div>
              <div class="br-advice">{{ b.advice }}</div>
            </div>
          </div>
        </div>
      </template>

      <!-- ---- 历史 ---- -->
      <template v-if="submitted.length > 1">
        <div class="mp-sub-head">
          <span>历次测评</span>
          <span class="mp-count mono">{{ submitted.length }} 次</span>
        </div>
        <div class="mp-list">
          <article
            v-for="row in submitted"
            :key="row.attempt_id"
            class="mp-row"
            :class="{ active: current?.attempt_id === row.attempt_id }"
            @click="openAttempt(row)"
          >
            <span class="row-type mono">{{ row.type_code }}</span>
            <span class="row-time mono">{{
              fmtDateTime(row.submitted_at)
            }}</span>
            <span v-if="current?.attempt_id === row.attempt_id" class="row-tag"
              >当前查看</span
            >
          </article>
        </div>
      </template>
    </section>

    <!-- ================= 团队分布 ================= -->
    <section v-if="teamVisible && team" class="mp-block">
      <div class="mp-block-head">
        <span>团队 16 型分布</span>
        <span class="mp-count mono">
          {{ team.scope_label }} · 已测 {{ team.tested_count }}/{{
            team.member_count
          }}
        </span>
      </div>

      <div class="mp-grid">
        <div
          v-for="cell in team.types"
          :key="cell.type_code"
          class="grid-cell"
          :class="{ empty: !cell.count }"
          :style="cellTint(cell.count)"
        >
          <div class="cell-head">
            <span class="cell-code mono">{{ cell.type_code }}</span>
            <span v-if="cell.count" class="cell-count mono">{{
              cell.count
            }}</span>
          </div>
          <div class="cell-nick">{{ typeMeta(cell.type_code)?.nickname }}</div>
          <div v-if="cell.members.length" class="cell-members">
            {{ cell.members.map(m => m.name).join("、") }}
          </div>
        </div>
      </div>

      <div v-if="team.untested.length" class="mp-untested">
        未测 {{ team.untested.length }} 人:{{
          team.untested
            .slice(0, 20)
            .map(m => m.name)
            .join("、")
        }}{{ team.untested.length > 20 ? " 等" : "" }}
      </div>

      <p class="mp-attribution">{{ team.attribution }}</p>
    </section>

    <div v-if="teamError" class="mp-error">
      <span>{{ teamError }}</span>
      <button type="button" class="mp-retry" @click="loadTeam">重试</button>
    </div>

    <!-- 用法边界:没有团队块时挂在这里;两处只会出现一处 -->
    <p v-if="!teamVisible" class="mp-attribution standalone">
      结果仅供自我认知与团队沟通参考,<strong>不作为招聘、晋升、绩效等人事决策依据</strong>;性格偏好本就会随情境和时间变化,换个时间重测结果可能不同。
    </p>
  </div>
</template>

<style scoped lang="scss">
.mp {
  display: flex;
  flex-direction: column;
  gap: 28px;
  min-height: 120px;
}
.mono {
  font-family: var(--font-mono);
  font-feature-settings:
    "tnum" 1,
    "lnum" 1;
}
.mp-block {
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.mp-block-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  font-size: 14.5px;
  font-weight: 600;
  color: var(--ink-strong);
}
.mp-sub-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  margin-top: 8px;
  font-size: 14px;
  font-weight: 600;
  color: var(--ink-strong);
}
.mp-count {
  font-size: 13.5px;
  font-weight: 400;
  color: var(--ink-muted);
}
.mp-head-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

/* ---- 错误 / 续答提示条 ---- */
.mp-error {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 14px;
  background: color-mix(in srgb, var(--danger) 8%, transparent);
  border-left: 3px solid var(--danger);
  border-radius: 0 10px 10px 0;
  font-size: 13.5px;
  color: var(--ink-body);
}
.mp-retry {
  flex: none;
  padding: 4px 12px;
  border: 1px solid color-mix(in srgb, var(--danger) 40%, transparent);
  border-radius: 8px;
  background: transparent;
  font-size: 13.5px;
  color: var(--danger);
  cursor: pointer;
}
.mp-resume {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 14px 16px;
  background: color-mix(in srgb, var(--brand-600) 6%, transparent);
  border-left: 3px solid var(--brand-600);
  border-radius: 0 10px 10px 0;
  font-size: 14px;
  color: var(--ink-body);
}

/* ---- 类型卡 ---- */
.mp-type {
  display: flex;
  align-items: center;
  gap: 20px;
  padding: 20px 22px;
  border: 1px solid var(--line);
  border-radius: 16px;
  background: var(--surface-panel);
}
.type-code {
  font-size: 42px;
  font-weight: 700;
  letter-spacing: 0.06em;
  line-height: 1;
  color: var(--brand-600);
}
.type-text {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.type-nick {
  font-size: 15px;
  font-weight: 600;
  color: var(--ink-strong);
}
.type-letters {
  font-size: 13.5px;
  color: var(--ink-muted);
}
.type-time {
  font-size: 13px;
  color: var(--ink-faint);
}

/* ---- 四条对立轴 ---- */
.mp-axes {
  border: 1px solid var(--line);
  border-radius: 16px;
  overflow: hidden;
  background: var(--surface-panel);
}
.axis {
  display: grid;
  grid-template-columns: 70px 1fr 70px;
  align-items: center;
  gap: 14px;
  padding: 14px 18px;
  border-bottom: 1px solid var(--line);
  &:last-child {
    border-bottom: 0;
  }
}
.axis-end {
  display: flex;
  flex-direction: column;
  gap: 2px;
  opacity: 0.42;
  &.left {
    text-align: right;
  }
  &.right {
    text-align: left;
  }
  &.picked {
    opacity: 1;
  }
}
.end-letter {
  font-size: 19px;
  font-weight: 700;
  line-height: 1.1;
  color: var(--brand-600);
}
.end-name {
  font-size: 13.5px;
  color: var(--ink-body);
}
.axis-mid {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.axis-title {
  font-size: 13.5px;
  color: var(--ink-muted);
}
.axis-track {
  position: relative;
  height: 8px;
  border-radius: 4px;
  background: var(--surface-sunken);
}
.track-mid {
  position: absolute;
  left: 50%;
  top: -3px;
  bottom: -3px;
  width: 1px;
  background: var(--line-strong);
}
.track-pin {
  position: absolute;
  top: 50%;
  width: 16px;
  height: 16px;
  margin-left: -8px;
  transform: translateY(-50%);
  border-radius: 50%;
  background: var(--surface-panel);
  border: 3px solid var(--brand-600);
}
.axis-pcts {
  font-size: 13px;
  color: var(--ink-faint);
}
.axis-warn {
  grid-column: 1 / -1;
  font-size: 13.5px;
  color: var(--warning);
}

/* ---- 型号解读 ---- */
.mp-meta-detail {
  padding: 18px 20px;
  border: 1px solid var(--line);
  border-radius: 16px;
  background: var(--surface-panel);
}
.md-summary {
  margin: 0 0 16px;
  font-size: 14px;
  line-height: 1.9;
  color: var(--ink-body);
}
.md-cols {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 18px;
}
.md-head {
  font-size: 13.5px;
  font-weight: 600;
  color: var(--brand-600);
  margin-bottom: 6px;
}
.md-cols ul {
  margin: 0;
  padding-left: 18px;
  font-size: 13.5px;
  line-height: 1.9;
  color: var(--ink-muted);
}
.md-collab {
  margin-top: 16px;
  padding: 12px 14px;
  border-radius: 10px;
  background: var(--surface-sunken);
  font-size: 13.5px;
  line-height: 1.8;
  color: var(--ink-body);
}
.md-collab-tag {
  display: inline-block;
  margin-right: 8px;
  padding: 1px 8px;
  border-radius: 6px;
  background: var(--brand-600);
  color: #fff;
  font-size: 12px;
}

/* ---- 八维认知功能栈 / 配合建议 ---- */
.mp-stack,
.mp-bridges {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.stack-row,
.bridge-row {
  display: flex;
  align-items: flex-start;
  gap: 12px;
  padding: 12px 14px;
  border: 1px solid var(--line);
  border-radius: 12px;
  background: var(--surface-panel);
}
/* 越靠前越顺手 —— 左侧色条浓淡表达层级,不另发明配色 */
.stack-row {
  &.dominant {
    border-left: 3px solid var(--brand-600);
    background: color-mix(in srgb, var(--brand-600) 5%, var(--surface-panel));
  }
  &.auxiliary {
    border-left: 3px solid color-mix(in srgb, var(--brand-600) 55%, transparent);
  }
  &.tertiary {
    border-left: 3px solid color-mix(in srgb, var(--brand-600) 30%, transparent);
  }
  &.inferior {
    border-left: 3px solid var(--line-strong);
  }
}
.sr-code {
  flex: none;
  width: 34px;
  font-size: 17px;
  font-weight: 700;
  line-height: 1.4;
  color: var(--brand-600);
}
.sr-body,
.br-body {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 3px;
}
.sr-head {
  display: flex;
  align-items: baseline;
  gap: 8px;
  flex-wrap: wrap;
}
.sr-role {
  padding: 1px 8px;
  border-radius: 6px;
  background: var(--surface-sunken);
  font-size: 12.5px;
  font-weight: 600;
  color: var(--brand-600);
}
.sr-name {
  font-size: 14.5px;
  font-weight: 600;
  color: var(--ink-strong);
}
.sr-blurb {
  font-size: 13.5px;
  line-height: 1.8;
  color: var(--ink-body);
}
.sr-hint {
  font-size: 13.5px;
  line-height: 1.7;
  color: var(--ink-faint);
}
.br-tag {
  flex: none;
  display: flex;
  align-items: center;
  gap: 4px;
  font-size: 14px;
  color: var(--ink-faint);
  .strong {
    font-weight: 700;
    color: var(--brand-600);
  }
}
.br-arrow {
  font-size: 12px;
}
.br-head {
  font-size: 14px;
  font-weight: 600;
  color: var(--ink-strong);
}
.br-advice {
  font-size: 13.5px;
  line-height: 1.8;
  color: var(--ink-body);
}

/* ---- 历史列表 ---- */
.mp-list {
  border: 1px solid var(--line);
  border-radius: 16px;
  overflow: hidden;
  background: var(--surface-panel);
}
.mp-row {
  display: flex;
  align-items: center;
  gap: 14px;
  padding: 12px 18px;
  border-bottom: 1px solid var(--line);
  cursor: pointer;
  transition: background 0.12s ease-out;
  &:last-child {
    border-bottom: 0;
  }
  &:hover {
    background: var(--surface-sunken);
  }
  &.active {
    box-shadow: inset 3px 0 0 var(--brand-600);
  }
}
.row-type {
  font-size: 15px;
  font-weight: 600;
  letter-spacing: 0.06em;
  color: var(--ink-strong);
}
.row-time {
  font-size: 13.5px;
  color: var(--ink-muted);
}
.row-tag {
  margin-left: auto;
  font-size: 12px;
  font-weight: 600;
  color: var(--brand-600);
}

/* ---- 团队 4×4 ---- */
.mp-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 10px;
}
.grid-cell {
  min-height: 92px;
  padding: 12px 12px 10px;
  border: 1px solid var(--line);
  border-radius: 12px;
  background: var(--surface-panel);
  display: flex;
  flex-direction: column;
  gap: 4px;
  &.empty {
    opacity: 0.5;
  }
}
.cell-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
}
.cell-code {
  font-size: 15px;
  font-weight: 700;
  letter-spacing: 0.05em;
  color: var(--ink-strong);
}
.cell-count {
  font-size: 15px;
  font-weight: 700;
  color: var(--brand-600);
}
.cell-nick {
  font-size: 13px;
  color: var(--ink-muted);
}
.cell-members {
  font-size: 13px;
  line-height: 1.6;
  color: var(--ink-body);
  overflow-wrap: anywhere;
}
.mp-untested {
  font-size: 13.5px;
  line-height: 1.8;
  color: var(--ink-muted);
}
.mp-attribution {
  margin: 0;
  font-size: 13.5px;
  line-height: 1.8;
  color: var(--ink-faint);
  &.standalone {
    margin-top: 4px;
  }
  strong {
    color: var(--ink-muted);
    font-weight: 600;
  }
}

@media (max-width: 760px) {
  .mp-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .md-cols {
    grid-template-columns: 1fr;
  }
  .axis {
    grid-template-columns: 56px 1fr 56px;
    gap: 10px;
  }
  .type-code {
    font-size: 34px;
  }
  :deep(.el-button) {
    min-height: 44px;
  }
}
</style>
