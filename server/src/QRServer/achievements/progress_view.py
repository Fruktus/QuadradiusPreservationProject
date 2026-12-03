import logging
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from enum import Enum

from QRServer.achievements.challenge import Challenge
from QRServer.db.models import ChallengeProgress

log = logging.getLogger(__name__)


class ChallengeStatus(str, Enum):
    NOT_STARTED = 'not_started'
    IN_PROGRESS = 'in_progress'
    COMPLETED = 'completed'
    EXPIRED = 'expired'  # ended before the player completed it


@dataclass(frozen=True)
class ChallengeView:
    key: str
    name: str
    status: ChallengeStatus
    summary: str  # challenge-formatted progress, empty when there is nothing to say (or it failed to format)
    completed_at: datetime | None
    expires_at: datetime | None  # when the challenge itself ends, not when the player's progress does


def format_progress(challenge: Challenge, progress: ChallengeProgress) -> str:
    try:
        return challenge.pretty_print_progress(challenge.decode_progress(progress.progress)).strip()
    except Exception:
        log.exception("failed to format progress of challenge '%s' for user %s", challenge.key, progress.user_id)
        return ''


def build_challenge_views(challenges: Iterable[Challenge], rows: Iterable[ChallengeProgress],
                          now: datetime) -> list[ChallengeView]:
    """Merges the challenges with the player's progress rows, keeping the order of the challenges.

    - challenges that ended are listed only if the player made progress in them
    - rows of challenges which are no longer defined are skipped, nobody knows how to read them
    """
    rows_by_key = {row.challenge_key: row for row in rows}
    views: list[ChallengeView] = []

    for challenge in challenges:
        row = rows_by_key.get(challenge.key)
        ended = challenge.expires_at is not None and now >= challenge.expires_at

        if not row:
            continue

        if row.completed_at:
            status = ChallengeStatus.COMPLETED
        elif ended or (row.expires_at is not None and now >= row.expires_at):
            status = ChallengeStatus.EXPIRED
        else:
            status = ChallengeStatus.IN_PROGRESS

        views.append(ChallengeView(
            key=challenge.key,
            name=challenge.display_name,
            status=status,
            summary=format_progress(challenge, row) if row else '',
            completed_at=row.completed_at if row else None,
            expires_at=challenge.expires_at,
        ))

    return views
