<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { ElMessageBox } from "element-plus";
import {
  resolveGroupTie,
  type Draw,
  type Match,
  type Tournament
} from "@/api/badminton";
import { errorMessage } from "./logic";
import GroupMatchDiagram from "./GroupMatchDiagram.vue";
import { groupProgress } from "./group-visual";

const props = defineProps<{ data: Tournament; draw: Draw; stale: boolean }>();
const emit = defineEmits<{
  open: [Match];
  updated: [Tournament];
  editing: [boolean];
  refresh: [];
}>();
const groupName = ref("");
const display = ref("diagram");
const selectedTeamId = ref<number | null>(null);
const pending = ref(false);
const error = ref("");
function locateOwnTeam() {
  const own = props.data.teams?.find(
    t =>
      t.category === props.draw.category &&
      t.members.some(m => m.id != null && m.id === props.data.viewer_id)
  );
  selectedTeamId.value = own?.id ?? null;
  groupName.value =
    props.draw.groups?.find(g => g.slots.some(s => s.team_id === own?.id))
      ?.name ??
    props.draw.groups?.[0]?.name ??
    "";
  display.value = "diagram";
}
defineExpose({ locateOwnTeam });
watch([() => props.draw.id, () => props.data.viewer_id], locateOwnTeam, {
  immediate: true
});
watch(groupName, value => {
  if (
    value &&
    !props.draw.groups
      ?.find(g => g.name === value)
      ?.slots.some(s => s.team_id === selectedTeamId.value)
  )
    selectedTeamId.value = null;
});
const categoryTeams = computed(
  () => props.data.teams?.filter(t => t.category === props.draw.category) ?? []
);
function selectTeam(id: number | null) {
  selectedTeamId.value = id;
  if (id !== null) {
    const group = props.draw.groups?.find(g =>
      g.slots.some(s => s.team_id === id)
    );
    if (group) groupName.value = group.name;
  }
}
const groups = computed(
  () =>
    props.draw.groups?.filter(
      g => !groupName.value || g.name === groupName.value
    ) ?? []
);
const name = (id: number | null) =>
  props.data.teams
    ?.find(t => t.id === id)
    ?.members.map(p => p.name)
    .join(" / ") ?? "待定";
const slot = (id: number | null) =>
  props.draw.groups?.flatMap(g => g.slots).find(s => s.team_id === id)?.slot ??
  "待定";
const matches = (group: string) =>
  props.draw.matches.filter(m => m.stage === "group" && m.group === group);
const womenSelection = computed(() => props.draw.qualification);
const qualified = (
  id: number,
  group: { qualified: boolean },
  rank: number | null
) =>
  womenSelection.value
    ? womenSelection.value.seeds.some(row => row.team_id === id)
    : group.qualified && !!rank && rank <= 2;
async function breakTie(group: string, ids: number[]) {
  if (pending.value || props.stale || !props.data.can_manage) return;
  pending.value = true;
  emit("editing", true);
  error.value = "";
  try {
    const expected = ids.map(slot);
    const { value } = await ElMessageBox.prompt(
      `仅登记现场公开抽签结果。请把 ${expected.join("、")} 按先后顺序填入，用空格分隔，例如 ${expected.join(" ")}。`,
      `${group} 组最终同分 · 登记抽签顺序`,
      {
        confirmButtonText: "下一步",
        cancelButtonText: "返回",
        inputValidator: input => {
          const values = (input ?? "")
            .trim()
            .toUpperCase()
            .split(/[\s,，、]+/);
          return (
            (values.length === ids.length &&
              new Set(values).size === ids.length &&
              values.every(v => expected.includes(v))) ||
            "必须逐一填写这些同分队号，不能遗漏或重复。"
          );
        }
      }
    );
    const ordered = value
      .trim()
      .toUpperCase()
      .split(/[\s,，、]+/)
      .map(s => ids.find(id => slot(id) === s)!);
    const { value: reason } = await ElMessageBox.prompt(
      "填写抽签见证人和结果说明，保留现场记录。",
      "确认同分处理依据",
      {
        confirmButtonText: "确认登记",
        cancelButtonText: "返回",
        inputValidator: input => !!input?.trim() || "请填写见证人和处理说明。"
      }
    );
    try {
      emit(
        "updated",
        await resolveGroupTie(
          props.draw.id,
          group,
          props.draw.version,
          ordered,
          reason.trim()
        )
      );
    } catch (e) {
      error.value = errorMessage(e);
      emit("refresh");
    }
  } catch {
    /* Dialog dismissed. */
  } finally {
    pending.value = false;
    emit("editing", false);
  }
}
</script>

