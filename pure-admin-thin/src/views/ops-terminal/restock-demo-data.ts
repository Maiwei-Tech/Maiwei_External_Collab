export type DemoTask = {
  id: string;
  product: string;
  sku: string;
  shop: string;
  action: "dispatch" | "purchase" | "followup" | "verify";
  state: "todo" | "cart" | "progress";
  priority: "urgent" | "today" | "normal";
  qty: number | null;
  maxQty?: number;
  channel: string;
  source: string;
  due: string;
  reason: string;
  fba: number | null;
  daily: number | null;
  days: number | null;
  transit: number | null;
  owner: string;
  verifyNeed?: string;
  evidence: string[];
  receipt?: string;
  note?: string;
  followupNote?: string;
  reviewDate?: string;
  submitted?: boolean;
  arrivalDate?: string;
  purchaseContext?: {
    history: {
      order: string;
      ordered: string;
      arrived: string;
      days: number;
    }[];
    ordered: string;
    quantity: number;
    status: string;
    logistics: string;
    sales7: number;
    sales30: number;
  };
};

// 仅用于交互演示；建议量为预设样例，不代表真实库存或计算结果。
export function createDemoTasks(): DemoTask[] {
  return [
    {
      id: "DEMO-01",
      product: "50pcs 便捷一次性鞋套",
      sku: "DEMO-SHOE-COVER",
      shop: "DEMO-95F1-AU",
      action: "dispatch",
      state: "todo",
      priority: "urgent",
      qty: 210,
      maxQty: 240,
      channel: "空派",
      source: "本地仓可用 240 件",
      due: "今天优先",
      reason: "FBA 仅够 1.1 天，本地有货；先发 210 件缩短缺货期。",
      fba: 4,
      daily: 3.69,
      days: 1.1,
      transit: 0,
      owner: "演示运营",
      evidence: [
        "2026-10-28 示例：FBA 可售 4 件，日均 3.69 件，覆盖约 1.1 天。",
        "本地仓可用 240 件，未发现已发在途或已安排的发货单。",
        "空派示例时效 10 天；本次发货仍无法避免短期缺货。",
        "210 件为演示建议量，办理前核对箱规与实际可发量。"
      ]
    },
    {
      id: "DEMO-02",
      product: "2pcs 反光衣",
      sku: "DEMO-REFLECTIVE-VEST",
      shop: "DEMO-2E96-UK",
      action: "dispatch",
      state: "todo",
      priority: "urgent",
      qty: 80,
      maxQty: 100,
      channel: "空派",
      source: "本地仓可用 100 件",
      due: "今天安排",
      reason: "现货仅够 12 天，空派约 10 天；今天安排可留 2 天余量。",
      fba: 24,
      daily: 2,
      days: 12,
      transit: 0,
      owner: "演示运营",
      evidence: [
        "2026-10-28 示例：FBA 可售 24 件，日均 2 件，覆盖 12 天。",
        "本地仓可用 100 件，已有在途为 0 件。",
        "渠道示例时效 10 天，按当前销速预计 11 月 9 日消耗完现货。",
        "80 件为演示发货量，到货日期须在正式办理时重新核对。"
      ]
    },
    {
      id: "DEMO-03",
      product: "2pcs 修脚器",
      sku: "DEMO-FOOT-FILE",
      shop: "DEMO-95F1-AU",
      action: "dispatch",
      state: "todo",
      priority: "today",
      qty: 60,
      maxQty: 90,
      channel: "空派",
      source: "本地仓可用 90 件",
      due: "今天核对",
      reason: "海运约 25 天晚于现货覆盖的 18.4 天，先核对空派补货。",
      fba: 36,
      daily: 1.96,
      days: 18.4,
      transit: 0,
      owner: "演示运营",
      evidence: [
        "2026-10-28 示例：FBA 可售 36 件，日均 1.96 件，覆盖约 18.4 天。",
        "本地仓可用 90 件，目前没有已发在途。",
        "海运示例时效 25 天，空派示例时效 10 天。",
        "60 件为演示发货量；渠道费用与可发条件需在核对时确认。"
      ]
    },
    {
      id: "DEMO-04",
      product: "6pcs 收纳挂钩",
      sku: "DEMO-STORAGE-HOOK",
      shop: "DEMO-2E96-UK",
      action: "purchase",
      state: "todo",
      priority: "today",
      qty: 180,
      channel: "到仓后空派",
      source: "供应商备货 · 本地可用 0 件",
      due: "今天下单",
      reason: "FBA 够 30 天，采购到仓加运输约 30 天；当前无在购，今天补单。",
      fba: 90,
      daily: 3,
      days: 30,
      transit: 0,
      owner: "演示运营",
      evidence: [
        "2026-10-28 示例：FBA 可售 90 件，日均 3 件，覆盖 30 天。",
        "本地仓可用、采购中与已发在途均为 0 件。",
        "供应商示例交期 18 天，到仓后运输约 12 天；两段合计 30 天。",
        "180 件为演示采购量，正式下单前应确认最新报价和供应商交期。"
      ]
    },
    {
      id: "DEMO-05",
      product: "3pcs 滚轮清洁工具",
      sku: "DEMO-ROLLER-TOOL",
      shop: "DEMO-95F1-AU",
      action: "purchase",
      state: "todo",
      priority: "normal",
      qty: 240,
      channel: "到仓后海运",
      source: "供应商备货 · 本地可用 0 件",
      due: "10 月 30 日前",
      reason: "现货够 45 天，完整补货约 38 天；本周补单，留出到仓核对时间。",
      fba: 180,
      daily: 4,
      days: 45,
      transit: 0,
      owner: "演示运营",
      evidence: [
        "2026-10-28 示例：FBA 可售 180 件，日均 4 件，覆盖 45 天。",
        "本地仓可用、采购中与已发在途均为 0 件。",
        "采购到仓示例 20 天、运输 18 天；合计 38 天，另留核对余量。",
        "240 件为演示采购量，不是依据真实业务数据计算的结果。"
      ]
    },
    {
      id: "DEMO-06",
      product: "10米自粘木纹胶带",
      sku: "DEMO-OAK-TAPE",
      shop: "DEMO-E298-UK",
      action: "followup",
      state: "todo",
      priority: "urgent",
      qty: null,
      channel: "到仓后空派",
      source: "已有采购 100 件 · 本地 0 件",
      due: "今天联系采购确认到仓日期",
      reason: "已有采购 100 件，交期待确认；本地无货，先确认到仓日期。",
      fba: 0,
      daily: 2.14,
      days: 0,
      transit: 0,
      owner: "演示采购",
      receipt: "DEMO-PO-1028-006",
      purchaseContext: {
        history: [
          {
            order: "DEMO-PO-0712",
            ordered: "2026-07-12",
            arrived: "2026-07-24",
            days: 12
          },
          {
            order: "DEMO-PO-0816",
            ordered: "2026-08-16",
            arrived: "2026-08-31",
            days: 15
          },
          {
            order: "DEMO-PO-0920",
            ordered: "2026-09-20",
            arrived: "2026-10-08",
            days: 18
          }
        ],
        ordered: "2026-10-18",
        quantity: 100,
        status: "采购中 · 尚未到本地仓",
        logistics:
          "供应商是否发货、运单和预计到仓日期均待采购确认；未安排发往 FBA。",
        sales7: 15,
        sales30: 64
      },
      evidence: [
        "2026-10-28 示例：FBA 可售为 0 件，日均 2.14 件，已无可售库存。",
        "本地可用为 0 件，现有采购 100 件未到仓；不把已有采购当成可发库存。",
        "先向演示采购核对预计到仓日期，再确认运输与预计可售时间。",
        "此行为固定演示数据；记录跟进不代表已补货、已发货或已恢复可售。"
      ]
    },
    {
      id: "DEMO-07",
      product: "6pcs 腰带扣",
      sku: "DEMO-BELT-BUCKLE",
      shop: "DEMO-95F1-AU",
      action: "verify",
      state: "todo",
      priority: "today",
      qty: null,
      channel: "待核后确定",
      source: "销量依据缺失",
      due: "核实后再安排",
      reason: "库存有数，但日均销量缺失，暂不能判断可售天数和补货量。",
      fba: 32,
      daily: null,
      days: null,
      transit: 0,
      owner: "演示数据专员",
      verifyNeed:
        "请演示数据专员核对 10 月 28 日销量取数及 SKU 映射，补齐日均后由运营复核。",
      evidence: [
        "2026-10-28 示例：FBA 可售 32 件，已发在途 0 件。",
        "日均销量未取得；缺失不按 0 处理，也不据此判定断货。",
        "需核对销量来源日期和 DEMO-BELT-BUCKLE 的商品映射。"
      ]
    },
    {
      id: "DEMO-08",
      product: "1pcs 三件套化妆包",
      sku: "DEMO-COSMETIC-BAG",
      shop: "DEMO-2E96-UK",
      action: "verify",
      state: "todo",
      priority: "today",
      qty: null,
      channel: "待核后确定",
      source: "本地仓可用量待核",
      due: "核实后再安排",
      reason: "FBA 还够 10 天，本地可用量未取得；先核库存再决定发货还是采购。",
      fba: 18,
      daily: 1.8,
      days: 10,
      transit: 0,
      owner: "演示仓库",
      verifyNeed:
        "请演示仓库确认可用库存及已占用量，演示运营据此选择发货或新增采购。",
      evidence: [
        "2026-10-28 示例：FBA 可售 18 件，日均 1.8 件，覆盖 10 天。",
        "本地仓库存查询未完成，可用量未知，不当作 0 件。",
        "当前没有已发在途；待仓库回复后再确定动作、数量和渠道。"
      ]
    },
    {
      id: "DEMO-09",
      product: "130pcs 树脂鸭子饰品",
      sku: "DEMO-RESIN-DUCK",
      shop: "DEMO-95F1-AU",
      action: "dispatch",
      state: "progress",
      priority: "normal",
      qty: 60,
      channel: "空派",
      source: "本地仓可用 120 件",
      due: "草稿待提交",
      reason: "已核对 60 件并生成发货草稿，继续提交即可，无需重复加入清单。",
      fba: 50,
      daily: 2.5,
      days: 20,
      transit: 0,
      owner: "演示运营",
      receipt: "DEMO-DRAFT-1028-009",
      note: "10 月 28 日 09:40 已生成演示草稿；尚未提交、未发货。",
      evidence: [
        "2026-10-28 示例：FBA 可售 50 件，日均 2.5 件，覆盖 20 天。",
        "本地仓可用 120 件，已核对演示发货量 60 件。",
        "草稿不计入已发在途；当前在途仍为 0 件。",
        "此记录用于演示办理进度，不对应任何真实外部单据。"
      ]
    }
  ];
}
