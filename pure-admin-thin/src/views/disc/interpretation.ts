// DISC 四型解读文案(权威释义,移植自验证过的原型 DISC性格测试.html)。
// 结果页(候选人)与 HR 记录详情共用,单一事实源。

export type DiscCode = "D" | "I" | "S" | "C";

export interface DiscTypeMeta {
  code: DiscCode;
  name: string; // 如 "D 支配型"
  short: string; // 如 "支配"
  animal: string; // 如 "老虎 Tiger"
  animalCn: string; // 如 "老虎"
  color: string;
  axis: string;
  keys: string[];
  plus: string[];
  minus: string[];
  drive: string;
  fear: string;
  talk: string;
  jobs: string;
}

// D 红 / I 琥珀 / S 绿 / C 蓝 —— DISC 通行语义色(非应用主题色)
export const DISC_COLORS: Record<DiscCode, string> = {
  D: "#d9483b",
  I: "#e3a52b",
  S: "#3e9a6d",
  C: "#3a6ea5"
};

export const DISC_TYPES: Record<DiscCode, DiscTypeMeta> = {
  D: {
    code: "D",
    name: "D 支配型",
    short: "支配",
    animal: "老虎 Tiger",
    animalCn: "老虎",
    color: DISC_COLORS.D,
    axis: "主动 / 外向 × 任务导向 —— 行动快、对事不对人",
    keys: ["果断、直接、结果导向、好胜、自信、敢冒险、要掌控"],
    plus: [
      "天生的领导者，敢拍板、决策快",
      "目标感强、推动力大，敢承担责任",
      "面对挑战和压力不退缩，能掌局"
    ],
    minus: [
      "容易显得强势、咄咄逼人",
      "急躁、不耐烦，独断专行",
      "只盯结果，忽视他人感受与过程"
    ],
    drive: "赢、掌控、达成结果、接受挑战",
    fear: "失去掌控、被人占便宜",
    talk: "对 D 沟通：直接讲结论和重点、谈结果和效率、给他选择权，别铺垫太长、别绕弯子。",
    jobs: "管理 / 领导、创业、攻坚型销售，以及需要快速决策、敢于掌局的角色。"
  },
  I: {
    code: "I",
    name: "I 影响型",
    short: "影响",
    animal: "孔雀 Peacock",
    animalCn: "孔雀",
    color: DISC_COLORS.I,
    axis: "主动 / 外向 × 人际导向 —— 行动快、关注人",
    keys: ["外向、热情、有说服力、乐观、善社交、有感染力"],
    plus: [
      "沟通与说服力强，擅长建立关系",
      "能激励鼓舞他人，点子多、有创意",
      "乐观有亲和力，能带动气氛"
    ],
    minus: [
      "不重细节、虎头蛇尾",
      "冲动、过度乐观，容易轻信",
      "不善倾听，情绪外露、易受影响"
    ],
    drive: "被认可、被喜欢、社交、影响他人",
    fear: "被冷落、失去社会认可",
    talk: "对 I 沟通：热情互动、给舞台和肯定、多谈人和愿景，允许他表达，别只甩冰冷的数据和细节。",
    jobs: "销售、市场、公关、品牌、客户关系、培训，以及需要社交魅力和感染力的角色。"
  },
  S: {
    code: "S",
    name: "S 稳健型",
    short: "稳健",
    animal: "考拉 Koala",
    animalCn: "考拉",
    color: DISC_COLORS.S,
    axis: "沉稳 / 内敛 × 人际导向 —— 节奏稳、关注人",
    keys: ["耐心、可靠、有同理心、忠诚、配合、重和谐"],
    plus: [
      "可靠稳定，是优秀的倾听者",
      "善协作、能建立信任，化解冲突",
      "营造安全感，团队的黏合剂"
    ],
    minus: [
      "抗拒变化，适应新环境慢",
      "不善拒绝、过度迁就，回避冲突",
      "决策慢、缺乏主见，容易自我否定"
    ],
    drive: "稳定、安全感、和谐、归属",
    fear: "突如其来的变化、冲突、失去安全感",
    talk: "对 S 沟通：温和有耐心、循序渐进、给足安全感和准备时间，表达真诚关心，别逼他当场拍板。",
    jobs: "HR、行政、客服、运营支持、护理 / 咨询，以及需要稳定、耐心与协作的角色。"
  },
  C: {
    code: "C",
    name: "C 谨慎型",
    short: "谨慎",
    animal: "猫头鹰 Owl",
    animalCn: "猫头鹰",
    color: DISC_COLORS.C,
    axis: "沉稳 / 内敛 × 任务导向 —— 节奏稳、对事不对人",
    keys: ["精确、有条理、重质量、善分析、注重细节、客观"],
    plus: [
      "逻辑严谨、注重细节，追求高质量",
      "有标准、有流程，做事系统化",
      "客观理性、依据事实，可靠可信"
    ],
    minus: [
      "过度追求完美，决策慢",
      "僵化、拘泥流程，不够变通",
      "过度谨慎，对人显得疏离、挑剔"
    ],
    drive: "正确、精确、质量、凡事有据可依",
    fear: "被批评、出错、做没把握的事",
    talk: "对 C 沟通：讲逻辑摆数据、给细节和思考时间、按流程来，别施压催促、别只靠情绪和感觉。",
    jobs: "财务 / 会计、研发、质量管理、数据分析、项目管理，以及需要精确与标准的角色。"
  }
};

export const DISC_ORDER: DiscCode[] = ["D", "I", "S", "C"];

// "D 支配 · 老虎"
export function typeShortLabel(code: DiscCode | null | undefined): string {
  if (!code || !DISC_TYPES[code]) return "—";
  const t = DISC_TYPES[code];
  return `${t.code} ${t.short} · ${t.animalCn}`;
}
