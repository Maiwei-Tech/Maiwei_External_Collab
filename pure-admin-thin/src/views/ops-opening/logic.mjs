export function shiftDate(value, amount) {
  const date = new Date(`${value}T12:00:00Z`);
  date.setUTCDate(date.getUTCDate() + amount);
  return date.toISOString().slice(0, 10);
}
export function monday(value) {
  const day = new Date(`${value}T12:00:00Z`).getUTCDay();
  return shiftDate(value, -(day + 6) % 7);
}
export function weekDays(value) {
  return Array.from({ length: 7 }, (_, d) => shiftDate(value, d));
}
/** 隐藏没有任务或源记录的休息日，保留原日期索引供表格取值和下钻。 */
export function progressDayColumns(days, rows, isWorkday) {
  return days
    .map((date, index) => ({ date, index }))
    .filter(({ date, index }) =>
      isWorkday(date) || rows.some(row => {
        const day = row.days[index];
        return day?.target_count != null || (day?.source_count ?? 0) > 0;
      })
    );
}
/** 汇总完整进度响应；未安排与读取失败均保留为空，不随展示列或搜索过滤。 */
export function teamProgressTotals(progress) {
  const rows = progress.rows;
  const sumAssigned = values => {
    const assigned = values.filter(value => value != null);
    return assigned.length
      ? assigned.reduce((sum, value) => sum + value, 0)
      : null;
  };
  const sumKnown = values =>
    values.length && values.every(value => value != null)
      ? sumAssigned(values)
      : null;
  const gap = (target, source, unassigned) =>
    target != null && source != null && unassigned === 0
      ? source - target
      : null;
  const sourceUnavailable = progress.source?.status === "unavailable";
  const days = progress.days.map((work_date, index) => {
    const targets = rows.map(row => row.days[index]?.target_count);
    const target_total = sumAssigned(targets);
    const source_total = sourceUnavailable
      ? null
      : sumKnown(rows.map(row => row.days[index]?.source_count));
    const unassigned_count = targets.filter(value => value == null).length;
    return {
      work_date,
      target_total,
      source_total,
      unassigned_count,
      gap: gap(target_total, source_total, unassigned_count)
    };
  });
  const base_target_total = sumAssigned(days.map(day => day.target_total));
  const expired_extra = progress.penalty_status === "unavailable"
    ? null
    : sumKnown(rows.map(row => row.expired_extra));
  const target_total = expired_extra == null
    ? null
    : base_target_total != null || expired_extra > 0
      ? (base_target_total ?? 0) + expired_extra
      : null;
  const source_total = sourceUnavailable
    ? null
    : sumKnown(rows.map(row => row.source_total));
  const unassigned_count = rows.filter(row =>
    progress.days.every((_, index) => row.days[index]?.target_count == null)
  ).length;
  return {
    people_count: rows.length,
    days,
    week: {
      target_total,
      source_total,
      base_target_total,
      expired_extra,
      unassigned_count,
      gap: gap(target_total, source_total, unassigned_count)
    }
  };
}
/**
 * 「新建周计划」默认排哪一周。`isWorkday(date)` 由调用方按公司日历给。
 *
 * 规则:本周**今天之后**还有工作日 → 本周;否则顺延到下一个有工作日的周。
 *
 * ★「今天之后」不是「今天起」。2026-09-20 是中秋调休**补班**(周日要上班),
 *   那天主管打开「新建周计划」,本周只剩今天 —— 要排的是 09-21 那一周,
 *   给她一个 09-14 至 09-20 就是把已经过完的一周又摆一遍。
 * ★ 工作日一律问日历,不写死「周一到周五」:09-20 补班要算上班,
 *   09-25 中秋要算放假,写死星期几两头都错。
 */
export function planWeekStart(today, isWorkday) {
  let start = monday(today);
  for (let guard = 0; guard < 8; guard += 1) {
    if (weekDays(start).some(day => day > today && isWorkday(day)))
      return start;
    start = shiftDate(start, 7);
  }
  // 连着八周一个工作日都没有,多半是日历配错了。宁可回本周,也别把人甩到两个月后。
  return monday(today);
}

/**
 * 落在休息日 / 假期上的目标,用来提醒主管。
 * 只算**大于 0** 的:空白是「未安排」,0 是「明确零目标」,这两个排在假期上没有害处。
 */
export function restDayTargets(rows, start, isWorkday) {
  return weekDays(start)
    .map((date, day) => ({
      date,
      people: rows.filter(row => (row.targets[day] ?? 0) > 0).length,
      total: rows.reduce((sum, row) => sum + (row.targets[day] ?? 0), 0)
    }))
    .filter(day => day.people > 0 && !isWorkday(day.date));
}

/**
 * 把休息日 / 假期那几列清空,返回新的行和清掉了多少。
 * 「复制上周」按星期几对位搬数字,上周的周五是工作日、这周的周五是中秋 ——
 * 不清就会把目标排到假期上,而且没有任何提示。
 */
