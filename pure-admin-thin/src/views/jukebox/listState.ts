import { ref, shallowRef } from "vue";

export function issueText(issue: unknown) {
  const detail = (issue as any)?.response?.data?.detail;
  return typeof detail === "string"
    ? detail
    : issue instanceof Error
      ? issue.message
      : "请求失败，请稍后重试";
}

export function useRevisionList<T extends { revision: number }>(
  read: (signal: AbortSignal) => Promise<T>
) {
  const state = shallowRef<T>();
  const loading = ref(false);
  const saving = ref(false);
  const stale = ref(true);
  const error = ref("");
  const notice = ref("");
  let version = 0;
  let reads = 0;

  async function load(signal: AbortSignal) {
    if (signal.aborted || saving.value) return;
    const request = ++version;
    reads++;
    loading.value = true;
    try {
      const result = await read(signal);
      if (signal.aborted || request !== version) return;
      if (!state.value || result.revision >= state.value.revision)
        state.value = result;
      stale.value = false;
      error.value = "";
    } catch (issue) {
      if (signal.aborted || request !== version) return;
      stale.value = true;
      error.value = issueText(issue);
    } finally {
      loading.value = --reads > 0;
    }
  }

  async function mutate(
    write: (expectedRevision: number) => Promise<T>,
    signal: AbortSignal
  ) {
    if (!state.value || stale.value || saving.value || signal.aborted)
      return false;
    const revision = state.value.revision;
    const request = ++version;
    saving.value = true;
    notice.value = "";
    try {
      const result = await write(revision);
      if (signal.aborted || request !== version) return false;
      state.value = result;
      stale.value = false;
      error.value = "";
      return true;
    } catch (issue) {
      if (signal.aborted || request !== version) return false;
      stale.value = true;
      notice.value =
        (issue as any)?.response?.status === 409
          ? "列表已更新，本次操作未提交，请核对最新列表后再操作。"
          : "本次操作结果未确认，未自动重试，请以最新列表为准。";
      error.value = issueText(issue);
    } finally {
      saving.value = false;
    }
    // A failed CAS or uncertain write is read back, never replayed.
    await load(signal);
    return false;
  }

  function invalidate() {
    version++;
    stale.value = true;
  }

  function clear() {
    invalidate();
    state.value = undefined;
    error.value = "";
    notice.value = "";
  }

  return {
    state,
    loading,
    saving,
    stale,
    error,
    notice,
    load,
    mutate,
    invalidate,
    clear
  };
}
