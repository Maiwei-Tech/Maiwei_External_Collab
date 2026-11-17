// MBTI 十六型解读文案 —— 单一事实源。
// 结果页、在线考试「性格测评」页签、HR 记录抽屉共用,别再抄第二份。
//
// ⚠️ 文案为本项目原创,基于荣格类型论与 Myers 公开著述的通用描述撰写。
// **不得**从 16Personalities / MBTI® 官方材料复制文案或型号昵称 —— 那些受版权保护,
// 且本测评本就不是官方 MBTI®(题库是开源 OEJTS,见 backend/mbti/instrument.py)。
//
// 写作纪律:描述的是**偏好**,不是能力高低,也不是性格好坏。
// 任何一句话都不该读起来像「这种人适合/不适合做某岗位」。
import type { MbtiDim, MbtiLetter } from "@/api/mbti";

export interface PoleMeta {
  letter: MbtiLetter;
  name: string;
  en: string;
  blurb: string;
}

/** 八极。name 用通行中文译名,blurb 只讲「精力/信息/决策/节奏从哪来」。 */
export const POLES: Record<MbtiLetter, PoleMeta> = {
  E: {
    letter: "E",
    name: "外倾",
    en: "Extraversion",
    blurb: "在与人来回中攒起精神,想法边说边成形,热闹之后觉得充电了。"
  },
  I: {
    letter: "I",
    name: "内倾",
    en: "Introversion",
    blurb: "在安静里回血,想清楚了再开口,长时间社交之后需要独处补回来。"
  },
  S: {
    letter: "S",
    name: "实感",
    en: "Sensing",
    blurb: "先看清眼前的事实、细节和已经验证过的做法,踏实推进。"
  },
  N: {
    letter: "N",
    name: "直觉",
    en: "Intuition",
    blurb: "先抓模式、关联和可能性,对「还能怎样」比「现在如何」更来劲。"
  },
  T: {
    letter: "T",
    name: "思考",
    en: "Thinking",
    blurb: "决策时先摆逻辑与标准,力求前后一致、对事不对人。"
  },
  F: {
    letter: "F",
    name: "情感",
    en: "Feeling",
    blurb: "决策时先掂量对人的影响与价值取向,重视关系与共识。"
  },
  J: {
    letter: "J",
    name: "判断",
    en: "Judging",
    blurb: "喜欢定下来:有计划、有节点、有结论,事情落听了才安心。"
  },
  P: {
    letter: "P",
    name: "感知",
    en: "Perceiving",
    blurb: "喜欢留口子:边走边看、随时调整,过早锁死反而难受。"
  }
};

export interface DimMeta {
  dim: MbtiDim;
  title: string;
  question: string;
  low: MbtiLetter; // 原始分 ≤ 24 那一端
  high: MbtiLetter; // 原始分 > 24 那一端
}

/** 四条对立轴。low/high 与后端维度名的两个字母一一对应(IE = 低 I 高 E)。 */
export const DIMENSIONS: DimMeta[] = [
  {
    dim: "IE",
    title: "精力从哪来",
    question: "独处回血,还是人群充电?",
    low: "I",
    high: "E"
  },
  {
    dim: "SN",
    title: "先看什么",
    question: "先看事实细节,还是先看模式可能?",
    low: "S",
    high: "N"
  },
  {
    dim: "FT",
    title: "怎么下判断",
    question: "先掂量人和价值,还是先摆逻辑标准?",
    low: "F",
    high: "T"
  },
  {
    dim: "JP",
    title: "怎么安排",
    question: "先定下来,还是先留口子?",
    low: "J",
    high: "P"
  }
];

export interface TypeMeta {
  code: string;
  nickname: string;
  tagline: string;
  summary: string;
  strengths: string[];
  watchouts: string[];
  collaboration: string;
}

