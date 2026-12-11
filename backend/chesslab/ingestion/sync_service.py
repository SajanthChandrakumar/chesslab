"""Idempotent historical and incremental Chess.com synchronization service.

Core guarantees (Phase 1):
  - Atomic per-archive SQLite write transactions (`BEGIN IMMEDIATE`).
  - ETags are persisted ONLY inside the same committing transaction after all games
    and moves of that archive have been durably written.
  - Before sending `If-None-Match`, local completeness is verified so HTTP 304
    can NEVER mask missing or incomplete local rows.
  - Historical monthly archives are never treated as permanently immutable; a
    conservative TTL-based ETag revalidation policy picks up retroactively added
    `accuracies` and metadata updates (e.g. opponent anonymization) cheaply via 304.
  - Conflicting UUID/URL/fallback identities are logged to `identity_conflicts`
    and never silently merged.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from chesslab.config.settings import Settings
from chesslab.db.models import (
    Game,
    IdentityConflict,
    ImportRun,
    Move,
    Player,
    RatingSnapshot,
    SyncState,
    utc_now_iso,
)
from chesslab.db.session import begin_immediate
from chesslab.ingestion.chesscom_client import (
    ApiResponse,
    ChessComApiError,
    ChessComClient,
)
from chesslab.ingestion.identity import (
    compute_game_identity,
    find_existing_game_or_conflict,
    resolve_or_create_player,
    sha256_text,
)
from chesslab.ingestion.pgn_parser import ParsedGameResult, parse_chesscom_game

logger = logging.getLogger(__name__)

STATS_TIME_CLASSES = {
    "chess_bullet": "bullet",
    "chess_blitz": "blitz",
    "chess_rapid": "rapid",
    "chess_daily": "daily",
}


@dataclass(slots=True)
class SyncSummary:
    import_run_id: int
    username: str
    mode: str
    status: str
    archives_total: int = 0
    archives_fetched: int = 0
    archives_304: int = 0
    archives_skipped_fresh: int = 0
    games_seen: int = 0
    games_inserted: int = 0
    games_updated: int = 0
    games_unchanged: int = 0
    games_skipped_conflict: int = 0
    games_parse_failed: int = 0
    moves_inserted: int = 0
    errors: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "import_run_id": self.import_run_id,
            "username": self.username,
            "mode": self.mode,
            "status": self.status,
            "archives_total": self.archives_total,
            "archives_fetched": self.archives_fetched,
            "archives_304": self.archives_304,
            "archives_skipped_fresh": self.archives_skipped_fresh,
            "games_seen": self.games_seen,
            "games_inserted": self.games_inserted,
            "games_updated": self.games_updated,
            "games_unchanged": self.games_unchanged,
            "games_skipped_conflict": self.games_skipped_conflict,
            "games_parse_failed": self.games_parse_failed,
            "moves_inserted": self.moves_inserted,
            "errors": self.errors,
        }


def _parse_iso_utc(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _archive_month_from_url(archive_url: str) -> str:
    parts = archive_url.rstrip("/").split("/")
    if len(parts) >= 2:
        return f"{parts[-2]}/{parts[-1]}"
    return archive_url


def _months_age(archive_month: str, now_utc: datetime) -> int | None:
    try:
        year_s, month_s = archive_month.split("/", 1)
        year, month = int(year_s), int(month_s)
        return (now_utc.year - year) * 12 + (now_utc.month - month)
    except (ValueError, AttributeError):
        return None


def _get_sync_state(
    session: Session, player_id: int, resource_type: str, resource_key: str
) -> SyncState | None:
    return session.scalar(
        select(SyncState).where(
            SyncState.player_id == player_id,
            SyncState.resource_type == resource_type,
            SyncState.resource_key == resource_key,
        )
    )


def _upsert_sync_state(
    session: Session,
    *,
    player_id: int,
    resource_type: str,
    resource_key: str,
    endpoint_url: str,
    etag: str | None,
    last_modified_raw: str | None,
    http_status: int,
    games_count_last_seen: int | None,
    import_complete: bool,
    synced: bool,
    error: str | None = None,
    now_iso: str | None = None,
) -> SyncState:
    now = now_iso or utc_now_iso()
    row = _get_sync_state(session, player_id, resource_type, resource_key)
    if row is None:
        row = SyncState(
            player_id=player_id,
            resource_type=resource_type,
            resource_key=resource_key,
            endpoint_url=endpoint_url,
        )
        session.add(row)
    row.endpoint_url = endpoint_url
    row.last_http_status = http_status
    row.last_revalidated_at_utc = now
    row.last_error = error
    if etag is not None:
        row.etag = etag
    if last_modified_raw is not None:
        row.last_modified_raw = last_modified_raw
    if games_count_last_seen is not None:
        row.games_count_last_seen = games_count_last_seen
    row.import_complete = import_complete
    if synced:
        row.last_synced_at_utc = now
    return row


class SyncService:
    """Orchestrates Chess.com profile, stats, and monthly archive synchronization."""

    def __init__(
        self,
        engine: Engine,
        client: ChessComClient,
        settings: Settings,
        *,
        now_fn: Callable[[], datetime] | None = None,
        after_archive_games_hook: Callable[[str, Session], None] | None = None,
    ) -> None:
        self.engine = engine
        self.client = client
        self.settings = settings
        self._now = now_fn or (lambda: datetime.now(timezone.utc))
        # Optional test hook invoked inside the archive transaction before ETag commit
        self._after_archive_games_hook = after_archive_games_hook

    def _now_iso(self) -> str:
        return self._now().strftime("%Y-%m-%dT%H:%M:%SZ")

    def fetch_profile_and_stats(
        self,
        username: str | None = None,
        *,
        force_revalidate: bool = False,
    ) -> dict[str, Any]:
        """Fetch and persist player profile and rating snapshots."""
        uname = (username or self.settings.chesscom_username).strip().lower()

        # Check existing state before calling network (never send ETag if local data missing)
        profile_etag: str | None = None
        stats_etag: str | None = None
        with Session(self.engine) as session:
            player = session.scalar(
                select(Player).where(
                    Player.username_lower == uname,
                    Player.is_primary_user.is_(True),
                )
            )
            if player is not None and not force_revalidate:
                p_state = _get_sync_state(session, player.id, "profile", uname)
                if p_state and p_state.import_complete and player.raw_profile_json:
                    profile_etag = p_state.etag
                s_state = _get_sync_state(session, player.id, "stats", uname)
                has_snap = (
                    session.scalar(
                        select(func.count(RatingSnapshot.id)).where(
                            RatingSnapshot.player_id == player.id
                        )
                    )
                    or 0
                ) > 0
                if s_state and s_state.import_complete and has_snap:
                    stats_etag = s_state.etag

        profile_resp = self.client.get_player_profile(uname, etag=profile_etag)
        stats_resp = self.client.get_player_stats(uname, etag=stats_etag)

        snapshots_written = 0
        with begin_immediate(self.engine) as session:
            if not profile_resp.not_modified and profile_resp.data is not None:
                pdata = profile_resp.data
                joined_ts = pdata.get("joined")
                joined_iso = (
                    datetime.fromtimestamp(int(joined_ts), tz=timezone.utc).strftime(
                        "%Y-%m-%dT%H:%M:%SZ"
                    )
                    if isinstance(joined_ts, int)
                    else None
                )
                country_url = str(pdata.get("country") or "")
                country_code = country_url.rstrip("/").split("/")[-1] if country_url else None
                player = resolve_or_create_player(
                    session,
                    username=str(pdata.get("username") or uname),
                    player_uuid=pdata.get("uuid"),
                    profile_url=pdata.get("url"),
                    external_player_id=(
                        int(pdata["player_id"])
                        if isinstance(pdata.get("player_id"), int)
                        else None
                    ),
                    country_code=country_code,
                    joined_at_utc=joined_iso,
                    raw_profile_json=profile_resp.raw_text,
                    is_primary_user=True,
                )
            else:
                player = resolve_or_create_player(
                    session,
                    username=uname,
                    player_uuid=None,
                    is_primary_user=True,
                )

            _upsert_sync_state(
                session,
                player_id=player.id,
                resource_type="profile",
                resource_key=uname,
                endpoint_url=profile_resp.final_url,
                etag=profile_resp.etag,
                last_modified_raw=profile_resp.last_modified_raw,
                http_status=profile_resp.status_code,
                games_count_last_seen=None,
                import_complete=True,
                synced=not profile_resp.not_modified,
            )

            if not stats_resp.not_modified and stats_resp.data is not None:
                now = utc_now_iso()
                sdata = stats_resp.data
                for api_key, tclass in STATS_TIME_CLASSES.items():
                    section = sdata.get(api_key)
                    if not isinstance(section, dict):
                        continue
                    last_info = section.get("last")
                    if not isinstance(last_info, dict) or not isinstance(
                        last_info.get("rating"), int
                    ):
                        continue
                    best_info = section.get("best") if isinstance(section.get("best"), dict) else {}
                    rec_info = (
                        section.get("record") if isinstance(section.get("record"), dict) else {}
                    )
                    session.add(
                        RatingSnapshot(
                            player_id=player.id,
                            captured_at_utc=now,
                            time_class=tclass,
                            rating=int(last_info["rating"]),
                            rd=(
                                int(last_info["rd"])
                                if isinstance(last_info.get("rd"), int)
                                else None
                            ),
                            best_rating=(
                                int(best_info["rating"])
                                if isinstance(best_info.get("rating"), int)
                                else None
                            ),
                            wins=(
                                int(rec_info["win"])
                                if isinstance(rec_info.get("win"), int)
                                else None
                            ),
                            losses=(
                                int(rec_info["loss"])
                                if isinstance(rec_info.get("loss"), int)
                                else None
                            ),
                            draws=(
                                int(rec_info["draw"])
                                if isinstance(rec_info.get("draw"), int)
                                else None
                            ),
                            raw_stats_json=stats_resp.raw_text or json.dumps(sdata),
                        )
                    )
                    snapshots_written += 1

            _upsert_sync_state(
                session,
                player_id=player.id,
                resource_type="stats",
                resource_key=uname,
                endpoint_url=stats_resp.final_url,
                etag=stats_resp.etag,
                last_modified_raw=stats_resp.last_modified_raw,
                http_status=stats_resp.status_code,
                games_count_last_seen=None,
                import_complete=True,
                synced=not stats_resp.not_modified,
            )

            player_id = player.id
            player_key = player.player_key

        return {
            "username": uname,
            "player_id": player_id,
            "player_key": player_key,
            "profile_status": profile_resp.status_code,
            "stats_status": stats_resp.status_code,
            "snapshots_written": snapshots_written,
        }

    def _is_local_archive_complete(
        self, session: Session, archive_month: str, state: SyncState | None
    ) -> bool:
        """Verify local DB has complete games & moves before allowing conditional ETag/304."""
        if state is None or not state.import_complete or state.etag is None:
            return False
        if state.games_count_last_seen is None:
            return False

        local_game_count = (
            session.scalar(
                select(func.count(Game.id)).where(Game.archive_month == archive_month)
            )
            or 0
        )
        conflict_count = (
            session.scalar(
                select(func.count(IdentityConflict.id)).where(
                    IdentityConflict.entity_type == "game",
                    IdentityConflict.archive_month == archive_month,
                )
            )
            or 0
        )
        if local_game_count + conflict_count < state.games_count_last_seen:
            return False

        # Verify that parsed games in this archive actually have all their expected moves
        expected_plies = (
            session.scalar(
                select(func.coalesce(func.sum(Game.ply_count), 0)).where(
                    Game.archive_month == archive_month,
                    Game.parse_status == "ok",
                )
            )
            or 0
        )
        actual_moves = (
            session.scalar(
                select(func.count(Move.id))
                .join(Game, Move.game_id == Game.id)
                .where(
                    Game.archive_month == archive_month,
                    Game.parse_status == "ok",
                )
            )
            or 0
        )
        if actual_moves < expected_plies:
            return False

        return True

    def _plan_archive_action(
        self,
        session: Session,
        *,
        player_id: int,
        archive_month: str,
        mode: str,
        force_revalidate: bool,
        now_utc: datetime,
    ) -> tuple[str, str | None]:
        """Decide whether to skip, fetch unconditionally, or conditionally revalidate an archive.

        Returns (action, etag_to_send) where action in {"skip_fresh", "fetch_full", "revalidate"}.
        """
        state = _get_sync_state(session, player_id, "monthly_games", archive_month)
        local_complete = self._is_local_archive_complete(session, archive_month, state)

        # If local archive is missing or incomplete, NEVER send If-None-Match (prevents 304 masking gaps!)
        if not local_complete:
            return "fetch_full", None

        assert state is not None and state.etag is not None

        if mode == "full" or force_revalidate:
            return "revalidate", state.etag

        # Incremental mode: conservative TTL-based revalidation (no archive is permanently immutable!)
        age_months = _months_age(archive_month, now_utc)
        if age_months is None or age_months <= 0:
            return "revalidate", state.etag
        if age_months == 1 and now_utc.day <= 7:
            # First week of a new month: always recheck previous month for timezone boundary games
            return "revalidate", state.etag

        last_reval = _parse_iso_utc(state.last_revalidated_at_utc)
        if last_reval is None:
            return "revalidate", state.etag

        if age_months <= 3:
            ttl = timedelta(hours=self.settings.chesscom_recent_revalidate_hours)
        else:
            ttl = timedelta(days=self.settings.chesscom_historical_revalidate_days)

        if (now_utc - last_reval) >= ttl:
            return "revalidate", state.etag

        return "skip_fresh", None

    def sync_games(
        self,
        username: str | None = None,
        *,
        mode: str = "incremental",
        force_revalidate: bool = False,
        months_filter: set[str] | None = None,
        sync_profile_first: bool = True,
    ) -> SyncSummary:
        """Run a full historical import or incremental sync for `username`."""
        uname = (username or self.settings.chesscom_username).strip().lower()
        if mode not in ("full", "incremental"):
            raise ValueError(f"Unsupported sync mode: {mode!r}")

        if sync_profile_first:
            self.fetch_profile_and_stats(uname, force_revalidate=force_revalidate)

        # Ensure primary player row exists & create durable ImportRun record
        with begin_immediate(self.engine) as session:
            player = resolve_or_create_player(
                session,
                username=uname,
                player_uuid=None,
                is_primary_user=True,
            )
            player_id = player.id
            run = ImportRun(
                username=uname,
                mode=mode,
                status="running",
                started_at_utc=utc_now_iso(),
            )
            session.add(run)
            session.flush()
            import_run_id = run.id

            idx_state = _get_sync_state(session, player_id, "archives_index", "index")
            known_archive_rows = list(
                session.scalars(
                    select(SyncState)
                    .where(
                        SyncState.player_id == player_id,
                        SyncState.resource_type == "monthly_games",
                    )
                    .order_by(SyncState.resource_key.asc())
                )
            )
            idx_etag: str | None = None
            if (
                idx_state is not None
                and idx_state.import_complete
                and idx_state.etag
                and idx_state.games_count_last_seen is not None
                and len(known_archive_rows) >= idx_state.games_count_last_seen
                and known_archive_rows
                and not force_revalidate
            ):
                idx_etag = idx_state.etag
            known_archive_urls = [r.endpoint_url for r in known_archive_rows]

        summary = SyncSummary(
            import_run_id=import_run_id,
            username=uname,
            mode=mode,
            status="running",
        )

        try:
            # Fetch archives index
            archives_resp = self.client.get_game_archives(uname, etag=idx_etag)
            if archives_resp.not_modified:
                archive_urls = known_archive_urls
                with begin_immediate(self.engine) as session:
                    _upsert_sync_state(
                        session,
                        player_id=player_id,
                        resource_type="archives_index",
                        resource_key="index",
                        endpoint_url=archives_resp.final_url,
                        etag=archives_resp.etag,
                        last_modified_raw=archives_resp.last_modified_raw,
                        http_status=304,
                        games_count_last_seen=len(archive_urls),
                        import_complete=True,
                        synced=False,
                    )
            else:
                raw_archives = (archives_resp.data or {}).get("archives")
                if not isinstance(raw_archives, list):
                    raise ChessComApiError(
                        "Archives response missing 'archives' list"
                    )
                archive_urls = [str(u) for u in raw_archives]
                with begin_immediate(self.engine) as session:
                    # Register placeholder sync_state rows for every newly discovered archive
                    # so an interrupted run can still resume cleanly even if /games/archives returns 304.
                    for discovered_url in archive_urls:
                        ym_key = _archive_month_from_url(discovered_url)
                        existing_arch = _get_sync_state(
                            session, player_id, "monthly_games", ym_key
                        )
                        if existing_arch is None:
                            session.add(
                                SyncState(
                                    player_id=player_id,
                                    resource_type="monthly_games",
                                    resource_key=ym_key,
                                    endpoint_url=discovered_url,
                                    etag=None,
                                    import_complete=False,
                                )
                            )
                    _upsert_sync_state(
                        session,
                        player_id=player_id,
                        resource_type="archives_index",
                        resource_key="index",
                        endpoint_url=archives_resp.final_url,
                        etag=archives_resp.etag,
                        last_modified_raw=archives_resp.last_modified_raw,
                        http_status=archives_resp.status_code,
                        games_count_last_seen=len(archive_urls),
                        import_complete=True,
                        synced=True,
                    )

            if months_filter:
                archive_urls = [
                    u for u in archive_urls if _archive_month_from_url(u) in months_filter
                ]

            summary.archives_total = len(archive_urls)
            now_utc = self._now()

            for archive_url in archive_urls:
                archive_month = _archive_month_from_url(archive_url)
                with Session(self.engine) as session:
                    action, etag_to_send = self._plan_archive_action(
                        session,
                        player_id=player_id,
                        archive_month=archive_month,
                        mode=mode,
                        force_revalidate=force_revalidate,
                        now_utc=now_utc,
                    )

                if action == "skip_fresh":
                    summary.archives_skipped_fresh += 1
                    continue

                logger.info(
                    "Syncing monthly archive",
                    extra={
                        "archive_month": archive_month,
                        "action": action,
                        "conditional": etag_to_send is not None,
                    },
                )

                try:
                    resp = self.client.get_monthly_games(archive_url, etag=etag_to_send)
                except ChessComApiError as exc:
                    summary.errors.append(
                        {"archive_month": archive_month, "error": str(exc)}
                    )
                    logger.error(
                        "Failed to fetch monthly archive",
                        extra={"archive_month": archive_month, "error": str(exc)},
                    )
                    # Record error without overwriting any previously valid ETag/import_complete flag
                    with begin_immediate(self.engine) as session:
                        existing_state = _get_sync_state(
                            session, player_id, "monthly_games", archive_month
                        )
                        if existing_state is None:
                            _upsert_sync_state(
                                session,
                                player_id=player_id,
                                resource_type="monthly_games",
                                resource_key=archive_month,
                                endpoint_url=archive_url,
                                etag=None,
                                last_modified_raw=None,
                                http_status=getattr(exc, "status_code", None) or 0,
                                games_count_last_seen=None,
                                import_complete=False,
                                synced=False,
                                error=str(exc),
                            )
                        else:
                            existing_state.last_error = str(exc)
                            existing_state.last_revalidated_at_utc = self._now_iso()
                    continue

                if resp.not_modified:
                    summary.archives_304 += 1
                    with begin_immediate(self.engine) as session:
                        existing_state = _get_sync_state(
                            session, player_id, "monthly_games", archive_month
                        )
                        if existing_state is not None:
                            existing_state.last_http_status = 304
                            existing_state.last_revalidated_at_utc = self._now_iso()
                            existing_state.last_error = None
                            if resp.etag:
                                existing_state.etag = resp.etag
                    continue

                raw_games = (resp.data or {}).get("games")
                if not isinstance(raw_games, list):
                    err = f"Archive {archive_month} missing 'games' list"
                    summary.errors.append({"archive_month": archive_month, "error": err})
                    continue

                summary.archives_fetched += 1
                self._import_archive_atomically(
                    player_id=player_id,
                    primary_username_lower=uname,
                    import_run_id=import_run_id,
                    archive_month=archive_month,
                    resp=resp,
                    raw_games=raw_games,
                    summary=summary,
                )

            summary.status = "completed" if not summary.errors else "completed_with_errors"
            self._finalize_import_run(summary)
            return summary

        except KeyboardInterrupt:
            summary.status = "interrupted"
            summary.errors.append({"error": "Interrupted by user (KeyboardInterrupt)"})
            self._finalize_import_run(summary)
            raise
        except Exception as exc:
            summary.status = "failed"
            summary.errors.append({"error": f"{type(exc).__name__}: {exc}"})
            self._finalize_import_run(summary)
            raise

    def _import_archive_atomically(
        self,
        *,
        player_id: int,
        primary_username_lower: str,
        import_run_id: int,
        archive_month: str,
        resp: ApiResponse,
        raw_games: list[Any],
        summary: SyncSummary,
    ) -> None:
        """Parse all games in memory, then persist games + moves + ETag in ONE atomic transaction."""
        # Step 1: Parse all games outside the SQLite write lock
        prepared: list[tuple[dict[str, Any], str, str, str | None, str | None, ParsedGameResult]] = []
        for item in raw_games:
            if not isinstance(item, dict):
                summary.errors.append(
                    {
                        "archive_month": archive_month,
                        "error": f"Non-dict game entry: {type(item).__name__}",
                    }
                )
                continue
            raw_json_str = json.dumps(item, sort_keys=True, ensure_ascii=False)
            raw_json_hash = sha256_text(raw_json_str)
            raw_pgn = item.get("pgn") if isinstance(item.get("pgn"), str) else None
            raw_pgn_hash = sha256_text(raw_pgn.strip()) if raw_pgn and raw_pgn.strip() else None
            parsed = parse_chesscom_game(item)
            prepared.append(
                (item, raw_json_str, raw_json_hash, raw_pgn, raw_pgn_hash, parsed)
            )

        # Track deltas locally so summary is only incremented if the transaction commits!
        delta_seen = 0
        delta_inserted = 0
        delta_updated = 0
        delta_unchanged = 0
        delta_conflict = 0
        delta_parse_failed = 0
        delta_moves = 0

        # Step 2: ONE atomic BEGIN IMMEDIATE transaction for the entire archive + ETag!
        with begin_immediate(self.engine) as session:
            now = utc_now_iso()
            for item, raw_json_str, raw_json_hash, raw_pgn, raw_pgn_hash, parsed in prepared:
                delta_seen += 1
                if parsed.parse_status != "ok":
                    delta_parse_failed += 1

                white_obj = item.get("white") if isinstance(item.get("white"), dict) else {}
                black_obj = item.get("black") if isinstance(item.get("black"), dict) else {}

                w_uname = str(white_obj.get("username") or "unknown")
                b_uname = str(black_obj.get("username") or "unknown")

                white_player = resolve_or_create_player(
                    session,
                    username=w_uname,
                    player_uuid=white_obj.get("uuid"),
                    profile_url=white_obj.get("@id"),
                    is_primary_user=(w_uname.lower() == primary_username_lower),
                    import_run_id=import_run_id,
                    archive_month=archive_month,
                )
                black_player = resolve_or_create_player(
                    session,
                    username=b_uname,
                    player_uuid=black_obj.get("uuid"),
                    profile_url=black_obj.get("@id"),
                    is_primary_user=(b_uname.lower() == primary_username_lower),
                    import_run_id=import_run_id,
                    archive_month=archive_month,
                )

                identity = compute_game_identity(
                    item,
                    archive_month=archive_month,
                    white_player_key=white_player.player_key,
                    black_player_key=black_player.player_key,
                    result_pgn=parsed.result_pgn,
                    raw_pgn_sha256=raw_pgn_hash,
                )

                lookup = find_existing_game_or_conflict(session, identity)
                if lookup.conflict_type is not None:
                    delta_conflict += 1
                    session.add(
                        IdentityConflict(
                            import_run_id=import_run_id,
                            entity_type="game",
                            archive_month=archive_month,
                            conflict_type=lookup.conflict_type,
                            existing_key=(lookup.conflict_details or {}).get("existing_key"),
                            incoming_uuid=identity.external_uuid,
                            incoming_url=identity.external_url,
                            details_json=json.dumps(
                                lookup.conflict_details or {}, ensure_ascii=False
                            ),
                            detected_at_utc=now,
                        )
                    )
                    logger.warning(
                        "Skipped game due to identity conflict",
                        extra={
                            "archive_month": archive_month,
                            "conflict_type": lookup.conflict_type,
                            "incoming_uuid": identity.external_uuid,
                        },
                    )
                    continue

                acc = item.get("accuracies") if isinstance(item.get("accuracies"), dict) else {}
                acc_white = (
                    float(acc["white"])
                    if isinstance(acc.get("white"), (int, float))
                    else None
                )
                acc_black = (
                    float(acc["black"])
                    if isinstance(acc.get("black"), (int, float))
                    else None
                )

                if lookup.existing_game is not None:
                    existing = lookup.existing_game
                    changed = self._apply_metadata_updates(
                        session=session,
                        existing=existing,
                        item=item,
                        raw_json_str=raw_json_str,
                        raw_json_hash=raw_json_hash,
                        raw_pgn=raw_pgn,
                        raw_pgn_hash=raw_pgn_hash,
                        parsed=parsed,
                        white_player=white_player,
                        black_player=black_player,
                        acc_white=acc_white,
                        acc_black=acc_black,
                        now=now,
                    )
                    if changed > 0:
                        delta_updated += 1
                        delta_moves += changed - 1  # helper returns 1 + inserted_moves
                    else:
                        delta_unchanged += 1
                    continue

                # Insert new Game + Moves
                game_row = Game(
                    source="chesscom",
                    source_game_key=identity.source_game_key,
                    identity_source=identity.identity_source,
                    external_uuid=identity.external_uuid,
                    external_url=identity.external_url,
                    archive_month=archive_month,
                    white_player_id=white_player.id,
                    black_player_id=black_player.id,
                    white_username_at_game=w_uname,
                    black_username_at_game=b_uname,
                    white_rating=(
                        int(white_obj["rating"])
                        if isinstance(white_obj.get("rating"), int)
                        else None
                    ),
                    black_rating=(
                        int(black_obj["rating"])
                        if isinstance(black_obj.get("rating"), int)
                        else None
                    ),
                    white_result_raw=parsed.white_result_raw,
                    black_result_raw=parsed.black_result_raw,
                    result_pgn=parsed.result_pgn,
                    termination_normalized=parsed.termination_normalized,
                    termination_raw_pgn=parsed.termination_raw_pgn,
                    termination_username_mismatch=parsed.termination_username_mismatch,
                    rules=parsed.rules,
                    time_class=parsed.time_class,
                    time_control_raw=parsed.time_control_raw,
                    base_time_seconds=parsed.base_time_seconds,
                    increment_seconds=parsed.increment_seconds,
                    rated=bool(item.get("rated", False)),
                    started_at_utc=parsed.started_at_utc,
                    start_time_source=parsed.start_time_source,
                    ended_at_utc=parsed.ended_at_utc,
                    pgn_timezone_raw=parsed.pgn_timezone_raw,
                    eco_code=parsed.eco_code,
                    eco_url=parsed.eco_url,
                    tournament_url=(
                        str(item["tournament"])
                        if isinstance(item.get("tournament"), str)
                        else None
                    ),
                    match_url=(
                        str(item["match"]) if isinstance(item.get("match"), str) else None
                    ),
                    initial_setup_fen=parsed.initial_setup_fen,
                    final_fen_raw=parsed.final_fen_raw,
                    raw_fen_field_count=parsed.raw_fen_field_count,
                    final_fen_reconstructed=parsed.final_fen_reconstructed,
                    final_fen_epd_matches=parsed.final_fen_epd_matches,
                    ply_count=parsed.ply_count,
                    clock_semantics=parsed.clock_semantics,
                    chesscom_accuracy_white=acc_white,
                    chesscom_accuracy_black=acc_black,
                    accuracies_updated_at_utc=(
                        now if (acc_white is not None or acc_black is not None) else None
                    ),
                    parse_status=parsed.parse_status,
                    parse_error=parsed.parse_error,
                    data_quality_flags_json=(
                        json.dumps(parsed.data_quality_flags, ensure_ascii=False)
                        if parsed.data_quality_flags
                        else None
                    ),
                    analysis_eligible=parsed.analysis_eligible,
                    ineligible_reason=parsed.ineligible_reason,
                    raw_json=raw_json_str,
                    raw_json_sha256=raw_json_hash,
                    raw_pgn=raw_pgn,
                    raw_pgn_sha256=raw_pgn_hash,
                    imported_at_utc=now,
                    metadata_updated_at_utc=None,
                )
                session.add(game_row)
                session.flush()

                if parsed.moves:
                    session.add_all(
                        [
                            Move(
                                game_id=game_row.id,
                                ply=m.ply,
                                fullmove_number=m.fullmove_number,
                                side_to_move=m.side_to_move,
                                san=m.san,
                                uci=m.uci,
                                fen_before=m.fen_before,
                                fen_after=m.fen_after,
                                epd_before=m.epd_before,
                                position_history_hash=m.position_history_hash,
                                halfmove_clock_before=m.halfmove_clock_before,
                                legal_moves_count=m.legal_moves_count,
                                is_capture=m.is_capture,
                                is_check=m.is_check,
                                is_checkmate=m.is_checkmate,
                                is_castling=m.is_castling,
                                is_en_passant=m.is_en_passant,
                                promotion_piece=m.promotion_piece,
                                clock_raw=m.clock_raw,
                                clock_remaining_ms=m.clock_remaining_ms,
                                time_spent_ms=m.time_spent_ms,
                                raw_clock_delta_ms=m.raw_clock_delta_ms,
                                data_quality_status=m.data_quality_status,
                            )
                            for m in parsed.moves
                        ]
                    )
                    session.flush()
                    delta_moves += len(parsed.moves)
                delta_inserted += 1

            # Optional test hook to verify rollback behavior before ETag commit
            if self._after_archive_games_hook is not None:
                self._after_archive_games_hook(archive_month, session)

            # Persist ETag & import_complete ONLY inside the same committing transaction!
            _upsert_sync_state(
                session,
                player_id=player_id,
                resource_type="monthly_games",
                resource_key=archive_month,
                endpoint_url=resp.final_url,
                etag=resp.etag,
                last_modified_raw=resp.last_modified_raw,
                http_status=resp.status_code,
                games_count_last_seen=len(prepared),
                import_complete=True,
                synced=True,
                error=None,
                now_iso=self._now_iso(),
            )

        # Transaction committed durably: apply deltas to summary
        summary.games_seen += delta_seen
        summary.games_inserted += delta_inserted
        summary.games_updated += delta_updated
        summary.games_unchanged += delta_unchanged
        summary.games_skipped_conflict += delta_conflict
        summary.games_parse_failed += delta_parse_failed
        summary.moves_inserted += delta_moves

    def _apply_metadata_updates(
        self,
        *,
        session: Session,
        existing: Game,
        item: dict[str, Any],
        raw_json_str: str,
        raw_json_hash: str,
        raw_pgn: str | None,
        raw_pgn_hash: str | None,
        parsed: ParsedGameResult,
        white_player: Player,
        black_player: Player,
        acc_white: float | None,
        acc_black: float | None,
        now: str,
    ) -> int:
        """Update retroactively changed metadata (e.g. accuracies, anonymized handles).

        Returns 0 if unchanged, or (1 + newly_inserted_moves) if updated.
        """
        updated = False
        moves_added = 0

        acc_changed = (
            existing.chesscom_accuracy_white != acc_white
            or existing.chesscom_accuracy_black != acc_black
        )
        if acc_changed and (acc_white is not None or acc_black is not None):
            existing.chesscom_accuracy_white = acc_white
            existing.chesscom_accuracy_black = acc_black
            existing.accuracies_updated_at_utc = now
            updated = True

        if existing.raw_json_sha256 != raw_json_hash:
            existing.raw_json = raw_json_str
            existing.raw_json_sha256 = raw_json_hash
            existing.white_player_id = white_player.id
            existing.black_player_id = black_player.id
            existing.white_username_at_game = str(
                (item.get("white") or {}).get("username") or existing.white_username_at_game
            )
            existing.black_username_at_game = str(
                (item.get("black") or {}).get("username") or existing.black_username_at_game
            )
            existing.eco_code = parsed.eco_code or existing.eco_code
            existing.eco_url = parsed.eco_url or existing.eco_url
            if isinstance(item.get("tournament"), str):
                existing.tournament_url = item["tournament"]
            if isinstance(item.get("match"), str):
                existing.match_url = item["match"]
            existing.termination_username_mismatch = parsed.termination_username_mismatch
            existing.data_quality_flags_json = (
                json.dumps(parsed.data_quality_flags, ensure_ascii=False)
                if parsed.data_quality_flags
                else None
            )
            updated = True

        # Backfill moves only if previous parse failed (or moves were missing) and now succeeded
        existing_move_count = (
            session.scalar(
                select(func.count(Move.id)).where(Move.game_id == existing.id)
            )
            or 0
        )
        if parsed.parse_status == "ok" and parsed.moves and existing_move_count == 0:
            existing.raw_pgn = raw_pgn
            existing.raw_pgn_sha256 = raw_pgn_hash
            existing.parse_status = parsed.parse_status
            existing.parse_error = None
            existing.ply_count = parsed.ply_count
            existing.final_fen_reconstructed = parsed.final_fen_reconstructed
            existing.final_fen_epd_matches = parsed.final_fen_epd_matches
            existing.analysis_eligible = parsed.analysis_eligible
            existing.ineligible_reason = parsed.ineligible_reason
            session.add_all(
                [
                    Move(
                        game_id=existing.id,
                        ply=m.ply,
                        fullmove_number=m.fullmove_number,
                        side_to_move=m.side_to_move,
                        san=m.san,
                        uci=m.uci,
                        fen_before=m.fen_before,
                        fen_after=m.fen_after,
                        epd_before=m.epd_before,
                        position_history_hash=m.position_history_hash,
                        halfmove_clock_before=m.halfmove_clock_before,
                        legal_moves_count=m.legal_moves_count,
                        is_capture=m.is_capture,
                        is_check=m.is_check,
                        is_checkmate=m.is_checkmate,
                        is_castling=m.is_castling,
                        is_en_passant=m.is_en_passant,
                        promotion_piece=m.promotion_piece,
                        clock_raw=m.clock_raw,
                        clock_remaining_ms=m.clock_remaining_ms,
                        time_spent_ms=m.time_spent_ms,
                        raw_clock_delta_ms=m.raw_clock_delta_ms,
                        data_quality_status=m.data_quality_status,
                    )
                    for m in parsed.moves
                ]
            )
            moves_added = len(parsed.moves)
            updated = True

        if updated:
            existing.metadata_updated_at_utc = now
            return 1 + moves_added
        return 0

    def _finalize_import_run(self, summary: SyncSummary) -> None:
        with begin_immediate(self.engine) as session:
            run = session.get(ImportRun, summary.import_run_id)
            if run is None:
                return
            run.status = summary.status
            run.finished_at_utc = utc_now_iso()
            run.archives_total = summary.archives_total
            run.archives_fetched = summary.archives_fetched
            run.archives_304 = summary.archives_304
            run.archives_skipped_fresh = summary.archives_skipped_fresh
            run.games_seen = summary.games_seen
            run.games_inserted = summary.games_inserted
            run.games_updated = summary.games_updated
            run.games_unchanged = summary.games_unchanged
            run.games_skipped_conflict = summary.games_skipped_conflict
            run.games_parse_failed = summary.games_parse_failed
            run.moves_inserted = summary.moves_inserted
            run.errors_json = (
                json.dumps(summary.errors, ensure_ascii=False)
                if summary.errors
                else None
            )
