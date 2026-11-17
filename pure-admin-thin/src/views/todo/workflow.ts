import type { Todo } from "../../api/todo";

export function getWorkflowDestination(todo: Todo) {
  const path = todo.workflow?.path;
  if (
    !path?.startsWith("/") ||
    path.startsWith("//") ||
    /[\\\u0000-\u0020]/.test(path)
  )
    return null;
  const standalone = todo.workflow?.module === "monthly_targets";
  if (standalone && !path.startsWith("/mwkj2-app/monthly-targets.html?"))
    return null;
  return { path, standalone };
}
