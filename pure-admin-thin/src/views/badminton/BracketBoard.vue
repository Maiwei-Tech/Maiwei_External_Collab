<script setup lang="ts">
import { computed, nextTick, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import { Aim, Trophy, Plus, Delete } from "@element-plus/icons-vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import {
  submitMatchResult,
  startMatch,
  type Tournament,
  type Category,
  type MatchReference,
  type Match
} from "@/api/badminton";
import {
  halfOf,
  layout,
  teamPath,
  matchScore,
  firstRoundSummary,
  MATCH_HEIGHT,
  MATCH_WIDTH,
  type Half
} from "./bracket-layout";
import { errorMessage } from "./logic";
import MatchRules from "./MatchRules.vue";
import CourtBoard from "./CourtBoard.vue";
import { clockTime, matchStatus } from "./courts";
import GroupStageBoard from "./GroupStageBoard.vue";
import {
  groupTeamSlot,
  matchCode,
  scoringLabel,
  sourceLabel
} from "./group-stage";

const props = defineProps<{ data: Tournament; stale: boolean }>();
const emit = defineEmits<{
  updated: [Tournament];
  refresh: [];
  editing: [boolean];
}>();
const category = ref<Category>("mixed");
const half = ref<Half>("all");
const selected = ref<Match>();
const modal = ref(false);
const saving = ref(false);
const error = ref("");
const note = ref("");
const forfeit = ref(false);
const forfeitWinner = ref<number>();
const scores = ref<[number, number][]>([]);
const editVersion = ref(0);
const editDrawId = ref(0);
const rulesOpen = ref(false);
const view = ref("bracket");
const groupBoard = ref<InstanceType<typeof GroupStageBoard>>();
const court = ref<number>();
const mine = computed(() =>
  props.data.teams?.find(t =>
    t.members.some(m => m.id === props.data.viewer_id)
  )
);
const draw = computed(() =>
  props.data.draws?.find(d => d.category === category.value)
);
const isGrouped = computed(() => !!draw.value?.groups?.length);
const bronze = computed(() =>
  draw.value?.matches.find(m => m.stage === "bronze")
);
const path = computed(() => teamPath(draw.value, mine.value?.id));
const ownHalf = computed(() =>
  path.value.length ? halfOf(path.value[0]) : "all"
);
const scene = computed(() =>
  draw.value ? layout(draw.value, half.value) : undefined
);
const columns = computed(() =>
  [
    ...new Map(
      scene.value?.matches.map(m => [
        m.x,
        {
          x: m.x,
          label: m.rule.label,
          points: m.rule.points
        }
      ])
    ).values()
  ].sort((a, b) => a.x - b.x)
);
const teams = computed(() => new Map(props.data.teams?.map(t => [t.id, t])));
const categoryCount = computed(
  () => props.data.teams?.filter(t => t.category === category.value).length ?? 0
);
const current = computed(
  () =>
    draw.value?.matches
      .filter(m => m.teams.includes(mine.value?.id ?? -1))
      .filter(m => m.stage !== "group")
      .sort((a, b) => b.rule.round - a.rule.round)[0]
);
const personalStatus = computed(() => {
  if (!current.value || !mine.value) return "";
  if (draw.value?.champion_id === mine.value.id) return "冠军";
  if (draw.value?.runner_up_id === mine.value.id) return "亚军";
  if (draw.value?.third_id === mine.value.id) return "季军";
  if (
    current.value.state === "completed" &&
    current.value.winner_id !== mine.value.id
  )
    return "已淘汰";
  if (current.value.state === "completed" || current.value.state === "bye")
    return "已晋级，等待下一轮对手";
  return current.value.rule.label + " · " + matchStatus(current.value);
});
const teamName = (id: number | null) =>
  id
    ? `${groupTeamSlot(draw.value, id) ? `${groupTeamSlot(draw.value, id)} · ` : ""}${
        teams.value
          .get(id)
          ?.members.map(m => m.name)
          .join(" / ") ?? `队伍 ${id}`
      }`
    : "待定";
