import unittest
from datetime import datetime, timedelta, timezone

from QRServer.achievements.challenge import Challenge
from QRServer.achievements.progress_view import ChallengeStatus, build_challenge_views, format_progress
from QRServer.db.models import ChallengeProgress

NOW = datetime(2026, 12, 10, 12, tzinfo=timezone.utc)


class ViewChallenge(Challenge):
    reward_key = 'reward'

    def __init__(self, key, display_name=None, expires_at=None):
        self.key = key
        self.display_name = display_name or key.title()
        self.expires_at = expires_at

    def pretty_print_progress(self, progress):
        return f'  Done: {progress}  '  # padded on purpose, it gets stripped


class BrokenChallenge(ViewChallenge):
    def pretty_print_progress(self, progress):
        raise ValueError('boom')


def row(key, progress='2', completed_at=None, expires_at=None, user_id='u1'):
    return ChallengeProgress(user_id=user_id, challenge_key=key, progress=progress, completed_at=completed_at,
                             updated_at=NOW - timedelta(days=1), expires_at=expires_at)


class ProgressViewTest(unittest.TestCase):
    def test_not_started_challenge_list_is_empty(self):
        views = build_challenge_views([ViewChallenge('open', 'Open One')], [], NOW)

        self.assertEqual(views, [])

    def test_started_challenge_uses_the_challenges_own_formatting(self):
        views = build_challenge_views([ViewChallenge('c')], [row('c', '7')], NOW)

        self.assertEqual(views[0].status, ChallengeStatus.IN_PROGRESS)
        self.assertEqual(views[0].summary, 'Done: 7')

    def test_completed_challenge(self):
        done_at = NOW - timedelta(hours=3)
        views = build_challenge_views([ViewChallenge('c')], [row('c', completed_at=done_at)], NOW)

        self.assertEqual(views[0].status, ChallengeStatus.COMPLETED)
        self.assertEqual(views[0].completed_at, done_at)

    def test_completed_wins_over_expired(self):
        ended = NOW - timedelta(days=1)
        views = build_challenge_views([ViewChallenge('c', expires_at=ended)],
                                      [row('c', completed_at=ended - timedelta(days=2), expires_at=ended)], NOW)

        self.assertEqual(views[0].status, ChallengeStatus.COMPLETED)

    def test_ended_challenge_is_listed_only_with_progress(self):
        ended = NOW - timedelta(days=1)
        challenges = [ViewChallenge('with', expires_at=ended), ViewChallenge('without', expires_at=ended)]

        views = build_challenge_views(challenges, [row('with')], NOW)

        self.assertEqual([(v.key, v.status) for v in views], [('with', ChallengeStatus.EXPIRED)])

    def test_expired_by_the_rows_own_expiry(self):
        # challenge expiry was moved later but the stored row still carries the old date
        views = build_challenge_views([ViewChallenge('c', expires_at=NOW + timedelta(days=5))],
                                      [row('c', expires_at=NOW - timedelta(seconds=1))], NOW)

        self.assertEqual(views[0].status, ChallengeStatus.EXPIRED)

    def test_challenge_expiry_is_exposed(self):
        ends = NOW + timedelta(days=5)
        views = build_challenge_views(
            [ViewChallenge('c', expires_at=ends)],
            [row('c')],
            NOW,
        )

        self.assertEqual(views[0].expires_at, ends)

    def test_order_of_the_challenges_is_kept_and_unknown_rows_are_skipped(self):
        views = build_challenge_views(
            [ViewChallenge('b'), ViewChallenge('a'), ViewChallenge('c')],
            [row('a'), row('removed'), row('b')], NOW)

        self.assertEqual([v.key for v in views], ['b', 'a'])

    def test_broken_formatting_does_not_break_the_list(self):
        with self.assertLogs('QRServer.achievements.progress_view', level='ERROR'):
            views = build_challenge_views([BrokenChallenge('c')], [row('c')], NOW)

        self.assertEqual(views[0].status, ChallengeStatus.IN_PROGRESS)
        self.assertEqual(views[0].summary, '')

    def test_format_progress(self):
        self.assertEqual(format_progress(ViewChallenge('c'), row('c', '3')), 'Done: 3')

    def test_unstarted_challenges_are_not_listed(self):
        challenges = [
            ViewChallenge('a'),
            ViewChallenge('b'),
        ]

        views = build_challenge_views(challenges, [], NOW)

        self.assertEqual(views, [])
