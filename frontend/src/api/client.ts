export interface HealthResponse {
  status: "ok" | "degraded";
  api_version: string;
  sqlite_journal_mode: string | null;
  sqlite_foreign_keys: number | null;
  stockfish_configured_path: string;
  stockfish_binary_exists: boolean;
  production_config_version: string;
  production_model_id: string;
  games_total: number;
  v1_eligible_games: number;
  analyzed_games: number;
  jobs_queued: number;
  jobs_running: number;
  jobs_failed: number;
}

export interface ModeRatingCard {
  time_class: "bullet" | "blitz" | "rapid";
  current_rating: number | null;
  best_rating: number | null;
  snapshot_captured_at_utc: string | null;
  latest_game_rating: number | null;
  latest_game_ended_at_utc: string | null;
  target_elo: number;
  distance_to_target: number | null;
  progress_pct: number | null;
  games_played: number;
  wins: number;
  losses: number;
  draws: number;
  analyzed_games: number;
}

export interface GameSummaryItem {
  id: number;
  external_url: string | null;
  time_class: string;
  time_control_raw: string;
  rules: string;
  rated: boolean;
  ended_at_utc: string | null;
  user_side: "white" | "black";
  opponent_username: string;
  user_rating: number | null;
  opponent_rating: number | null;
  white_username: string;
  black_username: string;
  white_rating: number | null;
  black_rating: number | null;
  outcome_for_user: "win" | "loss" | "draw";
  termination_normalized: string;
  ply_count: number;
  eco_code: string | null;
  opening_name: string | null;
  analysis_eligible: boolean;
  ineligible_reason: string | null;
  analysis_status:
    | "analyzed"
    | "queued"
    | "running"
    | "failed"
    | "not_analyzed"
    | "ineligible";
  analysis_run_id: number | null;
  analysis_profile: string | null;
  chesslab_accuracy_white: number | null;
  chesslab_accuracy_black: number | null;
  chesslab_accuracy_user: number | null;
  chesslab_accuracy_method: string | null;
  chesslab_is_complete: boolean | null;
  chesscom_accuracy_white: number | null;
  chesscom_accuracy_black: number | null;
  chesscom_accuracy_user: number | null;
}

export interface OverviewResponse {
  username: string;
  target_elo: number;
  filters: { time_class: string | null; days: number | null };
  modes: ModeRatingCard[];
  totals: {
    games_played: number;
    wins: number;
    losses: number;
    draws: number;
    analyzed_games: number;
    analysis_coverage_pct: number;
  };
  last_successful_sync_utc: string | null;
  active_jobs: Record<string, number>;
  recent_games: GameSummaryItem[];
  production_config: Record<string, unknown>;
}

export interface RatingPoint {
  game_id: number;
  ended_at_utc: string;
  time_class: string;
  rating: number;
  outcome: "win" | "loss" | "draw";
  source: "game_history";
}

export interface RatingHistoryResponse {
  username: string;
  time_class: string | null;
  days: number | null;
  points: RatingPoint[];
  snapshots: Array<{
    time_class: string;
    rating: number;
    best_rating: number | null;
    captured_at_utc: string;
    source: string;
  }>;
}

export interface PaginatedGamesResponse {
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
  items: GameSummaryItem[];
}

export interface EvalPointSchema {
  score_type: string | null;
  white_cp: number | null;
  white_mate: number | null;
  mover_cp: number | null;
  mover_mate: number | null;
  white_win_pct: number | null;
  is_lowerbound: boolean;
  is_upperbound: boolean;
  depth: number | null;
  nodes: number | null;
  search_profile: string | null;
  is_time_capped: boolean;
  is_incomplete: boolean;
}

export interface MoveReviewItem {
  move_id: number;
  ply: number;
  fullmove_number: number;
  side_to_move: "white" | "black";
  san: string;
  uci: string;
  fen_before: string;
  fen_after: string;
  legal_moves_count: number;
  is_capture: boolean;
  is_check: boolean;
  is_checkmate: boolean;
  is_castling: boolean;
  is_en_passant: boolean;
  promotion_piece: string | null;
  clock_raw: string | null;
  clock_remaining_ms: number | null;
  time_spent_ms: number | null;
  clock_quality_status: string;
  eval_before: EvalPointSchema | null;
  eval_after: EvalPointSchema | null;
  best_move_uci: string | null;
  best_move_san: string | null;
  best_pv_uci: string[];
  best_pv_san: string[];
  played_pv_uci: string[];
  played_pv_san: string[];
  pv_is_legal: boolean;
  basic_quality: string | null;
  quality_status: string | null;
  uncertainty_reasons: string[];
  raw_cp_loss: number | null;
  raw_win_pct_loss: number | null;
  clamped_model_loss: number | null;
  is_negative_loss: boolean;
  move_accuracy: number | null;
  mate_transition_type: string | null;
  special_flags: string[];
  special_determinability: Record<string, string>;
  explanation: string | null;
  explanation_items: string[];
  is_critical_moment: boolean;
}

export interface AccuracyDetailItem {
  side: "white" | "black";
  aggregation_method: string;
  accuracy_value: number | null;
  total_player_plies: number;
  evaluable_plies: number;
  included_plies: number;
  excluded_forced_plies: number;
  excluded_book_plies: number;
  excluded_uncertain_plies: number;
  excluded_insufficient_plies: number;
  mate_plies: number;
  coverage_pct: number;
  is_complete_game: boolean;
  meets_min_moves: boolean;
}

