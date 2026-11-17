export interface MergeSectionLike {
  id: number;
  question_count: number;
  total_question_count: number;
}

export type SectionMergeFlowOutcome<T> =
  | { ok: true; result: T }
  | { ok: false; phase: "merge"; error: unknown }
  | { ok: false; phase: "refresh"; error: unknown; result: T };

export interface SectionMergeRefreshActions {
  loadPapers: () => Promise<void>;
  loadSections: () => Promise<void>;
  selectSection: (key: string) => void;
  loadQuestions: () => Promise<void>;
  loadConfig: () => Promise<void>;
}

export function buildSectionMergePayload(
  sectionIds: number[],
  label: string
): { section_ids: number[]; label: string } {
  return { section_ids: [...sectionIds], label: label.trim() };
}

export function sectionMergeError(sectionIds: number[], label: string): string {
  if (sectionIds.length < 2) return "请至少选择两个题组";
  if (new Set(sectionIds).size < 2) return "请至少选择两个不同题组";
  if (!label.trim()) return "请输入合并后的题组名称";
  return "";
}

export function sectionMergePreview(
  sections: MergeSectionLike[],
  sectionIds: number[]
): { sectionCount: number; questionCount: number } {
  const selected = new Set(sectionIds);
  return {
    sectionCount: selected.size,
    questionCount: sections
      .filter(section => selected.has(section.id))
      .reduce((sum, section) => sum + section.total_question_count, 0)
  };
}

export async function runSectionMergeFlow<T>(
  merge: () => Promise<T>,
  refresh: (result: T) => Promise<void>
): Promise<SectionMergeFlowOutcome<T>> {
  let result: T;
  try {
    result = await merge();
  } catch (error) {
    return { ok: false, phase: "merge", error };
  }

  try {
    await refresh(result);
    return { ok: true, result };
  } catch (error) {
    return { ok: false, phase: "refresh", error, result };
  }
}

export async function refreshAfterSectionMerge(
  result: { section: { key: string } },
  actions: SectionMergeRefreshActions
): Promise<void> {
  await actions.loadPapers();
  await actions.loadSections();
  actions.selectSection(result.section.key);
  await Promise.all([actions.loadQuestions(), actions.loadConfig()]);
}
