export interface QuestionRemovalRequest {
  id: number;
  deletePrompt: string;
}

export type QuestionRemovalResult =
  | { kind: "success"; action: "deleted" | "disabled" }
  | { kind: "refresh_failed"; action: "deleted" | "disabled" }
  | { kind: "mutation_failed"; action: "delete" | "disable"; message: string }
  | { kind: "cancelled" }
  | { kind: "busy" };

interface QuestionRemovalDependencies {
  confirmDelete: (prompt: string) => Promise<void>;
  deleteQuestion: (id: number) => Promise<void>;
  confirmDisable: (prompt: string) => Promise<void>;
  disableQuestion: (id: number) => Promise<void>;
  refreshAfterDelete: () => Promise<void>;
  refreshAfterDisable: () => Promise<void>;
  errorInfo: (
    error: unknown,
    fallback: string
  ) => { code?: string; message: string };
}

export function createQuestionRemovalRunner(
  dependencies: QuestionRemovalDependencies
): (request: QuestionRemovalRequest) => Promise<QuestionRemovalResult> {
  let running = false;

  return async request => {
    if (running) return { kind: "busy" };
    running = true;
    try {
      try {
        await dependencies.confirmDelete(request.deletePrompt);
      } catch (error: unknown) {
        if (error === "cancel" || error === "close")
          return { kind: "cancelled" };
        return {
          kind: "mutation_failed",
          action: "delete",
          message: dependencies.errorInfo(error, "删除失败").message
        };
      }

      try {
        await dependencies.deleteQuestion(request.id);
      } catch (error: unknown) {
        const info = dependencies.errorInfo(error, "删除失败");
        if (info.code !== "question_in_use") {
          return {
            kind: "mutation_failed",
            action: "delete",
            message: info.message
          };
        }

        try {
          await dependencies.confirmDisable(
            `${info.message} 是否改为停用题目？`
          );
        } catch (confirmError: unknown) {
          if (confirmError === "cancel" || confirmError === "close") {
            return { kind: "cancelled" };
          }
          return {
            kind: "mutation_failed",
            action: "disable",
            message: dependencies.errorInfo(confirmError, "停用失败").message
          };
        }

        try {
          await dependencies.disableQuestion(request.id);
        } catch (disableError: unknown) {
          return {
            kind: "mutation_failed",
            action: "disable",
            message: dependencies.errorInfo(disableError, "停用失败").message
          };
        }

        try {
          await dependencies.refreshAfterDisable();
        } catch {
          return { kind: "refresh_failed", action: "disabled" };
        }
        return { kind: "success", action: "disabled" };
      }

      try {
        await dependencies.refreshAfterDelete();
      } catch {
        return { kind: "refresh_failed", action: "deleted" };
      }
      return { kind: "success", action: "deleted" };
    } finally {
      running = false;
    }
  };
}
