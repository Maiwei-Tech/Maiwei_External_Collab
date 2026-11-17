<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { Download, Refresh } from "@element-plus/icons-vue";
import { http } from "@/utils/http";
import type { Tournament } from "@/api/badminton";
import MatchRules from "./MatchRules.vue";
import {
  GROUP_FORMAT,
  PREVIOUS_GROUP_FORMAT,
  isThreeTeamGroupFormat
} from "./group-stage";
import { errorMessage } from "./logic";

const props = defineProps<{ data: Tournament }>();
interface SchedulePlan {
  counts: { women: number; mixed: number };
  courts: number;
  warmup_courts: number[];
  start_time: string;
  check_in: string;
  rest_minutes: number;
  match_count: number;
  estimated_finish: string;
  awards_start: string;
  awards_end: string;
  target_end: string;
  buffer_minutes: number;
  warnings: string[];
  sensitivity: { estimated_finish: string; awards_end: string };
  schedule: {
    code: string;
    stage: string;
    category: string;
    court: number;
    start: string;
    end: string;
    source_start: string;
    source_end: string;
    left: string;
    right: string;
    points: number;
    wins_required: number;
  }[];
}
const plan = ref<SchedulePlan>();
const loading = ref(false);
const exporting = ref("");
const error = ref("");
const category = ref("");
const schedule = computed(
  () =>
    plan.value?.schedule.filter(
      m => !category.value || m.category === category.value
    ) ?? []
);
const oldDraw = computed(() =>
  props.data.draws?.some(d => !isThreeTeamGroupFormat(d.format))
);
const groupFormat = computed(
  () =>
    props.data.draws?.find(d => d.category === "women")?.format ??
    props.data.draws?.[0]?.format ??
    GROUP_FORMAT
);
const previousNumbering = computed(
  () => groupFormat.value === PREVIOUS_GROUP_FORMAT
);
const prints = [
  {
    kind: "results-board",
    title: "公司版整张成绩看板",
    detail: "240×120cm · 混双与女双整板 · 公司标识、赛事主题与手写成绩空栏"
  },
  {
    kind: "results-panels",
    title: "公司版混双女双分板",
    detail: "两页各120×120cm · 第一页混双、第二页女双 · 每页含公司标识与赛事主题"
  }
];
async function load() {
  loading.value = true;
  error.value = "";
  try {
    plan.value = await http.request<SchedulePlan>(
      "get",
      "/api/badminton/event-plan"
    );
  } catch (e) {
    error.value = errorMessage(e);
  } finally {
    loading.value = false;
  }
}
async function download(kind: string, title: string) {
  if (exporting.value) return;
  exporting.value = kind;
  error.value = "";
  try {
    const blob = await http.request<Blob>(
      "get",
      `/api/badminton/print/${kind}`,
      { responseType: "blob" }
    );
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = `${title}.pdf`;
    anchor.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  } catch (e) {
    error.value = errorMessage(e);
  } finally {
    exporting.value = "";
  }
}
onMounted(load);
</script>