function opponent(match: Match, side: number) {
  if (match.teams[side]) return teamName(match.teams[side]);
  const source = match.sources[side];
  if (source && "node" in source) {
    const origin = draw.value?.matches.find(m => m.node === source.node);
    if (origin)
      return `${matchCode(origin)} ${source.outcome === "loser" ? "负者" : "胜者"}`;
  }
  return sourceLabel(match, side);
}
async function locate() {
  if (!mine.value) return;
  category.value = mine.value.category;
  const d = props.data.draws?.find(d => d.category === category.value);
  if (d?.groups?.length && view.value !== "bracket") {
    view.value = "groups";
    await nextTick();
    groupBoard.value?.locateOwnTeam();
    return;
  }
  view.value = "bracket";
  const p = teamPath(d, mine.value.id);
  half.value = p.length ? halfOf(p[0]) : "all";
}
watch(() => props.data.viewer_id, locate, { immediate: true });
watch(
  () => draw.value?.id,
  () => {
    half.value = ownHalf.value;
    if (isGrouped.value) view.value = "groups";
  },
  { immediate: true }
);
const editingScore = computed(
  () =>
    !!props.data.can_manage &&
    modal.value &&
    (forfeit.value ||
      selected.value?.state === "completed" ||
      selected.value?.timing?.status === "playing")
);
watch(editingScore, value => emit("editing", value));
watch(
  () => props.data,
  updated => {
    if (!modal.value || saving.value || editingScore.value || !selected.value)
      return;
    const freshDraw = updated.draws?.find(d => d.id === editDrawId.value);
    const freshMatch = freshDraw?.matches.find(
      m => m.node === selected.value!.node
    );
    if (freshDraw && freshMatch) {
      selected.value = freshMatch;
      editVersion.value = freshDraw.version;
      if (!court.value)
        court.value = updated.schedule?.courts.find(c => !c.match)?.number;
    }
  }
);
const editable = computed(
  () =>
    props.data.can_manage &&
    !props.stale &&
    selected.value &&
    ["ready", "completed"].includes(selected.value.state)
);
function open(match: Match) {
  selected.value = match;
  editVersion.value = draw.value!.version;
  editDrawId.value = draw.value!.id;
  scores.value = match.scores.length ? match.scores.map(s => [...s]) : [[0, 0]];
  forfeit.value = match.method === "forfeit";
  forfeitWinner.value =
    match.method === "forfeit" ? (match.winner_id ?? undefined) : undefined;
  note.value = "";
  error.value = "";
  court.value = props.data.schedule?.courts.find(c => !c.match)?.number;
  modal.value = true;
}
function openCourtMatch(ref: MatchReference) {
  const target = props.data.draws?.find(d => d.id === ref.draw_id);
  const match = target?.matches.find(m => m.node === ref.node);
  if (!target || !match) return;
  category.value = target.category;
  open(match);
}
async function start() {
  if (!selected.value || !editable.value || !court.value || saving.value)
    return;
  saving.value = true;
  error.value = "";
  try {
    const updated = await startMatch(
      editDrawId.value,
      selected.value.node,
      editVersion.value,
      court.value
    );
    const updatedDraw = updated.draws!.find(d => d.id === editDrawId.value)!;
    selected.value = updatedDraw.matches.find(
      m => m.node === selected.value!.node
    );
    editVersion.value = updatedDraw.version;
    emit("updated", updated);
    ElMessage.success("已登记开赛");
  } catch (e) {
    error.value = errorMessage(e);
    emit("refresh");
  } finally {
    saving.value = false;
  }
}
async function save() {
  if (!selected.value || !editable.value || saving.value) return;
  saving.value = true;
  error.value = "";
  try {
    const updated = await submitMatchResult(
      editDrawId.value,
      selected.value.node,
      {
        version: editVersion.value,
        scores: forfeit.value ? [] : scores.value,
        forfeit_winner_id: forfeit.value ? forfeitWinner.value : undefined,
        note: note.value
      }
    );
    emit("updated", updated);
    modal.value = false;
    ElMessage.success("赛果已保存，小组排名与晋级已更新");
  } catch (e) {
    error.value = errorMessage(e);
    emit("refresh");
  } finally {
    saving.value = false;
  }
}
</script>

