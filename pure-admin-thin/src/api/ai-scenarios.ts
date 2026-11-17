import { http } from "@/utils/http";

export type ReviewRole = "business" | "finance" | "technical";
export type Outcome = "approved" | "conditional" | "returned";
export interface Signer {
  id: number;
  name: string;
  role: ReviewRole;
  role_label: string;
  outcome: Outcome | "pending";
  note: string;
  confirmed_at: string | null;
}
export interface ScenarioStep {
  id: number;
  title: string;
  roles: ReviewRole[];
  fields: [string, string][];
  answers: Record<string, string>;
  revision: number;
  required: Signer[];
  unlocked: boolean;
  complete: boolean;
}
export interface AiScenario {
  code: string;
  title: string;
  count: number;
  evidence: string[];
  problem: string;
  context: string;
  rules: string;
  risk: string;
  version: number | null;
  completed_steps: number;
  steps: ScenarioStep[];
  my_roles?: ReviewRole[];
  can_edit?: boolean;
  auto_publish_enabled?: false;
}
export interface ScenarioList {
  items: AiScenario[];
  can_initialize: boolean;
  user_id: number;
  user_name: string;
}
export interface ReviewRecord {
  id: number;
  step: number;
  revision: number;
  kind: string;
  actor_name: string;
  role: string;
  outcome: string;
  note: string;
  snapshot: unknown;
  created_at: string;
}
const base = "/api/digital-work/ai-scenarios";
export const listScenarios = () => http.request<ScenarioList>("get", base);
export const initializeScenario = (code: string) =>
  http.request<AiScenario>("post", `${base}/${code}/initialize`);
export const saveScenarioStep = (
  code: string,
  step: number,
  data: { version: number; answers: Record<string, string> }
) => http.request<AiScenario>("put", `${base}/${code}/steps/${step}`, { data });
export const confirmScenarioStep = (
  code: string,
  step: number,
  data: {
    version: number;
    role: ReviewRole;
    outcome: Outcome;
    note: string;
    attested: true;
  }
) =>
  http.request<AiScenario>("post", `${base}/${code}/steps/${step}/decisions`, {
    data
  });
export const scenarioHistory = (code: string) =>
  http.request<ReviewRecord[]>("get", `${base}/${code}/history`);
export const downloadScenarioDocument = (code: string, step: number) =>
  http.request<string>("get", `${base}/${code}/steps/${step}/document`, {
    responseType: "text"
  });