<template>
  <section class="group-board">
    <div class="group-toolbar">
      <el-radio-group v-model="groupName" aria-label="小组筛选"
        ><el-radio-button value="">全部小组</el-radio-button
        ><el-radio-button
          v-for="group in draw.groups"
          :key="group.name"
          :value="group.name"
          >{{ group.name }} 组</el-radio-button
        ></el-radio-group
      >
      <div class="team-search">
        <label for="badminton-team-search">找队伍</label>
        <el-select
          id="badminton-team-search"
          :model-value="selectedTeamId"
          filterable
          clearable
          placeholder="姓名或队号"
          aria-label="按姓名或队号找队伍"
          @change="selectTeam($event || null)"
        >
          <el-option
            v-for="team in categoryTeams"
            :key="team.id"
            :value="team.id"
            :label="`${slot(team.id)} · ${name(team.id)}`"
          />
        </el-select>
      </div>
    </div>
    <div class="group-view-toolbar">
      <p class="group-help">
        <strong>组内每两队都打一场，输一场还能继续。</strong
        ><span>{{
          womenSelection
            ? "女双：六个小组第一名 + 成绩最好的两个第二名，晋级八强。"
            : "每组前两名晋级八强。"
        }}</span>
      </p>
      <el-radio-group v-model="display" aria-label="小组显示方式">
        <el-radio-button value="diagram">图形对战</el-radio-button>
        <el-radio-button value="standings">积分排名</el-radio-button>
      </el-radio-group>
    </div>
    <el-alert v-if="error" :title="error" type="error" :closable="false" />
    <section
      v-if="womenSelection && display === 'standings'"
      class="group-section"
    >
      <h3>女双跨组比较与八强名单</h3>
      <p>
        六组全部确认后，按胜场、净胜分、总得分排序；六个第一排1–6、最佳两个第二排7、8。同组对阵时交换7、8。
      </p>
      <el-alert
        v-if="!womenSelection.completed"
        title="尚未收齐六组成绩或小组同分未处理，不能确定女双八强。"
        type="info"
        :closable="false"
      />
      <el-table :data="womenSelection.standings" row-key="team_id">
        <el-table-column label="候选" width="105"
          ><template #default="{ row }">{{
            row.pool === "winners" ? "小组第一" : "小组第二"
          }}</template></el-table-column
        >
        <el-table-column prop="slot" label="原队号" width="85" />
        <el-table-column label="队员" min-width="185"
          ><template #default="{ row }">{{
            name(row.team_id)
          }}</template></el-table-column
        >
        <el-table-column prop="wins" label="胜场" width="70" />
        <el-table-column prop="point_difference" label="净胜分" width="85" />
        <el-table-column prop="points_for" label="总得分" width="85" />
      </el-table>
      <el-button
        v-for="tie in womenSelection.ties"
        :key="tie.pool + tie.team_ids.join(',')"
        :disabled="!data.can_manage || stale || pending"
        @click="breakTie(tie.pool, tie.team_ids)"
        >登记{{
          tie.pool === "winners" ? "第一名排序" : "最佳第二"
        }}同分抽签：{{ tie.team_ids.map(slot).join(" / ") }}</el-button
      >
      <p v-if="womenSelection.swapped">
        为避开同组首轮对阵，名单7、8已交换；原队号不变。
      </p>
      <el-table
        v-if="womenSelection.qualified"
        :data="womenSelection.seeds"
        row-key="seed"
      >
        <el-table-column prop="seed" label="八强名单号" width="120" />
        <el-table-column prop="slot" label="原队号" width="100" />
        <el-table-column label="队员" min-width="185"
          ><template #default="{ row }">{{
            name(row.team_id)
          }}</template></el-table-column
        >
      </el-table>
    </section>
    <article v-for="group in groups" :key="group.name" class="group-section">
      <header>
        <h3>
          {{ draw.category === "mixed" ? "混双" : "女双" }} {{ group.name }} 组
          <span class="group-count">{{ group.slots.length }} 支队伍</span>
        </h3>
        <el-tag
          :type="
            group.qualified ? 'success' : group.completed ? 'warning' : 'info'
          "
          >{{ groupProgress(group, matches(group.name)) }}</el-tag
        >
        <span
          >已结束
          {{ matches(group.name).filter(m => m.state === "completed").length }}
          / {{ matches(group.name).length }} 场</span
        >
      </header>
      <GroupMatchDiagram
        v-if="display === 'diagram'"
        :group="group"
        :matches="draw.matches"
        :teams="categoryTeams"
        :category="draw.category"
        :selected-team-id="selectedTeamId"
        @select="selectTeam"
        @open="emit('open', $event)"
      />
      <el-table
        v-else
        :data="group.standings"
        row-key="team_id"
        :row-class-name="
          ({ row }) =>
            qualified(row.team_id, group, row.rank) ? 'qualified-row' : ''
        "
      >
        <el-table-column label="排名" width="90"
          ><template #default="{ row }">{{
            row.rank ? `第 ${row.rank} 名` : "待定"
          }}</template></el-table-column
        >
        <el-table-column prop="slot" label="固定队号" width="100" />
        <el-table-column label="两名队员" min-width="200"
          ><template #default="{ row }">{{
            name(row.team_id)
          }}</template></el-table-column
        >
        <el-table-column prop="played" label="已打" width="65" align="right" />
        <el-table-column prop="wins" label="胜" width="60" align="right" />
        <el-table-column prop="losses" label="负" width="60" align="right" />
        <el-table-column
          prop="points_for"
          label="得分"
          width="75"
          align="right"
        />
        <el-table-column
          prop="points_against"
          label="失分"
          width="75"
          align="right"
        />
        <el-table-column
          prop="point_difference"
          label="净胜分"
          width="85"
          align="right"
        />
        <el-table-column label="出线" width="100"
          ><template #default="{ row }">{{
            group.qualified
              ? qualified(row.team_id, group, row.rank)
                ? "晋级八强"
                : womenSelection && row.rank <= 2 && !womenSelection.qualified
                  ? "待跨组确认"
                  : "小组结束"
              : group.completed
                ? "待同分确认"
                : "待全组完赛"
          }}</template></el-table-column
        >
      </el-table>
      <div v-if="group.completed && group.ties.length" class="tie-notice">
        <p>
          按本签表排名规则仍无法区分。请公开抽签并登记顺序，系统不会自行选队晋级。
        </p>
        <el-button
          v-for="(ids, index) in group.ties"
          :key="index"
          :disabled="!data.can_manage || stale || pending"
          @click="breakTie(group.name, ids)"
          >登记 {{ ids.map(slot).join(" / ") }} 同分抽签</el-button
        >
      </div>
    </article>
  </section>
