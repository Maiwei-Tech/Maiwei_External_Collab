import { http } from "@/utils/http";
import { emitter } from "@/utils/mitt";

function notifyTodoChange<T>(result: T): T {
  emitter.emit("todoChanged");
  return result;
}

export type Priority = "low" | "normal" | "high";
export type TodoStatus = "pending" | "done";

export interface Subtask {
  id: number;
  todo_id: number;
  title: string;
  completed: boolean;
  sort_order: number;
}

export interface TodoList {
  id: number;
  name: string;
  icon?: string | null;
  /** 8 色 swatch 预设 hex(如 "#024EBA");无值时前端兜底 brand-600 */
  color?: string | null;
  sort_order: number;
  task_count: number; // 派生:该清单下 pending 数,用于侧栏徽章
}

export interface Todo {
  id: number;
  user_id: number;
  list_id?: number | null;
  title: string;
  description?: string | null;
  due_at?: string | null;
  priority: Priority;
  status: TodoStatus;
  completed_at?: string | null;
  created_at?: string;
  updated_at?: string;
  subtasks: Subtask[];
  attachments?: TodoAttachment[];
  dispatch?: TodoDispatchInfo | null;
  workflow?: {
    module: "digital_work" | "monthly_targets" | "supply_chain_reference";
    entity_id: number;
    path: string;
  } | null;
}

export interface TodoAttachment {
  id: string;
  todo_id?: number | null;
  filename: string;
  media_type: string;
  size: number;
}

export interface TodoDispatchInfo {
  id: number;
  created_by_id?: number | null;
  source_name: string;
  source_url?: string | null;
  notification_status: string;
  notification_error?: string | null;
  notified_at?: string | null;
}

export interface AssignmentUser {
  id: number;
  name: string;
  departments: string[];
}

export interface TodoAssignment extends TodoDispatchInfo {
  todo_id: number | null;
  external_id: string;
  created: boolean;
  title: string;
  assignee_user_id: number;
  assignee_name: string;
  status: TodoStatus | "deleted";
  created_at: string;
  todo: Todo | null;
}

export interface AssignmentInput {
  external_id: string;
  assignee_user_id: number;
  title: string;
  description?: string;
  due_at?: string | null;
  priority: Priority;
  source_url?: string | null;
  attachment_ids: string[];
}

export interface TodoNotification {
  id: number;
  title: string;
  due_at: string;
  priority: Priority;
  is_overdue: boolean;
  minutes_until_due: number;
}

// ---------- 主任务 ----------

export const listTodos = (params?: {
  status?: TodoStatus;
  /** -1 = 未分类(list_id IS NULL) */
  list_id?: number;
}) => http.request<Todo[]>("get", "/api/todos", { params });

export const getTodoPendingCount = () =>
  http.request<{ count: number }>("get", "/api/todos/pending-count");

export const createTodo = (data: Partial<Todo>) =>
  http.request<Todo>("post", "/api/todos", { data }).then(notifyTodoChange);

export const getTodo = (id: number) =>
  http.request<Todo>("get", `/api/todos/${id}`);

export const getTodoAssignmentOptions = () =>
  http.request<{ can_assign: boolean; users: AssignmentUser[] }>(
    "get",
    "/api/todos/assignment-options"
  );

export const listTodoAssignments = () =>
  http.request<TodoAssignment[]>("get", "/api/todos/assignments");

export const assignTodo = (data: AssignmentInput) =>
  http
    .request<TodoAssignment>("post", "/api/todos/assignments", {
      data,
      timeout: 45000
    })
    .then(notifyTodoChange);

export const retryTodoNotification = (id: number, confirm_resend = false) =>
  http.request<TodoAssignment>(
    "post",
    `/api/todos/dispatches/${id}/retry-notification`,
    {
      data: { confirm_resend },
      timeout: 45000
    }
  );

export const uploadTodoAttachment = (file: File, todoId?: number) => {
  const data = new FormData();
  data.append("file", file);
  if (todoId != null) data.append("todo_id", String(todoId));
  return http.request<TodoAttachment>("post", "/api/todos/attachments", {
    data,
    headers: { "Content-Type": "multipart/form-data" },
    timeout: 45000
  });
};

export const fetchTodoAttachment = (id: string, preview = false) =>
  http.request<Blob>("get", `/api/todos/attachments/${id}`, {
    params: { preview },
    responseType: "blob"
  });

export const deleteTodoAttachment = (id: string) =>
  http.request<{ success: boolean }>("delete", `/api/todos/attachments/${id}`);

export const updateTodo = (id: number, data: Partial<Todo>) =>
  http
    .request<Todo>("put", `/api/todos/${id}`, { data })
    .then(notifyTodoChange);

export const deleteTodo = (id: number) =>
  http
    .request<{ success: boolean }>("delete", `/api/todos/${id}`)
    .then(notifyTodoChange);

export const completeTodo = (id: number) =>
  http
    .request<Todo>("post", `/api/todos/${id}/complete`)
    .then(notifyTodoChange);

export const uncompleteTodo = (id: number) =>
  http
    .request<Todo>("post", `/api/todos/${id}/uncomplete`)
    .then(notifyTodoChange);

export const fetchTodoNotifications = () =>
  http.request<TodoNotification[]>("get", "/api/todos/notifications");

// ---------- 清单 ----------

export const listTodoLists = () =>
  http.request<TodoList[]>("get", "/api/todos/lists");

export const createTodoList = (data: {
  name: string;
  icon?: string;
  color?: string;
}) => http.request<TodoList>("post", "/api/todos/lists", { data });

export const updateTodoList = (
  id: number,
  data: {
    name?: string;
    icon?: string;
    color?: string | null;
    sort_order?: number;
  }
) => http.request<TodoList>("put", `/api/todos/lists/${id}`, { data });

export const deleteTodoList = (id: number) =>
  http.request<{ success: boolean }>("delete", `/api/todos/lists/${id}`);

// ---------- 子任务 ----------

export const createSubtask = (todoId: number, title: string) =>
  http.request<Subtask>("post", `/api/todos/${todoId}/subtasks`, {
    data: { title }
  });

export const updateSubtask = (
  id: number,
  data: { title?: string; completed?: boolean; sort_order?: number }
) => http.request<Subtask>("put", `/api/todos/subtasks/${id}`, { data });

export const deleteSubtask = (id: number) =>
  http.request<{ success: boolean }>("delete", `/api/todos/subtasks/${id}`);
