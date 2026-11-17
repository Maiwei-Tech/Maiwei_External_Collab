import { http } from "@/utils/http";

export type Category = "mixed" | "women";
export type StaffRole = "logistics" | "referee";
export interface StaffRegistration {
  id: number;
  user_id: number;
  name: string;
  role: StaffRole;
  created_at: string;
  can_cancel: boolean;
}
export interface Player {
  id: number;
  name: string;
  sex: "male" | "female";
  team_id?: number | null;
  staff_role?: StaffRole | null;
}
export interface UnregisteredEmployee {
  id: number;
  name: string;
  sex?: "male" | "female";
  departments: string[];
}
export interface Team {
  id: number;
  category: Category;
  members: (
    | Player
    | { id: null; name: string; sex: "female"; external: true }
  )[];
  created_at: string;
  cancelled_at: string | null;
  can_cancel: boolean;
  source?: "self_selected" | "automatic" | "organizer_confirmed";
}
export interface PairingStatus {
  state: "pending" | "needs_coordination" | "completed" | "legacy_draw";
  men?: number;
  women?: number;
  issues?: string[];
  team_ids: number[];
  candidates?: Player[];
  exclusions?: Record<string, { reason: string; actor_id: number; at: string }>;
  completed_at?: string | null;
}
export interface Tournament {
  configured: boolean;
  can_manage: boolean;
  title: string;
  viewer_id?: number;
  version?: number;
  registration_open?: boolean;
  status?: "active" | "finished";
  completion?: {
    finished_at: string;
    match_date: string;
    source: "organizer_confirmed";
    podium: Record<
      Category,
      {
        rank: number;
        team_id: number;
        members: { id: number | null; name: string }[];
      }[]
    >;
  } | null;
  participants?: Player[];
  unregistered?: UnregisteredEmployee[];
  teams?: Team[];
  staff?: StaffRegistration[];
  staff_capacities?: Record<StaffRole, number>;
  pairing?: PairingStatus;
  draws?: Draw[];
  draw_locked?: boolean;
  schedule?: CourtSchedule;
  timing?: EventTiming;
  roster_confirmation?: {
    needed: boolean;
    can_confirm: boolean;
    names: string[];
    message: string;
  };
}
export interface EventTiming {
  server_time: string;
  registration_deadline: string;
  match_date: string;
  match_date_tentative: boolean;
}
export interface MatchReference {
  draw_id: number;
  node: number;
}
export interface CourtSchedule {
  server_time: string;
  court_count: number;
  rest_minutes: number;
  courts: { number: number; match: MatchReference | null }[];
  queue: MatchReference[];
}
export interface MatchTiming {
  status:
    | "available"
    | "resting"
    | "playing"
    | "busy"
    | "bye"
    | "waiting"
    | "completed";
  court: number | null;
  started_at: string | null;
  finished_at: string | null;
  rest_until: string | null;
  remaining_seconds: number;
  can_start: boolean;
}
export interface Match {
  node: number;
  code?: string;
  stage?: "group" | "quarterfinal" | "semifinal" | "final" | "bronze";
  group?: string | null;
  group_round?: number | null;
  bye?: boolean;
  sources: (
    | { node: number; outcome?: "winner" | "loser" }
    | { team_id: number | null }
    | { group: string; rank: number }
    | { seed: number; label: string }
  )[];
  teams: (number | null)[];
  winner_id: number | null;
  state: "bye" | "ready" | "waiting" | "completed";
  rule: {
    label: string;
    points: number;
    wins_required: number;
    round: number;
    max_points?: number;
    win_by_two?: boolean;
  };
  scores: [number, number][];
  effective_scores?: [number, number][];
  technical_score?: boolean;
  method: "played" | "forfeit" | null;
  note: string;
  next_node: number | null;
  timing?: MatchTiming;
}
export interface Draw {
  id: number;
  category: Category;
  version: number;
  created_at: string;
  size: number;
  team_count: number;
  champion_id: number | null;
  format?: string;
  groups?: GroupStanding[];
  qualification?: {
    completed: boolean;
    qualified: boolean;
    swapped: boolean;
    seeds: { team_id: number; slot: string; group: string; seed: number }[];
    standings: {
      team_id: number;
      slot: string;
      group: string;
      pool: string;
      wins: number;
      point_difference: number;
      points_for: number;
      rank: number | null;
    }[];
    ties: { pool: string; team_ids: number[] }[];
  } | null;
  runner_up_id?: number | null;
  third_id?: number | null;
  matches: Match[];
}
export interface GroupStanding {
  name: string;
  slots: { slot: string; team_id: number }[];
  standings: {
    team_id: number;
    slot: string;
    played: number;
    wins: number;
    losses: number;
    points_for: number;
    points_against: number;
    point_difference: number;
    rank: number | null;
  }[];
  completed: boolean;
  qualified: boolean;
  ties: number[][];
}
export interface PhysicalAssignment {
  team_id: number;
  slot: string;
}
export const publishPhysicalDraw = (
  version: number,
  assignments: PhysicalAssignment[]
) =>
  http.request<Tournament>("post", "/api/badminton/draws", {
    data: { version, mode: "manual", assignments }
  });
