import type { Dimension } from "@/api/digital-work";

export const dimensions: {
  key: Dimension;
  label: string;
  employee: string[];
  manager: string[];
}[] = [
  {
    key: "efficiency",
    label: "工作效率",
    employee: [
      "按时高效完成本职与临时任务，无拖延遗漏",
      "偶有延迟但不影响进度",
      "频繁拖延"
    ],
    manager: [
      "高效承接老板需求与部门事务，响应及时无拖延",
      "偶有延迟但可控",
      "频繁拖延"
    ]
  },
  {
    key: "delivery",
    label: "项目交付",
    employee: [
      "按节点交付，成果质量达标",
      "小偏差但可补救",
      "重大失误影响项目"
    ],
    manager: [
      "部门项目按节点推进，无重大失误",
      "小偏差可补救",
      "重大失误影响公司目标"
    ]
  },
  {
    key: "process",
    label: "流程规范",
    employee: ["文档、交接完整规范，无违规", "偶有疏漏", "多次违规"],
    manager: ["部门流程落地执行，文档、交接规范", "偶有疏漏", "流程执行混乱"]
  },
  {
    key: "teamwork",
    label: "团队协作",
    employee: ["主动配合，沟通顺畅", "偶有配合偏差", "协作消极"],
    manager: ["统筹团队协作顺畅，赋能员工成长", "偶有配合偏差", "团队内耗严重"]
  },
  {
    key: "communication",
    label: "沟通反馈",
    employee: ["信息同步及时，沟通清晰", "反馈滞后", "信息闭塞导致问题"],
    manager: [
      "对内对外沟通清晰，主动同步老板需求与部门进展",
      "反馈滞后",
      "信息差导致问题"
    ]
  }
];
