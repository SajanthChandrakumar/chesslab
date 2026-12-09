"""Stable player & game identity resolution with strict conflict detection.

Policy (Phase 1 / ADR-004):
  - Never silently merge rows with conflicting UUIDs, URLs, or fallback identities.
  - A bare PGN hash alone is NOT a globally safe game identity; composite fallback
    includes archive_month, end_time, player keys, time_control, result, and PGN hash.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse, urlunparse

from sqlalchemy import select
from sqlalchemy.orm import Session

from chesslab.db.models import Game, IdentityConflict, Player, utc_now_iso

UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)


def normalize_uuid(raw_uuid: Any) -> str | None:
    if not isinstance(raw_uuid, str):
        return None
    cleaned = raw_uuid.strip().lower()
    if not cleaned:
        return None
    if UUID_RE.fullmatch(cleaned):
        return cleaned
    return None


def canonicalize_url(raw_url: Any) -> str | None:
    if not isinstance(raw_url, str):
        return None
    cleaned = raw_url.strip()
    if not cleaned:
        return None
    parsed = urlparse(cleaned)
    if not parsed.scheme or not parsed.netloc:
        return cleaned.rstrip("/")
    path = parsed.path.rstrip("/")
    return urlunparse(
        (parsed.scheme.lower(), parsed.netloc.lower(), path, "", "", "")
    )


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class GameIdentity:
    source_game_key: str
    identity_source: str  # uuid | url | composite_fallback
    external_uuid: str | None
    external_url: str | None


@dataclass(frozen=True, slots=True)
class GameLookupResult:
    existing_game: Game | None
    conflict_type: str | None
    conflict_details: dict[str, Any] | None


def compute_game_identity(
    game_payload: dict[str, Any],
    *,
    archive_month: str | None,
    white_player_key: str,
    black_player_key: str,
    result_pgn: str | None,
    raw_pgn_sha256: str | None,
) -> GameIdentity:
    """Derive deterministic game identity with safe composite fallback (never PGN hash alone)."""
    ext_uuid = normalize_uuid(game_payload.get("uuid"))
    ext_url = canonicalize_url(game_payload.get("url"))

    if ext_uuid:
        return GameIdentity(
            source_game_key=f"chesscom:uuid:{ext_uuid}",
            identity_source="uuid",
            external_uuid=ext_uuid,
            external_url=ext_url,
        )

    if ext_url:
        return GameIdentity(
            source_game_key=f"chesscom:url:{ext_url}",
            identity_source="url",
            external_uuid=None,
            external_url=ext_url,
        )

    # Composite fallback: binds archive, end_time, both players, time_control, result, and PGN/JSON hash
    body_hash = raw_pgn_sha256 or sha256_text(
        json.dumps(game_payload, sort_keys=True, ensure_ascii=False)
    )
    composite_material = "|".join(
        [
            str(archive_month or ""),
            str(game_payload.get("end_time") or ""),
            white_player_key,
            black_player_key,
            str(game_payload.get("time_control") or ""),
            str(result_pgn or ""),
            body_hash,
        ]
    )
    digest = sha256_text(composite_material)
    return GameIdentity(
        source_game_key=f"chesscom:composite:{digest}",
        identity_source="composite_fallback",
        external_uuid=None,
        external_url=None,
    )


def find_existing_game_or_conflict(
    session: Session,
    identity: GameIdentity,
) -> GameLookupResult:
    """Locate an existing Game or detect conflicting UUID / URL / fallback identities."""
    by_uuid: Game | None = None
    by_url: Game | None = None
    by_key: Game | None = None

    if identity.external_uuid:
        by_uuid = session.scalar(
            select(Game).where(Game.external_uuid == identity.external_uuid)
        )
    if identity.external_url:
        by_url = session.scalar(
            select(Game).where(Game.external_url == identity.external_url)
        )
    by_key = session.scalar(
        select(Game).where(Game.source_game_key == identity.source_game_key)
    )

    # 1. Split conflict: UUID points to one DB row, URL points to a different DB row.
    if by_uuid is not None and by_url is not None and by_uuid.id != by_url.id:
        return GameLookupResult(
            existing_game=None,
            conflict_type="uuid_url_split_conflict",
            conflict_details={
                "uuid_game_id": by_uuid.id,
                "uuid_game_key": by_uuid.source_game_key,
                "url_game_id": by_url.id,
                "url_game_key": by_url.source_game_key,
                "incoming_uuid": identity.external_uuid,
                "incoming_url": identity.external_url,
            },
        )

    # 2. UUID matches an existing row whose stored URL disagrees with incoming URL.
    if by_uuid is not None:
        if (
            identity.external_url
            and by_uuid.external_url
            and by_uuid.external_url != identity.external_url
        ):
            return GameLookupResult(
                existing_game=None,
                conflict_type="uuid_matches_different_url",
                conflict_details={
                    "existing_game_id": by_uuid.id,
                    "existing_key": by_uuid.source_game_key,
                    "existing_url": by_uuid.external_url,
                    "incoming_url": identity.external_url,
                    "incoming_uuid": identity.external_uuid,
                },
            )
        return GameLookupResult(by_uuid, None, None)

    # 3. URL matches an existing row whose stored UUID disagrees with incoming UUID (or incoming is missing UUID while existing had UUID -> conservative check).
    if by_url is not None:
        if (
            identity.external_uuid
            and by_url.external_uuid
            and by_url.external_uuid != identity.external_uuid
        ):
            return GameLookupResult(
                existing_game=None,
                conflict_type="url_matches_different_uuid",
                conflict_details={
                    "existing_game_id": by_url.id,
                    "existing_key": by_url.source_game_key,
                    "existing_uuid": by_url.external_uuid,
                    "incoming_uuid": identity.external_uuid,
                    "incoming_url": identity.external_url,
                },
            )
        if identity.external_uuid and by_url.external_uuid is None:
            # Do not silently merge an existing URL-only fallback record with a newly arriving UUID
            return GameLookupResult(
                existing_game=None,
                conflict_type="url_fallback_uuid_mismatch",
                conflict_details={
                    "existing_game_id": by_url.id,
                    "existing_key": by_url.source_game_key,
                    "existing_uuid": None,
                    "incoming_uuid": identity.external_uuid,
                    "incoming_url": identity.external_url,
                },
            )
        if identity.external_uuid is None and by_url.external_uuid is not None:
            return GameLookupResult(
                existing_game=None,
                conflict_type="incoming_missing_uuid_against_uuid_game",
                conflict_details={
                    "existing_game_id": by_url.id,
                    "existing_key": by_url.source_game_key,
                    "existing_uuid": by_url.external_uuid,
                    "incoming_uuid": None,
                    "incoming_url": identity.external_url,
                },
            )
        return GameLookupResult(by_url, None, None)

    # 4. Key match (e.g., composite_fallback)
    if by_key is not None:
        if (
            identity.identity_source == "composite_fallback"
            and (by_key.external_uuid is not None or by_key.external_url is not None)
        ):
            return GameLookupResult(
                existing_game=None,
                conflict_type="fallback_collides_with_identified_game",
                conflict_details={
                    "existing_game_id": by_key.id,
                    "existing_key": by_key.source_game_key,
                },
            )
        return GameLookupResult(by_key, None, None)

    return GameLookupResult(None, None, None)


def resolve_or_create_player(
    session: Session,
    *,
    username: str | None,
    player_uuid: str | None,
    profile_url: str | None = None,
    external_player_id: int | None = None,
    country_code: str | None = None,
    joined_at_utc: str | None = None,
    raw_profile_json: str | None = None,
    is_primary_user: bool = False,
    import_run_id: int | None = None,
    archive_month: str | None = None,
) -> Player:
    """Resolve or insert a Player without silently merging conflicting identities.

    Rules:
      - If `player_uuid` is present, canonical key is `chesscom:uuid:{uuid}`.
        Username changes (e.g., anonymized `x-<digits>` accounts) update
        `username_current`/`username_lower` on that UUID row cleanly.
      - If `player_uuid` is absent, canonical key is `chesscom:username:{lower}`.
        If an existing UUID-backed player has the same `username_lower`, we do NOT
        silently merge them; instead we log an explicit `IdentityConflict` and use
        the separate username-fallback key unless an exact fallback row exists.
    """
    norm_uuid = normalize_uuid(player_uuid)
    clean_username = (username or "").strip() or "unknown"
    username_lower = clean_username.lower()
    now = utc_now_iso()

    if norm_uuid:
        key = f"chesscom:uuid:{norm_uuid}"
        existing = session.scalar(select(Player).where(Player.player_key == key))
        if existing is None:
            existing = session.scalar(
                select(Player).where(Player.external_uuid == norm_uuid)
            )
        if existing is not None:
            existing.username_current = clean_username
            existing.username_lower = username_lower
            if profile_url:
                existing.profile_url = profile_url
            if external_player_id is not None:
                existing.external_player_id = external_player_id
            if country_code:
                existing.country_code = country_code
            if joined_at_utc:
                existing.joined_at_utc = joined_at_utc
            if raw_profile_json:
                existing.raw_profile_json = raw_profile_json
            if is_primary_user:
                existing.is_primary_user = True
            existing.updated_at_utc = now
            return existing

        # Check if a username-only fallback row already existed (e.g., from /player/{user} profile fetch
        # which does not return a `uuid` field, before monthly games provide the player's `uuid`!).
        fallback_key = f"chesscom:username:{username_lower}"
        fallback_row = session.scalar(
            select(Player).where(Player.player_key == fallback_key)
        )
        if fallback_row is not None and fallback_row.external_uuid is None:
            # Special safe case: Chess.com's /player/{user} endpoint does NOT emit `uuid`,
            # only `player_id` & `username`. If this is the primary user row created from
            # `/player/{user}` (has `is_primary_user=True` and `external_player_id`),
            # attach the verified UUID only when username_lower matches and no other row owns that UUID.
            if fallback_row.is_primary_user and is_primary_user:
                fallback_row.external_uuid = norm_uuid
                fallback_row.player_key = key
                fallback_row.identity_source = "uuid"
                fallback_row.username_current = clean_username
                fallback_row.updated_at_utc = now
                return fallback_row
            # For non-primary fallback rows, do NOT silently merge: record conflict and keep separate UUID row.
            session.add(
                IdentityConflict(
                    import_run_id=import_run_id,
                    entity_type="player",
                    archive_month=archive_month,
                    conflict_type="player_uuid_vs_username_fallback",
                    existing_key=fallback_row.player_key,
                    incoming_uuid=norm_uuid,
                    incoming_url=profile_url,
                    details_json=json.dumps(
                        {
                            "existing_player_id": fallback_row.id,
                            "username_lower": username_lower,
                            "incoming_uuid": norm_uuid,
                        },
                        ensure_ascii=False,
                    ),
                    detected_at_utc=now,
                )
            )

        player = Player(
            source="chesscom",
            player_key=key,
            identity_source="uuid",
            external_uuid=norm_uuid,
            external_player_id=external_player_id,
            username_current=clean_username,
            username_lower=username_lower,
            profile_url=profile_url,
            country_code=country_code,
            joined_at_utc=joined_at_utc,
            is_primary_user=is_primary_user,
            raw_profile_json=raw_profile_json,
            created_at_utc=now,
            updated_at_utc=now,
        )
        session.add(player)
        session.flush()
        return player

    # No UUID available (e.g., /player/{username} profile endpoint or degraded payload)
    if is_primary_user:
        # Prefer already-known primary user row (which may already have a UUID from games)
        primary_existing = session.scalar(
            select(Player).where(
                Player.is_primary_user.is_(True),
                Player.username_lower == username_lower,
            )
        )
        if primary_existing is not None:
            primary_existing.username_current = clean_username
            if profile_url:
                primary_existing.profile_url = profile_url
            if external_player_id is not None:
                primary_existing.external_player_id = external_player_id
            if country_code:
                primary_existing.country_code = country_code
            if joined_at_utc:
                primary_existing.joined_at_utc = joined_at_utc
            if raw_profile_json:
                primary_existing.raw_profile_json = raw_profile_json
            primary_existing.updated_at_utc = now
            return primary_existing

    key = f"chesscom:username:{username_lower}"
    existing_fallback = session.scalar(select(Player).where(Player.player_key == key))
    if existing_fallback is not None:
        existing_fallback.username_current = clean_username
        if profile_url:
            existing_fallback.profile_url = profile_url
        if external_player_id is not None:
            existing_fallback.external_player_id = external_player_id
        if country_code:
            existing_fallback.country_code = country_code
        if joined_at_utc:
            existing_fallback.joined_at_utc = joined_at_utc
        if raw_profile_json:
            existing_fallback.raw_profile_json = raw_profile_json
        if is_primary_user:
            existing_fallback.is_primary_user = True
        existing_fallback.updated_at_utc = now
        return existing_fallback

    # Check if UUID-backed players already exist with this username_lower (avoid silent merge!)
    uuid_matches = list(
        session.scalars(
            select(Player).where(
                Player.username_lower == username_lower,
                Player.external_uuid.is_not(None),
            )
        )
    )
    if uuid_matches and not is_primary_user:
        session.add(
            IdentityConflict(
                import_run_id=import_run_id,
                entity_type="player",
                archive_month=archive_month,
                conflict_type="player_missing_uuid_against_uuid_record",
                existing_key=uuid_matches[0].player_key,
                incoming_uuid=None,
                incoming_url=profile_url,
                details_json=json.dumps(
                    {
                        "existing_player_ids": [p.id for p in uuid_matches],
                        "username_lower": username_lower,
                    },
                    ensure_ascii=False,
                ),
                detected_at_utc=now,
            )
        )

    player = Player(
        source="chesscom",
        player_key=key,
        identity_source="username",
        external_uuid=None,
        external_player_id=external_player_id,
        username_current=clean_username,
        username_lower=username_lower,
        profile_url=profile_url,
        country_code=country_code,
        joined_at_utc=joined_at_utc,
        is_primary_user=is_primary_user,
        raw_profile_json=raw_profile_json,
        created_at_utc=now,
        updated_at_utc=now,
    )
    session.add(player)
    session.flush()
    return player