<template>
  <section class="bracket-workspace">
    <div class="board-toolbar">
      <el-radio-group v-model="view" aria-label="赛事视图">
        <el-radio-button
          v-if="data.draws?.some(d => d.groups?.length)"
          value="groups"
          >小组对战</el-radio-button
        >
        <el-radio-button value="bracket">对阵图</el-radio-button>
        <el-radio-button value="courts">四场地调度</el-radio-button>
      </el-radio-group>
      <el-radio-group
        v-if="view !== 'courts'"
        v-model="category"
        aria-label="比赛项目"
      >
        <el-radio-button value="mixed">混双</el-radio-button
        ><el-radio-button value="women">女双</el-radio-button>
      </el-radio-group>
      <span v-if="view !== 'courts'" class="draw-facts"
        >{{ categoryCount }} 队<template v-if="draw">
          ·
          {{
            isGrouped ? `${draw.groups?.length} 个小组` : `${draw.size} 签位`
          }}
          · {{ firstRoundSummary(draw) }}</template
        ></span
      >
      <el-button v-if="mine" :icon="Aim" @click="locate">{{
        isGrouped && view !== "bracket" ? "我的小组" : "我的半区"
      }}</el-button>
      <el-button :aria-expanded="rulesOpen" @click="rulesOpen = !rulesOpen"
        >比赛规则</el-button
      >
    </div>
    <MatchRules
      v-if="rulesOpen"
      :legacy="!!draw && !isGrouped"
      :group-format="draw?.format"
      class="expanded-rules"
    />
    <CourtBoard v-if="view === 'courts'" :data="data" @open="openCourtMatch" />
    <GroupStageBoard
      v-else-if="view === 'groups' && isGrouped"
      ref="groupBoard"
      :data="data"
      :draw="draw"
      :stale="stale"
      @open="open"
      @updated="emit('updated', $event)"
      @editing="emit('editing', $event)"
      @refresh="emit('refresh')"
    />
    <EmptyState
      v-else-if="!draw"
      icon="ri/team-line"
      :title="
        data.registration_open ? '报名进行中，尚未抽签' : '尚未公布本项目签位'
      "
      :description="
        data.registration_open
          ? '报名截止后先补配搭档，再由管理员登记现场抽签结果。'
          : '请等待管理员核对并发布现场抽签结果。'
      "
    />
    <template v-else-if="scene">
      <div v-if="path.length && mine" class="personal-match">
        <div>
          <strong
            >{{
              ownHalf === "upper"
                ? "上半区"
                : ownHalf === "lower"
                  ? "下半区"
                  : "总决赛"
            }}
            · {{ teamName(mine.id) }}</strong
          >
          <p>{{ personalStatus }}</p>
        </div>
        <div v-if="current && current.state === 'ready'">
          <span>本轮对手</span
          ><strong>{{
            teamName(current.teams.find(id => id !== mine.id) ?? null)
          }}</strong>
        </div>
        <div>
          <span>晋级路线</span
          ><span>{{
            path
              .map(n => {
                const match = draw.matches.find(m => m.node === n);
                return match ? matchCode(match) : `M${n}`;
              })
              .join(" → ")
          }}</span>
        </div>
      </div>
      <div class="board-toolbar secondary-toolbar">
        <el-radio-group
          v-model="half"
          aria-label="半区"
          :disabled="draw.size === 2"
        >
          <el-radio-button value="all">全部对阵</el-radio-button
          ><el-radio-button value="upper">上半区</el-radio-button
          ><el-radio-button value="lower">下半区</el-radio-button>
        </el-radio-group>
        <span
          >抽签时间 {{ draw.created_at.slice(0, 16).replace("T", " ") }}</span
        >
        <span v-if="draw.champion_id" class="champion"
          ><el-icon><Trophy /></el-icon>冠军
          {{ teamName(draw.champion_id) }}</span
        >
      </div>
      <div class="bracket-scroll" tabindex="0" aria-label="淘汰赛对阵表">
        <div class="round-headings" :style="{ width: `${scene.width}px` }">
          <strong
            v-for="column in columns"
            :key="column.x"
            :style="{ left: `${column.x}px`, width: `${MATCH_WIDTH}px` }"
            >{{ column.label }} · {{ column.points }} 分</strong
          >
        </div>
        <div
          class="bracket-canvas"
          :style="{ width: `${scene.width}px`, height: `${scene.height}px` }"
        >
          <svg
            class="connections"
            :viewBox="`0 0 ${scene.width} ${scene.height}`"
            aria-hidden="true"
          >
            <path
              v-for="edge in scene.edges"
              :key="edge!.node"
              :d="edge!.d"
              :class="{
                'my-edge':
                  path.includes(edge!.node) && path.includes(edge!.parent)
              }"
            />
          </svg>
          <button
            v-for="match in scene.matches"
            :key="match.node"
            type="button"
            class="match-node"
            :class="{
              'my-path': path.includes(match.node),
              final: match.node === 1
            }"
            :style="{
              left: `${match.x}px`,
              top: `${match.y - MATCH_HEIGHT / 2}px`,
              width: `${MATCH_WIDTH}px`,
              height: `${MATCH_HEIGHT}px`
            }"
            :aria-label="`${matchCode(match)} ${match.rule.label} ${opponent(match, 0)} 对 ${opponent(match, 1)}`"
            @click="open(match)"
          >
            <span class="match-heading"
              >{{ matchCode(match) }} · {{ match.rule.label }}</span
            >
            <span class="match-status" :class="match.timing?.status">{{
              matchStatus(match)
            }}</span>
            <span
              v-for="side in [0, 1]"
              :key="side"
              class="match-team"
              :class="{
                winner:
                  match.winner_id && match.teams[side] === match.winner_id,
                own: match.teams[side] === mine?.id
              }"
              :title="opponent(match, side)"
              ><span>{{ opponent(match, side) }}</span
              ><b>{{ matchScore(match, side) }}</b></span
            >
            <span class="match-policy"
              ><template v-if="match.bye">轮空，不占场地、不记比分</template>
              <template v-else
                >{{ match.rule.points }} 分 ·
                {{ scoringLabel(match) }}</template
              ></span
            >
          </button>
        </div>
      </div>
      <button
        v-if="bronze"
        type="button"
        class="bronze-match"
        @click="open(bronze)"
      >
        <strong>{{ matchCode(bronze) }} · 季军赛</strong>
        <span>{{ opponent(bronze, 0) }} 对 {{ opponent(bronze, 1) }}</span>
        <span>{{
          bronze.scores.map(s => s.join(" : ")).join(" / ") ||
          matchStatus(bronze)
        }}</span>
      </button>
      <p v-if="isGrouped" class="podium-line">
        冠军：{{ teamName(draw.champion_id) }} · 亚军：{{
          teamName(draw.runner_up_id ?? null)
        }}
        · 季军：{{ teamName(draw.third_id ?? null) }}
      </p>
    </template>
    <el-drawer
      v-model="modal"
      class="badminton-match-drawer"
      :title="
        selected
          ? `${matchCode(selected)} · ${selected.rule.label}`
          : '比赛详情'
      "
      size="min(520px, 100vw)"
      append-to-body
      destroy-on-close
      :before-close="
        done => {
          if (!saving) done();
        }
      "
    >
      <div v-if="selected" class="result-content">
        <h3>{{ opponent(selected, 0) }}</h3>
        <p class="versus">对阵</p>
        <h3>{{ opponent(selected, 1) }}</h3>
        <p v-if="selected.bye">本轮轮空，不占场地、不录入比分。</p>
        <p v-else>
          {{ selected.rule.points }} 分 / 局 ·
          {{ scoringLabel(selected) }}
          · {{ selected.rule.win_by_two ? "20平领先2分，30分封顶" : "不加分" }}
        </p>
        <p v-if="isGrouped && !selected.bye">
          <template v-if="selected.rule.win_by_two"
            >决赛每局21分，20平后领先2分，29平先到30分赢；局间换边，决胜局到11分换边。</template
          >
          <template v-else
            >本活动单局 {{ selected.rule.points }} 分封顶，{{
              selected.rule.points - 1
            }}
            平下一球胜；任一方先到
            {{ Math.floor(selected.rule.points / 2) + 1 }} 分换边。</template
          >
        </p>
        <p class="timing-note">
          {{ matchStatus(selected)
          }}<template v-if="selected.timing?.started_at">
            · {{ clockTime(selected.timing.started_at) }} 开赛</template
          >
        </p>
        <p v-if="selected.timing?.finished_at">
          {{ clockTime(selected.timing.finished_at) }} 确认结束；下一场至少间隔
          15 分钟。
        </p>
        <p v-if="selected.stage === 'group' && selected.method === 'forfeit'">
          弃权 · 技术比分
          {{
            selected.effective_scores?.[0]?.join(" : ") ??
            (selected.winner_id === selected.teams[0] ? "11 : 0" : "0 : 11")
          }}，用于小组积分统计，非实打比分。
        </p>
        <el-alert v-if="error" :title="error" type="error" :closable="false" />
        <el-alert
          v-if="selected.note"
          :title="`已记录备注：${selected.note}`"
          type="info"
          :closable="false"
        />
        <el-form
          v-if="editable"
          label-position="top"
          :disabled="saving"
          class="score-form"
          @submit.prevent="save"
        >
          <el-switch
            v-model="forfeit"
            active-text="弃权处理"
            aria-label="弃权处理"
          />
          <div
            v-if="
              !forfeit &&
              selected.state !== 'completed' &&
              selected.timing?.status !== 'playing'
            "
            class="start-match"
          >
            <el-form-item label="比赛场地">
              <el-select
                v-model="court"
                placeholder="选择空闲场地"
                aria-label="比赛场地"
              >
                <el-option
                  v-for="c in data.schedule?.courts ?? []"
                  :key="c.number"
                  :value="c.number"
                  :disabled="!!c.match"
                  :label="`${c.number} 号场${c.match ? ' · 占用中' : ' · 空闲'}`"
                />
              </el-select>
            </el-form-item>
            <el-button
              type="primary"
              :loading="saving"
              :disabled="
                !selected.timing?.can_start ||
                !court ||
                !!data.schedule?.courts.find(c => c.number === court)?.match
              "
              @click="start"
              >确认开赛</el-button
            >
            <p>双方上一场结束后至少休息 15 分钟，开赛时再次核对。</p>
          </div>
          <template v-if="forfeit">
            <el-form-item label="获胜队伍" required
              ><el-select v-model="forfeitWinner" placeholder="选择非弃权队伍"
                ><el-option
                  v-for="id in selected.teams"
                  :key="id!"
                  :value="id!"
                  :label="teamName(id)" /></el-select
            ></el-form-item>
          </template>
          <template
            v-else-if="
              selected.state === 'completed' ||
              selected.timing?.status === 'playing'
            "
          >
            <div class="score-heading">
              <span>局数</span><span>{{ opponent(selected, 0) }}</span
              ><span>{{ opponent(selected, 1) }}</span
              ><span />
            </div>
            <div v-for="(s, index) in scores" :key="index" class="score-row">
              <strong>{{ index + 1 }}</strong
              ><el-input-number
                v-model="s[0]"
                :min="0"
                :max="selected.rule.max_points ?? selected.rule.points"
                :precision="0"
                controls-position="right"
                :aria-label="`第${index + 1}局队伍一得分`"
              /><el-input-number
                v-model="s[1]"
                :min="0"
                :max="selected.rule.max_points ?? selected.rule.points"
                :precision="0"
                controls-position="right"
                :aria-label="`第${index + 1}局队伍二得分`"
              /><el-tooltip content="删除本局"
                ><el-button
                  v-if="scores.length > 1"
                  :icon="Delete"
                  aria-label="删除本局"
                  @click="scores.splice(index, 1)"
              /></el-tooltip>
            </div>
            <el-button
              v-if="
                selected.rule.wins_required > 1 &&
                scores.length < selected.rule.wins_required * 2 - 1
              "
              :icon="Plus"
              @click="scores.push([0, 0])"
              >增加一局</el-button
            >
          </template>
          <el-form-item
            v-if="
              forfeit ||
              selected.state === 'completed' ||
              selected.timing?.status === 'playing'
            "
            :label="
              selected.state === 'completed'
                ? '更正原因'
                : forfeit
                  ? '弃权原因'
                  : '备注'
            "
            :required="forfeit || selected.state === 'completed'"
            ><el-input
              v-model="note"
              type="textarea"
              :rows="3"
              maxlength="500"
              show-word-limit
          /></el-form-item>
          <el-button
            v-if="
              forfeit ||
              selected.state === 'completed' ||
              selected.timing?.status === 'playing'
            "
            type="primary"
            native-type="submit"
            :loading="saving"
            :disabled="
              (forfeit && !forfeitWinner) ||
              ((forfeit || selected.state === 'completed') && !note.trim())
            "
            >确认赛果并更新排名</el-button
          >
        </el-form>
        <template v-else
          ><p>
            {{
              selected.state === "bye"
                ? "轮空，已自动晋级。"
                : selected.state === "waiting"
                  ? selected.bye
                    ? "已固定为轮空位，前轮胜者确定后自动晋级。"
                    : "等待前轮胜者，尚不可比赛。"
                  : selected.state === "ready"
                    ? "赛果由管理员在比赛结束后录入。"
                    : `胜者：${teamName(selected.winner_id)}`
            }}
          </p>
          <p v-for="(s, i) in selected.scores" :key="i">
            第 {{ i + 1 }} 局：{{ s[0] }} : {{ s[1] }}
          </p></template
        >
      </div>
    </el-drawer>
  </section>
