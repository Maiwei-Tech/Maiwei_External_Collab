export const planPrefixes: Record<string, string> = {
  disposal: "弃置｜店铺：",
  ship: "发走｜月份：",
  exception: "异常｜原因："
};
export const ownerSuggestionSeparator = "\n建议负责人：";
export function readPlanChoice(value: unknown) {
  const text = String(value || "");
  for (const [kind, prefix] of Object.entries(planPrefixes)) {
    if (text.startsWith(prefix)) {
      const content = text.slice(prefix.length);
      const split =
        kind === "exception"
          ? content.lastIndexOf(ownerSuggestionSeparator)
          : -1;
      return {
        kind,
        value: split < 0 ? content : content.slice(0, split),
        suggestedOwner:
          split < 0
            ? ""
            : content.slice(split + ownerSuggestionSeparator.length)
      };
    }
  }
  return { kind: text ? "legacy" : "", value: text, suggestedOwner: "" };
}
export function planDeadline(value: unknown) {
  const choice = readPlanChoice(value);
  if (choice.kind !== "ship" || !/^20\d{2}-(0[1-9]|1[0-2])$/.test(choice.value))
    return "";
  const [year, month] = choice.value.split("-").map(Number);
  return `${choice.value}-${new Date(year, month, 0).getDate()}`;
}
export const isDisposalPlan = (value: unknown) => {
  const choice = readPlanChoice(value);
  if (choice.kind !== "legacy") return choice.kind === "disposal";
  return (
    !String(value || "").startsWith("其他方案：") &&
    String(value || "").includes("弃置")
  );
};
