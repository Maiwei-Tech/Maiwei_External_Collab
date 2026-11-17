export type ScopeSelection = { shop: string; operator: string; team: string };
export type ScopeRelation = ScopeSelection & { memberShops?: string[] };

/** 旧站点链接只依据服务端授权成员归一化，不从店铺名称推断权限或分组。 */
export function canonicalScopeShop(rows: ScopeRelation[], shop: string) {
  if (shop === "all" || rows.some(row => row.shop === shop)) return shop;
  const aliases = new Set(
    rows.filter(row => row.memberShops?.includes(shop)).map(row => row.shop)
  );
  return aliases.size === 1 ? [...aliases][0] : shop;
}

export function scopeOptions(rows: ScopeRelation[], selected: ScopeSelection) {
  const selectedShop = canonicalScopeShop(rows, selected.shop);
  const matches = (actual: string, value: string) =>
    value === "all" || actual === value;
  const values = (field: keyof ScopeSelection, filtered: ScopeRelation[]) =>
    [...new Set(filtered.map(row => row[field]).filter(Boolean))].sort();
  const teamRows = rows.filter(row => matches(row.team, selected.team));
  return {
    teams: values("team", rows),
    shops: values(
      "shop",
      teamRows.filter(row => matches(row.operator, selected.operator))
    ),
    operators: values(
      "operator",
      teamRows.filter(row => matches(row.shop, selectedShop))
    )
  };
}

// The changed field wins; retain compatible choices and clear only conflicts.
export function reconcileScope(
  rows: ScopeRelation[],
  selected: ScopeSelection,
  changed: keyof ScopeSelection
) {
  const next = { ...selected, shop: canonicalScopeShop(rows, selected.shop) };
  const teamRows = rows.filter(
    row => next.team === "all" || row.team === next.team
  );
  const order: Array<"shop" | "operator"> =
    changed === "shop" ? ["shop", "operator"] : ["operator", "shop"];
  let compatible = teamRows;
  for (const field of order) {
    if (next[field] === "all") continue;
    const matches = compatible.filter(row => row[field] === next[field]);
    if (matches.length) compatible = matches;
    else next[field] = "all";
  }
  return next;
}
