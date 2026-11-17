<script setup lang="ts">
import { computed } from "vue";
import type { Tournament, MatchReference } from "@/api/badminton";
import { clockTime, matchStatus, resolveMatch } from "./courts";
import { groupTeamSlot, matchCode, scoringLabel } from "./group-stage";

const props = defineProps<{ data: Tournament }>();
const emit = defineEmits<{ open: [MatchReference] }>();
const names = computed(
  () =>
    new Map(
      props.data.teams?.map(t => [t.id, t.members.map(m => m.name).join(" / ")])
    )
);
const queue = computed(
  () =>
    props.data.schedule?.queue.flatMap(ref => {
      const value = resolveMatch(props.data, ref);
      return value ? [{ ...value, ref }] : [];
    }) ?? []
);
const courts = computed(
  () =>
    props.data.schedule?.courts.map(c => ({
      ...c,
      current: resolveMatch(props.data, c.match)
    })) ?? []
);
const name = (id: number | null) =>
  id
    ? `${props.data.draws?.map(d => groupTeamSlot(d, id)).find(Boolean) ?? `队伍 ${id}`} · ${names.value.get(id) ?? ""}`
    : "待定";
</script>

<template>
  <section class="court-board">
    <div class="court-heading">
      <h3>场地与候场</h3>
      <span
        >{{ data.schedule?.court_count }} 片场地共用 · 场间至少休息
        {{ data.schedule?.rest_minutes }} 分钟</span
      >
    </div>
    <div class="courts">
      <article
        v-for="court in courts"
        :key="court.number"
        class="court"
        :class="{ occupied: court.current }"
      >
        <header>
          <strong>{{ court.number }} 号场</strong
          ><span>{{ court.current ? "比赛中" : "空闲" }}</span>
        </header>
        <template v-if="court.current">
          <p>
            {{ court.current.draw.category === "mixed" ? "混双" : "女双" }} ·
            {{ matchCode(court.current.match) }} ·
            {{ court.current.match.rule.label }}
          </p>
          <strong>{{ name(court.current.match.teams[0]) }}</strong>
          <span class="versus">对阵</span>
          <strong>{{ name(court.current.match.teams[1]) }}</strong>
          <p>{{ clockTime(court.current.match.timing?.started_at) }} 开赛</p>
          <el-button @click="emit('open', court.match!)">{{
            data.can_manage ? "登记赛果" : "比赛详情"
          }}</el-button>
        </template>
        <p v-else class="court-idle">
          {{
            queue.some(q => q.match.timing?.can_start)
              ? "等待安排比赛"
              : "暂无可开赛比赛"
          }}
        </p>
      </article>
    </div>
    <h3 class="queue-title">
      候场队列 <span>{{ queue.length }} 场</span>
    </h3>
    <div v-if="!queue.length" class="queue-empty">暂无候场比赛</div>
    <div
      v-for="item in queue"
      :key="`${item.draw.id}:${item.match.node}`"
      class="queue-row"
      :class="{ resting: item.match.timing?.status === 'resting' }"
    >
      <div>
        <strong
          >{{ item.draw.category === "mixed" ? "混双" : "女双" }} ·
          {{ matchCode(item.match) }}</strong
        ><span
          >{{ item.match.rule.label }} · {{ item.match.rule.points }} 分{{
            ` / ${scoringLabel(item.match)}`
          }}</span
        >
      </div>
      <div class="queue-teams">
        <strong>{{ name(item.match.teams[0]) }}</strong
        ><span>对 {{ name(item.match.teams[1]) }}</span>
      </div>
      <div class="queue-state">
        <strong>{{ matchStatus(item.match) }}</strong
        ><span v-if="item.match.timing?.status === 'resting'"
          >还需至少
          {{ Math.ceil(item.match.timing.remaining_seconds / 60) }} 分钟</span
        >
      </div>
      <el-button
        :type="
          data.can_manage && item.match.timing?.can_start
            ? 'primary'
            : 'default'
        "
        @click="emit('open', item.ref)"
        >{{
          data.can_manage && item.match.timing?.can_start
            ? "安排开赛"
            : "查看详情"
        }}</el-button
      >
    </div>
  </section>
</template>

<style scoped>
.court-board {
  min-width: 0;
  color: var(--ink-strong);
  font-size: var(--text-base);
}
.court-heading {
  display: flex;
  gap: 12px;
  align-items: center;
  flex-wrap: wrap;
  margin-block: 20px 16px;
}
h3 {
  margin: 0;
  font: 600 var(--text-lg) var(--font-sans);
}
.court-heading > span,
.queue-title span {
  color: var(--ink-muted);
  font-size: var(--text-base);
  font-weight: 400;
}
.courts {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
}
.court {
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 232px;
  padding: 16px;
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
  background: var(--surface-panel);
  overflow-wrap: anywhere;
}
.court.occupied {
  border-top: 3px solid var(--success);
  padding-top: 14px;
}
.court header {
  display: flex;
  justify-content: space-between;
  gap: 8px;
}
.court header strong {
  font-size: var(--text-lg);
}
.court header span,
.court p,
.versus {
  color: var(--ink-muted);
}
.court .versus {
  margin-block: 6px;
}
.court .el-button {
  margin-top: auto;
}
.court-idle {
  margin-block: auto;
  text-align: center;
}
.queue-title {
  margin-block: 24px 12px;
}
.queue-row {
  display: grid;
  grid-template-columns:
    minmax(140px, 1fr) minmax(200px, 2fr) minmax(180px, 1fr)
    110px;
  gap: 16px;
  align-items: center;
  padding: 16px 0;
  border-top: 1px solid var(--line);
}
.queue-row > div {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
  overflow-wrap: anywhere;
}
.queue-row span {
  color: var(--ink-muted);
}
.queue-row.resting .queue-state strong {
  color: var(--warning);
}
.queue-empty {
  padding: 28px 0;
  color: var(--ink-muted);
  border-top: 1px solid var(--line);
}
@media (max-width: 1100px) {
  .courts {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .queue-row {
    grid-template-columns: 1fr 1fr;
  }
  .queue-row > .el-button {
    justify-self: end;
  }
}
@media (max-width: 520px) {
  .courts {
    grid-template-columns: 1fr;
  }
  .court {
    min-height: 150px;
  }
  .queue-row {
    grid-template-columns: 1fr;
    gap: 12px;
  }
  .queue-row > .el-button {
    justify-self: start;
  }
}
</style>
