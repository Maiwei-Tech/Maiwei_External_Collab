export function hasUnfinishedAiAnswers(details: any[]): boolean {
  return details.some(
    q =>
      (q.type === "fill_blank" || q.type === "subjective") &&
      q.manual_score == null &&
      (q.ai_status === "pending" || q.ai_status == null)
  );
}

export function hasFailedAiAnswers(details: any[]): boolean {
  return details.some(
    q =>
      (q.type === "fill_blank" || q.type === "subjective") &&
      q.manual_score == null &&
      q.ai_status === "failed"
  );
}

export function createAiPollingLifecycle() {
  let generation = 0;
  let attemptId: number | null = null;

  return {
    invalidate(): number {
      generation += 1;
      attemptId = null;
      return generation;
    },
    bind(expectedGeneration: number, nextAttemptId: number): boolean {
      if (expectedGeneration !== generation) return false;
      attemptId = nextAttemptId;
      return true;
    },
    accepts(expectedGeneration: number, expectedAttemptId?: number): boolean {
      return (
        expectedGeneration === generation &&
        (expectedAttemptId === undefined || expectedAttemptId === attemptId)
      );
    },
    generationForAttempt(nextAttemptId: number): number | null {
      return attemptId === nextAttemptId ? generation : null;
    }
  };
}

export type AiPollingLifecycle = ReturnType<typeof createAiPollingLifecycle>;

export async function applyCurrentAiPollingResult<T>(
  lifecycle: Pick<AiPollingLifecycle, "accepts">,
  generation: number,
  attemptId: number,
  fetchResult: () => Promise<T>,
  applyResult: (value: T) => void
): Promise<{ accepted: true; value: T } | { accepted: false }> {
  const value = await fetchResult();
  if (!lifecycle.accepts(generation, attemptId)) {
    return { accepted: false };
  }
  applyResult(value);
  return { accepted: true, value };
}

export function createAiGradeBusyOwner() {
  let nextRequestId = 0;
  let activeRequestId: number | null = null;

  return {
    claim(): number {
      nextRequestId += 1;
      activeRequestId = nextRequestId;
      return nextRequestId;
    },
    release(requestId: number): boolean {
      if (requestId !== activeRequestId) return false;
      activeRequestId = null;
      return true;
    }
  };
}

type AiGradeBusyOwner = ReturnType<typeof createAiGradeBusyOwner>;

export async function runWithAiGradeBusyOwnership<T>(
  owner: AiGradeBusyOwner,
  attemptId: number,
  work: () => Promise<T>,
  setBusyAttemptId: (attemptId: number | null) => void
): Promise<T> {
  const requestId = owner.claim();
  setBusyAttemptId(attemptId);
  try {
    return await work();
  } finally {
    if (owner.release(requestId)) setBusyAttemptId(null);
  }
}
