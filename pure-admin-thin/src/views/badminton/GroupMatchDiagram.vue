<script setup lang="ts">
import { computed } from "vue";
import type { Category, GroupStanding, Match, Team } from "@/api/badminton";
import { groupFixtures, groupScore } from "./group-visual";
import { matchStatus } from "./courts";

const props = defineProps<{
  group: GroupStanding;
  matches: Match[];
  teams: Team[];
  category: Category;
  selectedTeamId: number | null;
}>();
const emit = defineEmits<{ open: [Match]; select: [number | null] }>();
const fixtures = computed(() => groupFixtures(props.group, props.matches));
const categoryName = computed(() =>
  props.category === "mixed" ? "混双" : "女双"
);
const players = (id: number | null) =>
  props.teams.find(t => t.id === id)?.members.map(m => m.name) ?? ["待定"];
const slot = (id: number | null) =>
  props.group.slots.find(s => s.team_id === id)?.slot ?? "待定";
const focused = (match: Match) =>
  props.selectedTeamId !== null && match.teams.includes(props.selectedTeamId);
const coordinates = [
  [300, 72],
  [108, 348],
  [492, 348]
];
const edges = computed(() =>
  fixtures.value.map(fixture => {
    const indices = fixture.match.teams.map(id =>
      props.group.slots.findIndex(s => s.team_id === id)
    );
    const sides = indices.map(index => coordinates[index]);
    const key = [...indices].sort().join("-");
    return { ...fixture, sides, key };
  })
);
const triangle = computed(
  () =>
    props.group.slots.length === 3 &&
    edges.value.length === 3 &&
    edges.value.every(e => e.sides.length === 2 && e.sides.every(Boolean)) &&
    new Set(edges.value.map(e => e.key)).size === 3
);
</script>

<template>
  <div class="group-visual" :class="{ 'has-focus': selectedTeamId !== null }">
    <div class="visual-layout">
      <div
        v-if="triangle"
        class="round-robin-graph"
        :aria-label="`${categoryName}${group.name}组循环对战图`"
      >
        <svg
          viewBox="0 0 600 420"
          preserveAspectRatio="none"
          class="round-robin-lines"
          aria-hidden="true"
        >
          <line
            v-for="edge in edges"
            :key="edge.match.node"
            :x1="edge.sides[0][0]"
            :y1="edge.sides[0][1]"
            :x2="edge.sides[1][0]"
            :y2="edge.sides[1][1]"
            :class="{
              focused: focused(edge.match),
              finished: edge.match.state === 'completed'
            }"
          />
        </svg>
        <button
          v-for="(team, index) in group.slots"
          :key="team.team_id"
          type="button"
          class="graph-team"
          :class="[
            `vertex-${index}`,
            { selected: selectedTeamId === team.team_id }
          ]"
          :aria-pressed="selectedTeamId === team.team_id"
          :aria-label="`${categoryName}${team.slot}，${players(team.team_id).join('和')}，关注这支队伍`"
          @click="
            emit(
              'select',
              selectedTeamId === team.team_id ? null : team.team_id
            )
          "
        >
          <strong class="team-ball">{{ team.slot }}</strong>
          <span
            v-for="(player, side) in players(team.team_id)"
            :key="side"
            class="team-player"
            >{{ player }}</span
          >
        </button>
        <button
          v-for="edge in edges"
          :key="edge.match.node"
          type="button"
          class="graph-fixture"
          :class="[`edge-${edge.key}`, { focused: focused(edge.match) }]"
          :aria-label="`${categoryName}${group.name}组第${edge.number}场：${slot(edge.match.teams[0])}对${slot(edge.match.teams[1])}`"
          @click="emit('open', edge.match)"
        >
          <strong>第{{ edge.number }}场</strong>
          <span>{{
            edge.match.state === "completed" ? "已结束" : "11分"
          }}</span>
        </button>
        <div class="graph-center">
          <strong>每队打两场</strong><span>输一场，还能继续</span>
        </div>
      </div>
      <div v-else class="group-roster">
        <button
          v-for="team in group.slots"
          :key="team.team_id"
          class="roster-team"
          type="button"
          :aria-pressed="selectedTeamId === team.team_id"
          @click="
            emit(
              'select',
              selectedTeamId === team.team_id ? null : team.team_id
            )
          "
        >
          <strong>{{ team.slot }}</strong
          ><span>{{ players(team.team_id).join(" / ") }}</span>
        </button>
      </div>
      <ol
        class="fixture-list"
        :aria-label="`${categoryName}${group.name}组完整循环场次`"
      >
        <li
          v-for="fixture in fixtures"
          :key="fixture.match.node"
          class="fixture-item"
          :class="{
            focused: focused(fixture.match),
            finished: fixture.match.state === 'completed'
          }"
        >
          <button
            type="button"
            class="fixture-button"
            :aria-label="`${categoryName}${group.name}组第${fixture.number}场，${players(fixture.match.teams[0]).join('和')} 对 ${players(fixture.match.teams[1]).join('和')}`"
            @click="emit('open', fixture.match)"
          >
            <span class="fixture-top"
              ><strong>第{{ fixture.number }}场</strong
              ><span>{{
                fixture.match.state === "ready" &&
                (!fixture.match.timing ||
                  fixture.match.timing.status === "available")
                  ? "待开赛"
                  : matchStatus(fixture.match)
              }}</span></span
            >
            <span class="fixture-opponents">
              <span
                class="fixture-team"
                :class="{
                  winner: fixture.match.winner_id === fixture.match.teams[0]
                }"
              >
                <b class="fixture-slot">{{ slot(fixture.match.teams[0]) }}</b>
                <strong
                  v-for="(player, side) in players(fixture.match.teams[0])"
                  :key="side"
                  >{{ player }}</strong
                >
                <span
                  v-if="fixture.match.winner_id === fixture.match.teams[0]"
                  class="winner-label"
                  >本场获胜</span
                >
              </span>
              <span
                class="fixture-score"
                :class="{ technical: fixture.match.method === 'forfeit' }"
                >{{ groupScore(fixture.match) }}</span
              >
              <span
                class="fixture-team"
                :class="{
                  winner: fixture.match.winner_id === fixture.match.teams[1]
                }"
              >
                <b class="fixture-slot">{{ slot(fixture.match.teams[1]) }}</b>
                <strong
                  v-for="(player, side) in players(fixture.match.teams[1])"
                  :key="side"
                  >{{ player }}</strong
                >
                <span
                  v-if="fixture.match.winner_id === fixture.match.teams[1]"
                  class="winner-label"
                  >本场获胜</span
                >
              </span>
            </span>
            <span v-if="fixture.resting.length" class="fixture-rest"
              >本轮休息：{{
                fixture.resting
                  .map(t => `${t.slot} ${players(t.team_id).join(" / ")}`)
                  .join("、")
              }}</span
            >
          </button>
        </li>
      </ol>
    </div>
    <p class="group-rest-rule">
      每场11分，一局定胜负。两场比赛之间至少休息15分钟，开赛以现场叫号为准。
    </p>
  </div>