<template>
  <section class="event-plan">
    <div class="plan-heading">
      <h3>本次赛制与现场资料</h3>
      <el-button :icon="Refresh" :loading="loading" @click="load"
        >刷新排程</el-button
      >
    </div>
    <el-alert v-if="error" :title="error" type="error" :closable="false" />
    <el-alert
      v-if="oldDraw"
      title="检测到已经发布的旧签表：本页是新赛制资料，旧签表仍按发布时规则执行，不能覆盖重抽。"
      type="warning"
      :closable="false"
    />
    <p v-if="!oldDraw" class="plan-intro">
      <template v-if="previousNumbering"
        >已发布旧签表保留原队号：女双18队分A–F六组、混双12队分A–D四组，不重新编号。</template
      >
      <template v-else
        >混双12队分A–D四组、女双18队分E–J六组，全场30个队号不重复。</template
      >
      各组三队。混双每组前二晋级；女双六个第一及最佳两个第二晋级。共46场，每队至少两场，无淘汰轮空。
    </p>
    <p>
      四强赛就是半决赛，海报按“八强赛 → 半决赛 →
      决赛”绘制，另列季军赛，避免多算一轮。
    </p>
    <MatchRules :legacy="oldDraw" :group-format="groupFormat" />

    <section v-if="!oldDraw" class="field-guide">
      <h3>给参赛队员：记住这四件事</h3>
      <ol>
        <li>
          记住本队固定队号（例如“女双{{
            previousNumbering ? "A1" : "E1"
          }}”），两位队员贴相同队号，名字各填自己的。队号是抽签编号，不是排名。
        </li>
        <li>
          小组赛要打完本组全部对手，输了也继续候场；听“场次编号＋双方队号＋场地”的叫号。
        </li>
        <li>
          打完与裁判核对比分，休息满 15
          分钟再上场；不要自己按“赢了留场”决定下一场。
        </li>
        <li>
          本组全部打完后查积分榜：混双每组前两名进入八强；女双六个小组第一和最佳两个第二进入八强。半决赛输了仍要打季军赛。
        </li>
      </ol>
      <h3>给裁判和检录：一场一行，先核对再开打</h3>
      <ol>
        <li>
          <strong>开打前：</strong
          >核对场次编号、项目、双方固定队号和四人姓名；看 ERP
          的休息状态，双方都满15分钟才开赛。
        </li>
        <li>
          <strong>比赛中：</strong
          >小组11分；八强、半决赛、季军15分单局；总决赛21
          分三局两胜。按本场分制报分，明确发球方及发接球顺序；争议暂停交总裁判。
        </li>
        <li>
          <strong>封顶与换边：</strong>小组及15分单局到分即胜，10/14
          平下一球胜。决赛20平领先2分、29平先到30分；局间换边，决胜局11分换边。
        </li>
        <li>
          <strong>比赛后：</strong
          >双方确认逐局比分、胜者和实际结束时间；在本场对应行签字勾“已完成”，及时交管理员录入。
        </li>
        <li>
          出现弃权须交总裁判确认原因；小组赛按 11:0
          技术分统计，管理员选择“弃权处理”，不要编造实打比分。
        </li>
        <li>
          <strong>下一场：</strong
          >回到全循环清单叫号，逐行检查未打场次。三队组有人暂时休赛很正常，不是晋级，也不能跳过后续比赛。
        </li>
      </ol>
      <h3>{{ previousNumbering ? "已发布旧签表的队号" : "现场怎么抽签" }}</h3>
      <p v-if="previousNumbering">
        旧签表女双使用A1–F3，混双使用A1–D3；不同项目存在同号，纸表、号码贴和叫场必须带项目名称，如“女双A1”“混双A1”。保留实际抽签结果，不重新编号或重抽。
      </p>
      <p v-else>
        准备两个不透明箱和同规格乒乓球：混双12球写A1–D3，女双18球写E1–J3。球上只写队号，无需项目中文；全场30个队号不重复，两个箱分开。分项目依报名顺序每队派一人抽一球，不放回、不换球。
      </p>
      <p>
        一人唱号，一人登记“队号＋两名姓名”，队员复核。管理员在“现场抽签”按纸表逐队录入，另一位工作人员再复核，最后一次发布。ERP
        不重新随机分组。
      </p>
      <p>
        建议两位队员都在胸前或上臂贴同样的大队号，下面写自己的姓名；赛场叫完整队号，避免只叫“1
        号”。使用运动贴或号码布，汗湿脱落及时补贴；晋级后不换队号。
      </p>
    </section>

    <section class="print-section">
      <h3>下载打印资料</h3>
      <p>
        海报预留手写空栏，小组第一 / 第二为晋级来源；不要把队号 A1 当作 A
        组第一填写。按成品尺寸 1:1 打印，文件已含四周 3mm 出血。
      </p>
      <div v-for="item in prints" :key="item.kind" class="print-row">
        <div>
          <strong>{{ item.title }}</strong
          ><span>{{ item.detail }}</span>
        </div>
        <el-button
          :icon="Download"
          :loading="exporting === item.kind"
          :disabled="!!exporting && exporting !== item.kind"
          @click="download(item.kind, item.title)"
          >下载 PDF</el-button
        >
      </div>
    </section>

    <section v-if="plan" class="schedule-section">
      <h3>13:00 集合 · 13:10 比赛 · 4 片比赛场地＋第 5 片热身</h3>
      <p>
        {{ plan.check_in }} 签到，预计 {{ plan.estimated_finish }} 完赛，{{
          plan.awards_start
        }}
        颁奖，预计 {{ plan.awards_end }} 结束颁奖；活动目标仍为
        {{ plan.target_end }}
        前结束。场间休息至少
        {{ plan.rest_minutes }} 分钟。
      </p>
      <el-alert
        v-if="plan.buffer_minutes < 0"
        :title="`当前预算比原定 17:50 颁奖开始晚 ${-plan.buffer_minutes} 分钟，预计 ${plan.awards_end} 结束颁奖，存在超过 ${plan.target_end} 目标的风险。`"
        type="warning"
        :closable="false"
      />
      <el-alert
        v-for="(warning, index) in plan.warnings"
        :key="index"
        :title="warning"
        type="warning"
        :closable="false"
      />
      <p class="schedule-boundary">
        以下是排程预算，不是到时强制结束比赛；实际开赛以场地空闲和双方已休息满
        15 分钟为准。较慢耗时预计
        {{ plan.sensitivity.estimated_finish }} 完赛、{{
          plan.sensitivity.awards_end
        }}
        结束颁奖，可能超过 18:00。
      </p>
      <el-radio-group v-model="category" aria-label="排程项目筛选"
        ><el-radio-button value=""
          >全部 {{ plan.match_count }} 场</el-radio-button
        ><el-radio-button value="women">女双</el-radio-button
        ><el-radio-button value="mixed">混双</el-radio-button></el-radio-group
      >
      <el-table :data="schedule" row-key="code" max-height="620">
        <el-table-column prop="code" label="场次编号" width="105" />
        <el-table-column label="资料包原计划" width="145"
          ><template #default="{ row }"
            >{{ row.source_start }}–{{ row.source_end }}</template
          ></el-table-column
        >
        <el-table-column label="预计时段" width="145"
          ><template #default="{ row }"
            >{{ row.start }}–{{ row.end }}</template
          ></el-table-column
        >
        <el-table-column label="场地" width="80"
          ><template #default="{ row }"
            >{{ row.court }} 号</template
          ></el-table-column
        >
        <el-table-column label="双方 / 晋级来源" min-width="310"
          ><template #default="{ row }"
            >{{ row.left }} 对 {{ row.right }}</template
          ></el-table-column
        >
        <el-table-column label="计分" width="150"
          ><template #default="{ row }"
            >{{ row.points }} 分 ·
            {{ row.wins_required === 2 ? "三局两胜" : "一局" }}</template
          ></el-table-column
        >
      </el-table>
    </section>
  </section>
</template>

<style scoped>
.event-plan {
  font-size: var(--text-base);
  color: var(--ink-strong);
}
.plan-heading {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  margin-block: 16px;
}
.event-plan p {
  line-height: 1.8;
  margin-block: 12px !important;
}
.field-guide,
.print-section,
.schedule-section {
  border-top: 1px solid var(--line);
  margin-top: 28px;
  padding-top: 24px;
}
.field-guide h3 {
  margin-top: 20px !important;
}
ol {
  padding-left: 24px;
  line-height: 1.9;
}
li {
  margin-block: 8px;
}
.print-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding-block: 18px;
  border-bottom: 1px solid var(--line);
}
.print-row > div {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.print-row span,
.schedule-boundary {
  color: var(--ink-muted);
}
.el-alert {
  margin-block: 12px;
}
.schedule-section .el-table {
  margin-top: 16px;
}
@media (max-width: 640px) {
  .print-row {
    align-items: flex-start;
    flex-direction: column;
  }
}
</style>