</template>

<style scoped>
.group-board {
  font-size: var(--text-base);
  color: var(--ink-strong);
}
.group-help {
  display: grid;
  gap: 6px;
  font-size: var(--text-md);
  line-height: 1.6;
}
.group-help span {
  font-size: var(--text-base);
  color: var(--ink-muted);
}
.group-view-toolbar {
  display: flex;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
  align-items: center;
  padding-block: 12px 20px;
  border-bottom: 1px solid var(--line);
}
.team-search {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-left: auto;
  max-width: 100%;
}
.team-search .el-select {
  width: 290px;
  max-width: 100%;
}
.team-search label {
  flex-shrink: 0;
}
.group-count {
  font-size: var(--text-md);
  font-weight: 400;
  margin-left: 12px;
  color: var(--ink-muted);
}
.group-toolbar,
header {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  margin-block: 20px 14px;
}
.group-toolbar > span,
header > span {
  color: var(--ink-muted);
}
.group-section {
  margin-block: 24px 36px;
}
header h3 {
  margin-right: auto;
}
.tie-notice {
  margin-block: 12px;
  padding: 12px;
  background: color-mix(in srgb, var(--warning) 10%, transparent);
}
.tie-notice p {
  margin-bottom: 10px;
}
:deep(.qualified-row) {
  --el-table-tr-bg-color: color-mix(in srgb, var(--success) 7%, transparent);
}
@media (max-width: 640px) {
  .team-search {
    margin-left: 0;
    width: 100%;
  }
}
</style>