</template>

<style scoped>
.group-visual {
  container-type: inline-size;
  font-size: var(--text-md);
  color: var(--event-ink, var(--ink-strong));
}
.visual-layout {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
  gap: 32px;
  align-items: start;
}
.round-robin-graph {
  position: relative;
  width: 100%;
  max-width: 650px;
  height: 440px;
  margin: 32px auto;
}
.round-robin-lines {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  overflow: visible;
}
.round-robin-lines line {
  stroke: var(--event-line, var(--line));
  stroke-width: 3;
  vector-effect: non-scaling-stroke;
}
.round-robin-lines line.finished {
  stroke: var(--event-green, var(--success));
}
.round-robin-lines line.focused {
  stroke: var(--event-blue, var(--brand-600));
  stroke-width: 4;
}
.graph-team,
.graph-fixture,
.roster-team {
  appearance: none;
  font: inherit;
  cursor: pointer;
  border: 1px solid var(--event-line, var(--line));
  border-radius: var(--event-radius, var(--radius-control));
  color: inherit;
  background: var(--event-surface, var(--surface-panel));
}
.graph-team {
  position: absolute;
  width: 36%;
  max-width: 180px;
  height: 144px;
  padding: 12px 6px;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  transform: translateX(-50%);
  box-shadow: var(--event-shadow);
}
.vertex-0 {
  left: 50%;
  top: 0;
}
.vertex-1 {
  left: 18%;
  bottom: 0;
}
.vertex-2 {
  left: 82%;
  bottom: 0;
}
.team-ball {
  font-size: var(--text-xl);
  line-height: 1.3;
  margin-bottom: 8px;
}
.team-player {
  font-size: var(--text-lg);
  font-weight: 600;
  line-height: 1.45;
  overflow-wrap: anywhere;
  max-width: 100%;
}
.graph-team.selected,
.roster-team[aria-pressed="true"] {
  border: 2px solid var(--event-blue, var(--brand-600));
  background: var(--event-wash, var(--surface-sunken));
}
.graph-fixture {
  position: absolute;
  display: flex;
  flex-direction: column;
  justify-content: center;
  gap: 2px;
  min-height: 56px;
  width: 84px;
  transform: translate(-50%, -50%);
  font-size: var(--text-base);
}
.graph-fixture.focused {
  border-color: var(--event-blue, var(--brand-600));
  color: var(--event-blue, var(--brand-ink));
}
.edge-0-1 {
  left: 29%;
  top: 47%;
}
.edge-0-2 {
  left: 71%;
  top: 47%;
}
.edge-1-2 {
  left: 50%;
  top: 83%;
}
.graph-center {
  position: absolute;
  left: 50%;
  top: 60%;
  transform: translate(-50%, -50%);
  text-align: center;
  display: flex;
  flex-direction: column;
  white-space: nowrap;
  font-size: var(--text-base);
  line-height: 1.6;
}
.graph-center span {
  color: var(--event-muted, var(--ink-muted));
}
.fixture-list {
  display: grid;
  gap: 14px;
  list-style: none;
  padding: 0;
  margin: 0;
  min-width: 0;
}
.fixture-item {
  min-width: 0;
  border: 1px solid var(--event-line, var(--line));
  border-radius: var(--event-radius, var(--radius-control));
  overflow: hidden;
  background: var(--event-surface, var(--surface-panel));
}
.fixture-item.focused {
  border-color: var(--event-blue, var(--brand-600));
  box-shadow: inset 3px 0 var(--event-blue, var(--brand-600));
}
.fixture-button {
  appearance: none;
  width: 100%;
  height: 100%;
  border: 0;
  background: transparent;
  padding: 14px 18px;
  color: inherit;
  font: inherit;
  text-align: left;
  cursor: pointer;
}
.fixture-button:hover,
.graph-fixture:hover {
  background: var(--event-wash, var(--surface-sunken));
}
.fixture-top {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  font-size: var(--text-base);
}
.fixture-top > span {
  color: var(--event-muted, var(--ink-muted));
}
.fixture-opponents {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(56px, auto) minmax(0, 1fr);
  align-items: center;
  gap: 10px;
  margin: 10px 0;
}
.fixture-team {
  display: flex;
  flex-direction: column;
  align-items: center;
  min-width: 0;
  text-align: center;
  line-height: 1.45;
}
.fixture-team > strong {
  font-size: var(--text-lg);
  overflow-wrap: anywhere;
  max-width: 100%;
}
.fixture-slot {
  font-size: var(--text-base);
  color: var(--event-muted, var(--ink-muted));
  margin-bottom: 4px;
}
.fixture-score {
  font-size: var(--text-xl);
  font-weight: 700;
  text-align: center;
}
.fixture-score.technical {
  max-width: 110px;
  font-size: var(--text-base);
}
.winner-label {
  color: var(--event-green, var(--success-ink));
  font-size: var(--text-base);
}
.fixture-rest {
  display: block;
  padding-top: 8px;
  border-top: 1px solid var(--event-line, var(--line));
  color: var(--event-muted, var(--ink-muted));
  font-size: var(--text-base);
  overflow-wrap: anywhere;
}
.group-rest-rule {
  padding: 16px 0;
  color: var(--event-muted, var(--ink-muted));
  font-size: var(--text-base);
  line-height: 1.7;
}
.group-roster {
  display: grid;
  gap: 12px;
}
.roster-team {
  display: flex;
  flex-wrap: wrap;
  padding: 16px;
  gap: 16px;
}
:is(.graph-team, .graph-fixture, .fixture-button, .roster-team):focus-visible {
  outline: 3px solid var(--event-blue, var(--brand-600));
  outline-offset: 3px;
}
@container (max-width: 850px) {
  .visual-layout {
    grid-template-columns: minmax(0, 1fr);
    gap: 12px;
  }
  .round-robin-graph {
    margin: 0 auto 20px;
  }
}
@container (max-width: 440px) {
  .graph-team {
    height: 144px;
  }
  .team-player,
  .fixture-team > strong {
    font-size: var(--text-md);
  }
  .graph-fixture {
    width: 70px;
  }
  .fixture-button {
    padding: 14px 12px;
  }
  .fixture-opponents {
    gap: 6px;
  }
}
</style>