</template>

<style scoped>
.bracket-workspace {
  min-width: 0;
  font-size: var(--text-base);
}
.bronze-match {
  display: flex;
  flex-wrap: wrap;
  gap: 16px;
  width: 100%;
  padding: 16px;
  margin-top: 20px;
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
  background: var(--surface-panel);
  color: var(--ink-strong);
  font: inherit;
  text-align: left;
  cursor: pointer;
}
.podium-line {
  margin-top: 16px !important;
  line-height: 1.8;
}
.board-toolbar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px;
  margin-block: 16px;
}
.draw-facts {
  flex: 1;
  color: var(--ink-muted);
}
.expanded-rules {
  margin-bottom: 24px;
}
.secondary-toolbar > span {
  color: var(--ink-muted);
}
.personal-match {
  display: flex;
  gap: 24px;
  flex-wrap: wrap;
  padding: 20px 0;
  border-block: 1px solid var(--line);
}
.personal-match > div {
  display: flex;
  flex-direction: column;
  gap: 8px;
  min-width: 0;
  overflow-wrap: anywhere;
}
.personal-match > div:first-child {
  flex: 1;
}
.personal-match p {
  margin: 0;
  color: var(--success);
}
.champion {
  display: inline-flex;
  gap: 8px;
  align-items: center;
}
.bracket-scroll {
  max-width: 100%;
  overflow: auto;
  padding: 8px 0;
}
.bracket-canvas {
  position: relative;
  margin-inline: auto;
}
.round-headings {
  position: relative;
  height: 40px;
  margin-inline: auto;
  color: var(--ink-muted);
}
.round-headings strong {
  position: absolute;
  text-align: center;
  font-weight: 600;
}
.connections {
  position: absolute;
  width: 100%;
  height: 100%;
  pointer-events: none;
}
.connections path {
  fill: none;
  stroke: var(--line-strong);
  stroke-width: 1.5;
}
.connections .my-edge {
  stroke: var(--brand-600);
  stroke-width: 2;
}
.match-node {
  position: absolute;
  display: flex;
  flex-direction: column;
  text-align: left;
  padding: 10px;
  border: 1px solid var(--line-strong);
  border-radius: var(--radius-md);
  background: var(--surface-panel);
  color: var(--ink-strong);
  cursor: pointer;
  font-size: var(--text-base);
}
.match-node:hover,
.match-node:focus-visible {
  outline: 2px solid var(--brand-600);
  outline-offset: 1px;
}
.match-node.my-path {
  border-color: var(--brand-600);
  background: color-mix(in srgb, var(--brand-600) 6%, var(--surface-panel));
}
.match-node.final {
  border-color: var(--success);
}
.match-heading {
  display: flex;
  justify-content: space-between;
  gap: 4px;
  color: var(--ink-muted);
  font-size: var(--text-base);
  margin-bottom: 6px;
}
.match-status {
  min-height: 24px;
  padding-block: 3px;
  margin-bottom: 4px;
  border-bottom: 1px solid var(--line);
  color: var(--ink-muted);
}
.match-status.playing {
  color: var(--success);
}
.match-status.resting {
  color: var(--warning);
}
.timing-note {
  color: var(--ink-muted);
}
.start-match {
  padding-block: 12px;
}
.match-team {
  display: flex;
  gap: 4px;
  align-items: center;
  min-height: 37px;
  border-bottom: 1px solid var(--line);
}
.match-team > span {
  flex: 1;
  overflow: hidden;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  line-height: 1.25;
  overflow-wrap: anywhere;
}
.match-team b {
  font-family: var(--font-mono);
}
.match-team.winner {
  color: var(--success);
  font-weight: 600;
}
.match-team.own > span {
  text-decoration: underline;
  text-underline-offset: 3px;
}
.match-policy {
  margin-top: auto;
  color: var(--ink-muted);
  font-size: var(--text-base);
}
.result-content {
  color: var(--ink-strong);
  font-size: var(--text-base);
  overflow-wrap: anywhere;
}
.result-content h3 {
  margin: 0;
  font-size: var(--text-lg);
}
.result-content p {
  margin: 16px 0;
}
.versus {
  color: var(--ink-muted);
}
.score-form {
  margin-top: 20px;
}
.score-form :deep(.el-form-item) {
  margin-block: 20px;
}
.score-row,
.score-heading {
  display: grid;
  grid-template-columns: 36px minmax(0, 1fr) minmax(0, 1fr) 36px;
  align-items: center;
  gap: 8px;
  margin-block: 12px;
}
.score-row :deep(.el-input-number) {
  width: 100%;
  min-width: 0;
}
.score-heading {
  align-items: start;
}
@media (max-width: 760px) {
  .personal-match {
    flex-direction: column;
    gap: 16px;
  }
  .draw-facts {
    flex-basis: 100%;
  }
}
</style>