export interface GameReviewResponse {
  game: GameSummaryItem;
  initial_setup_fen: string;
  clock_semantics: string;
  analysis_meta: Record<string, unknown>;
  classification_meta: {
    classification_run_id: number;
    model_id: string;
    config_fingerprint: string;
    production_config_version: string;
    status: string;
    is_complete_game: boolean;
    coverage_pct: number;
    ok_plies: number;
    uncertain_plies: number;
    insufficient_plies: number;
  } | null;
  accuracies: AccuracyDetailItem[];
  primary_accuracy_white: number | null;
  primary_accuracy_black: number | null;
  primary_accuracy_method: string;
  accuracy_disclaimer: string;
  chesscom_accuracy_reference: { white: number | null; black: number | null } | null;
  moves: MoveReviewItem[];
  critical_plies: number[];
  user_blunder_plies: number[];
  user_mistake_plies: number[];
}

export interface JobItem {
  id: number;
  job_type: string;
  game_id: number | null;
  status: string;
  priority: number;
  attempt_count: number;
  max_attempts: number;
  progress_done: number;
  progress_total: number;
  analysis_run_id: number | null;
  profile_name: string | null;
  worker_id: string | null;
  last_error: string | null;
  created_at_utc: string;
  updated_at_utc: string;
  finished_at_utc: string | null;
}

export interface JobsListResponse {
  counts_by_status: Record<string, number>;
  total_jobs: number;
  items: JobItem[];
}

export interface EnqueueJobResponse {
  job_id: number;
  game_id: number;
  created: boolean;
  profile: string;
  status: string;
}

const API_BASE = "/api/v1";

async function apiFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(`${API_BASE}${path}`, {
    headers: { "Content-Type": "application/json" },
    ...init,
  });
  if (!resp.ok) {
    let detail = `HTTP ${resp.status}`;
    try {
      const body = await resp.json();
      if (body && typeof body.detail === "string") {
        detail = body.detail;
      }
    } catch {
      // ignore JSON parse error
    }
    throw new Error(detail);
  }
  return (await resp.json()) as T;
}

export function fetchHealth(): Promise<HealthResponse> {
  return apiFetch("/health");
}

export function fetchOverview(params?: {
  time_class?: string;
  days?: number;
}): Promise<OverviewResponse> {
  const q = new URLSearchParams();
  if (params?.time_class) q.set("time_class", params.time_class);
  if (params?.days) q.set("days", String(params.days));
  const qs = q.toString();
  return apiFetch(`/player/overview${qs ? `?${qs}` : ""}`);
}

export function fetchRatings(params?: {
  time_class?: string;
  days?: number;
}): Promise<RatingHistoryResponse> {
  const q = new URLSearchParams();
  if (params?.time_class) q.set("time_class", params.time_class);
  if (params?.days) q.set("days", String(params.days));
  const qs = q.toString();
  return apiFetch(`/player/ratings${qs ? `?${qs}` : ""}`);
}

export function fetchGames(params: {
  page?: number;
  page_size?: number;
  time_class?: string;
  outcome?: string;
  side?: string;
  date_from?: string;
  date_to?: string;
  rated?: string;
  analyzed?: string;
  opponent?: string;
}): Promise<PaginatedGamesResponse> {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== "" && v !== "all") {
      q.set(k, String(v));
    }
  }
  return apiFetch(`/games?${q.toString()}`);
}

export function fetchGameReview(gameId: number): Promise<GameReviewResponse> {
  return apiFetch(`/games/${gameId}`);
}

export function enqueueGameAnalysis(
  gameId: number,
  profile: "quick" | "standard" | "deep" = "quick"
): Promise<EnqueueJobResponse> {
  return apiFetch(`/games/${gameId}/analyze`, {
    method: "POST",
    body: JSON.stringify({ profile }),
  });
}

export function enqueueBulkAnalysis(
  gameIds: number[],
  profile: "quick" | "standard" | "deep" = "quick"
): Promise<{
  requested: number;
  created: number;
  reused_existing: number;
  skipped_ineligible: number[];
}> {
  return apiFetch(`/games/analyze-bulk`, {
    method: "POST",
    body: JSON.stringify({ game_ids: gameIds, profile }),
  });
}

export function enqueueDeepAnalyzePly(
  gameId: number,
  ply: number
): Promise<EnqueueJobResponse> {
  return apiFetch(`/games/${gameId}/plies/${ply}/deep-analyze`, {
    method: "POST",
    body: JSON.stringify({ priority: 25 }),
  });
}

export function fetchJobs(status?: string): Promise<JobsListResponse> {
  const qs = status && status !== "all" ? `?status=${encodeURIComponent(status)}` : "";
  return apiFetch(`/jobs${qs}`);
}

export function retryJob(jobId: number): Promise<{ requeued: number }> {
  return apiFetch(`/jobs/${jobId}/retry`, { method: "POST" });
}

export function retryAllFailedJobs(): Promise<{ requeued: number }> {
  return apiFetch(`/jobs/retry-failed`, { method: "POST" });
}

export function triggerSync(
  mode: "incremental" | "full" = "incremental"
): Promise<{ status: string; username: string; summary?: Record<string, unknown>; error?: string }> {
  return apiFetch(`/sync`, {
    method: "POST",
    body: JSON.stringify({ mode }),
  });
}
