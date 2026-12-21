import asyncio
import sqlite3
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
import uuid
from QRServer.common.classes import GameResultHistory
from QRServer.db import migrations
from QRServer.db.migrations import db_migrations, achievements_migrations
from QRServer.db.connector import DbConnector
from QRServer.db.models import ChallengeProgress, Achievement, DbMatchReport, DbRecordedMessage, ScheduledTaskStatus, \
     Tournament, TournamentParticipant, Trophy, UserAchievement
from QRServer.common.classes import RankingEntry
from QRServer.common.utils import utils
from QRServer.config import Config
from QRServer.db.password import password_hash

TROPHY_SVG = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><path d="M2 1h6v3a3 3 0 0 1-6 0z"/></svg>'


class DbTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.conn = DbConnector(':memory:', Config())
        await self.conn.connect()

    async def asyncTearDown(self):
        await self.conn.close()

    async def test_get_nonexistent_user(self):
        user = await self.conn.get_user('1234')
        self.assertIsNone(user)

    async def test_get_user_by_username(self):
        with patch('uuid.uuid4') as mock_uuid, \
             patch('QRServer.db.connector.datetime') as mock_datetime:
            mock_uuid.return_value = '1234'
            mock_datetime.now.return_value = datetime(2020, 1, 1, 0, 0, 0, tzinfo=timezone.utc)

            await self.conn.authenticate_user(username='test GUEST', password=None, auto_create=True)
            user = await self.conn.get_user_by_username('test GUEST')
            self.assertEqual(user.user_id, '1234')
            self.assertEqual(user.username, 'test GUEST')
            self.assertEqual(user.created_at, datetime(2020, 1, 1, 0, 0, 0, tzinfo=timezone.utc).timestamp())
            self.assertTrue(user.is_guest)

    async def test_create_match_and_add_result(self):
        with patch('uuid.uuid4') as mock_uuid:
            mock_uuid.return_value = '1'
            winner = await self.conn.authenticate_user('test_user_1', b'password', auto_create=True)

            mock_uuid.return_value = '2'
            loser = await self.conn.authenticate_user('test_user_2', b'password', auto_create=True)

            mock_uuid.return_value = '1234'
            test_match = DbMatchReport(
                match_id=str(uuid.uuid4()),
                winner_id=winner.user_id,
                loser_id=loser.user_id,
                winner_pieces_left=10,
                loser_pieces_left=5,
                move_counter=20,
                grid_size='small',
                squadron_size='medium',
                started_at=datetime(2020, 1, 1, 0, 0, 0, tzinfo=timezone.utc),
                finished_at=datetime(2020, 1, 1, 1, 0, 0, tzinfo=timezone.utc),
                is_ranked=True,
                is_void=False,
            )
            await self.conn.create_match_and_add_result(test_match)
            match = await self.conn.get_match(test_match.match_id)

            self.assertEqual(match.match_id, '1234')
            self.assertEqual(match.winner_id, winner.user_id)
            self.assertEqual(match.loser_id, loser.user_id)
            self.assertEqual(match.winner_pieces_left, 10)
            self.assertEqual(match.loser_pieces_left, 5)
            self.assertEqual(match.move_counter, 20)
            self.assertEqual(match.grid_size, 'small')
            self.assertEqual(match.squadron_size, 'medium')
            self.assertEqual(match.started_at, datetime(2020, 1, 1, 0, 0, 0, tzinfo=timezone.utc))
            self.assertEqual(match.finished_at, datetime(2020, 1, 1, 1, 0, 0, tzinfo=timezone.utc))
            self.assertTrue(match.is_ranked)
            self.assertEqual(type(match.is_ranked), bool)
            self.assertFalse(match.is_void)
            self.assertEqual(type(match.is_void), bool)

            winner = await self.conn.get_user(winner.user_id)
            self.assertEqual(winner.user_id, winner.user_id)
            self.assertEqual(winner.username, 'test_user_1')

            loser = await self.conn.get_user(loser.user_id)
            self.assertEqual(loser.user_id, loser.user_id)
            self.assertEqual(loser.username, 'test_user_2')

            ranking = await self.conn.get_ranking(
                start_date=datetime(2020, 1, 1, 0, 0, 0, tzinfo=timezone.utc),
                end_date=datetime(2020, 1, 2, 0, 0, 0, tzinfo=timezone.utc))
            self.assertEqual(len(ranking), 2)
            self.assertEqual(ranking[0].username, 'test_user_1')
            self.assertEqual(ranking[0].user_id, '1')
            self.assertEqual(ranking[0].wins, 1)
            self.assertEqual(ranking[0].games, 1)
            self.assertEqual(ranking[1].username, 'test_user_2')
            self.assertEqual(ranking[1].user_id, '2')
            self.assertEqual(ranking[1].wins, 0)
            self.assertEqual(ranking[1].games, 1)

    async def test_create_match_without_result(self):
        test_match_id = '1234'

        await self.conn.create_match(
            match_id=test_match_id,
            started_at=datetime(2020, 1, 1, 0, 0, 0, tzinfo=timezone.utc),
            user_1_id='1',
            user_2_id='2',
            is_ranked=True,
        )

        match = await self.conn.get_match(test_match_id)
        self.assertIsNone(match)

    async def test_get_nonexistent_match(self):
        match = await self.conn.get_match('1234')
        self.assertIsNone(match)

    async def test_add_and_get_match_recording(self):
        user_1 = await self.conn.authenticate_user('test_user_1', b'password', auto_create=True)
        user_2 = await self.conn.authenticate_user('test_user_2', b'password', auto_create=True)
        await self.conn.create_match(
            match_id='1234',
            started_at=datetime(2020, 1, 1, 0, 0, 0, tzinfo=timezone.utc),
            user_1_id=user_1.user_id,
            user_2_id=user_2.user_id,
            is_ranked=True,
        )

        messages = [
            DbRecordedMessage(
                timestamp=datetime(2020, 1, 1, 0, 0, 1, tzinfo=timezone.utc),
                sender_id=user_1.user_id,
                receiver_id=user_2.user_id,
                message_type=35,
                message=b'<S>~<GRAB_PIECE>~3',
            ),
            DbRecordedMessage(
                timestamp=datetime(2020, 1, 1, 0, 0, 1, tzinfo=timezone.utc),
                sender_id=user_2.user_id,
                receiver_id=user_1.user_id,
                message_type=37,
                message=b'<S>~<SWITCH_PLAYER>~3',
            ),
            DbRecordedMessage(
                timestamp=datetime(2020, 1, 1, 0, 0, 2, tzinfo=timezone.utc),
                sender_id=None,
                receiver_id=None,
                message_type=35,
                message=b'<S>~<GRAB_PIECE>~4',
            ),
        ]

        recording_id = await self.conn.add_match_recording('1234', messages)
        self.assertTrue(recording_id)

        # order is preserved, even for messages sharing a timestamp
        self.assertEqual(await self.conn.get_match_recording('1234'), messages)

    async def test_add_match_recording_twice_for_match(self):
        user_1 = await self.conn.authenticate_user('test_user_1', b'password', auto_create=True)
        user_2 = await self.conn.authenticate_user('test_user_2', b'password', auto_create=True)
        await self.conn.create_match(
            match_id='1234',
            started_at=datetime(2020, 1, 1, 0, 0, 0, tzinfo=timezone.utc),
            user_1_id=user_1.user_id,
            user_2_id=user_2.user_id,
            is_ranked=True,
        )
        message = DbRecordedMessage(
            timestamp=datetime(2020, 1, 1, 0, 0, 1, tzinfo=timezone.utc),
            sender_id=user_1.user_id,
            receiver_id=user_2.user_id,
            message_type=35,
            message=b'<S>~<GRAB_PIECE>~3',
        )

        await self.conn.add_match_recording('1234', [message])
        with self.assertRaises(sqlite3.IntegrityError):
            await self.conn.add_match_recording('1234', [message, message])

        # the failed attempt must not leave anything behind
        self.assertEqual(await self.conn.get_match_recording('1234'), [message])

    async def test_get_nonexistent_match_recording(self):
        self.assertEqual(await self.conn.get_match_recording('1234'), [])

    async def test_get_recent_matches(self):
        with patch('uuid.uuid4') as mock_uuid:
            recent_matches = []
            for i in range(1, 16):
                mock_uuid.return_value = str(i)
                winner = await self.conn.authenticate_user(f'test_user_{i}', b'password', auto_create=True)

                mock_uuid.return_value = str(i*100)
                loser = await self.conn.authenticate_user(f'test_user_{i*100}', b'password', auto_create=True)

                test_match = DbMatchReport(
                    match_id=f'1234{i}',
                    winner_id=winner.user_id,
                    loser_id=loser.user_id,
                    winner_pieces_left=i,
                    loser_pieces_left=20-i,
                    move_counter=20,
                    grid_size='small',
                    squadron_size='medium',
                    started_at=datetime(2020, 1, 1, i, 0, 0, tzinfo=timezone.utc),
                    finished_at=datetime(2020, 1, 1, i+1, 0, 0, tzinfo=timezone.utc),
                    is_ranked=True,
                    is_void=False,
                )

                await self.conn.create_match_and_add_result(test_match)
                recent_matches.append(
                    GameResultHistory(
                        player_won=f'test_user_{i}',
                        player_lost=f'test_user_{i*100}',
                        won_score=i,
                        lost_score=20-i,
                        start=datetime(2020, 1, 1, i, 0, 0, tzinfo=timezone.utc),
                        finish=datetime(2020, 1, 1, i+1, 0, 0, tzinfo=timezone.utc),
                        moves=20,
                    )
                )

            recent_matches.reverse()

            matches = await self.conn.get_recent_matches()

            self.assertEqual(len(matches), len(recent_matches))
            for i in range(len(matches)):
                self.assertEqual(matches[i].player_won, recent_matches[i].player_won)
                self.assertEqual(matches[i].player_lost, recent_matches[i].player_lost)
                self.assertEqual(matches[i].won_score, recent_matches[i].won_score)
                self.assertEqual(matches[i].lost_score, recent_matches[i].lost_score)
                self.assertEqual(matches[i].start, recent_matches[i].start)
                self.assertEqual(matches[i].finish, recent_matches[i].finish)

    async def test_get_ranking(self):
        with patch('uuid.uuid4') as mock_uuid:
            # Set up 4 users
            mock_uuid.return_value = '0'
            user0 = await self.conn.authenticate_user('test_user_0', b'password', auto_create=True)
            mock_uuid.return_value = '1'
            user1 = await self.conn.authenticate_user('test_user_1', b'password', auto_create=True)
            mock_uuid.return_value = '2'
            user2 = await self.conn.authenticate_user('test_user_2', b'password', auto_create=True)
            mock_uuid.return_value = '3'
            user3 = await self.conn.authenticate_user('test_user_3', b'password', auto_create=True)

            # Generate 7 matches for user 1 in month 1
            for i in range(1, 8):
                test_match = DbMatchReport(
                    match_id=f'0{i}',
                    winner_id=user0.user_id,
                    loser_id=user2.user_id,
                    winner_pieces_left=i,
                    loser_pieces_left=20-i,
                    move_counter=20,
                    grid_size='small',
                    squadron_size='medium',
                    started_at=datetime(2020, 1, 1, i, 0, 0, tzinfo=timezone.utc),
                    finished_at=datetime(2020, 1, 1, i+1, 0, 0, tzinfo=timezone.utc),
                    is_ranked=True,
                    is_void=False,
                )

                await self.conn.create_match_and_add_result(test_match)

            # Generate 5 matches for user 1 in month 1
            for i in range(1, 6):
                test_match = DbMatchReport(
                    match_id=f'1{i}',
                    winner_id=user1.user_id,
                    loser_id=user2.user_id,
                    winner_pieces_left=i,
                    loser_pieces_left=20-i,
                    move_counter=20,
                    grid_size='small',
                    squadron_size='medium',
                    started_at=datetime(2020, 1, 1, i, 0, 0, tzinfo=timezone.utc),
                    finished_at=datetime(2020, 1, 1, i+1, 0, 0, tzinfo=timezone.utc),
                    is_ranked=True,
                    is_void=False,
                )

                await self.conn.create_match_and_add_result(test_match)

            # Generate 10 matches for user 2 in month 1
            for i in range(1, 11):
                test_match = DbMatchReport(
                    match_id=f'2{i}',
                    winner_id=user2.user_id,
                    loser_id=user3.user_id,
                    winner_pieces_left=i,
                    loser_pieces_left=20-i,
                    move_counter=20,
                    grid_size='small',
                    squadron_size='medium',
                    started_at=datetime(2020, 1, 1, i, 0, 0, tzinfo=timezone.utc),
                    finished_at=datetime(2020, 1, 1, i+1, 0, 0, tzinfo=timezone.utc),
                    is_ranked=True,
                    is_void=False,
                )

                await self.conn.create_match_and_add_result(test_match)

            # Generate 10 matches for user 2 in month 2
            for i in range(1, 11):
                mock_uuid.return_value = f'3{i}'
                test_match = DbMatchReport(
                    match_id=f'3{i}',
                    winner_id=user2.user_id,
                    loser_id=user3.user_id,
                    winner_pieces_left=i,
                    loser_pieces_left=20-i,
                    move_counter=20,
                    grid_size='small',
                    squadron_size='medium',
                    started_at=datetime(2020, 2, 1, i, 0, 0, tzinfo=timezone.utc),
                    finished_at=datetime(2020, 2, 1, i+1, 0, 0, tzinfo=timezone.utc),
                    is_ranked=True,
                    is_void=False,
                )

                await self.conn.create_match_and_add_result(test_match)

            # Generate 2 unranked matches in month 1
            for i in range(1, 3):
                mock_uuid.return_value = f'4{i}'
                test_match = DbMatchReport(
                    match_id=f'4{i}',
                    winner_id=user2.user_id,
                    loser_id=user3.user_id,
                    winner_pieces_left=i,
                    loser_pieces_left=20-i,
                    move_counter=20,
                    grid_size='small',
                    squadron_size='medium',
                    started_at=datetime(2020, 1, 1, i, 0, 0, tzinfo=timezone.utc),
                    finished_at=datetime(2020, 1, 1, i+1, 0, 0, tzinfo=timezone.utc),
                    is_ranked=False,
                    is_void=False,
                )

                await self.conn.create_match_and_add_result(test_match)

            # Generate 3 ranked void matches
            for i in range(1, 4):
                mock_uuid.return_value = f'5{i}'
                test_match = DbMatchReport(
                    match_id=f'5{i}',
                    winner_id=user2.user_id,
                    loser_id=user3.user_id,
                    winner_pieces_left=i,
                    loser_pieces_left=20-i,
                    move_counter=20,
                    grid_size='small',
                    squadron_size='medium',
                    started_at=datetime(2020, 1, 1, i, 0, 0, tzinfo=timezone.utc),
                    finished_at=datetime(2020, 1, 1, i+1, 0, 0, tzinfo=timezone.utc),
                    is_ranked=True,
                    is_void=True,
                )

                await self.conn.create_match_and_add_result(test_match)

            ranking_entries = [
                RankingEntry(username='test_user_0', user_id='0', wins=7, games=7, rating=571),
                RankingEntry(username='test_user_1', user_id='1', wins=5, games=5, rating=556),
                RankingEntry(username='test_user_2', user_id='2', wins=10, games=22, rating=472),
                RankingEntry(username='test_user_3', user_id='3', wins=0, games=10, rating=401),
            ]

            start_date, end_date = utils.make_month_dates(month=1, year=2020)

            self.assertEqual(ranking_entries, await self.conn.get_ranking(
                start_date=start_date, end_date=end_date
            ))

    async def test_get_ranking_elo(self):
        # Test to check if the difference between playing against the same vs different players
        # is noticeable
        with patch('uuid.uuid4') as mock_uuid:
            # Set up 4 users
            mock_uuid.return_value = '0'
            user0 = await self.conn.authenticate_user('test_user_0', b'password', auto_create=True)
            mock_uuid.return_value = '1'
            user1 = await self.conn.authenticate_user('test_user_1', b'password', auto_create=True)
            mock_uuid.return_value = '2'
            user2 = await self.conn.authenticate_user('test_user_2', b'password', auto_create=True)
            mock_uuid.return_value = '3'
            user3 = await self.conn.authenticate_user('test_user_3', b'password', auto_create=True)

            # Generate 2 matches for user_2 (winner) vs user_3 (loser)
            for i in range(1, 3):
                test_match = DbMatchReport(
                    match_id=f'1{i}',
                    winner_id=user2.user_id,
                    loser_id=user3.user_id,
                    winner_pieces_left=i,
                    loser_pieces_left=20-i,
                    move_counter=20,
                    grid_size='small',
                    squadron_size='medium',
                    started_at=datetime(2020, 1, 1, i, 0, 0, tzinfo=timezone.utc),
                    finished_at=datetime(2020, 1, 1, i+1, 0, 0, tzinfo=timezone.utc),
                    is_ranked=True,
                    is_void=False,
                )

                await self.conn.create_match_and_add_result(test_match)

            # Generate 2 matches for user_2 (winner) vs user_1 (loser)
            for i in range(1, 3):
                test_match = DbMatchReport(
                    match_id=f'2{i}',
                    winner_id=user2.user_id,
                    loser_id=user1.user_id,
                    winner_pieces_left=i,
                    loser_pieces_left=20-i,
                    move_counter=20,
                    grid_size='small',
                    squadron_size='medium',
                    started_at=datetime(2020, 1, 1, i, 0, 0, tzinfo=timezone.utc),
                    finished_at=datetime(2020, 1, 1, i+1, 0, 0, tzinfo=timezone.utc),
                    is_ranked=True,
                    is_void=False,
                )

                await self.conn.create_match_and_add_result(test_match)

            # Generate 4 matches for user_0 (winner) vs user_1 (loser) - user_1 lost some rating on user_2
            for i in range(1, 5):
                test_match = DbMatchReport(
                    match_id=f'0{i}',
                    winner_id=user0.user_id,
                    loser_id=user1.user_id,
                    winner_pieces_left=i,
                    loser_pieces_left=20-i,
                    move_counter=20,
                    grid_size='small',
                    squadron_size='medium',
                    started_at=datetime(2020, 1, 1, i, 0, 0, tzinfo=timezone.utc),
                    finished_at=datetime(2020, 1, 1, i+1, 0, 0, tzinfo=timezone.utc),
                    is_ranked=True,
                    is_void=False,
                )

                await self.conn.create_match_and_add_result(test_match)

            # user_0 and user_2 both won 4 games,
            # but user_2 beat different players, therefore should have higher rating
            ranking_entries_default = [
                RankingEntry(user_id='2', username='test_user_2', wins=4, games=4, rating=591),
                RankingEntry(user_id='0', username='test_user_0', wins=4, games=4, rating=556),
                RankingEntry(user_id='3', username='test_user_3', wins=0, games=2, rating=451),
                RankingEntry(user_id='1', username='test_user_1', wins=0, games=6, rating=402),
            ]

            start_date, end_date = utils.make_month_dates(month=1, year=2020)

            self.assertEqual(ranking_entries_default, await self.conn.get_ranking(
                start_date=start_date, end_date=end_date
            ))

    async def test_create_member(self):
        with patch('uuid.uuid4') as mock_uuid, \
             patch('QRServer.db.connector.datetime') as mock_datetime:
            mock_uuid.return_value = '1234'
            mock_datetime.now.return_value = datetime(2020, 1, 1, 0, 0, 0, tzinfo=timezone.utc)

            await self.conn.create_member('test_user', b'password', '11111111111')
            user = await self.conn.get_user('1234')

            self.assertEqual(user.user_id, '1234')
            self.assertEqual(user.username, 'test_user')
            self.assertEqual(user.created_at, datetime(2020, 1, 1, 0, 0, 0, tzinfo=timezone.utc).timestamp())
            self.assertEqual(user.discord_user_id, '11111111111')
            self.assertFalse(user.is_guest)

    async def test_concurrent_rating_updates_do_not_lose_or_crash(self):
        # Simulates two matches finishing at (almost) the same time and both trying to update same rating

        with patch('uuid.uuid4') as mock_uuid:
            mock_uuid.return_value = '0'
            winner = await self.conn.authenticate_user('test_user_0', b'asd', auto_create=True)
            mock_uuid.return_value = '1'
            loser = await self.conn.authenticate_user('test_user_1', b'asd', auto_create=True)

        month, year = 4, 2025

        async def call():
            await self.conn._update_users_rating(winner.user_id, loser.user_id, month, year)

        await asyncio.wait_for(
            asyncio.gather(call(), call(), return_exceptions=False),
            timeout=5,
        )

        winner_rating = await self.conn.get_user_rating(winner.user_id, month, year)
        loser_rating = await self.conn.get_user_rating(loser.user_id, month, year)

        self.assertIsNotNone(winner_rating)
        self.assertIsNotNone(loser_rating)

        self.assertEqual(winner_rating.revision, 1)
        self.assertEqual(loser_rating.revision, 1)

    async def test_ban_user(self):
        user_id = await self.conn.create_member('test_user', b'password', '11111111111')
        user = await self.conn.get_user(user_id)
        self.assertFalse(user.is_banned)
        self.assertIsNone(user.banned_at)
        self.assertIsNone(user.ban_reason)
        async with self.conn._transaction('r') as c:
            await c.execute('select * from bans_audit_log')
            rows = await c.fetchall()
            self.assertEqual(len(rows), 0)

        with patch('QRServer.db.connector.datetime') as dt_mock:
            dt_mock.now.return_value = datetime(2020, 1, 1, 0, 0, 0, tzinfo=timezone.utc)
            result = await self.conn.ban_user(user_id, '123', 'Test Ban')
            self.assertTrue(result)

        user = await self.conn.get_user(user_id)

        self.assertEqual(user.is_banned, True)
        self.assertEqual(user.banned_at, datetime(2020, 1, 1, 0, 0, 0, tzinfo=timezone.utc))
        self.assertEqual(user.ban_reason, 'Test Ban')
        async with self.conn._transaction('r') as c:
            await c.execute('select id, timestamp, user_id, action, source_discord_id, ban_reason from bans_audit_log')
            rows = await c.fetchall()
            self.assertEqual(len(rows), 1)
            row = rows[0]
            self.assertEqual(row[0], 1)
            self.assertEqual(row[1], int(datetime(2020, 1, 1, 0, 0, 0, tzinfo=timezone.utc).timestamp()))
            self.assertEqual(row[2], user_id)
            self.assertEqual(row[3], 'ban')
            self.assertEqual(row[4], '123')
            self.assertEqual(row[5], 'Test Ban')

    @unittest.skip('At the time of writing sqlite does not enforce FK constraints, this will fail')
    async def test_ban_nonexistent_user(self):
        result = await self.conn.ban_user('asd', '123', 'Test Ban')
        self.assertFalse(result)

    async def test_ban_banned_user(self):
        user_id = await self.conn.create_member('test_user', b'password', '11111111111')

        # Ban user for the first time
        with patch('QRServer.db.connector.datetime') as dt_mock:
            dt_mock.now.return_value = datetime(2020, 1, 1, 0, 0, 0, tzinfo=timezone.utc)
            result = await self.conn.ban_user(user_id, '123', 'Test Ban')
            self.assertTrue(result)

        user = await self.conn.get_user(user_id)
        self.assertEqual(user.is_banned, True)
        self.assertEqual(user.banned_at, datetime(2020, 1, 1, 0, 0, 0, tzinfo=timezone.utc))
        self.assertEqual(user.ban_reason, 'Test Ban')

        # Ban user for the second time
        with patch('QRServer.db.connector.datetime') as dt_mock:
            dt_mock.now.return_value = datetime(2020, 2, 1, 0, 0, 0, tzinfo=timezone.utc)
            result = await self.conn.ban_user(user_id, '321', 'Test Ban 2')
            self.assertTrue(result)

        user = await self.conn.get_user(user_id)
        self.assertEqual(user.is_banned, True)
        self.assertEqual(user.banned_at, datetime(2020, 2, 1, 0, 0, 0, tzinfo=timezone.utc))
        self.assertEqual(user.ban_reason, 'Test Ban 2')

        async with self.conn._transaction('r') as c:
            await c.execute('select * from bans_audit_log')
            rows = await c.fetchall()
            self.assertEqual(len(rows), 2)

    async def test_unban_user(self):
        user_id = await self.conn.create_member('test_user', b'password', '11111111111')
        user = await self.conn.get_user(user_id)

        await self.conn.ban_user(user_id, '123', 'Test Ban')
        user = await self.conn.get_user(user_id)
        self.assertEqual(user.is_banned, True)

        with patch('QRServer.db.connector.datetime') as dt_mock:
            dt_mock.now.return_value = datetime(2020, 2, 1, 0, 0, 0, tzinfo=timezone.utc)
            result = await self.conn.unban_user(user_id, '321')
            self.assertTrue(result)

        user = await self.conn.get_user(user_id)
        self.assertFalse(user.is_banned)
        self.assertIsNone(user.banned_at)
        self.assertIsNone(user.ban_reason)

        async with self.conn._transaction('r') as c:
            await c.execute('select id, timestamp, user_id, action, source_discord_id, ban_reason from bans_audit_log')
            rows = await c.fetchall()
            self.assertEqual(len(rows), 2)
            row = rows[1]
            self.assertEqual(row[0], 2)
            self.assertEqual(row[1], int(datetime(2020, 2, 1, 0, 0, 0, tzinfo=timezone.utc).timestamp()))
            self.assertEqual(row[2], user_id)
            self.assertEqual(row[3], 'unban')
            self.assertEqual(row[4], '321')
            self.assertEqual(row[5], None)

    async def test_unban_nonexistent_user(self):
        result = await self.conn.unban_user('asd', '123')
        self.assertFalse(result)

        async with self.conn._transaction('r') as c:
            await c.execute('select * from bans_audit_log')
            rows = await c.fetchall()
            self.assertEqual(len(rows), 0)

    async def test_match_invite(self):
        with patch('uuid.uuid4') as mock_uuid, \
             patch('QRServer.db.connector.datetime') as mock_datetime, \
             patch('random.randint') as mock_randint:
            mock_datetime.now.return_value = datetime(2020, 1, 1, 0, 0, 0, tzinfo=timezone.utc)

            mock_uuid.return_value = '0'
            user_1 = await self.conn.authenticate_user('test_user_0', b'password', auto_create=True)
            mock_uuid.return_value = '1'
            user_2 = await self.conn.authenticate_user('test_user_1', b'password', auto_create=True)

            mock_randint.side_effect = [123, 456]
            mock_uuid.side_effect = ['1234', '567', '890']
            await self.conn.create_match_invite(user_1.user_id, user_2.user_id)

        invite = await self.conn.get_match_invite('1234')

        self.assertEqual(invite.invite_id, '1234')
        self.assertEqual(invite.challenger_id, '0')
        self.assertEqual(invite.challenged_id, '1')
        self.assertEqual(invite.challenger_auth, 123)
        self.assertEqual(invite.challenged_auth, 456)
        self.assertEqual(invite.challenger_tmp_pass, '567')
        self.assertEqual(invite.challenged_tmp_pass, '890')
        self.assertEqual(invite.issued_at, datetime(2020, 1, 1, 0, 0, 0, tzinfo=timezone.utc))
        self.assertEqual(invite.active_until, datetime(2020, 1, 1, 0, 15, 0, tzinfo=timezone.utc))
        self.assertFalse(invite.is_used)
        self.assertEqual(invite.used_at, None)
        self.assertEqual(invite.match_id, None)
        with patch('QRServer.db.models.datetime') as mock_datetime:
            mock_datetime.now.return_value = datetime(2020, 1, 1, 0, 0, 0, tzinfo=timezone.utc)
            self.assertTrue(invite.can_be_used)

        with patch('QRServer.db.connector.datetime') as mock_datetime:
            mock_datetime.now.return_value = datetime(2020, 1, 1, 0, 10, 0, tzinfo=timezone.utc)
            res = await self.conn.use_match_invite('1234', '5678')
            self.assertTrue(res)
        invite = await self.conn.get_match_invite('1234')

        self.assertEqual(invite.is_used, True)
        self.assertEqual(invite.used_at, datetime(2020, 1, 1, 0, 10, 0, tzinfo=timezone.utc))
        self.assertEqual(invite.match_id, '5678')
        with patch('QRServer.db.models.datetime') as mock_datetime:
            mock_datetime.now.return_value = datetime(2020, 1, 1, 0, 0, 0, tzinfo=timezone.utc)
            self.assertFalse(invite.can_be_used)

        res = await self.conn.use_match_invite('1234', '1234')
        self.assertFalse(res)

    async def test_get_latest_match_invite_between_no_invites(self):
        user_1 = await self.conn.authenticate_user('test_user_0', b'asd', auto_create=True)
        user_2 = await self.conn.authenticate_user('test_user_1', b'asd', auto_create=True)

        result = await self.conn.get_latest_match_invite_between(user_1.user_id, user_2.user_id)
        self.assertIsNone(result)

    async def test_get_latest_match_invite_between_both_directions(self):
        with patch('uuid.uuid4') as mock_uuid, \
             patch('QRServer.db.connector.datetime') as mock_datetime, \
             patch('random.randint', return_value=1):
            mock_datetime.now.return_value = datetime(2020, 1, 1, tzinfo=timezone.utc)
            mock_uuid.return_value = '1'
            user_1 = await self.conn.authenticate_user('test_user_0', b'asd', auto_create=True)
            mock_uuid.return_value = '2'
            user_2 = await self.conn.authenticate_user('test_user_1', b'asd', auto_create=True)

            mock_uuid.side_effect = ['1234', '5678', '9012']
            await self.conn.create_match_invite(user_1.user_id, user_2.user_id)

        # Check both directions (order doesn't matter)
        result = await self.conn.get_latest_match_invite_between(user_1.user_id, user_2.user_id)
        self.assertIsNotNone(result)
        self.assertEqual(result.invite_id, '1234')
        self.assertEqual(result.challenger_id, user_1.user_id)
        self.assertEqual(result.challenged_id, user_2.user_id)
        result = await self.conn.get_latest_match_invite_between(user_2.user_id, user_1.user_id)
        self.assertIsNotNone(result)
        self.assertEqual(result.invite_id, '1234')
        self.assertEqual(result.challenger_id, user_1.user_id)
        self.assertEqual(result.challenged_id, user_2.user_id)

    async def test_get_latest_match_invite_between_most_recent(self):
        with patch('uuid.uuid4') as mock_uuid, \
             patch('QRServer.db.connector.datetime') as mock_datetime, \
             patch('random.randint', return_value=1):
            mock_uuid.return_value = '1'
            mock_datetime.now.return_value = datetime(2020, 1, 1, tzinfo=timezone.utc)
            user_1 = await self.conn.authenticate_user('test_user_0', b'asd', auto_create=True)
            mock_uuid.return_value = '2'
            user_2 = await self.conn.authenticate_user('test_user_1', b'asd', auto_create=True)

            mock_uuid.side_effect = ['1234', '5678', '9012']
            mock_datetime.now.return_value = datetime(2020, 1, 1, 0, 0, tzinfo=timezone.utc)
            await self.conn.create_match_invite(user_1.user_id, user_2.user_id)

            mock_uuid.side_effect = ['4321', '8765', '2109']
            mock_datetime.now.return_value = datetime(2020, 1, 1, 0, 5, tzinfo=timezone.utc)
            await self.conn.create_match_invite(user_2.user_id, user_1.user_id)

        result = await self.conn.get_latest_match_invite_between(user_1.user_id, user_2.user_id)
        self.assertEqual(result.invite_id, '4321')

    async def test_get_latest_match_invite_between_unrelated_users(self):
        user_1 = await self.conn.authenticate_user('test_user_0', b'asd', auto_create=True)
        user_2 = await self.conn.authenticate_user('test_user_1', b'asd', auto_create=True)
        user_3 = await self.conn.authenticate_user('test_user_2', b'asd', auto_create=True)

        await self.conn.create_match_invite(user_1.user_id, user_2.user_id)

        result = await self.conn.get_latest_match_invite_between(user_1.user_id, user_3.user_id)
        self.assertIsNone(result)

    async def test_trophy(self):
        user_id = await self.conn.create_member('test_user', b'password', '11111111111')
        other_id = await self.conn.create_member('other_user', b'password', '22222222222')
        tournament_id = await self.conn.create_tournament('test_tournament', '123', '456', 3)

        trophy_id = await self.conn.create_trophy('trophy', TROPHY_SVG, tournament_id)
        expected = Trophy(
            trophy_id=trophy_id,
            user_id=None,
            tournament_id=tournament_id,
            name='trophy',
            svg=TROPHY_SVG,
            awarded_at=None,
        )
        self.assertEqual(await self.conn.get_tournament_trophy(tournament_id), expected)
        self.assertEqual(await self.conn.get_user_trophies(user_id), [])

        with patch('QRServer.db.connector.datetime') as mock_datetime:
            mock_datetime.now.return_value = datetime(2020, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
            self.assertTrue(await self.conn.award_trophy(trophy_id, user_id))

        expected.user_id = user_id
        expected.awarded_at = datetime(2020, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
        self.assertEqual(await self.conn.get_tournament_trophy(tournament_id), expected)
        self.assertEqual(await self.conn.get_user_trophies(user_id), [expected])

        # already awarded / nonexistent trophies cannot be awarded
        self.assertFalse(await self.conn.award_trophy(trophy_id, other_id))
        self.assertFalse(await self.conn.award_trophy('missing', other_id))
        self.assertEqual(await self.conn.get_tournament_trophy(tournament_id), expected)
        self.assertEqual(await self.conn.get_user_trophies(other_id), [])

    async def test_create_trophy_duplicates(self):
        tournament_id = await self.conn.create_tournament('test_tournament', '123', '456', 3)

        self.assertIsNotNone(await self.conn.create_trophy('trophy', TROPHY_SVG, tournament_id))
        self.assertIsNone(await self.conn.create_trophy('trophy', TROPHY_SVG, None))
        self.assertIsNone(await self.conn.create_trophy('other', TROPHY_SVG, tournament_id))

        # trophies without a tournament do not conflict with each other
        self.assertIsNotNone(await self.conn.create_trophy('no_tournament_1', TROPHY_SVG, None))
        self.assertIsNotNone(await self.conn.create_trophy('no_tournament_2', TROPHY_SVG, None))

    async def test_get_trophy_by_name(self):
        user_id = await self.conn.create_member('test_user', b'password', '11111111111')
        trophy_id = await self.conn.create_trophy('trophy', TROPHY_SVG, None)

        expected = Trophy(
            trophy_id=trophy_id,
            user_id=None,
            tournament_id=None,
            name='trophy',
            svg=TROPHY_SVG,
            awarded_at=None,
        )
        self.assertEqual(await self.conn.get_trophy_by_name('trophy'), expected)
        self.assertEqual(await self.conn.get_trophy_by_name('Trophy'), expected)
        self.assertIsNone(await self.conn.get_trophy_by_name('missing'))

        self.assertTrue(await self.conn.award_trophy(trophy_id, user_id))
        self.assertEqual((await self.conn.get_trophy_by_name('trophy')).user_id, user_id)

    async def test_get_trophy_names(self):
        user_id = await self.conn.create_member('test_user', b'password', '11111111111')
        tournament_id = await self.conn.create_tournament('test_tournament', '123', '456', 3)

        await self.conn.create_trophy('Bravo', TROPHY_SVG, None)
        await self.conn.create_trophy('alpha cup', TROPHY_SVG, None)
        awarded_id = await self.conn.create_trophy('Awarded', TROPHY_SVG, None)
        await self.conn.create_trophy('Tournament', TROPHY_SVG, tournament_id)
        await self.conn.award_trophy(awarded_id, user_id)

        # sorted case-insensitively
        self.assertEqual(await self.conn.get_trophy_names(),
                         ['alpha cup', 'Awarded', 'Bravo', 'Tournament'])
        # awarded and tournament trophies are excluded
        self.assertEqual(await self.conn.get_trophy_names(unawarded_only=True), ['alpha cup', 'Bravo'])
        # search is case insensitive and treats wildcards literally
        self.assertEqual(await self.conn.get_trophy_names('ALPHA'), ['alpha cup'])
        self.assertEqual(await self.conn.get_trophy_names('%'), [])
        self.assertEqual(await self.conn.get_trophy_names('missing'), [])
        self.assertEqual(await self.conn.get_trophy_names(limit=1), ['alpha cup'])

    async def test_get_nonexistent_trophies(self):
        self.assertIsNone(await self.conn.get_tournament_trophy('missing'))
        self.assertEqual(await self.conn.get_user_trophies('missing'), [])

    async def create_users(self, *usernames: str):
        return [await self.conn.authenticate_user(name, b'password', auto_create=True) for name in usernames]

    async def report_match(self, match_id: str, winner, loser, finished_at: datetime, duration_s=600, moves=20,
                           is_ranked=True, is_void=False):
        await self.conn.create_match_and_add_result(DbMatchReport(
            match_id=match_id,
            winner_id=winner.user_id,
            loser_id=loser.user_id,
            winner_pieces_left=5,
            loser_pieces_left=0,
            move_counter=moves,
            grid_size='small',
            squadron_size='medium',
            started_at=finished_at - timedelta(seconds=duration_s),
            finished_at=finished_at,
            is_ranked=is_ranked,
            is_void=is_void,
        ))

    async def report_win_in_month(self, winner, loser, year: int, month: int):
        await self.report_match(f'{year}-{month}', winner, loser, datetime(year, month, 5, 12, tzinfo=timezone.utc))

    async def test_get_monthly_summary_without_games(self):
        summary = await self.conn.get_monthly_summary(2020, 3)

        self.assertEqual(summary.ranking, [])
        self.assertEqual(summary.champion_streak, 0)
        self.assertIsNone(summary.longest_match)
        self.assertIsNone(summary.most_moves_match)

    async def test_get_monthly_summary_includes_ranking_of_the_month(self):
        alice, bob = await self.create_users('alice', 'bob')
        await self.report_win_in_month(bob, alice, 2020, 2)
        await self.report_win_in_month(alice, bob, 2020, 3)

        summary = await self.conn.get_monthly_summary(2020, 3)

        self.assertEqual([entry.username for entry in summary.ranking], ['alice', 'bob'])
        self.assertEqual(summary.ranking[0].wins, 1)

    async def test_get_monthly_summary_champion_streak_counts_consecutive_months(self):
        alice, bob = await self.create_users('alice', 'bob')
        for month in (1, 2, 3):
            await self.report_win_in_month(alice, bob, 2020, month)

        summary = await self.conn.get_monthly_summary(2020, 3)

        self.assertEqual(summary.champion_streak, 3)

    async def test_get_monthly_summary_champion_streak_restarts_when_champion_changes(self):
        alice, bob = await self.create_users('alice', 'bob')
        await self.report_win_in_month(alice, bob, 2020, 1)
        await self.report_win_in_month(alice, bob, 2020, 2)
        await self.report_win_in_month(bob, alice, 2020, 3)

        self.assertEqual((await self.conn.get_monthly_summary(2020, 3)).champion_streak, 1)
        self.assertEqual((await self.conn.get_monthly_summary(2020, 2)).champion_streak, 2)

    async def test_get_monthly_summary_champion_streak_is_broken_by_month_without_games(self):
        alice, bob = await self.create_users('alice', 'bob')
        await self.report_win_in_month(alice, bob, 2020, 1)
        await self.report_win_in_month(alice, bob, 2020, 3)

        summary = await self.conn.get_monthly_summary(2020, 3)

        self.assertEqual(summary.champion_streak, 1)

    async def test_get_monthly_summary_champion_streak_spans_year_boundary(self):
        alice, bob = await self.create_users('alice', 'bob')
        await self.report_win_in_month(alice, bob, 2019, 12)
        await self.report_win_in_month(alice, bob, 2020, 1)

        summary = await self.conn.get_monthly_summary(2020, 1)

        self.assertEqual(summary.champion_streak, 2)

    async def test_get_monthly_summary_champion_streak_is_zero_for_month_without_games(self):
        alice, bob = await self.create_users('alice', 'bob')
        await self.report_win_in_month(alice, bob, 2020, 1)

        summary = await self.conn.get_monthly_summary(2020, 2)

        self.assertEqual(summary.champion_streak, 0)

    async def test_get_monthly_summary_match_details(self):
        alice, bob = await self.create_users('alice', 'bob')
        finished_at = datetime(2020, 3, 5, 12, tzinfo=timezone.utc)
        await self.report_match('a', alice, bob, finished_at, duration_s=600, moves=42)

        summary = await self.conn.get_monthly_summary(2020, 3)

        self.assertEqual(summary.longest_match, GameResultHistory(
            player_won='alice',
            player_lost='bob',
            won_score=5,
            lost_score=0,
            start=finished_at - timedelta(seconds=600),
            finish=finished_at,
            moves=42,
        ))

    async def test_get_monthly_summary_longest_match(self):
        alice, bob = await self.create_users('alice', 'bob')
        day = datetime(2020, 3, 5, 12, tzinfo=timezone.utc)
        await self.report_match('regular', alice, bob, day, duration_s=600)
        await self.report_match('long', bob, alice, day + timedelta(hours=1), duration_s=3000)
        await self.report_match('short', alice, bob, day + timedelta(hours=2), duration_s=60)

        summary = await self.conn.get_monthly_summary(2020, 3)

        assert summary.longest_match is not None
        self.assertEqual(summary.longest_match.finish - summary.longest_match.start, timedelta(seconds=3000))

    async def test_get_monthly_summary_most_moves_match(self):
        alice, bob = await self.create_users('alice', 'bob')
        day = datetime(2020, 3, 5, 12, tzinfo=timezone.utc)
        await self.report_match('regular', alice, bob, day, moves=40)
        await self.report_match('busy', bob, alice, day + timedelta(hours=1), moves=120)
        await self.report_match('short', alice, bob, day + timedelta(hours=2), moves=10)

        summary = await self.conn.get_monthly_summary(2020, 3)

        assert summary.most_moves_match is not None
        self.assertEqual(summary.most_moves_match.moves, 120)

    async def test_get_monthly_summary_ignores_void_matches(self):
        alice, bob = await self.create_users('alice', 'bob')
        day = datetime(2020, 3, 5, 12, tzinfo=timezone.utc)
        await self.report_match('regular', alice, bob, day, moves=40)
        await self.report_match('void', alice, bob, day + timedelta(hours=1), moves=500, is_void=True)

        summary = await self.conn.get_monthly_summary(2020, 3)

        assert summary.most_moves_match is not None
        self.assertEqual(summary.most_moves_match.moves, 40)

    async def test_get_monthly_summary_ignores_unranked_matches(self):
        alice, bob = await self.create_users('alice', 'bob')
        day = datetime(2020, 3, 5, 12, tzinfo=timezone.utc)
        await self.report_match('regular', alice, bob, day, moves=40)
        await self.report_match('unranked', alice, bob, day + timedelta(hours=1), moves=500, is_ranked=False)

        summary = await self.conn.get_monthly_summary(2020, 3)

        assert summary.most_moves_match is not None
        self.assertEqual(summary.most_moves_match.moves, 40)

    async def test_get_monthly_summary_includes_void_matches_when_configured(self):
        self.conn.config.set('leaderboards.include_void', True)
        alice, bob = await self.create_users('alice', 'bob')
        day = datetime(2020, 3, 5, 12, tzinfo=timezone.utc)
        await self.report_match('regular', alice, bob, day, moves=40)
        await self.report_match('void', alice, bob, day + timedelta(hours=1), moves=500, is_void=True)

        summary = await self.conn.get_monthly_summary(2020, 3)

        assert summary.most_moves_match is not None
        self.assertEqual(summary.most_moves_match.moves, 500)

    async def test_get_monthly_summary_includes_unranked_matches_when_configured(self):
        self.conn.config.set('leaderboards.ranked_only', False)
        alice, bob = await self.create_users('alice', 'bob')
        day = datetime(2020, 3, 5, 12, tzinfo=timezone.utc)
        await self.report_match('regular', alice, bob, day, moves=40)
        await self.report_match('unranked', alice, bob, day + timedelta(hours=1), moves=500, is_ranked=False)

        summary = await self.conn.get_monthly_summary(2020, 3)

        assert summary.most_moves_match is not None
        self.assertEqual(summary.most_moves_match.moves, 500)

    async def test_get_monthly_summary_includes_match_finished_at_the_start_of_the_month(self):
        alice, bob = await self.create_users('alice', 'bob')
        await self.report_match('first', alice, bob, datetime(2020, 3, 1, tzinfo=timezone.utc), moves=77)

        summary = await self.conn.get_monthly_summary(2020, 3)

        assert summary.most_moves_match is not None
        self.assertEqual(summary.most_moves_match.moves, 77)

    async def test_get_monthly_summary_excludes_match_finished_at_the_start_of_next_month(self):
        alice, bob = await self.create_users('alice', 'bob')
        await self.report_match('next', alice, bob, datetime(2020, 4, 1, tzinfo=timezone.utc), moves=77)

        summary = await self.conn.get_monthly_summary(2020, 3)

        self.assertIsNone(summary.most_moves_match)

    async def test_create_scheduled_task(self):
        run_at = datetime(2026, 11, 1, tzinfo=timezone.utc)

        self.assertTrue(await self.conn.create_scheduled_task('a', 'handler', run_at, {'x': 1}))

        tasks = await self.conn.get_scheduled_tasks()
        self.assertEqual(len(tasks), 1)
        task = tasks[0]
        self.assertEqual((task.id, task.handler, task.payload, task.run_at, task.status),
                         ('a', 'handler', {'x': 1}, run_at, ScheduledTaskStatus.PENDING))
        self.assertIsNone(task.error)
        self.assertIsNone(task.started_at)
        self.assertIsNone(task.finished_at)

    async def test_create_scheduled_task_without_payload(self):
        await self.conn.create_scheduled_task('a', 'handler', datetime(2026, 11, 1, tzinfo=timezone.utc))

        self.assertEqual((await self.conn.get_scheduled_tasks())[0].payload, {})

    async def test_create_scheduled_task_with_existing_id_is_ignored(self):
        run_at = datetime(2026, 11, 1, tzinfo=timezone.utc)
        await self.conn.create_scheduled_task('a', 'handler', run_at)

        self.assertFalse(await self.conn.create_scheduled_task('a', 'other', run_at + timedelta(days=1)))

        tasks = await self.conn.get_scheduled_tasks()
        self.assertEqual([(t.handler, t.run_at) for t in tasks], [('handler', run_at)])

    async def test_upsert_scheduled_task_creates_the_task(self):
        run_at = datetime(2026, 11, 1, tzinfo=timezone.utc)

        self.assertTrue(await self.conn.upsert_scheduled_task('a', 'handler', run_at, {'x': 1}))

        task = (await self.conn.get_scheduled_tasks())[0]
        self.assertEqual((task.id, task.handler, task.payload, task.run_at, task.status),
                         ('a', 'handler', {'x': 1}, run_at, ScheduledTaskStatus.PENDING))

    async def test_upsert_scheduled_task_overwrites_a_pending_task(self):
        run_at = datetime(2026, 11, 1, tzinfo=timezone.utc)
        later = run_at + timedelta(days=1)
        await self.conn.create_scheduled_task('a', 'handler', run_at, {'x': 1})

        self.assertTrue(await self.conn.upsert_scheduled_task('a', 'other', later, {'y': 2}))

        tasks = await self.conn.get_scheduled_tasks()
        self.assertEqual([(t.handler, t.payload, t.run_at) for t in tasks], [('other', {'y': 2}, later)])

    async def test_upsert_scheduled_task_does_not_touch_a_started_task(self):
        run_at = datetime(2026, 11, 1, tzinfo=timezone.utc)
        for status in (ScheduledTaskStatus.RUNNING, ScheduledTaskStatus.DONE, ScheduledTaskStatus.FAILED):
            with self.subTest(status=status):
                await self.conn.create_scheduled_task(status.value, 'handler', run_at, {'x': 1})
                await self.conn.update_scheduled_task_status(status.value, status)

                self.assertFalse(await self.conn.upsert_scheduled_task(
                    status.value, 'other', run_at + timedelta(days=1), {'y': 2}))

                task = next(t for t in await self.conn.get_scheduled_tasks() if t.id == status.value)
                self.assertEqual((task.handler, task.payload, task.run_at, task.status),
                                 ('handler', {'x': 1}, run_at, status))

    async def test_get_scheduled_tasks_ordered_by_run_at(self):
        run_at = datetime(2026, 11, 1, tzinfo=timezone.utc)
        await self.conn.create_scheduled_task('late', 'handler', run_at + timedelta(days=1))
        await self.conn.create_scheduled_task('early', 'handler', run_at)

        self.assertEqual([t.id for t in await self.conn.get_scheduled_tasks()], ['early', 'late'])

    async def test_update_scheduled_task_status(self):
        await self.conn.create_scheduled_task('a', 'handler', datetime(2026, 11, 1, tzinfo=timezone.utc))

        await self.conn.update_scheduled_task_status('a', ScheduledTaskStatus.RUNNING)
        task = (await self.conn.get_scheduled_tasks())[0]
        self.assertEqual(task.status, ScheduledTaskStatus.RUNNING)
        self.assertIsNotNone(task.started_at)
        self.assertIsNone(task.finished_at)

        await self.conn.update_scheduled_task_status('a', ScheduledTaskStatus.FAILED, 'boom')
        task = (await self.conn.get_scheduled_tasks())[0]
        self.assertEqual((task.status, task.error), (ScheduledTaskStatus.FAILED, 'boom'))
        self.assertIsNotNone(task.started_at)
        self.assertIsNotNone(task.finished_at)

    async def test_delete_scheduled_task(self):
        await self.conn.create_scheduled_task('a', 'handler', datetime(2026, 11, 1, tzinfo=timezone.utc))

        self.assertTrue(await self.conn.delete_scheduled_task('a'))
        self.assertFalse(await self.conn.delete_scheduled_task('a'))

        self.assertEqual(await self.conn.get_scheduled_tasks(), [])

    async def test_update_trophy_svg(self):
        user_id = await self.conn.create_member('test_user', b'password', '11111111111')
        trophy_id = await self.conn.create_trophy('trophy', TROPHY_SVG, None)
        await self.conn.award_trophy(trophy_id, user_id)
        new_svg = TROPHY_SVG + b' '

        self.assertTrue(await self.conn.update_trophy_svg(trophy_id, new_svg))
        trophy = await self.conn.get_trophy_by_name('trophy')
        self.assertEqual(trophy.svg, new_svg)
        self.assertEqual(trophy.user_id, user_id)
        self.assertFalse(await self.conn.update_trophy_svg('missing', new_svg))

    async def test_achievement(self):
        user_id = await self.conn.create_member('test_user', b'password', '11111111111')

        async with self.conn._transaction('w') as c:
            await c.execute(
                "insert into achievements (key, name, description, created_at)"
                " values (?, ?, ?, ?)", (
                    'demo',
                    'Demo Ach',
                    'Awarded every test run.',
                    int(datetime(2026, 11, 7, tzinfo=timezone.utc).timestamp()),
                )
            )
            self.assertTrue(bool(c.rowcount))

        ach = await self.conn.get_achievement('demo')
        self.assertEqual(ach.key, 'demo')
        self.assertEqual(ach.name, 'Demo Ach')
        self.assertEqual(ach.description, 'Awarded every test run.')
        self.assertEqual(ach.created_at, datetime(2026, 11, 7, tzinfo=timezone.utc))
        self.assertIsNone(ach.svg)

        with patch('QRServer.db.connector.datetime') as mock_datetime:
            mock_datetime.now.return_value = datetime(2020, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
            self.assertTrue(await self.conn.award_achievement('demo', user_id))

        user_ach = await self.conn.get_user_achievements(user_id)
        self.assertEqual(user_ach, [UserAchievement('demo', datetime(2020, 1, 1, 12, 0, 0, tzinfo=timezone.utc))])

        # cannot award nonexistent achievement
        self.assertFalse(await self.conn.award_achievement('missing', user_id))

        # svg handling
        missing_svgs = await self.conn.get_achievement_keys_without_svg()
        res = await self.conn.update_achievement_svg('demo', b'1234')
        missing_svgs_updated = await self.conn.get_achievement_keys_without_svg()
        ach = await self.conn.get_achievement('demo')

        self.assertTrue(res)
        self.assertEqual(len(missing_svgs) - len(missing_svgs_updated), 1)
        self.assertEqual(ach.svg, b'1234')

        # update svg again
        res = await self.conn.update_achievement_svg('demo', b'4321')
        ach = await self.conn.get_achievement('demo')

        self.assertTrue(res)
        self.assertEqual(ach.svg, b'4321')

    async def test_challenge_progress(self):
        user_id = await self.conn.create_member('test_user', b'password', '11111111111')

        # nothing saved yet
        self.assertIsNone(await self.conn.get_challenge_progress(user_id, 'adv'))

        # insert
        with patch('QRServer.db.connector.datetime') as mock_datetime:
            mock_datetime.now.return_value = datetime(2020, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
            await self.conn.save_challenge_progress(user_id, 'adv', '1')

        prog = await self.conn.get_challenge_progress(user_id, 'adv')
        self.assertEqual(prog, ChallengeProgress(
            user_id=user_id,
            challenge_key='adv',
            progress='1',
            completed_at=None,
            updated_at=datetime(2020, 1, 1, 12, 0, 0, tzinfo=timezone.utc),
            expires_at=None,
        ))

        # update overwrites the same row, timestamps round-trip
        completed = datetime(2020, 1, 2, 12, 0, 0, tzinfo=timezone.utc)
        expires = datetime(2020, 2, 1, tzinfo=timezone.utc)
        with patch('QRServer.db.connector.datetime') as mock_datetime:
            mock_datetime.now.return_value = datetime(2020, 1, 2, 12, 0, 0, tzinfo=timezone.utc)
            await self.conn.save_challenge_progress(user_id, 'adv', '2', completed_at=completed, expires_at=expires)

        prog = await self.conn.get_challenge_progress(user_id, 'adv')
        self.assertEqual(prog.progress, '2')
        self.assertEqual(prog.completed_at, completed)
        self.assertEqual(prog.expires_at, expires)
        self.assertEqual(prog.updated_at, datetime(2020, 1, 2, 12, 0, 0, tzinfo=timezone.utc))

        # saving without timestamps clears them (full overwrite semantics)
        await self.conn.save_challenge_progress(user_id, 'adv', '3')
        prog = await self.conn.get_challenge_progress(user_id, 'adv')
        self.assertEqual(prog.progress, '3')
        self.assertIsNone(prog.completed_at)
        self.assertIsNone(prog.expires_at)

        # other keys and other users are unaffected
        other_id = await self.conn.create_member('other_user', b'password', '22222222222')
        self.assertIsNone(await self.conn.get_challenge_progress(user_id, 'other'))
        self.assertIsNone(await self.conn.get_challenge_progress(other_id, 'adv'))

    async def test_open_challenge_progress(self):
        user_id = await self.conn.create_member('test_user', b'password', '11111111111')
        other_id = await self.conn.create_member('other_user', b'password', '22222222222')

        # no keys at all
        self.assertEqual(await self.conn.get_open_challenge_progress(user_id, []), {})

        # nothing saved yet, every challenge is available with no progress
        self.assertEqual(await self.conn.get_open_challenge_progress(user_id, ['a', 'b']), {'a': None, 'b': None})

        now = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
        await self.conn.save_challenge_progress(user_id, 'started', '1')
        await self.conn.save_challenge_progress(user_id, 'timed', '2', expires_at=now + timedelta(days=1))
        await self.conn.save_challenge_progress(user_id, 'done', '3', completed_at=now)
        await self.conn.save_challenge_progress(user_id, 'expired', '4', expires_at=now - timedelta(days=1))
        await self.conn.save_challenge_progress(user_id, 'unrequested', '5')
        await self.conn.save_challenge_progress(other_id, 'new', '6')

        keys = ['started', 'timed', 'done', 'expired', 'new']
        with patch('QRServer.db.connector.datetime') as mock_datetime:
            mock_datetime.now.return_value = now
            mock_datetime.fromtimestamp = datetime.fromtimestamp
            res = await self.conn.get_open_challenge_progress(user_id, keys)

        # done and expired are left out, a challenge without a progress entry is open, other users' progresses
        # are not included
        self.assertEqual(set(res), {'started', 'timed', 'new'})
        self.assertEqual(res['started'], await self.conn.get_challenge_progress(user_id, 'started'))
        self.assertEqual(res['timed'], await self.conn.get_challenge_progress(user_id, 'timed'))
        self.assertIsNone(res['new'])

    async def test_user_challenge_progress(self):
        user_id = await self.conn.create_member('test_user', b'password', '11111111111')
        other_id = await self.conn.create_member('other_user', b'password', '22222222222')
        now = datetime.now(timezone.utc).replace(microsecond=0)

        self.assertEqual(await self.conn.get_user_challenge_progress(user_id), [])

        await self.conn.save_challenge_progress(user_id, 'started', '1')
        await self.conn.save_challenge_progress(user_id, 'done', '3', completed_at=now)
        await self.conn.save_challenge_progress(user_id, 'expired', '4', expires_at=now - timedelta(days=1))
        await self.conn.save_challenge_progress(other_id, 'started', '9')

        # unlike the open ones, everything of the user is returned (done and expired too), and only theirs
        res = await self.conn.get_user_challenge_progress(user_id)
        self.assertEqual([p.challenge_key for p in res], ['done', 'expired', 'started'])
        self.assertTrue(all(p.user_id == user_id for p in res))
        self.assertEqual(res[0].completed_at, now)
        self.assertEqual(res[1].expires_at, now - timedelta(days=1))
        self.assertEqual(res[2], await self.conn.get_challenge_progress(user_id, 'started'))

    async def test_all_challenge_progress(self):
        user_id = await self.conn.create_member('test_user', b'password', '11111111111')
        other_id = await self.conn.create_member('other_user', b'password', '22222222222')
        now = datetime.now(timezone.utc).replace(microsecond=0)

        self.assertEqual(await self.conn.get_all_challenge_progress('c'), [])

        await self.conn.save_challenge_progress(user_id, 'c', '1')
        await self.conn.save_challenge_progress(other_id, 'c', '3', completed_at=now)
        await self.conn.save_challenge_progress(user_id, 'unrelated', '9')

        # only the given challenge, everyone's, whatever their state
        res = await self.conn.get_all_challenge_progress('c')
        self.assertEqual({p.user_id for p in res}, {user_id, other_id})
        self.assertTrue(all(p.challenge_key == 'c' for p in res))
        self.assertEqual(res, [await self.conn.get_challenge_progress(u, 'c') for u in sorted([user_id, other_id])])

        res = await self.conn.get_all_challenge_progress('c', completed=True)
        self.assertEqual([(p.user_id, p.completed_at) for p in res], [(other_id, now)])
        res = await self.conn.get_all_challenge_progress('c', completed=False)
        self.assertEqual([(p.user_id, p.completed_at) for p in res], [(user_id, None)])

    async def test_unrewarded_challenge_users(self):
        done_id = await self.conn.create_member('done_user', b'password', '11111111111')
        pending_id = await self.conn.create_member('pending_user', b'password', '22222222222')

        async with self.conn._transaction('w') as c:
            await c.execute(
                "insert into achievements (key, name, description, created_at)"
                " values (?, ?, ?, ?)", (
                    'demo',
                    'Demo Ach',
                    'Awarded every test run.',
                    int(datetime(2026, 11, 7, tzinfo=timezone.utc).timestamp()),
                )
            )

        now = datetime(2020, 1, 1, tzinfo=timezone.utc)
        await self.conn.save_challenge_progress(done_id, 'adv', '24', completed_at=now)
        await self.conn.save_challenge_progress(done_id, 'other', '24', completed_at=now)
        await self.conn.save_challenge_progress(pending_id, 'adv', '5')  # not completed

        # only the completed one for this exact challenge key
        self.assertEqual(await self.conn.get_unrewarded_challenge_user_ids('adv', 'demo'), [done_id])

        # gone once awarded
        self.assertTrue(await self.conn.award_achievement('demo', done_id))
        self.assertEqual(await self.conn.get_unrewarded_challenge_user_ids('adv', 'demo'), [])


class DbMigrationTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        import aiosqlite

        self.dbconn = DbConnector(':memory:', Config())
        # manually initialize the dbconn to avoid executing migrations
        self.dbconn.conn = await aiosqlite.connect(':memory:', autocommit=True)

        async with self.dbconn._transaction('w') as c:
            await migrations.setup_metadata(c)

        self.transaction = self.dbconn._transaction

    async def asyncTearDown(self):
        await self.dbconn.conn.close()

    async def get_table_names(self) -> list[str]:
        # Utility to pull the names of the existing tables
        # Flattens them to list of strings from tuples
        async with self.transaction('r') as c:
            await c.execute("select name from sqlite_master where type='table';")
            tables = await c.fetchall()
            return [i[0] for i in tables]

    async def get_table_info(self, table_name: str) -> list[tuple]:
        async with self.transaction('r') as c:
            await c.execute(f'pragma table_info(\'{table_name}\')')
            return await c.fetchall()

    async def get_db_version(self) -> int | None:
        async with self.transaction('r') as c:
            return await migrations.select_version(c, db_migrations.VERSION_KEY)

    async def get_index_names(self, table_name: str) -> list[str]:
        async with self.transaction('r') as c:
            await c.execute(
                "select name from sqlite_master where type='index' and tbl_name=?", (table_name,))
            return [i[0] for i in await c.fetchall()]

    async def test_migration_v1(self):
        self.assertNotIn('users', await self.get_table_names())

        await db_migrations.execute_migrations(self.transaction, self.dbconn.config, 1)

        self.assertIn('users', await self.get_table_names())
        table_info = await self.get_table_info('users')
        ver = await self.get_db_version()

        self.assertEqual(len(table_info), 3)
        self.assertEqual(ver, 1)
        self.assertEqual(table_info[0][:3], (0, 'id', 'varchar'))
        self.assertEqual(table_info[1][:3], (1, 'username', 'varchar'))
        self.assertEqual(table_info[2][:3], (2, 'password', 'varchar'))

    async def test_migration_v2(self):
        await db_migrations.execute_migrations(self.transaction, self.dbconn.config, 1)

        table_info = await self.get_table_info('users')
        self.assertEqual(len(table_info), 3)

        await db_migrations.execute_migrations(self.transaction, self.dbconn.config, 2)

        table_info = await self.get_table_info('users')
        ver = await self.get_db_version()

        self.assertEqual(len(table_info), 4)
        self.assertEqual(ver, 2)
        self.assertEqual(table_info[3][:3], (3, 'comment', 'varchar'))

    async def test_migration_v3(self):
        await db_migrations.execute_migrations(self.transaction, self.dbconn.config, 2)

        self.assertNotIn('matches', await self.get_table_names())

        await db_migrations.execute_migrations(self.transaction, self.dbconn.config, 3)

        self.assertIn('matches', await self.get_table_names())
        table_info = await self.get_table_info('matches')
        ver = await self.get_db_version()

        self.assertEqual(len(table_info), 12)
        self.assertEqual(ver, 3)
        self.assertEqual(table_info[0][:3], (0, 'id', 'varchar'))
        self.assertEqual(table_info[1][:3], (1, 'winner_id', 'varchar'))
        self.assertEqual(table_info[2][:3], (2, 'loser_id', 'varchar'))
        self.assertEqual(table_info[3][:3], (3, 'winner_pieces_left', 'INTEGER'))
        self.assertEqual(table_info[4][:3], (4, 'loser_pieces_left', 'INTEGER'))
        self.assertEqual(table_info[5][:3], (5, 'move_counter', 'INTEGER'))
        self.assertEqual(table_info[6][:3], (6, 'grid_size', 'varchar'))
        self.assertEqual(table_info[7][:3], (7, 'squadron_size', 'varchar'))
        self.assertEqual(table_info[8][:3], (8, 'started_at', 'INTEGER'))
        self.assertEqual(table_info[9][:3], (9, 'finished_at', 'INTEGER'))
        self.assertEqual(table_info[10][:3], (10, 'is_ranked', 'INTEGER'))
        self.assertEqual(table_info[11][:3], (11, 'is_void', 'INTEGER'))

    async def test_migration_v4(self):
        await db_migrations.execute_migrations(self.transaction, self.dbconn.config, 3)

        table_info = await self.get_table_info('users')
        self.assertEqual(len(table_info), 4)

        await db_migrations.execute_migrations(self.transaction, self.dbconn.config, 4)

        table_info = await self.get_table_info('users')
        ver = await self.get_db_version()

        self.assertEqual(len(table_info), 5)
        self.assertEqual(ver, 4)
        self.assertEqual(table_info[4][:3], (4, 'created_at', 'INTEGER'))

    async def test_migration_v5(self):
        await db_migrations.execute_migrations(self.transaction, self.dbconn.config, 4)

        table_info = await self.get_table_info('users')
        self.assertEqual(len(table_info), 5)

        await db_migrations.execute_migrations(self.transaction, self.dbconn.config, 5)

        table_info = await self.get_table_info('users')
        ver = await self.get_db_version()

        self.assertEqual(len(table_info), 6)
        self.assertEqual(ver, 5)
        self.assertEqual(table_info[5][:3], (5, 'discord_user_id', 'varchar'))

    async def test_migration_v6(self):
        await db_migrations.execute_migrations(self.transaction, self.dbconn.config, 5)

        async def make_user(id_: str, username: str):
            async with self.transaction('w') as c:
                await c.execute(
                    "insert or ignore into users(id, username, password, created_at, discord_user_id"
                    ") values (?, ?, ?, ?, ?)",
                    (id_, username, password_hash(b'password'), datetime.now(timezone.utc).timestamp(), None)
                )

        await make_user('1', 'test_user_1')
        await make_user('2', 'test_user_2')

        test_match = DbMatchReport(
            winner_id='1',
            loser_id='2',
            winner_pieces_left=10,
            loser_pieces_left=5,
            move_counter=20,
            grid_size='small',
            squadron_size='medium',
            started_at=datetime(2020, 1, 1, 0, 0, 0, tzinfo=timezone.utc),
            finished_at=datetime(2020, 1, 1, 1, 0, 0, tzinfo=timezone.utc),
            is_ranked=True,
            is_void=False,
            match_id='1234',
        )
        async with self.transaction('w') as c:
            await c.execute(
                "insert into matches ("
                "  id,"
                "  winner_id,"
                "  loser_id,"
                "  winner_pieces_left,"
                "  loser_pieces_left,"
                "  move_counter,"
                "  grid_size,"
                "  squadron_size,"
                "  started_at,"
                "  finished_at,"
                "  is_ranked,"
                "  is_void"
                ") values ("
                "?, ?, ?, ?, ?, ?,"
                "?, ?, ?, ?, ?, ?"
                ")", (
                    test_match.match_id,
                    test_match.winner_id,
                    test_match.loser_id,
                    test_match.winner_pieces_left,
                    test_match.loser_pieces_left,
                    test_match.move_counter,
                    test_match.grid_size,
                    test_match.squadron_size,
                    test_match.started_at.timestamp(),
                    test_match.finished_at.timestamp(),
                    test_match.is_ranked,
                    test_match.is_void
                )
            )

        self.assertNotIn('rankings', await self.get_table_names())

        await db_migrations.execute_migrations(self.transaction, self.dbconn.config, 6)

        self.assertIn('rankings', await self.get_table_names())
        table_info = await self.get_table_info('rankings')
        ver = await self.get_db_version()

        self.assertEqual(len(table_info), 6)
        self.assertEqual(ver, 6)
        self.assertEqual(table_info[0][:3], (0, 'year', 'INTEGER'))
        self.assertEqual(table_info[1][:3], (1, 'month', 'INTEGER'))
        self.assertEqual(table_info[2][:3], (2, 'position', 'INTEGER'))
        self.assertEqual(table_info[3][:3], (3, 'user_id', 'varchar'))
        self.assertEqual(table_info[4][:3], (4, 'wins', 'INTEGER'))
        self.assertEqual(table_info[5][:3], (5, 'total_games', 'INTEGER'))

        # TODO self.get_ranking, compare
        async with self.transaction('r') as c:
            await c.execute('select * from rankings')
            ranking_data = await c.fetchall()
        self.assertEqual(len(ranking_data), 2)
        self.assertEqual(ranking_data[0], (2020, 1, 1, '1', 1, 1))
        self.assertEqual(ranking_data[1], (2020, 1, 2, '2', 0, 1))

    async def test_migration_v7(self):
        await db_migrations.execute_migrations(self.transaction, self.dbconn.config, 6)

        self.assertNotIn('user_ratings', await self.get_table_names())

        await db_migrations.execute_migrations(self.transaction, self.dbconn.config, 7)

        self.assertIn('user_ratings', await self.get_table_names())

        table_info = await self.get_table_info('user_ratings')
        ver = await self.get_db_version()

        self.assertEqual(len(table_info), 5)
        self.assertEqual(ver, 7)
        self.assertEqual(table_info[0][:3], (0, 'user_id', 'varchar'))
        self.assertEqual(table_info[1][:3], (1, 'year', 'INTEGER'))
        self.assertEqual(table_info[2][:3], (2, 'month', 'INTEGER'))
        self.assertEqual(table_info[3][:3], (3, 'revision', 'INTEGER'))
        self.assertEqual(table_info[4][:3], (4, 'rating', 'INTEGER'))

    async def test_migration_v8(self):
        await db_migrations.execute_migrations(self.transaction, self.dbconn.config, 7)

        table_names = await self.get_table_names()
        self.assertNotIn('tournaments', table_names)
        self.assertNotIn('tournament_participants', table_names)
        self.assertNotIn('tournament_duels', table_names)
        self.assertNotIn('tournament_matches', table_names)

        await db_migrations.execute_migrations(self.transaction, self.dbconn.config, 8)

        table_names = await self.get_table_names()
        ver = await self.get_db_version()
        self.assertEqual(ver, 8)

        self.assertIn('tournaments', table_names)
        self.assertIn('tournament_participants', table_names)
        self.assertIn('tournament_duels', table_names)
        self.assertIn('tournament_matches', table_names)

        table_info = await self.get_table_info('tournaments')
        self.assertEqual(len(table_info), 8)
        self.assertEqual(table_info[0][:3], (0, 'id', 'varchar'))
        self.assertEqual(table_info[1][:3], (1, 'name', 'varchar'))
        self.assertEqual(table_info[2][:3], (2, 'created_by_dc_id', 'varchar'))
        self.assertEqual(table_info[3][:3], (3, 'tournament_msg_dc_id', 'varchar'))
        self.assertEqual(table_info[4][:3], (4, 'required_matches_per_duel', 'INTEGER'))
        self.assertEqual(table_info[5][:3], (5, 'created_at', 'INTEGER'))
        self.assertEqual(table_info[6][:3], (6, 'started_at', 'INTEGER'))
        self.assertEqual(table_info[7][:3], (7, 'finished_at', 'INTEGER'))

        table_info = await self.get_table_info('tournament_participants')
        self.assertEqual(len(table_info), 2)
        self.assertEqual(table_info[0][:3], (0, 'tournament_id', 'varchar'))
        self.assertEqual(table_info[1][:3], (1, 'user_id', 'varchar'))

        table_info = await self.get_table_info('tournament_duels')
        self.assertEqual(len(table_info), 5)
        self.assertEqual(table_info[0][:3], (0, 'tournament_id', 'varchar'))
        self.assertEqual(table_info[1][:3], (1, 'duel_idx', 'INTEGER'))
        self.assertEqual(table_info[2][:3], (2, 'active_until', 'INTEGER'))
        self.assertEqual(table_info[3][:3], (3, 'user1_id', 'varchar'))
        self.assertEqual(table_info[4][:3], (4, 'user2_id', 'varchar'))

        table_info = await self.get_table_info('tournament_matches')
        self.assertEqual(len(table_info), 3)
        self.assertEqual(table_info[0][:3], (0, 'tournament_id', 'varchar'))
        self.assertEqual(table_info[1][:3], (1, 'duel_idx', 'INTEGER'))
        self.assertEqual(table_info[2][:3], (2, 'match_id', 'varchar'))

    async def test_migration_v9(self):
        await db_migrations.execute_migrations(self.transaction, self.dbconn.config, 8)

        table_names = await self.get_table_names()
        self.assertNotIn('match_results', table_names)

        table_info = await self.get_table_info('matches')
        self.assertEqual(len(table_info), 12)
        self.assertEqual(table_info[0][:3], (0, 'id', 'varchar'))
        self.assertEqual(table_info[1][:3], (1, 'winner_id', 'varchar'))
        self.assertEqual(table_info[2][:3], (2, 'loser_id', 'varchar'))
        self.assertEqual(table_info[3][:3], (3, 'winner_pieces_left', 'INTEGER'))
        self.assertEqual(table_info[4][:3], (4, 'loser_pieces_left', 'INTEGER'))
        self.assertEqual(table_info[5][:3], (5, 'move_counter', 'INTEGER'))
        self.assertEqual(table_info[6][:3], (6, 'grid_size', 'varchar'))
        self.assertEqual(table_info[7][:3], (7, 'squadron_size', 'varchar'))
        self.assertEqual(table_info[8][:3], (8, 'started_at', 'INTEGER'))
        self.assertEqual(table_info[9][:3], (9, 'finished_at', 'INTEGER'))
        self.assertEqual(table_info[10][:3], (10, 'is_ranked', 'INTEGER'))
        self.assertEqual(table_info[11][:3], (11, 'is_void', 'INTEGER'))

        async def make_user(id_: str, username: str):
            async with self.transaction('w') as c:
                await c.execute(
                    "insert or ignore into users(id, username, password, created_at, discord_user_id"
                    ") values (?, ?, ?, ?, ?)",
                    (id_, username, password_hash(b'password'), datetime.now(timezone.utc).timestamp(), None)
                )

        await make_user('1', 'test_user_1')
        await make_user('2', 'test_user_2')

        test_match = DbMatchReport(
            winner_id='1',
            loser_id='2',
            winner_pieces_left=10,
            loser_pieces_left=5,
            move_counter=20,
            grid_size='small',
            squadron_size='medium',
            started_at=datetime(2020, 1, 1, 0, 0, 0, tzinfo=timezone.utc),
            finished_at=datetime(2020, 1, 1, 1, 0, 0, tzinfo=timezone.utc),
            is_ranked=True,
            is_void=False,
            match_id='1234',
        )
        async with self.transaction('w') as c:
            await c.execute(
                "insert into matches ("
                "  id,"
                "  winner_id,"
                "  loser_id,"
                "  winner_pieces_left,"
                "  loser_pieces_left,"
                "  move_counter,"
                "  grid_size,"
                "  squadron_size,"
                "  started_at,"
                "  finished_at,"
                "  is_ranked,"
                "  is_void"
                ") values ("
                "?, ?, ?, ?, ?, ?,"
                "?, ?, ?, ?, ?, ?"
                ")", (
                    test_match.match_id,
                    test_match.winner_id,
                    test_match.loser_id,
                    test_match.winner_pieces_left,
                    test_match.loser_pieces_left,
                    test_match.move_counter,
                    test_match.grid_size,
                    test_match.squadron_size,
                    test_match.started_at.timestamp(),
                    test_match.finished_at.timestamp(),
                    test_match.is_ranked,
                    test_match.is_void
                )
            )

        await db_migrations.execute_migrations(self.transaction, self.dbconn.config, 9)

        table_names = await self.get_table_names()
        ver = await self.get_db_version()
        self.assertEqual(ver, 9)
        self.assertIn('matches', table_names)
        self.assertIn('match_results', table_names)

        table_info = await self.get_table_info('matches')
        self.assertEqual(len(table_info), 5)
        self.assertEqual(table_info[0][:3], (0, 'id', 'varchar'))
        self.assertEqual(table_info[1][:3], (1, 'user_1', 'varchar'))
        self.assertEqual(table_info[2][:3], (2, 'user_2', 'varchar'))
        self.assertEqual(table_info[3][:3], (3, 'is_ranked', 'INTEGER'))
        self.assertEqual(table_info[4][:3], (4, 'started_at', 'INTEGER'))

        table_info = await self.get_table_info('match_results')
        self.assertEqual(len(table_info), 12)
        self.assertEqual(table_info[0][:3], (0, 'match_id', 'varchar'))
        self.assertEqual(table_info[1][:3], (1, 'winner_id', 'varchar'))
        self.assertEqual(table_info[2][:3], (2, 'loser_id', 'varchar'))
        self.assertEqual(table_info[3][:3], (3, 'winner_pieces_left', 'INTEGER'))
        self.assertEqual(table_info[4][:3], (4, 'loser_pieces_left', 'INTEGER'))
        self.assertEqual(table_info[5][:3], (5, 'move_counter', 'INTEGER'))
        self.assertEqual(table_info[6][:3], (6, 'grid_size', 'varchar'))
        self.assertEqual(table_info[7][:3], (7, 'squadron_size', 'varchar'))
        self.assertEqual(table_info[8][:3], (8, 'started_at', 'INTEGER'))
        self.assertEqual(table_info[9][:3], (9, 'finished_at', 'INTEGER'))
        self.assertEqual(table_info[10][:3], (10, 'is_ranked', 'INTEGER'))
        self.assertEqual(table_info[11][:3], (11, 'is_void', 'INTEGER'))

        async with self.transaction('r') as c:
            await c.execute('select id, user_1, user_2, is_ranked, started_at from matches')
            rows = await c.fetchall()
            self.assertEqual(len(rows), 1)
            row = rows[0]
            self.assertEqual(row[0], '1234')
            self.assertEqual(row[1], '1')
            self.assertEqual(row[2], '2')
            self.assertEqual(row[3], 1)
            self.assertEqual(row[4], 1577836800)

            await c.execute(
                'select match_id, winner_id, loser_id, winner_pieces_left, loser_pieces_left,'
                ' move_counter, grid_size, squadron_size, finished_at, is_void from match_results',
            )
            rows = await c.fetchall()
            self.assertEqual(len(rows), 1)
            row = rows[0]
            self.assertEqual(row[0], '1234')
            self.assertEqual(row[1], '1')
            self.assertEqual(row[2], '2')
            self.assertEqual(row[3], 10)
            self.assertEqual(row[4], 5)
            self.assertEqual(row[5], 20)
            self.assertEqual(row[6], 'small')
            self.assertEqual(row[7], 'medium')
            self.assertEqual(row[8], 1577840400)
            self.assertEqual(row[9], 0)

    async def test_migration_v10(self):
        await db_migrations.execute_migrations(self.transaction, self.dbconn.config, 9)

        table_names = await self.get_table_names()
        self.assertNotIn('bans', table_names)
        self.assertNotIn('bans_audit_log', table_names)

        await db_migrations.execute_migrations(self.transaction, self.dbconn.config, 10)

        table_names = await self.get_table_names()
        ver = await self.get_db_version()
        self.assertEqual(ver, 10)
        self.assertIn('bans', table_names)
        self.assertIn('bans_audit_log', table_names)

        table_info = await self.get_table_info('bans')

        self.assertEqual(len(table_info), 3)
        self.assertEqual(table_info[0][:3], (0, 'user_id', 'varchar'))
        self.assertEqual(table_info[1][:3], (1, 'banned_at', 'INTEGER'))
        self.assertEqual(table_info[2][:3], (2, 'ban_reason', 'varchar'))

        table_info = await self.get_table_info('bans_audit_log')

        self.assertEqual(len(table_info), 6)
        self.assertEqual(ver, 10)
        self.assertEqual(table_info[0][:3], (0, 'id', 'INTEGER'))
        self.assertEqual(table_info[1][:3], (1, 'timestamp', 'INTEGER'))
        self.assertEqual(table_info[2][:3], (2, 'user_id', 'varchar'))
        self.assertEqual(table_info[3][:3], (3, 'action', 'varchar'))
        self.assertEqual(table_info[4][:3], (4, 'source_discord_id', 'varchar'))
        self.assertEqual(table_info[5][:3], (5, 'ban_reason', 'varchar'))

    async def test_migration_v11(self):
        await db_migrations.execute_migrations(self.transaction, self.dbconn.config, 10)

        table_info = await self.get_table_info('matches')
        self.assertEqual(table_info[1][:3], (1, 'user_1', 'varchar'))
        self.assertEqual(table_info[2][:3], (2, 'user_2', 'varchar'))

        await db_migrations.execute_migrations(self.transaction, self.dbconn.config, 11)

        table_info = await self.get_table_info('matches')
        ver = await self.get_db_version()
        self.assertEqual(ver, 11)
        self.assertEqual(table_info[1][:3], (1, 'user_1_id', 'varchar'))
        self.assertEqual(table_info[2][:3], (2, 'user_2_id', 'varchar'))

    async def test_migration_v12(self):
        await db_migrations.execute_migrations(self.transaction, self.dbconn.config, 11)

        table_names = await self.get_table_names()
        self.assertNotIn('match_invites', table_names)

        await db_migrations.execute_migrations(self.transaction, self.dbconn.config, 12)

        table_names = await self.get_table_names()
        self.assertIn('match_invites', table_names)

        table_info = await self.get_table_info('match_invites')
        self.assertEqual(len(table_info), 12)
        self.assertEqual(table_info[0][:3], (0, 'id', 'varchar'))
        self.assertEqual(table_info[1][:3], (1, 'challenger_id', 'varchar'))
        self.assertEqual(table_info[2][:3], (2, 'challenged_id', 'varchar'))
        self.assertEqual(table_info[3][:3], (3, 'challenger_auth', 'INTEGER'))
        self.assertEqual(table_info[4][:3], (4, 'challenged_auth', 'INTEGER'))
        self.assertEqual(table_info[5][:3], (5, 'challenger_tmp_pass', 'varchar'))
        self.assertEqual(table_info[6][:3], (6, 'challenged_tmp_pass', 'varchar'))
        self.assertEqual(table_info[7][:3], (7, 'issued_at_timestamp', 'INTEGER'))
        self.assertEqual(table_info[8][:3], (8, 'active_until_timestamp', 'INTEGER'))
        self.assertEqual(table_info[9][:3], (9, 'is_used', 'INTEGER'))
        self.assertEqual(table_info[10][:3], (10, 'used_at', 'INTEGER'))
        self.assertEqual(table_info[11][:3], (11, 'match_id', 'varchar'))

    async def test_migration_v13(self):
        await db_migrations.execute_migrations(self.transaction, self.dbconn.config, 12)

        table_info = await self.get_table_info('tournaments')
        self.assertEqual(len(table_info), 8)

        await db_migrations.execute_migrations(self.transaction, self.dbconn.config, 13)

        table_info = await self.get_table_info('tournaments')
        self.assertEqual(len(table_info), 11)
        ver = await self.get_db_version()
        self.assertEqual(ver, 13)

        self.assertEqual(table_info[0][:3], (0, 'id', 'varchar'))
        self.assertEqual(table_info[1][:3], (1, 'name', 'varchar'))
        self.assertEqual(table_info[2][:3], (2, 'created_by_dc_id', 'varchar'))
        self.assertEqual(table_info[3][:3], (3, 'tournament_msg_dc_id', 'varchar'))
        self.assertEqual(table_info[4][:3], (4, 'required_matches_per_duel', 'INTEGER'))
        self.assertEqual(table_info[5][:3], (5, 'created_at', 'INTEGER'))
        self.assertEqual(table_info[6][:3], (6, 'started_at', 'INTEGER'))
        self.assertEqual(table_info[7][:3], (7, 'finished_at', 'INTEGER'))
        self.assertEqual(table_info[8][:3], (8, 'cancelled_at', 'INTEGER'))
        self.assertEqual(table_info[9][:3], (9, 'cancelled_reason', 'varchar'))
        self.assertEqual(table_info[10][:3], (10, 'cancelled_by_dc_id', 'varchar'))

    async def test_migration_v14(self):
        await db_migrations.execute_migrations(self.transaction, self.dbconn.config, 13)
        self.assertNotIn('trophies', await self.get_table_names())

        await db_migrations.execute_migrations(self.transaction, self.dbconn.config, 14)

        self.assertIn('trophies', await self.get_table_names())
        self.assertEqual(await self.get_db_version(), 14)

        table_info = await self.get_table_info('trophies')
        self.assertEqual(len(table_info), 6)
        self.assertEqual(table_info[0][:3], (0, 'id', 'varchar'))
        self.assertEqual(table_info[1][:3], (1, 'user_id', 'varchar'))
        self.assertEqual(table_info[2][:3], (2, 'tournament_id', 'varchar'))
        self.assertEqual(table_info[3][:3], (3, 'name', 'varchar'))
        self.assertEqual(table_info[4][:3], (4, 'svg', 'BLOB'))
        self.assertEqual(table_info[5][:3], (5, 'awarded_at', 'INTEGER'))

    async def test_migration_v15(self):
        await db_migrations.execute_migrations(self.transaction, self.dbconn.config, 14)
        self.assertNotIn('idx_match_results_winner_id', await self.get_index_names('match_results'))
        self.assertNotIn('idx_match_results_loser_id', await self.get_index_names('match_results'))

        await db_migrations.execute_migrations(self.transaction, self.dbconn.config, 15)

        self.assertEqual(await self.get_db_version(), 15)
        indexes = await self.get_index_names('match_results')
        self.assertIn('idx_match_results_winner_id', indexes)
        self.assertIn('idx_match_results_loser_id', indexes)

    async def test_migration_v16(self):
        await db_migrations.execute_migrations(self.transaction, self.dbconn.config, 15)
        self.assertNotIn('scheduled_tasks', await self.get_table_names())

        await db_migrations.execute_migrations(self.transaction, self.dbconn.config, 16)

        self.assertIn('scheduled_tasks', await self.get_table_names())
        self.assertEqual(await self.get_db_version(), 16)

        table_info = await self.get_table_info('scheduled_tasks')
        self.assertEqual(len(table_info), 9)
        self.assertEqual(table_info[0][:3], (0, 'id', 'varchar'))
        self.assertEqual(table_info[1][:3], (1, 'handler', 'varchar'))
        self.assertEqual(table_info[2][:3], (2, 'payload', 'varchar'))
        self.assertEqual(table_info[3][:3], (3, 'run_at', 'INTEGER'))
        self.assertEqual(table_info[4][:3], (4, 'status', 'varchar'))
        self.assertEqual(table_info[5][:3], (5, 'error', 'varchar'))
        self.assertEqual(table_info[6][:3], (6, 'created_at', 'INTEGER'))
        self.assertEqual(table_info[7][:3], (7, 'started_at', 'INTEGER'))
        self.assertEqual(table_info[8][:3], (8, 'finished_at', 'INTEGER'))
        self.assertIn('idx_scheduled_tasks_status', await self.get_index_names('scheduled_tasks'))

    async def test_migration_v17(self):
        await db_migrations.execute_migrations(self.transaction, self.dbconn.config, 16)

        table_names = await self.get_table_names()
        self.assertNotIn('match_recordings', table_names)
        self.assertNotIn('match_recording_messages', table_names)

        await db_migrations.execute_migrations(self.transaction, self.dbconn.config, 17)

        table_names = await self.get_table_names()
        self.assertIn('match_recordings', table_names)
        self.assertIn('match_recording_messages', table_names)
        self.assertEqual(await self.get_db_version(), 17)

        table_info = await self.get_table_info('match_recordings')
        self.assertEqual(len(table_info), 2)
        self.assertEqual(table_info[0][:3], (0, 'id', 'varchar'))
        self.assertEqual(table_info[1][:3], (1, 'match_id', 'varchar'))

        table_info = await self.get_table_info('match_recording_messages')
        self.assertEqual(len(table_info), 7)
        self.assertEqual(table_info[0][:3], (0, 'recording_id', 'varchar'))
        self.assertEqual(table_info[1][:3], (1, 'seq', 'INTEGER'))
        self.assertEqual(table_info[2][:3], (2, 'timestamp', 'INTEGER'))
        self.assertEqual(table_info[3][:3], (3, 'sender_id', 'varchar'))
        self.assertEqual(table_info[4][:3], (4, 'receiver_id', 'varchar'))
        self.assertEqual(table_info[5][:3], (5, 'message_type', 'INTEGER'))
        self.assertEqual(table_info[6][:3], (6, 'message', 'BLOB'))

        self.assertIn('idx_match_recordings_match_id', await self.get_index_names('match_recordings'))

    async def test_migration_v18(self):
        await db_migrations.execute_migrations(self.transaction, self.dbconn.config, 17)

        self.assertNotIn('idx_trophies_name_nocase', await self.get_index_names('trophies'))

        await db_migrations.execute_migrations(self.transaction, self.dbconn.config, 18)

        self.assertEqual(await self.get_db_version(), 18)

        self.assertIn('idx_trophies_name_nocase', await self.get_index_names('trophies'))

    async def test_migration_v19(self):
        await db_migrations.execute_migrations(self.transaction, self.dbconn.config, 18)

        table_names = await self.get_table_names()
        self.assertNotIn('achievements', table_names)
        self.assertNotIn('user_achievements', table_names)
        self.assertNotIn('challenge_progress', table_names)

        await db_migrations.execute_migrations(self.transaction, self.dbconn.config, 19)

        table_names = await self.get_table_names()
        self.assertIn('achievements', table_names)
        self.assertIn('user_achievements', table_names)
        self.assertIn('challenge_progress', table_names)
        self.assertEqual(await self.get_db_version(), 19)

        table_info = await self.get_table_info('achievements')
        self.assertEqual(len(table_info), 5)
        self.assertEqual(table_info[0][:3], (0, 'key', 'varchar'))
        self.assertEqual(table_info[1][:3], (1, 'name', 'varchar'))
        self.assertEqual(table_info[2][:3], (2, 'description', 'varchar'))
        self.assertEqual(table_info[3][:3], (3, 'created_at', 'INTEGER'))
        self.assertEqual(table_info[4][:3], (4, 'svg', 'BLOB'))

        table_info = await self.get_table_info('user_achievements')
        self.assertEqual(len(table_info), 3)
        self.assertEqual(table_info[0][:3], (0, 'user_id', 'varchar'))
        self.assertEqual(table_info[1][:3], (1, 'achievement_key', 'varchar'))
        self.assertEqual(table_info[2][:3], (2, 'awarded_at', 'INTEGER'))

        self.assertIn('user_achievements_by_achievement', await self.get_index_names('user_achievements'))

        table_info = await self.get_table_info('challenge_progress')
        self.assertEqual(len(table_info), 6)
        self.assertEqual(table_info[0][:3], (0, 'user_id', 'varchar'))
        self.assertEqual(table_info[1][:3], (1, 'challenge_key', 'varchar'))
        self.assertEqual(table_info[2][:3], (2, 'progress', 'varchar'))
        self.assertEqual(table_info[3][:3], (3, 'completed_at', 'INTEGER'))
        self.assertEqual(table_info[4][:3], (4, 'updated_at', 'INTEGER'))
        self.assertEqual(table_info[5][:3], (5, 'expires_at', 'INTEGER'))


class DbAchievementMigrationTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        import aiosqlite

        self.dbconn = DbConnector(':memory:', Config())
        # manually initialize the dbconn to avoid executing migrations
        self.dbconn.conn = await aiosqlite.connect(':memory:', autocommit=True)

        async with self.dbconn._transaction('w') as c:
            await migrations.setup_metadata(c)

        self.transaction = self.dbconn._transaction

        await db_migrations.execute_migrations(self.transaction, self.dbconn.config)

    async def asyncTearDown(self):
        await self.dbconn.conn.close()

    async def get_achievements_version(self) -> int | None:
        async with self.transaction('r') as c:
            return await migrations.select_version(c, achievements_migrations.VERSION_KEY)

    async def get_achievement(self, achievement_key: str) -> Achievement | None:
        return await self.dbconn.get_achievement(achievement_key)

    async def test_v1_winter_2026(self):
        self.assertIsNone(await self.get_achievement('winter_2026'))

        await achievements_migrations.execute_migrations(self.transaction, self.dbconn.config, 1)
        self.assertEqual(await self.get_achievements_version(), 1)

        ach: Achievement = await self.get_achievement('winter_2026')

        self.assertIsNotNone(ach)
        self.assertEqual(ach.key, 'winter_2026')
        self.assertEqual(ach.name, 'Winter Calendar 2026')
        self.assertEqual(ach.description, 'Completed the 2026 Winter Calendar event.')
        self.assertEqual(ach.created_at, datetime(2026, 11, 7, tzinfo=timezone.utc))


class DbTournamentsTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.dbconn = DbConnector(':memory:', Config())
        await self.dbconn.connect()

    async def asyncTearDown(self):
        await self.dbconn.conn.close()

    async def test_create_tournament(self):
        with patch('QRServer.db.connector.datetime') as mock_datetime:
            mock_datetime.now.return_value = datetime(2020, 1, 1, 12, 0, 0, tzinfo=timezone.utc)

            tournament_id = await self.dbconn.create_tournament('test_tournament', '123', '456', 3)

        expected_tournament = Tournament(
            tournament_id=tournament_id,
            name='test_tournament',
            created_by_dc_id='123',
            tournament_msg_dc_id='456',
            required_matches_per_duel=3,
            created_at=datetime(2020, 1, 1, 12, 0, 0, tzinfo=timezone.utc),
            started_at=None,
            finished_at=None,
            cancelled_at=None,
            cancelled_reason=None,
            cancelled_by_dc_id=None,
        )
        tournament = await self.dbconn.get_tournament(tournament_id)
        self.assertEqual(tournament, expected_tournament)

        # Test create tournament with the same name
        with patch('QRServer.db.connector.datetime') as mock_datetime:
            mock_datetime.now.return_value = datetime(2020, 1, 1, 12, 0, 0, tzinfo=timezone.utc)

            tournament_id = await self.dbconn.create_tournament('test_tournament', '123', '456', 3)

            self.assertEqual(tournament_id, None)

    async def test_list_tournaments(self):
        self.assertEqual(await self.dbconn.list_tournaments(), [])

        expected_tournaments = []

        with patch('QRServer.db.connector.datetime') as mock_datetime:
            for i in range(3):
                mock_datetime.now.return_value = datetime(2020, 1, 1, 12, i, 0, tzinfo=timezone.utc)
                tournament_id = await self.dbconn.create_tournament(f'test_tournament_{i}', '123', '456', 3)

                expected_tournaments.append(Tournament(
                    tournament_id=tournament_id,
                    name=f'test_tournament_{i}',
                    created_by_dc_id='123',
                    tournament_msg_dc_id='456',
                    required_matches_per_duel=3,
                    created_at=datetime(2020, 1, 1, 12, i, 0, tzinfo=timezone.utc),
                    started_at=None,
                    finished_at=None,
                    cancelled_at=None,
                    cancelled_reason=None,
                    cancelled_by_dc_id=None,
                ))

        tournaments = await self.dbconn.list_tournaments()
        self.assertEqual(tournaments, expected_tournaments)

    async def test_add_participants(self):
        tournament_id = await self.dbconn.create_tournament('test_tournament', '123', '456', 3)

        # Create member and add as participant
        member_id = await self.dbconn.create_member('user_0', 'password_0'.encode())
        await self.dbconn.add_participant(tournament_id, member_id)

        participants = await self.dbconn.list_participants(tournament_id)

        self.assertEqual(len(participants), 1)
        self.assertIn(TournamentParticipant(tournament_id, member_id), participants)

        # Test add participant after tournament was started
        result = await self.dbconn.start_tournament(tournament_id)
        self.assertTrue(result)

        id_ = str(uuid.uuid4())
        result = await self.dbconn.add_participant(tournament_id, id_)
        self.assertFalse(result)

        participant_ids = await self.dbconn.list_participants(tournament_id)
        self.assertNotIn(id_, participant_ids)

    async def test_remove_participant(self):
        tournament_id = await self.dbconn.create_tournament('test_tournament', '123', '456', 3)

        # Create member, add as participant and try to remove (should remove)
        member_id = await self.dbconn.create_member('user_0', 'password_0'.encode())
        await self.dbconn.add_participant(tournament_id, member_id)

        participant_ids = await self.dbconn.list_participants(tournament_id)
        participant_ids = [p.user_id for p in participant_ids]

        self.assertEqual(participant_ids, [member_id])

        result = await self.dbconn.remove_participant(tournament_id, member_id)
        self.assertTrue(result)

        participant_ids = await self.dbconn.list_participants(tournament_id)

        self.assertEqual(participant_ids, [])

        # Re-add the participant, start the tournament and try to remove participant (should not remove)
        await self.dbconn.add_participant(tournament_id, member_id)
        participant_ids = await self.dbconn.list_participants(tournament_id)
        participant_ids = [p.user_id for p in participant_ids]

        self.assertEqual(participant_ids, [member_id])

        await self.dbconn.start_tournament(tournament_id)

        result = await self.dbconn.remove_participant(tournament_id, member_id)
        self.assertFalse(result)

        participant_ids = await self.dbconn.list_participants(tournament_id)
        participant_ids = [p.user_id for p in participant_ids]
        self.assertEqual(participant_ids, [member_id])

        # Test remove nonexistent participant
        result = await self.dbconn.remove_participant(tournament_id, str(uuid.uuid4()))
        self.assertFalse(result)

        participant_ids = await self.dbconn.list_participants(tournament_id)
        participant_ids = [p.user_id for p in participant_ids]
        self.assertEqual(participant_ids, [member_id])

    async def test_start_tournament(self):
        # Test start existing tournament
        tournament_id = await self.dbconn.create_tournament('test_tournament', '123', '456', 3)

        with patch('QRServer.db.connector.datetime') as mock_datetime:
            mock_datetime.now.return_value = datetime(2020, 1, 2, 12, 0, 0, tzinfo=timezone.utc)

            result = await self.dbconn.start_tournament(tournament_id)

        self.assertTrue(result)

        tournament = await self.dbconn.get_tournament(tournament_id)
        self.assertEqual(tournament.started_at, datetime(2020, 1, 2, 12, 0, 0, tzinfo=timezone.utc))

        # Test start non-existent tournament
        result = await self.dbconn.start_tournament(str(uuid.uuid4()))

        self.assertFalse(result)

    async def test_cancel_tournament(self):
        # Test cancel existing tournament
        tournament_id = await self.dbconn.create_tournament('test_tournament', '123', '456', 3)
        tournament = await self.dbconn.get_tournament(tournament_id)
        self.assertIsNone(tournament.cancelled_at)
        self.assertIsNone(tournament.cancelled_reason)
        self.assertIsNone(tournament.cancelled_by_dc_id)
        self.assertFalse(tournament.is_cancelled)

        with patch('QRServer.db.connector.datetime') as mock_datetime:
            mock_datetime.now.return_value = datetime(2020, 1, 3, 12, 0, 0, tzinfo=timezone.utc)
            res = await self.dbconn.cancel_tournament(tournament.tournament_id, 'test cancel', '123')
            self.assertTrue(res)

        tournament = await self.dbconn.get_tournament(tournament_id)
        self.assertTrue(tournament.is_cancelled)
        self.assertEqual(tournament.cancelled_at, datetime(2020, 1, 3, 12, 0, 0, tzinfo=timezone.utc))
        self.assertEqual(tournament.cancelled_reason, 'test cancel')
        self.assertEqual(tournament.cancelled_by_dc_id, '123')

    async def test_cancel_tournament_twice(self):
        # Test cancel existing tournament twice - second one should not modify the tournament
        tournament_id = await self.dbconn.create_tournament('test_tournament', '123', '456', 3)
        tournament = await self.dbconn.get_tournament(tournament_id)
        self.assertIsNone(tournament.cancelled_at)
        self.assertIsNone(tournament.cancelled_reason)
        self.assertIsNone(tournament.cancelled_by_dc_id)
        self.assertFalse(tournament.is_cancelled)

        with patch('QRServer.db.connector.datetime') as mock_datetime:
            mock_datetime.now.return_value = datetime(2020, 1, 3, 12, 0, 0, tzinfo=timezone.utc)
            res = await self.dbconn.cancel_tournament(tournament.tournament_id, 'test cancel', '123')
            self.assertTrue(res)

        res = await self.dbconn.cancel_tournament(tournament.tournament_id, 'test cancel two', '123123')
        self.assertFalse(res)

        tournament = await self.dbconn.get_tournament(tournament_id)
        self.assertTrue(tournament.is_cancelled)
        self.assertEqual(tournament.cancelled_at, datetime(2020, 1, 3, 12, 0, 0, tzinfo=timezone.utc))
        self.assertEqual(tournament.cancelled_reason, 'test cancel')
        self.assertEqual(tournament.cancelled_by_dc_id, '123')

    async def test_get_active_tournament(self):
        tournament = await self.dbconn.get_active_tournament()
        self.assertIsNone(tournament)

        await self.dbconn.create_tournament('test_tournament', '123', '456', 3)
        tournament = await self.dbconn.get_active_tournament()
        self.assertIsNotNone(tournament)
        self.assertEqual(tournament.name, 'test_tournament')

    async def test_duels(self):
        participants_count = 4
        active_until = datetime(2020, 1, 5, 12, 0, 0, tzinfo=timezone.utc)

        tournament_id = await self.dbconn.create_tournament('test_tournament', '123', '456', 3)

        member_ids = []
        for i in range(participants_count):
            member_id = await self.dbconn.create_member(f'user_{i}', f'password_{i}'.encode())
            member_ids.append(member_id)
            await self.dbconn.add_participant(tournament_id, member_id)

        await self.dbconn.add_duel(tournament_id, 0, active_until, member_ids[0], member_ids[1])
        await self.dbconn.add_duel(tournament_id, 1, active_until, member_ids[2], member_ids[3])

        # Test listing duels
        duels = await self.dbconn.list_duels(tournament_id)
        self.assertEqual(len(duels), 2)

        # Test specific duels
        duel_0 = await self.dbconn.get_duel(tournament_id, 0)
        duel_1 = await self.dbconn.get_duel(tournament_id, 1)

        self.assertEqual(duels[0], duel_0)
        self.assertEqual(duels[1], duel_1)

        # Test add existing duel idx
        result = await self.dbconn.add_duel(tournament_id, 0, active_until, member_ids[0], member_ids[1])
        self.assertFalse(result)

        # Test add duel with same users
        result = await self.dbconn.add_duel(tournament_id, 2, active_until, member_ids[0], member_ids[2])
        self.assertTrue(result)

        duels = await self.dbconn.list_duels(tournament_id)
        self.assertEqual(len(duels), 3)

    async def test_update_duel_without_deadline(self):
        active_until = datetime(2020, 1, 5, 12, 0, 0, tzinfo=timezone.utc)
        tournament_id = await self.dbconn.create_tournament('test_tournament', '123', '456', 3)
        member_ids = [await self.dbconn.create_member(f'user_{i}', f'password_{i}'.encode()) for i in range(3)]

        # A duel can be created without a deadline and without users
        self.assertTrue(await self.dbconn.add_duel(tournament_id, 0, None, member_ids[0], None))
        duel = await self.dbconn.get_duel(tournament_id, 0)
        self.assertIsNone(duel.active_until)
        self.assertIsNone(duel.user2_id)
        self.assertEqual((await self.dbconn.list_duels(tournament_id))[0], duel)

        # These can be filled out later - when the previous round ended for ex.
        self.assertTrue(await self.dbconn.update_duel(tournament_id, 0, active_until, member_ids[0], member_ids[1]))
        duel = await self.dbconn.get_duel(tournament_id, 0)
        self.assertEqual(duel.active_until, active_until)
        self.assertEqual(duel.user2_id, member_ids[1])

        # Updating a duel that does not exist changes nothing
        self.assertFalse(await self.dbconn.update_duel(tournament_id, 5, active_until, member_ids[0], member_ids[2]))

    async def test_add_duel_matches(self):
        participants_count = 2
        active_until = datetime(2020, 1, 5, 12, 0, 0, tzinfo=timezone.utc)

        tournament_id = await self.dbconn.create_tournament('test_tournament', '123', '456', 3)

        member_ids = []
        for i in range(participants_count):
            member_id = await self.dbconn.create_member(f'user_{i}', f'password_{i}'.encode())
            member_ids.append(member_id)
            await self.dbconn.add_participant(tournament_id, member_id)

        await self.dbconn.start_tournament(tournament_id)

        result = await self.dbconn.add_duel(tournament_id, 0, active_until, member_ids[0], member_ids[1])
        self.assertTrue(result)

        duel = await self.dbconn.get_duel(tournament_id, 0)

        match = DbMatchReport(
            match_id=str(uuid.uuid4()),
            winner_id=duel.user1_id,
            loser_id=duel.user2_id,
            winner_pieces_left=10,
            loser_pieces_left=0,
            move_counter=255,
            grid_size='standard',
            squadron_size='standard',
            started_at=datetime(2020, 1, 5, 12, 0, 0, tzinfo=timezone.utc),
            finished_at=datetime(2020, 1, 5, 13, 0, 0, tzinfo=timezone.utc),
            is_ranked=True,
            is_void=False,
        )
        await self.dbconn.create_match_and_add_result(match)
        result = await self.dbconn.add_duel_match(tournament_id, 0, match.match_id)

        self.assertTrue(result)

        duel_matches = await self.dbconn.get_duel_matches(tournament_id, 0)
        self.assertEqual(len(duel_matches), 1)
        self.assertEqual(duel_matches[0], match)
        self.assertEqual(type(duel_matches[0].is_ranked), bool)
        self.assertEqual(type(duel_matches[0].is_void), bool)

        match.match_id = str(uuid.uuid4())

        await self.dbconn.create_match_and_add_result(match)
        await self.dbconn.add_duel_match(tournament_id, 0, match.match_id)

        duel_matches = await self.dbconn.get_duel_matches(tournament_id, 0)
        self.assertEqual(len(duel_matches), 2)


class PlayerStatsTest(unittest.IsolatedAsyncioTestCase):
    START = datetime(2020, 1, 1, 12, 0, 0, tzinfo=timezone.utc)

    async def asyncSetUp(self):
        self.conn = DbConnector(':memory:', Config())
        await self.conn.connect()
        self.me = await self._get_or_create_user('me')
        self.rival_user = await self._get_or_create_user('rival')
        self.other_user = await self._get_or_create_user('other')
        self.datetime_helper = self.START

    async def asyncTearDown(self):
        await self.conn.close()

    async def _get_or_create_user(self, name):
        user = await self.conn.authenticate_user(name, b'password', auto_create=True)
        assert user is not None
        return user

    async def _create_match(self, winner, loser, *, moves=20, minutes=10, winner_left=10, loser_left=4,
                            ranked=True, void=False):
        self.datetime_helper += timedelta(hours=1)
        await self.conn.create_match_and_add_result(DbMatchReport(
            match_id=str(uuid.uuid4()),
            winner_id=winner.user_id,
            loser_id=loser.user_id,
            winner_pieces_left=winner_left,
            loser_pieces_left=loser_left,
            move_counter=moves,
            grid_size='standard',
            squadron_size='standard',
            started_at=self.datetime_helper,
            finished_at=self.datetime_helper + timedelta(minutes=minutes),
            is_ranked=ranked,
            is_void=void,
        ))

    async def test_no_matches(self):
        stats = await self.conn.get_player_stats(self.me.user_id)
        self.assertEqual(stats.total_matches, 0)
        self.assertEqual((stats.wins, stats.losses), (0, 0))
        self.assertIsNone(stats.win_rate)
        self.assertIsNone(stats.longest_match_seconds)
        self.assertIsNone(stats.most_moves)
        self.assertIsNone(stats.biggest_win_margin)
        self.assertIsNone(stats.nemesis)

    async def test_totals_and_records(self):
        await self._create_match(self.me, self.rival_user, moves=30, minutes=5, winner_left=12, loser_left=2)
        await self._create_match(self.me, self.other_user, moves=80, minutes=20, winner_left=6, loser_left=5)
        await self._create_match(self.rival_user, self.me, moves=50, minutes=45, winner_left=9, loser_left=0)
        await self._create_match(self.other_user, self.rival_user)  # not mine

        stats = await self.conn.get_player_stats(self.me.user_id)
        self.assertEqual(stats.total_matches, 3)
        self.assertEqual((stats.wins, stats.losses), (2, 1))
        self.assertAlmostEqual(stats.win_rate, 2 / 3)
        self.assertEqual(stats.longest_match_seconds, 45 * 60)
        self.assertEqual(stats.most_moves, 80)
        self.assertEqual(stats.biggest_win_margin, 10)

    async def test_biggest_win_margin_ignores_losses(self):
        await self._create_match(self.rival_user, self.me, winner_left=20, loser_left=0)
        stats = await self.conn.get_player_stats(self.me.user_id)
        self.assertIsNone(stats.biggest_win_margin)

    async def test_unranked_and_void_matches_are_not_counted(self):
        await self._create_match(self.me, self.rival_user, ranked=False, moves=999)
        await self._create_match(self.me, self.rival_user, void=True, moves=998)
        await self._create_match(self.me, self.rival_user, moves=10)

        stats = await self.conn.get_player_stats(self.me.user_id)
        self.assertEqual(stats.total_matches, 1)
        self.assertEqual(stats.most_moves, 10)

    async def test_unfinished_matches_are_not_counted(self):
        await self.conn.create_match(str(uuid.uuid4()), self.START, self.me.user_id, self.rival_user.user_id, True)
        stats = await self.conn.get_player_stats(self.me.user_id)
        self.assertEqual(stats.total_matches, 0)

    async def test_nemesis_needs_enough_losses(self):
        for _ in range(4):
            await self._create_match(self.rival_user, self.me)
        self.assertIsNone((await self.conn.get_player_stats(self.me.user_id)).nemesis)

        await self._create_match(self.rival_user, self.me)
        nemesis = (await self.conn.get_player_stats(self.me.user_id)).nemesis
        self.assertIsNotNone(nemesis)
        self.assertEqual((nemesis.username, nemesis.losses), ('rival', 5))

    async def test_nemesis_is_the_one_with_most_wins(self):
        for _ in range(5):
            await self._create_match(self.rival_user, self.me)
        for _ in range(6):
            await self._create_match(self.other_user, self.me)
        nemesis = (await self.conn.get_player_stats(self.me.user_id)).nemesis
        self.assertEqual((nemesis.username, nemesis.losses), ('other', 6))

    async def test_nemesis_tie_goes_to_most_recent_winner(self):
        for _ in range(5):
            await self._create_match(self.rival_user, self.me)
        for _ in range(5):
            await self._create_match(self.other_user, self.me)
        self.assertEqual((await self.conn.get_player_stats(self.me.user_id)).nemesis.username, 'other')
        await self._create_match(self.rival_user, self.me)
        self.assertEqual((await self.conn.get_player_stats(self.me.user_id)).nemesis.username, 'rival')

    async def test_nemesis_ignores_unranked_void_and_own_wins(self):
        for _ in range(5):
            await self._create_match(self.rival_user, self.me, ranked=False)
            await self._create_match(self.rival_user, self.me, void=True)
            await self._create_match(self.me, self.rival_user)
        self.assertIsNone((await self.conn.get_player_stats(self.me.user_id)).nemesis)

    async def test_nemesis_skips_banned_players(self):
        for _ in range(7):
            await self._create_match(self.rival_user, self.me)
        for _ in range(5):
            await self._create_match(self.other_user, self.me)
        await self.conn.ban_user(self.rival_user.user_id, '1', 'cheating')
        nemesis = (await self.conn.get_player_stats(self.me.user_id)).nemesis
        self.assertEqual(nemesis.username, 'other')