export const resolveGroupTie = (
  drawId: number,
  group: string,
  version: number,
  team_ids: number[],
  reason: string
) =>
  http.request<Tournament>(
    "post",
    `/api/badminton/draws/${drawId}/groups/${group}/tie-break`,
    {
      data: { version, team_ids, reason }
    }
  );
export interface MatchSubmission {
  version: number;
  scores: [number, number][];
  forfeit_winner_id?: number;
  note: string;
}
export const submitMatchResult = (
  drawId: number,
  node: number,
  data: MatchSubmission
) =>
  http.request<Tournament>(
    "put",
    `/api/badminton/draws/${drawId}/matches/${node}/result`,
    { data }
  );
export const getTournament = () =>
  http.request<Tournament>("get", "/api/badminton");
export const startMatch = (
  drawId: number,
  node: number,
  version: number,
  court: number
) =>
  http.request<Tournament>(
    "post",
    `/api/badminton/draws/${drawId}/matches/${node}/start`,
    {
      data: { version, court }
    }
  );
export const createTournament = () =>
  http.request<Tournament>("post", "/api/badminton/tournament");
export const confirmTournamentRoster = (version: number) =>
  http.request<Tournament>("post", "/api/badminton/roster/confirmed", {
    data: { version }
  });
export const setRegistration = (registration_open: boolean, version: number) =>
  http.request<Tournament>("patch", "/api/badminton/tournament", {
    data: { registration_open, version }
  });
export const registerTeam = (
  category: Category,
  partner_id: number,
  request_id: string
) =>
  http.request<Team>("post", "/api/badminton/teams", {
    data: { category, partner_id, request_id }
  });
export const cancelTeam = (id: number) =>
  http.request("delete", `/api/badminton/teams/${id}`);
export const pairRemaining = (version: number) =>
  http.request<Tournament>("post", "/api/badminton/pairing", {
    data: { version }
  });
export const coordinatePairing = (
  id: number,
  version: number,
  participating: boolean,
  reason: string
) =>
  http.request<Tournament>("patch", `/api/badminton/pairing/candidates/${id}`, {
    data: { version, participating, reason }
  });
export const registerStaff = (
  role: StaffRole,
  request_id: string,
  accepted_notice: boolean
) =>
  http.request<StaffRegistration>("post", "/api/badminton/staff", {
    data: { role, request_id, accepted_notice }
  });
export const cancelStaff = (id: number) =>
  http.request("delete", `/api/badminton/staff/${id}`);
export const exportTeams = () =>
  http.request<Blob>("get", "/api/badminton/export", { responseType: "blob" });