/** 16 型。nickname 为本项目自拟的描述性称呼,不使用任何商标化的型号别名。 */
export const TYPES: Record<string, TypeMeta> = {
  ISTJ: {
    code: "ISTJ",
    nickname: "稳务型",
    tagline: "说到就办到,记录留得住",
    summary:
      "偏好把事实、流程和承诺都落在实处。对既有规范有天然的尊重,交出去的东西通常经得起复查。变化来临时,更希望先看清代价再动。",
    strengths: ["把细节和期限守住", "口径前后一致", "复盘时拿得出记录"],
    watchouts: [
      "对新做法可能先本能地挑毛病",
      "标准容易不自觉套到别人身上",
      "临时改需求时消耗较大"
    ],
    collaboration: "给足背景和提前量,他们能把事情办得很稳;临时插队请说明取舍。"
  },
  ISFJ: {
    code: "ISFJ",
    nickname: "守护型",
    tagline: "记得住谁需要什么",
    summary:
      "偏好在具体事务里照顾到具体的人。对同事的处境和习惯格外敏感,常常悄悄补上别人漏掉的那一块。不太主动争功。",
    strengths: [
      "把琐碎的事接住",
      "记得住别人的偏好和难处",
      "交付前会替使用者想一遍"
    ],
    watchouts: ["容易揽太多而不吭声", "冲突面前倾向回避", "自己的需求说得太晚"],
    collaboration: "主动问一句「你手上还能接吗」,比等他们开口有效得多。"
  },
  INFJ: {
    code: "INFJ",
    nickname: "洞察型",
    tagline: "先想明白意义,再谈做法",
    summary:
      "偏好从人和长期走向里找规律,对「这件事到底为了什么」比对具体步骤更在意。表达时慢热,但一旦讲出来往往切中要害。",
    strengths: [
      "看得出没说出口的问题",
      "对方向有稳定的判断",
      "一对一沟通有穿透力"
    ],
    watchouts: [
      "标准高到自己也难达到",
      "想得太久才开口",
      "把别人的情绪扛在自己身上"
    ],
    collaboration: "问「你觉得这事的意义在哪」,比催进度更能拿到他们的真实判断。"
  },
  INTJ: {
    code: "INTJ",
    nickname: "谋略型",
    tagline: "先搭骨架,再谈细节",
    summary:
      "偏好把复杂问题拆成结构,然后按自己的推演往前推。对逻辑漏洞敏感,也乐意为长期正确牺牲短期顺畅。",
    strengths: ["系统性地想问题", "敢于推翻不成立的前提", "长线规划有耐心"],
    watchouts: [
      "表达偏简,容易被读成冷淡",
      "不耐烦解释已经想通的部分",
      "低估执行层的现实摩擦"
    ],
    collaboration:
      "直接摆事实和逻辑最有效;想推翻他们的结论,拿反例而不是拿态度。"
  },
  ISTP: {
    code: "ISTP",
    nickname: "拆解型",
    tagline: "上手弄明白它怎么坏的",
    summary:
      "偏好动手搞清楚机制,遇到问题先摸再说。冷静、务实,危机里往往最不慌的那个。对冗长的会议缺乏耐心。",
    strengths: ["排障和上手能力强", "临场判断快", "不被情绪带偏"],
    watchouts: ["嫌流程和文档麻烦", "长期规划兴趣低", "话少,进度不主动同步"],
    collaboration: "给问题、给权限,别给一堆步骤;进度记得主动去问。"
  },
  ISFP: {
    code: "ISFP",
    nickname: "体感型",
    tagline: "做出来的东西要对味",
    summary:
      "偏好用具体的感受和手感判断好坏,对细节的品质有自己的尺子。不爱争辩,但在自己在意的事上很难被说服。",
    strengths: ["对质感和体验敏锐", "手上功夫扎实", "不给人压迫感"],
    watchouts: ["不满意时容易闷着", "抗拒被硬性规范", "自我评价偏低"],
    collaboration: "反馈请具体到「哪一处、为什么」,泛泛的否定会直接关掉沟通。"
  },
  INFP: {
    code: "INFP",
    nickname: "理想型",
    tagline: "得先说服自己,才做得动",
    summary:
      "偏好从内在价值出发做判断,认同了就投入很深。对人的处境有天然的共情,也对不真诚的东西格外敏感。",
    strengths: ["表达和叙事有感染力", "认定的事很能坚持", "看得见个体差异"],
    watchouts: [
      "标准与现实之间容易内耗",
      "不喜欢的任务拖得久",
      "批评容易被听成否定人"
    ],
    collaboration: "先讲清「为什么值得做」,再谈排期;顺序反了就很难推动。"
  },
  INTP: {
    code: "INTP",
    nickname: "思辨型",
    tagline: "先把概念理清楚再说",
    summary:
      "偏好把问题抽象成模型来玩,享受推翻自己的过程。对精确用词很在意,常在别人以为已达成共识的地方提出异议。",
    strengths: ["逻辑清晰,能发现隐藏假设", "学新东西快", "不被权威结论吓住"],
    watchouts: [
      "容易停在「想清楚」而不收口",
      "不耐烦重复性工作",
      "沟通里省略太多中间步骤"
    ],
    collaboration: "给明确的收口时间点;讨论时请他们把推理讲全,而不是只给结论。"
  },
  ESTP: {
    code: "ESTP",
    nickname: "应变型",
    tagline: "先动起来再调整",
    summary:
      "偏好在真实场景里试出答案,反应快、不怕出错。谈判和救火时状态最好,长周期的铺垫则容易失去兴趣。",
    strengths: ["推进速度快", "现场应变强", "谈得下来"],
    watchouts: ["跳过必要的准备", "对长期影响估计不足", "不爱写下来"],
    collaboration: "把决定和结论当场记下来,否则事后各说各话。"
  },
  ESFP: {
    code: "ESFP",
    nickname: "现场型",
    tagline: "让气氛先转起来",
    summary:
      "偏好在人群和现场里工作,把注意力放在当下的真实反馈上。容易把僵住的场面重新带活。",
    strengths: ["点燃团队情绪", "对人的反应敏锐", "落地执行不拖泥带水"],
    watchouts: [
      "长线安排容易松",
      "被打断后难回到深度工作",
      "回避沉闷但必要的环节"
    ],
    collaboration: "把长任务切成看得见的小段,反馈越及时越有效。"
  },
  ENFP: {
    code: "ENFP",
    nickname: "点火型",
    tagline: "可能性多到用不完",
    summary:
      "偏好在人和想法之间牵线,总能看到还没被试过的路。热情来得快,收尾需要外部节奏帮忙。",
    strengths: ["带得动人", "点子密度高", "跨部门牵线自然"],
    watchouts: ["开的头比收的尾多", "细节和流程容易漏", "承诺给得偏快"],
    collaboration:
      "给他们探索空间,但把交付节点写死;收尾阶段配一个 J 型搭档最省心。"
  },
  ENTP: {
    code: "ENTP",
    nickname: "破题型",
    tagline: "这个前提真的成立吗",
    summary:
      "偏好从反方向捅一捅既有方案,靠辩论把问题想透。对停滞和套话的容忍度很低。",
    strengths: ["快速找到方案的软肋", "点子转化快", "不怕挑战共识"],
    watchouts: ["为辩而辩,容易伤人不自知", "兴趣转移快", "落地耐心有限"],
    collaboration:
      "把他们的质疑当免费压力测试;但请明确区分「现在是发散」还是「已经定了」。"
  },
  ESTJ: {
    code: "ESTJ",
    nickname: "执行型",
    tagline: "谁在什么时候交什么",
    summary:
      "偏好把事情组织起来,定责任、定节点、定标准,然后盯着它落地。对含糊其辞的进度汇报没耐心。",
    strengths: ["推进力强", "分工清楚", "该拍板时拍得下去"],
    watchouts: ["容易显得强硬", "对例外情况不够宽容", "先给结论再听解释"],
    collaboration: "汇报请直接给结论、风险和你要什么支持,铺垫越短越好。"
  },
  ESFJ: {
    code: "ESFJ",
    nickname: "协调型",
    tagline: "把人和事都对齐",
    summary:
      "偏好在协作里维持秩序与温度,主动张罗、主动确认。对团队里的紧张气氛很敏感,常第一个去化解。",
    strengths: ["跨人协调顺畅", "把事情安排周到", "团队氛围的稳定器"],
    watchouts: ["太在意别人评价", "回避必要的冲突", "把不属于自己的责任接过来"],
    collaboration:
      "明确表达认可;有分歧时把「对事」说清楚,别让他们误读成关系问题。"
  },
  ENFJ: {
    code: "ENFJ",
    nickname: "引导型",
    tagline: "把人带到他该在的位置",
    summary:
      "偏好通过影响人来推动事,擅长看出每个人的状态并给出恰当的推力。对团队的共同目标投入很深。",
    strengths: ["组织和带动力强", "会给反馈也会给台阶", "把共识凝出来"],
    watchouts: ["替别人做太多", "对负面反馈内耗", "理想化团队关系"],
    collaboration: "他们会主动照顾全场,记得反过来问一句他们自己怎么样。"
  },
  ENTJ: {
    code: "ENTJ",
    nickname: "统筹型",
    tagline: "目标定了,路径我来铺",
    summary:
      "偏好把资源、节奏和人一起纳入调度,朝明确目标推进。决策快,也乐于为结果承担责任。",
    strengths: ["目标感强", "资源调度果断", "扛得住压力"],
    watchouts: ["节奏压得别人喘不过气", "不自觉打断他人", "对慢热的人缺少耐心"],
    collaboration: "带着方案和数据去谈;反对意见要给替代路径,不要只给顾虑。"
  }
};

