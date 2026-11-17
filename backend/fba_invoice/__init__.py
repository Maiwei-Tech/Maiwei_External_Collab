"""服务商发票 —— 从影刀 RPA 移植的「按发货计划表 + 海关编码表出一份带图发票」。

两个入口共用同一套内核:独立工具页(`/api/fba-invoice`)与 FBA 补货入库联动
(箱标评论发出后自动排队)。设计文档见会话 scratchpad 的 `fba-invoice-design.md`,
从影刀提取的逐格规格见 `yingdao-invoice-spec.md`。

★ 与 `fba_inbound` 的关系:**import 复用,不复制** —— 解析器 `plan_parser`、飞书评论
  `feishu_comment`、审批归属 `approval`、数据盘助手 `datadir` 都从那边拿。
★ 发票没有「花钱不可逆」,状态机只有 QUEUED / RUNNING / DONE / FAILED 四态,
  DONE 和 FAILED 都能重跑;别把 `fba_inbound.runs` 那套终态闸照搬过来。
"""
