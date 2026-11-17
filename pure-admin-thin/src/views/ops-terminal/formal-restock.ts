type FormalRow = {
  executionAdvice?: {
    inventory: { immediateCoverageDays: number | null; immediateSellable: number | null };
    identity: { snapshotDate: string };
  } | null;
  recommendationPending?: boolean;
  formalRestock?: Record<string, number | string | null>;
  observationEvidence?: { date?: string };
  rate?: number | null;
  stockDays?: number | null;
  totalDays?: number | null;
  inputSuggestTotal?: number | null;
  observationReason?: string;
  gradeSource?: string;
};

export function formalRestockAdvice(row: FormalRow | null | undefined) {
  if (row?.recommendationPending) {
    return { conclusion: '有备货需求，最终数量待核对', reason: row.observationReason || '采购条件尚未确认' };
  }
  const total = row?.inputSuggestTotal;
  if (typeof total !== 'number' || !Number.isFinite(total) || total < 0) {
    return { conclusion: '备货建议待核对', reason: '建议数量未取得，暂无法给出结论' };
  }
  // 控制层标签不是业务原因；不能将“0件”同时描述为“未给建议”。
  const reason = (row?.observationReason || '')
    .replace(/运营核对/g, '')
    .replace(/暂不建议|暂不备货|暂无备货量/g, '')
    .replace(/^[\s·：:；;，,\-]+|[\s·：:；;，,\-]+$/g, '');
  return {
    conclusion: total === 0 ? '当前无需新增采购' : `建议新增采购 ${total.toLocaleString('zh-CN')} 件`,
    reason: reason || (total === 0 ? '正式表建议为 0 件；具体原因待补充' : '按正式表建议数量备货')
  };
}

export function totalInventoryCoverage(row: FormalRow | null | undefined) {
  const facts = row?.formalRestock;
  const valid = (value: unknown): value is number => typeof value === 'number' && Number.isFinite(value) && value >= 0;
  if (!facts) return { label: '总库存覆盖天数', value: row?.totalDays ?? null, caption: '含本地及在途 · 备货快照', supplement: '' };
  if (valid(facts['总量覆盖天数'])) return { label: '总库存覆盖天数（正式表）', value: facts['总量覆盖天数'], caption: '含本地及在途 · 正式表填写结果', supplement: '' };
  const fields = ['FBA可售', '本地仓', '在途空派', '在途卡航'];
  const quantities = fields.map(field => facts[field]);
  const rate = facts['销速/天'];
  const complete = quantities.every(valid) && valid(rate) && rate > 0;
  const total = complete ? (quantities as number[]).reduce((sum, value) => sum + value, 0) : null;
  return {
    label: '总库存覆盖天数（表内估算）',
    value: total !== null ? total / (rate as number) : null,
    caption: complete ? '（FBA可售 + 本地 + 已知在途）/ 表内销速' : '正式表库存或有效销速不完整，暂无法估算',
    supplement: complete ? `${fields.map((field, i) => `${field} ${quantities[i]} 件`).join(' + ')} = ${total} 件 ÷ ${rate} 件/天。不含预留、采购中、未发计划及渠道待核在途；本地仓发货分配不重复累加。总量覆盖不代表到货衔接无断货。` : ''
  };
}

export function formalCoverage(row: FormalRow | null | undefined) {
  const facts = row?.formalRestock;
  if (!facts) return null;
  const days = facts['现货库存天数'];
  const stock = facts['FBA可售'];
  const rate = facts['销速/天'];
  const valid = (value: unknown): value is number => typeof value === 'number' && Number.isFinite(value) && value >= 0;
  const explicit = valid(days);
  const estimate = valid(stock) && valid(rate) && rate > 0;
  return {
    label: explicit ? '现货可售天数（正式表）' : 'FBA 可售天数（表内估算）',
    value: explicit ? days : estimate ? stock / rate : null,
    caption: explicit ? `正式表 · ${row?.observationEvidence?.date || '日期未返回'}` : estimate
      ? 'FBA 可售 / 表内销速'
      : '正式表未填可售天数，库存或有效销速不足，暂无法估算',
    supplement: explicit ? '覆盖天数直接采用正式表填写结果。' : estimate
      ? `正式表 FBA 可售 ${stock} 件 ÷ 表内销速 ${rate} 件/天；不含预留、本地及在途。`
      : ''
  };
}

export function operatingCoverage(
  row: FormalRow | null | undefined,
  inventory: { fba_total_available?: boolean; fba_current?: number | null } | null | undefined
) {
  if (row?.executionAdvice) {
    const advice = row.executionAdvice;
    return {
      label: 'FBA现货可售天数',
      value: advice.inventory.immediateCoverageDays,
      caption: `${advice.identity.snapshotDate} · 仅FBA可售，不含预留`,
      supplement: '采用该快照FBA可售量除以备货销速；未计入预留、本地或在途，不是全链路缺口预测。'
    };
  }
  const formal = formalCoverage(row);
  if (formal) return formal;
  if (inventory?.fba_total_available) {
    const stock = inventory.fba_current;
    const rate = row?.gradeSource === 'temporary_default' ? null : row?.rate;
    const validRate = typeof rate === 'number' && Number.isFinite(rate) && rate > 0;
    const validStock = typeof stock === 'number' && Number.isFinite(stock) && stock >= 0;
    return {
      label: 'FBA 覆盖天数（含预留）',
      value: validRate && validStock ? stock / rate : null,
      caption: !validRate ? '备货销速缺失或为0，暂无法计算；不回退30日均销量'
        : !validStock ? 'FBA现货数量未取得，暂无法计算'
        : 'FBA 现货 / 当前销速',
      supplement: validRate && validStock
        ? `FBA 现货（可售 + 预留）${stock} 件 ÷ 当前备货销速 ${rate} 件/天；不含计划入库及调仓量，不采用30日均销量。`
        : ''
    };
  }
  return { label: '原备货快照覆盖天数（含预留）', value: row?.stockDays ?? null,
    caption: '库存详情未取得，展示原备货快照覆盖天数，非实时库存', supplement: '' };
}

export function refreshedCoverage(row: FormalRow | null | undefined, stock: number | null | undefined) {
  const rate = row?.gradeSource === 'temporary_default' ? null : row?.rate;
  return typeof stock === 'number' && Number.isFinite(stock) && stock >= 0 &&
    typeof rate === 'number' && Number.isFinite(rate) && rate > 0 ? stock / rate : null;
}