/** 取型号解读;传入未知/空值时返回 null,由调用方决定空态。 */
export function typeMeta(code: string | null | undefined): TypeMeta | null {
  if (!code) return null;
  return TYPES[code.toUpperCase()] ?? null;
}

/** 组合成「四个字母各自的中文名」,如 ENFP → 外倾 · 直觉 · 情感 · 感知 */
export function letterNames(code: string | null | undefined): string {
  if (!code) return "";
  return code
    .toUpperCase()
    .split("")
    .map(ch => POLES[ch as MbtiLetter]?.name ?? ch)
    .join(" · ");
}

// ===========================================================================
// 八维认知功能(功能栈)
//
// 四字母 → 功能栈是 Myers / Harold Grant 那套**确定性映射**,不需要新题目、
// 也不需要新数据 —— 所以这里是**推导**,不是硬编码 16 张表(表越大越容易抄错)。
// `interpretation.test.ts` 用一份独立手写的 16 型期望表来交叉验证这个推导。
//
// 规则:
//   1. J 型 → 判断功能(T/F)外倾、知觉功能(S/N)内倾;P 型反过来
//   2. 主导 = 四个字母里 E/I 指定的那个朝向上的功能
//   3. 辅助 = 另一个(朝向与主导相反)
//   4. 第三 = 辅助功能的对立面,朝向同主导
//   5. 劣势 = 主导功能的对立面,朝向同辅助
// ===========================================================================

