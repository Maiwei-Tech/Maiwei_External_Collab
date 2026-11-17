<script setup lang="ts">
import { PREVIOUS_GROUP_FORMAT } from "./group-stage";

defineProps<{ legacy?: boolean; groupFormat?: string }>();
</script>
<template>
  <div class="match-rules">
    <template v-if="groupFormat === 'group-round-robin-top2-v1'">
      <p>
        已发布旧小组签表：女双4/4/5/5队、混双四组三队，共60场；各组前两名晋级。按原相互战绩同分规则排名。
      </p>
      <p>
        小组11分、八强及季军15分、半决赛21分一局；决赛21分三局两胜，所有局到分即止。当前新资料不改变该签表。
      </p>
    </template>
    <template v-else-if="!legacy || groupFormat === PREVIOUS_GROUP_FORMAT">
      <div class="round-rules">
        <div>
          <span>组内单循环</span><strong>11 分</strong
          ><span>每两队都交手一次</span>
        </div>
        <div>
          <span>八强 / 季军赛</span><strong>15 分</strong
          ><span>一局定胜负</span>
        </div>
        <div>
          <span>半决赛</span><strong>15 分</strong
          ><span>一局定胜负，负队打季军赛</span>
        </div>
        <div>
          <span>总决赛</span><strong>21 分 / 局</strong
          ><span>三局两胜，先赢 2 局</span>
        </div>
      </div>
      <ul>
        <li v-if="groupFormat === PREVIOUS_GROUP_FORMAT">
          已发布旧签表沿用原队号：女双18队分A–F六组，混双12队分A–D四组，各组三队；混双各组前两名出线，女双六个小组第一及最好的两个第二出线。共46场，不重新编号。
        </li>
        <li v-else>
          混双12队分A–D四组，女双18队分E–J六组，各组三队，全场30个队号不重复；混双各组前两名出线，女双六个小组第一及最好的两个第二出线。共46场。
        </li>
        <li>
          <strong>小组赛输一场仍要打完。</strong
          >每组1对2、1对3、2对3，每队两场；同项目同队只打每个对手一次。
          <template v-if="groupFormat === PREVIOUS_GROUP_FORMAT"
            >旧签表报队号必须带项目，如混双A1、女双A1。</template
          >
          <template v-else
            >球上只写队号，如A1、E1；姓名标签可写“女双E1”。</template
          >
        </li>
        <li>
          小组11分一局，10平下一球赢；八强、半决赛及季军15分一局，14平下一球赢。决赛21分三局两胜，20平须领先2分，29平先到30分赢。
        </li>
        <li>
          11分局先到6分、15分局先到8分换边；决赛局间换边，决胜局任一方先到11分换边。
        </li>
        <li>
          小组赛弃权按 11:0
          技术比分统计胜场和净胜分，登记弃权原因，无需填实打比分；淘汰赛弃权只登记获胜方。
        </li>
        <li>
          小组、女双跨组和八强名单排序统一按全组胜场 → 净胜分 → 总得分 →
          公开抽签。女双必须收齐六组全部成绩后才选出最佳两个第二，系统不会按队号暗排。
        </li>
        <li>
          混双八强为A第一-B第二、C第一-D第二、B第一-A第二、D第一-C第二。女双六个第一排名单1–6、入选第二排7、8，首轮1对8、4对5、2对7、3对6；同组相遇则交换7、8。
        </li>
        <li>
          4 片比赛场地共用，第 5 片只作热身。每队从上一场实际结束起至少休息 15
          分钟，不能因为空场就缩短；暂时轮休不记比赛或胜场。
        </li>
      </ul>
    </template>
    <template v-else>
      <p>以下为已发布旧签表的原规则，新小组赛方案不覆盖旧赛果。</p>
      <div class="round-rules">
        <div>
          <span>第一轮</span><strong>11 分</strong><span>一局定胜负</span>
        </div>
        <div>
          <span>第二轮</span><strong>15 分</strong><span>一局定胜负</span>
        </div>
        <div>
          <span>半决赛</span><strong>21 分</strong><span>一局定胜负</span>
        </div>
        <div>
          <span>总决赛</span><strong>21 分 / 局</strong
          ><span>五局三胜，先赢 3 局</span>
        </div>
      </div>
      <ul>
        <li>
          每球得分，先到指定分数即赢下该局；不加分，不要求领先两分。10 平、14
          平、20 平时，下一球决定该局胜负。
        </li>
        <li>
          混双、女双分别抽签并进行单败淘汰赛，输一场即淘汰。轮空直接晋级，不虚记比分。
        </li>
        <li>
          混双最终为 11 队时：首轮 8 队在四片场地打 4 场，3 队轮空，共晋级 7
          队；第二轮打 3 场、1 队轮空，产生四强；随后半决赛 2 场、总决赛 1
          场，共 4 轮、10
          场比赛。第二轮轮空位置在抽签时一并公开固定，由指定首轮比赛的胜者取得，不连续轮空。
        </li>
        <li>
          轮次按整个签表计算，不按某队实际出场次数计算。队数较少时省略前轮，半决赛与总决赛规则优先；超过四轮时，第一轮
          11 分，其余半决赛前轮次 15 分。
        </li>
        <li>
          报名结束后随机固定签位，公开上、下半区；不因刷新重新抽签。比分由管理员确认后公布并自动晋级。
        </li>
        <li>
          暂定四片场地，混双与女双共用。上一场确认结束后，双方均须休息满 15
          分钟才可进入下一场；按双方较晚的可开赛时间执行，场地空闲也不缩短休息。轮空不占用场地，不额外产生休息时间；原有休息时间仍然有效。
        </li>
        <li>
          管理员先确认场地与开赛，再在比赛结束时及时登记完整赛果。比赛间的休息从确认结束时计算；这不是同一场总决赛的局间休息规定。
        </li>
        <li>
          比赛安排在一下午，总决赛最多打 5
          局，请为两项决赛预留充足时间。具体开赛时间、场地待公布。
        </li>
      </ul>
    </template>
  </div>
</template>

<style scoped>
.match-rules {
  font-size: var(--text-base);
  color: var(--ink-body);
}
.round-rules {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  border-block: 1px solid var(--line);
}
.round-rules > div {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 16px;
  border-right: 1px solid var(--line);
}
.round-rules > div:last-child {
  border-right: 0;
}
.round-rules strong {
  font-size: var(--text-lg);
  color: var(--ink-strong);
}
ul {
  padding: 16px 0 0 20px;
  margin: 0;
}
li {
  margin: 8px 0;
  line-height: 1.7;
}
@media (max-width: 760px) {
  .round-rules {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .round-rules > div {
    border-bottom: 1px solid var(--line);
  }
}
</style>
