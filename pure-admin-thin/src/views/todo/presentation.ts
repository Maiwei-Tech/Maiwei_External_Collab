import type { Todo } from "../../api/todo";
import type { SmartCounts, View } from "./types";

export interface TodoPresentation {
  title: string;
  sourceLabel: string;
  reference: string;
  nextAction: string;
  stage: string;
  contact: string;
}

export function getTodoPresentation(todo: Todo): TodoPresentation {
  const result: TodoPresentation = {
    title: todo.title,
    sourceLabel: todo.dispatch?.source_name ?? "个人待办",
    reference: "",
    nextAction: todo.description ?? "",
    stage: "",
    contact: ""
  };
  if (todo.workflow?.module !== "digital_work") return result;

  // 只拆解 todo_bridge.py 生成且与服务端业务 ID 一致的数字化标题。
  result.sourceLabel = todo.dispatch?.source_name ?? "数字化工作台";
  result.reference = `DW-${todo.workflow.entity_id}`;
  const title = todo.title.match(
    new RegExp(`^(.+?) · ${result.reference} · ([\\s\\S]+)$`)
  );
  if (title) {
    result.stage = title[1];
    result.title = title[2];
  }
  const lines = (todo.description ?? "").split(/\r?\n/);
  result.nextAction =
    lines.find(line => line.startsWith("当前动作："))?.slice(5) ??
    result.nextAction;
  const people = lines.find(line => /^需求人：.+｜开发主负责人：/.test(line));
  result.contact = people?.match(/^需求人：(.+?)｜开发主负责人：/)?.[1] ?? "";
  return result;
}

export function matchesTodoQuery(todo: Todo, query: string): boolean {
  const term = query.trim().toLowerCase();
  if (!term) return true;
  const details = getTodoPresentation(todo);
  return [
    todo.title,
    todo.description,
    details.sourceLabel,
    details.reference,
    details.contact
  ].some(value => value?.toLowerCase().includes(term));
}

export function getTodoSourceKey(todo: Todo): string {
  if (todo.workflow?.module === "digital_work") return "digital_work";
  return todo.dispatch ? `dispatch:${todo.dispatch.source_name}` : "personal";
}

function todayBounds(now: number): [number, number] {
  const date = new Date(now);
  return [
    new Date(date.getFullYear(), date.getMonth(), date.getDate()).getTime(),
    new Date(date.getFullYear(), date.getMonth(), date.getDate() + 1).getTime()
  ];
}

export function filterTodosByView(
  todos: Todo[],
  view: View,
  now: number
): Todo[] {
  const [todayStart, tomorrowStart] = todayBounds(now);
  return todos.filter(todo => {
    if (view.kind === "done") return todo.status === "done";
    if (todo.status !== "pending") return false;
    const due = todo.due_at ? new Date(todo.due_at).getTime() : NaN;
    switch (view.kind) {
      case "today":
        return due >= todayStart && due < tomorrowStart;
      case "overdue":
        return due < now;
      case "uncategorized":
        return todo.list_id == null;
      case "list":
        return todo.list_id === view.listId;
      default:
        return true;
    }
  });
}

export function getTodoCounts(todos: Todo[], now: number): SmartCounts {
  const counts: SmartCounts = {
    all: 0,
    today: 0,
    overdue: 0,
    done: 0,
    uncategorized: 0
  };
  const [todayStart, tomorrowStart] = todayBounds(now);
  for (const todo of todos) {
    if (todo.status === "done") {
      counts.done++;
      continue;
    }
    counts.all++;
    if (todo.list_id == null) counts.uncategorized++;
    const due = todo.due_at ? new Date(todo.due_at).getTime() : NaN;
    if (due < now) counts.overdue++;
    if (due >= todayStart && due < tomorrowStart) counts.today++;
  }
  return counts;
}