export type FunctionCode =
  | "Ne"
  | "Ni"
  | "Se"
  | "Si"
  | "Te"
  | "Ti"
  | "Fe"
  | "Fi";

export interface FunctionMeta {
  code: FunctionCode;
  name: string;
  en: string;
  blurb: string;
}

export const FUNCTIONS: Record<FunctionCode, FunctionMeta> = {
  Ne: {
    code: "Ne",
    name: "外倾直觉",
    en: "Extraverted Intuition",
    blurb:
      "往外抓可能性 —— 一件事能岔出多少条路、还能怎么组合。点子密度高,收口靠别的功能。"
  },
  Ni: {
    code: "Ni",
    name: "内倾直觉",
    en: "Introverted Intuition",
    blurb:
      "往里收敛成一个走向 —— 攒够线索后忽然「看见」结论,但常常说不清中间怎么来的。"
  },
  Se: {
    code: "Se",
    name: "外倾实感",
    en: "Extraverted Sensing",
    blurb:
      "盯住当下正在发生的事 —— 现场、细节、对方的即时反应。反应快,不爱纸上谈兵。"
  },
  Si: {
    code: "Si",
    name: "内倾实感",
    en: "Introverted Sensing",
    blurb:
      "拿眼前和过去的经验比对 ——「上次是这么做的、那次出过什么问题」。稳,但对没先例的事偏保守。"
  },
  Te: {
    code: "Te",
    name: "外倾思考",
    en: "Extraverted Thinking",
    blurb: "把外部世界组织起来 —— 定标准、排流程、要结果。见效快,容易显得强硬。"
  },
  Ti: {
    code: "Ti",
    name: "内倾思考",
    en: "Introverted Thinking",
    blurb:
      "在心里把逻辑理顺 —— 定义要精确、前后不能自相矛盾。想得清楚,但不一定想收口。"
  },
  Fe: {
    code: "Fe",
    name: "外倾情感",
    en: "Extraverted Feeling",
    blurb:
      "读场上的气氛和别人的需要 —— 主动维持关系与共识。容易接下不属于自己的责任。"
  },
  Fi: {
    code: "Fi",
    name: "内倾情感",
    en: "Introverted Feeling",
    blurb:
      "对照自己那杆内在的秤 ——「这事对不对得起我自己」。认定了很难动摇,也不太爱解释。"
  }
};

export type StackRole = "dominant" | "auxiliary" | "tertiary" | "inferior";

export const STACK_ROLES: Record<StackRole, { label: string; hint: string }> = {
  dominant: {
    label: "主导",
    hint: "最顺手、几乎不费力的那个。放松的时候是它在开车。"
  },
  auxiliary: {
    label: "辅助",
    hint: "给主导配平的副驾。用得起来,人就不容易走极端。"
  },
  tertiary: {
    label: "第三",
    hint: "时灵时不灵。状态好时是加分项,状态差时容易显得幼稚。"
  },
  inferior: {
    label: "劣势",
    hint: "最费劲、也最容易被戳到的地方。疲惫或高压时会以别扭的方式冒出来。"
  }
};

export interface StackEntry {
  role: StackRole;
  roleLabel: string;
  roleHint: string;
  fn: FunctionMeta;
}

const OPPOSITE_FN: Record<string, "S" | "N" | "T" | "F"> = {
  S: "N",
  N: "S",
  T: "F",
  F: "T"
};

