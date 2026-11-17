<script setup lang="ts">
// 考核指南(2026-09-22 定版口径):升级阶梯只由利润驱动,销量仅参考展示。
// 内容与 docs/modules/铺货人员考核.md、模型总览 xlsx 保持一致;改规则先改状态机再同步这里。
const visible = defineModel<boolean>({ required: true });
// 从卡片「考核月」点进来时,高亮该运营当前考核月的利润目标行(超12个月按 M12 封顶)。
const props = defineProps<{
  assessMonth?: number | null;
  operatorName?: string;
}>();
const activeMonth = () =>
  props.assessMonth ? Math.min(Number(props.assessMonth), 12) : 0;

const weeklyStates = [
  [
    "前4周观察",
    "人员首个店铺开卖第1—4周",
    "正常上新，只记录数据",
    "第5周开始考核"
  ],
  [
    "放宽权限/免考核",
    "上月实际或当月预估利润超过10万元",
    "正常上新，不累计下降",
    "每周更新利润后复核权限"
  ],
  ["正常", "未触发利润连续下降", "正常上新", "继续周度监控"],
  [
    "重点预警",
    "利润连续2周有效下降",
    "主管提前介入，定位利润下滑原因",
    "下降中断则回正常，再跌进整改第1周"
  ],
  [
    "整改第1周",
    "利润连续3次有效下降",
    "暂停新品采购并压缩上新，集中整改",
    "仍有≥2%下降则进入整改第2周"
  ],
  [
    "整改第2周",
    "第一次整改后仍有有效下降",
    "继续整改1周",
    "仍有≥2%下降则进入淘汰名单"
  ],
  ["淘汰名单", "两周整改均无效", "进入人员淘汰流程", "由管理层执行"]
];
const params = [
  [
    "利润免考核上限",
    "¥100,000",
    "上月实际或当月预估订单利润超过该值即放宽权限"
  ],
  [
    "有效下降幅度",
    "2%",
    "周环比利润降幅不足 2% 只提示：不计入连降，也不中断连降"
  ],
  ["新业务观察期", "4 周", "首个店铺开卖第 1—4 周不考核，第 5 周起计"],
  ["连续下降触发数", "3", "利润连续 3 次有效下降进入整改"],
  ["整改期", "1 + 1 周", "首次整改 1 个自然周；无效再给 1 周，仍无效进淘汰名单"]
];
// 个人开卖 12 个月利润目标(RMB)。合格线 = 范围最低标准,取消 80%/60% 缓冲档;
// 第1个月允许亏损(不超最大亏损标准),第2个月下限为负时以不亏为严格通过线。
const monthlyTargets = [
  ["第1个月", "允许亏损（不超过最大亏损标准）", "到货少，验证能否出单"],
  ["第2个月", "-500 ~ 2,000", "广告起量，亏损收窄"],
  ["第3个月", "2,000 ~ 8,000", "店铺整体利润平衡，判断跑通"],
  ["第4个月", "8,000 ~ 20,000", "进入稳定出单"],
  ["第5个月", "20,000 ~ 35,000", "利润率开始成型"],
  ["第6个月", "35,000 ~ 50,000", "接近5万利润"],
  ["第7个月", "50,000 ~ 65,000", "5万利润为合格线"],
  ["第8个月", "65,000 ~ 80,000", "稳定超过5万"],
  ["第9个月", "75,000 ~ 90,000", "优秀运营标准"],
  ["第10个月", "85,000 ~ 100,000", "高利润稳定输出"],
  ["第11个月", "95,000 ~ 110,000", "承担团队利润主力"],
  ["第12个月", "100,000 ~ 130,000", "年度成熟店标准"]
];
const monthly = [
  [
    "主指标·订单利润",
    "所有开卖人员",
    "当月订单毛利 / 当前月龄最低利润目标",
    "达成率<100% 即未达标，当月停止新品采购",
    "连续2个完整月未达利润100%，淘汰"
  ],
  [
    "亏损失控红线",
    "所有开卖人员",
    "超过最大亏损标准",
    "当月强预警，停止盲目扩品",
    "连续2个月触发亏损失控，淘汰"
  ],
  [
    "资金占用红线",
    "所有使用采购额度人员",
    "占用≥100% 且利润达成率<150%",
    "停止采购",
    "触发后30天仍未释放(<95%)且利润未达150%，淘汰"
  ],
  ["考试红线", "未转正人员", "考试 <70 分", "不予转正", "不予转正并淘汰"]
];
</script>

