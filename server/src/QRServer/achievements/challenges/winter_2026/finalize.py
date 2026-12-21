import logging
from datetime import datetime, timezone

from QRServer.achievements.challenges.winter_2026.challenge import WinterCalendar2026
from QRServer.db.connector import DbConnector
from QRServer.db.models import ScheduledTask
from QRServer.scheduler.task import Task

log = logging.getLogger(__name__)


class WinterFinalizeTask(Task):
    """Completes and rewards everyone who did enough days of the Winter Calendar 2026"""
    name = WinterCalendar2026.FINALIZE_HANDLER

    def __init__(self, connector: DbConnector):
        self.connector = connector

    async def run(self, task: ScheduledTask) -> None:
        challenge = WinterCalendar2026()
        failed = []

        for row in await self.connector.get_all_challenge_progress(challenge.key, completed=False):
            try:
                if len(challenge.decode_progress(row.progress)) < challenge.DAYS_REQUIRED:
                    continue

                # Mark first: if the award fails, the startup reconciliation retries it
                await self.connector.save_challenge_progress(
                    row.user_id, challenge.key, row.progress,
                    completed_at=datetime.now(timezone.utc), expires_at=row.expires_at)
                if not await self.connector.award_achievement(challenge.reward_key, row.user_id):
                    log.warning('award %s for user %s was not granted', challenge.reward_key, row.user_id)
            except Exception:
                log.exception('finalize failed for user %s', row.user_id)
                failed.append(row.user_id)

        if failed:
            raise RuntimeError(f'finalize failed for users: {failed}')