const VALID = [/^[EI]$/, /^[SN]$/, /^[TF]$/, /^[JP]$/];

/** 四字母 → 四层功能栈。类型码非法时返回 null(由调用方决定空态)。 */
export function functionStack(
  code: string | null | undefined
): StackEntry[] | null {
  if (!code) return null;
  const letters = code.toUpperCase().split("");
  if (letters.length !== 4) return null;
  if (!letters.every((ch, i) => VALID[i].test(ch))) return null;

  const [ei, sn, tf, jp] = letters;

  // J:判断功能朝外;P:知觉功能朝外
  const judging = { fn: tf, att: jp === "J" ? "e" : "i" };
  const perceiving = { fn: sn, att: jp === "J" ? "i" : "e" };

  // 主导 = 朝向与 E/I 一致的那个
  const wanted = ei === "E" ? "e" : "i";
  const dominant = judging.att === wanted ? judging : perceiving;
  const auxiliary = dominant === judging ? perceiving : judging;
  const tertiary = { fn: OPPOSITE_FN[auxiliary.fn], att: dominant.att };
  const inferior = { fn: OPPOSITE_FN[dominant.fn], att: auxiliary.att };

  const roles: StackRole[] = ["dominant", "auxiliary", "tertiary", "inferior"];
  return [dominant, auxiliary, tertiary, inferior].map((slot, i) => {
    const role = roles[i];
    return {
      role,
      roleLabel: STACK_ROLES[role].label,
      roleHint: STACK_ROLES[role].hint,
      fn: FUNCTIONS[`${slot.fn}${slot.att}` as FunctionCode]
    };
  });
}

/** 「Ne-Fi-Te-Si」这样的一行简写,给列表 / 徽章用。 */
export function stackShorthand(code: string | null | undefined): string {
  const stack = functionStack(code);
  return stack ? stack.map(s => s.fn.code).join(" · ") : "";
}

// ===========================================================================
// 与其他型怎么处
//
// 不写 16×16 = 256 对(既写不完,写出来也没人看)。真正有用的信息在**轴的差异**上:
// 你跟对方在哪条轴上不同,沟通就在哪里卡壳。所以按「对方偏哪一极」给建议,
// 四条轴各一条,组合起来覆盖所有人。
//
// 写作纪律:只讲**沟通方式**的差异,不讲「谁跟谁天生合得来」——
// 那既没有证据支持,也会变成给同事贴标签。
// ===========================================================================

export const BRIDGES: Record<MbtiLetter, string> = {
  E: "他们边说边想 —— 刚出口的话未必是结论,别急着当承诺记下来。想让他们停一下,直接说「我说完这段」比等空隙有效。",
  I: "他们想清楚了才开口 —— 会上不说话不等于没意见,散会后单独问一句往往能拿到最有价值的判断。别用抢话逼他们当场表态。",
  S: "他们要具体 —— 讲方案先给事实、数字、上次是怎么做的。「大概往这个方向」对他们约等于什么都没说。",
  N: "他们要意义 —— 先讲这件事解决什么、往哪走,再谈步骤。一上来就派活,他们会提不起劲。",
  T: "他们对事不对人 —— 被反驳通常不是针对你。想说服就摆逻辑和数据,情绪牌基本没用。",
  F: "他们在意影响到谁 —— 结论照说,但把「考虑过谁会受影响」讲出来。纯效率论容易被听成不近人情。",
  J: "他们要定下来 —— 给明确的时间点和结论。反复「再看看」会让他们焦虑;真要改,提前说并讲清代价。",
  P: "他们要留口子 —— 过早锁死会让他们抵触。把死线说死、中间过程放手,比全程盯着有效。"
};

export interface BridgeItem {
  dim: MbtiDim;
  /** 你自己在这条轴上的字母 */
  mine: MbtiLetter;
  /** 对方的另一极 */
  theirs: MbtiLetter;
  theirName: string;
  advice: string;
}

/** 给定自己的类型,列出「遇到四条轴上另一极的同事」各该怎么配合。 */
export function bridges(code: string | null | undefined): BridgeItem[] {
  if (!functionStack(code)) return [];
  const letters = code!.toUpperCase().split("") as MbtiLetter[];
  return DIMENSIONS.map((d, i) => {
    const mine = letters[i];
    const theirs = (mine === d.low ? d.high : d.low) as MbtiLetter;
    return {
      dim: d.dim,
      mine,
      theirs,
      theirName: POLES[theirs].name,
      advice: BRIDGES[theirs]
    };
  });
}