<template>
  <el-drawer v-model="visible" title="周趋势考核指南" size="min(760px, 100vw)">
    <div class="guide">
      <h3>一、按人员维度的自然周趋势管理整改模型</h3>
      <ul>
        <li>
          同一人员名下<strong>所有店铺合并</strong>统计，按自然周（周一至周日）取已结束的完整周。
        </li>
        <li>
          <strong>利润周环比下降即提示</strong>；降幅不足 2%
          只提示，不计入连降、也不中断连降。
        </li>
        <li>
          利润<strong>连续 2 周有效下降</strong>进入重点预警，由主管提前介入。
        </li>
        <li>利润<strong>连续 3 周下降达到 2%</strong>，暂停上新并进入整改。</li>
        <li>
          <strong>连续两周整改无效</strong>，列入淘汰名单（由管理层执行）。
        </li>
        <li>
          新业务<strong>前 4 周只观察</strong>；上月实际或当月预估利润超过
          <strong>10 万元放宽权限</strong>。
        </li>
      </ul>
      <p class="hint">
        页面中的销量曲线与销量数字仅作经营参考展示，<strong>不参与考核判定</strong>。
      </p>

      <h3>二、状态与动作对照</h3>
      <table>
        <thead>
          <tr>
            <th>状态</th>
            <th>进入条件</th>
            <th>本周动作</th>
            <th>下一周判断</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="r in weeklyStates" :key="r[0]">
            <td>
              <strong>{{ r[0] }}</strong>
            </td>
            <td>{{ r[1] }}</td>
            <td>{{ r[2] }}</td>
            <td>{{ r[3] }}</td>
          </tr>
        </tbody>
      </table>

      <h3>三、规则参数</h3>
      <table>
        <thead>
          <tr>
            <th>参数</th>
            <th>当前值</th>
            <th>执行口径</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="r in params" :key="r[0]">
            <td>{{ r[0] }}</td>
            <td>
              <strong>{{ r[1] }}</strong>
            </td>
            <td>{{ r[2] }}</td>
          </tr>
        </tbody>
      </table>

      <h3>四、个人开卖 12 个月利润目标（RMB）</h3>
      <p class="hint">
        利润以既定目标<strong>范围最低标准为合格线</strong>，取消 80%/60%
        缓冲档；月龄按开卖起点次月 1 号起算（开售当月不算）。
        <template v-if="activeMonth()">
          当前查看：<strong
            >{{ operatorName }} · 考核月 M{{ activeMonth() }}</strong
          >
        </template>
      </p>
      <table>
        <thead>
          <tr>
            <th>考核月</th>
            <th>利润目标（合格线 = 下限）</th>
            <th>管理判断</th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="(r, index) in monthlyTargets"
            :key="r[0]"
            :class="{ active: activeMonth() === index + 1 }"
          >
            <td>
              <strong>{{ r[0] }}</strong>
              <span v-if="activeMonth() === index + 1" class="me"
                >← {{ operatorName }} 当前考核月</span
              >
            </td>
            <td>{{ r[1] }}</td>
            <td>{{ r[2] }}</td>
          </tr>
        </tbody>
      </table>

      <h3>五、月度淘汰红线（正式通知口径）</h3>
      <table>
        <thead>
          <tr>
            <th>模块</th>
            <th>适用对象</th>
            <th>触发条件</th>
            <th>处理动作</th>
            <th>最终淘汰口径</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="r in monthly" :key="r[0]">
            <td>
              <strong>{{ r[0] }}</strong>
            </td>
            <td>{{ r[1] }}</td>
            <td>{{ r[2] }}</td>
            <td>{{ r[3] }}</td>
            <td class="danger">{{ r[4] }}</td>
          </tr>
        </tbody>
      </table>
      <p class="hint">配套说明（正式通知）：</p>
      <ul>
        <li>① 首次触发红线后，新开新品由<strong>中台接管上架</strong>。</li>
        <li>
          ② 利润达成 <strong>150%+</strong> 可享受对应宽限政策（资金红线可再给
          15 天改善；考试不作为淘汰依据但仍需补考完成）。
        </li>
        <li>
          ③ 连续两月利润 ≥5 万，资金占用上限为<strong>月订单利润 6 倍</strong>。
        </li>
      </ul>

      <h3>六、数据说明</h3>
      <ul>
        <li>
          利润为当前口径，成本结算可能<strong>回溯调整历史周</strong>；正式整改/淘汰判定以主管确认为准。
        </li>
        <li>
          本页状态与<strong>负责人看板同源</strong>（同一接口同一缓存），两处结论一致。
        </li>
        <li>
          主管谈话与动作请在卡片右侧「负责人记录」留痕 ——
          该记录同时进入响应账本作为已行动依据。
        </li>
      </ul>
    </div>
  </el-drawer>
</template>

<style scoped lang="scss">
.guide {
  font-size: 14px;
  color: var(--ink-body);
  line-height: 1.8;
  h3 {
    font-size: 15px;
    font-weight: 700;
    color: var(--ink-strong);
    margin: 18px 0 8px;
    &:first-child {
      margin-top: 0;
    }
  }
  ul {
    padding-left: 20px;
    margin: 8px 0;
  }
  li {
    margin: 4px 0;
  }
  table {
    width: 100%;
    border-collapse: collapse;
    margin: 8px 0 12px;
    font-size: 13.5px;
    th,
    td {
      border: 1px solid var(--line);
      padding: 6px 10px;
      text-align: left;
      vertical-align: top;
    }
    th {
      background: var(--surface-sunken);
      color: var(--ink-strong);
      white-space: nowrap;
    }
  }
  .danger {
    color: var(--danger);
  }
  tr.active td {
    background: color-mix(in srgb, var(--brand-600) 12%, transparent);
  }
  .me {
    margin-left: 8px;
    font-size: 13.5px;
    font-weight: 700;
    color: var(--brand-600);
    white-space: nowrap;
  }
  .hint {
    background: var(--surface-sunken);
    border-radius: 8px;
    padding: 8px 12px;
    margin: 8px 0;
    color: var(--ink-muted);
  }
}
</style>
