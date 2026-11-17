const ROLE_LABELS = { artwork: "作图任务", opening: "开品任务" };
const TASK_PATHS = new Set([
  "/tools/ext/listing-artwork",
  "/ops-opening/index"
]);

export function taskRoles(data) {
  return [...new Set(data?.roles || [])]
    .filter(role => Object.hasOwn(ROLE_LABELS, role) && data?.[role])
    .map(value => ({ value, label: ROLE_LABELS[value] }));
}

export function selectedTaskRole(data, previous = "") {
  const roles = taskRoles(data);
  return roles.some(role => role.value === previous)
    ? previous
    : roles[0]?.value || "";
}

/** Only the two task destinations may be navigated to from the homepage. */
export function safeTaskRoute(value) {
  if (
    typeof value !== "string" ||
    !value.startsWith("/") ||
    /[\\\s]/.test(value)
  )
    return "";
  try {
    const url = new URL(value, "https://portal.invalid");
    if (
      url.origin !== "https://portal.invalid" ||
      !TASK_PATHS.has(url.pathname)
    )
      return "";
    return `${url.pathname}${url.search}${url.hash}`;
  } catch {
    return "";
  }
}

export function taskCount(value, missing = "待核实") {
  return typeof value === "number" && Number.isFinite(value) && value >= 0
    ? String(value)
    : missing;
}

export function shanghaiDate(now = new Date()) {
  return new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Shanghai",
    year: "numeric",
    month: "2-digit",
    day: "2-digit"
  }).format(now);
}

export function taskTimestamp(value) {
  if (typeof value !== "string" || !value.trim()) return "";
  // Backend timestamps without a zone are local Shanghai business timestamps.
  const iso = value.trim().replace(" ", "T");
  const date = new Date(
    /[zZ]$|[+-]\d{2}:?\d{2}$/.test(iso) ? iso : `${iso}+08:00`
  );
  if (!Number.isFinite(date.getTime())) return "";
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Shanghai",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23"
  }).formatToParts(date);
  const part = type => parts.find(p => p.type === type)?.value || "";
  return `${part("year")}-${part("month")}-${part("day")} ${part("hour")}:${part("minute")}`;
}

export function assignmentLabel(assignedAt, currentDate) {
  const date = taskTimestamp(assignedAt);
  if (!date) return "分配时间未记录";
  return date.slice(0, 10) === currentDate
    ? `今日分配 ${date.slice(11)}`
    : `${date.slice(5)} 分配`;
}

export function openingMetrics(section) {
  return [
    { label: "今日目标", value: taskCount(section?.target, "未安排") },
    { label: "已录入", value: taskCount(section?.source_count) },
    {
      label: "待完成",
      value: taskCount(
        section?.remaining,
        section?.target == null ? "未安排" : "待核实"
      )
    }
  ];
}