export function clearRestDays(rows, start, isWorkday) {
  const rest = weekDays(start)
    .map((date, day) => ({ date, day }))
    .filter(entry => !isWorkday(entry.date));
  const next = rows.map(row => ({
    ...row,
    targets: [...row.targets],
    notes: [...row.notes]
  }));
  let cleared = 0;
  const dates = [];
  for (const entry of rest) {
    let touched = false;
    for (const row of next) {
      if (
        row.targets[entry.day] === null ||
        row.targets[entry.day] === undefined
      )
        continue;
      cleared += 1;
      touched = true;
      row.targets[entry.day] = null;
    }
    if (touched) dates.push(entry.date);
  }
  return { rows: cleared ? next : rows, cleared, dates };
}

export function cycleDays(start, end) {
  if (!start || !end) return "未记录";
  const timestamp = value => {
    const normalized = value.replace(" ", "T");
    return Date.parse(
      /(?:Z|[+-]\d{2}:\d{2})$/.test(normalized)
        ? normalized
        : `${normalized}+08:00`
    );
  };
  const elapsed = timestamp(end) - timestamp(start);
  return Number.isFinite(elapsed) && elapsed >= 0
    ? `${(elapsed / 86400000).toFixed(1)} 天`
    : "时间待核实";
}
/**
 * 团队进度排序:离目标差得越多的排越上面(用户 2026-09-20 要求)。
 *
 * 三档,先分档再档内排 —— 「不知道」和「差很多」不是一回事,混在一起排会撒谎:
 *   0 档 有目标、源记录也数得出来 → 按 (源记录 - 目标) 升序,差得最多的在最前,超额的沉底
 *   1 档 有目标、但源记录**待核实** → 排不出差距,放在有差距的人后面;档内按目标从大到小
 *   2 档 **未安排**目标 → 无从谈起差多少,垫底
 *
 * 同档保持原顺序(Array.sort 按规范是稳定的),不凭空制造一个名次。
 */
export function byShortfall(rows) {
  const tier = row =>
    row.target_total === null || row.target_total === undefined
      ? 2
      : row.source_total === null || row.source_total === undefined
        ? 1
        : 0;
  return [...rows].sort((a, b) => {
    const left = tier(a);
    const right = tier(b);
    if (left !== right) return left - right;
    if (left === 0)
      return (
        a.source_total - a.target_total - (b.source_total - b.target_total)
      );
    if (left === 1) return b.target_total - a.target_total;
    return 0;
  });
}

/** 同团队连续展示，团队内保留原进度顺序；未填写团队的放最后。 */
export function byTeamProgress(rows) {
  return byShortfall(rows).sort((a, b) => {
    const left = (a.team_name || "").trim();
    const right = (b.team_name || "").trim();
    if (!left || !right) return Number(!left) - Number(!right);
    return left.localeCompare(right, "zh-CN");
  });
}

/** 「差 12 个」/「超 4 个」/「刚好」—— 不写出来,排序看着就像乱的。 */
export function shortfallText(row) {
  if (row.target_total === null || row.target_total === undefined) return "";
  if (row.source_total === null || row.source_total === undefined) return "";
  const gap = row.source_total - row.target_total;
  return gap < 0 ? `差 ${-gap} 个` : gap > 0 ? `超 ${gap} 个` : "刚好";
}

export function countValue(value) {
  const text = String(value ?? "").trim();
  if (!text) return null;
  if (!/^\d+$/.test(text) || Number(text) > 10000)
    throw new Error("目标需为 0 至 10000 的整数");
  return Number(text);
}
export function pasteTargets(rows, rowIndex, dayIndex, text) {
  const lines = text.replace(/\r\n?/g, "\n").replace(/\n$/, "").split("\n");
  if (lines.length + rowIndex > rows.length)
    throw new Error("粘贴行数超过已选员工数");
  const next = rows.map(r => ({ ...r, targets: [...r.targets] }));
  lines.forEach((line, r) => {
    const cells = line.split("\t");
    if (cells.length + dayIndex > 7)
      throw new Error("粘贴列数超过本周日期范围");
    cells.forEach((cell, d) => {
      next[rowIndex + r].targets[dayIndex + d] = countValue(cell);
    });
  });
  return next;
}
export function rowsFromItems(items, employees, start) {
  const dates = weekDays(start);
  const groups = new Map();
  for (const item of items) {
    const day = dates.indexOf(item.work_date);
    if (day < 0) continue;
    if (!groups.has(item.employee_id)) {
      const person = employees.find(p => p.id === item.employee_id);
      groups.set(item.employee_id, {
        employee_id: item.employee_id,
        employee_name:
          item.employee_name || person?.name || `#${item.employee_id}`,
        team_name: item.team_name || person?.team_name || "",
        targets: Array(7).fill(null),
        notes: Array(7).fill("")
      });
    }
    const row = groups.get(item.employee_id);
    row.targets[day] = item.target_count;
    row.notes[day] = item.note || "";
  }
  return [...groups.values()];
}
export function itemsFromRows(rows, start) {
  const dates = weekDays(start);
  return rows.flatMap(row =>
    dates.map((work_date, day) => ({
      employee_id: row.employee_id,
      work_date,
      target_count: countValue(row.targets[day]),
      note: row.notes[day] || ""
    }))
  );
}
export function sumTargets(targets) {
  return targets.reduce((sum, n) => sum + (n ?? 0), 0);
}
export function requestGate() {
  let version = 0;
  return {
    next: () => ++version,
    current: v => v === version,
    cancel: () => ++version
  };
}
