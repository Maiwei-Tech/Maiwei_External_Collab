export interface OwnerScope {
  kind: "self" | "team" | "all";
  options: string[];
}

export function ownerScopeLabel(scope?: OwnerScope): string {
  return scope?.kind === "all"
    ? "全部负责人"
    : scope?.kind === "team"
      ? "本人及组内成员"
      : scope?.kind === "self"
        ? "本人"
        : "当前可见负责人";
}

export function ownerOptions(
  scope: OwnerScope | undefined,
  candidates: string[]
): string[] {
  // Only administrators derive choices from historical source labels.
  const values = scope?.kind === "all" ? candidates : scope?.options || [];
  return [...new Set(values.map(v => v.trim()).filter(Boolean))].sort();
}

export function ownerMatches(
  row: { owner?: string; ownerNames?: string[] },
  selected: string
): boolean {
  if (!selected) return true;
  if (row.ownerNames) return row.ownerNames.includes(selected);
  return (
    row.owner === selected ||
    (row.owner || "")
      .split(/[、,，;；/]+/)
      .map(v => v.trim())
      .includes(selected)
  );
}
