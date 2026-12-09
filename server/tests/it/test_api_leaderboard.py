import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from QRServer.db.models import DbMatchReport

from . import QuadradiusIntegrationTestCase

PASSWORD = 'ff585d509bf09ce1d2ff5d4226b7dacb'


class ApiLeaderboardIT(QuadradiusIntegrationTestCase):
    async def itSetUpConfig(self, config):
        config.set('api.enabled', True)
        config.set('auth.auto_register', True)

    async def _login(self, api_client, username):
        await self.connector.authenticate_user(username, PASSWORD.encode(), auto_create=True)
        data = {'username': username, 'password': PASSWORD, 'grant_type': 'password'}
        async with api_client.post('/api/oauth/token', json=data) as r:
            self.assertEqual(r.status, 200)
            return {'Authorization': f'Bearer {(await r.json())["access_token"]}'}

    async def _match(self, winner_id, loser_id, finished_at=None):
        finished_at = finished_at or datetime.now(timezone.utc)
        await self.connector.create_match_and_add_result(DbMatchReport(
            match_id=str(uuid.uuid4()),
            winner_id=winner_id,
            loser_id=loser_id,
            winner_pieces_left=10,
            loser_pieces_left=4,
            move_counter=20,
            grid_size='standard',
            squadron_size='standard',
            started_at=finished_at - timedelta(minutes=10),
            finished_at=finished_at,
            is_ranked=True,
            is_void=False,
        ))

    async def test_requires_authentication(self):
        api_client = await self.new_api_client('v1')
        async with api_client.get('/api/v1/leaderboard') as r:
            self.assertEqual(r.status, 401)

    async def test_empty_leaderboard(self):
        api_client = await self.new_api_client('v1')
        headers = await self._login(api_client, 'PlayerA')

        async with api_client.get('/api/v1/leaderboard', headers=headers) as r:
            self.assertEqual(r.status, 200)
            body = await r.json()

        now = datetime.now(timezone.utc)
        self.assertEqual(body, {'leaderboard': {'year': now.year, 'month': now.month, 'entries': []}})

    async def test_entries_are_ordered_best_first_with_positions(self):
        api_client = await self.new_api_client('v1')
        headers = await self._login(api_client, 'PlayerA')
        player_a = await self.connector.get_user_by_username('PlayerA')
        player_b = await self.connector.authenticate_user('Player B', PASSWORD.encode(), auto_create=True)
        await self._match(player_b.user_id, player_a.user_id)

        async with api_client.get('/api/v1/leaderboard', headers=headers) as r:
            self.assertEqual(r.status, 200)
            body = await r.json()

        entries = body['leaderboard']['entries']
        self.assertEqual([(e['position'], e['username']) for e in entries], [(1, 'Player B'), (2, 'PlayerA')])
        self.assertGreater(entries[0]['rating'], entries[1]['rating'])

    async def test_matches_from_other_months_are_not_included(self):
        api_client = await self.new_api_client('v1')
        headers = await self._login(api_client, 'PlayerA')
        player_a = await self.connector.get_user_by_username('PlayerA')
        player_b = await self.connector.authenticate_user('Player B', PASSWORD.encode(), auto_create=True)
        await self._match(player_b.user_id, player_a.user_id, finished_at=datetime(2020, 1, 1, tzinfo=timezone.utc))

        async with api_client.get('/api/v1/leaderboard', headers=headers) as r:
            body = await r.json()

        self.assertEqual(body['leaderboard']['entries'], [])

    async def test_response_is_served_from_cache(self):
        api_client = await self.new_api_client('v1')
        headers = await self._login(api_client, 'PlayerA')
        player_a = await self.connector.get_user_by_username('PlayerA')
        player_b = await self.connector.authenticate_user('Player B', PASSWORD.encode(), auto_create=True)
        async with api_client.get('/api/v1/leaderboard', headers=headers) as r:
            self.assertEqual((await r.json())['leaderboard']['entries'], [])

        await self._match(player_b.user_id, player_a.user_id)

        async with api_client.get('/api/v1/leaderboard', headers=headers) as r:
            self.assertEqual((await r.json())['leaderboard']['entries'], [])

    async def test_cache_expires(self):
        api_client = await self.new_api_client('v1')
        headers = await self._login(api_client, 'PlayerA')
        player_a = await self.connector.get_user_by_username('PlayerA')
        player_b = await self.connector.authenticate_user('Player B', PASSWORD.encode(), auto_create=True)
        async with api_client.get('/api/v1/leaderboard', headers=headers) as r:
            self.assertEqual((await r.json())['leaderboard']['entries'], [])
        await self._match(player_b.user_id, player_a.user_id)

        with patch('QRServer.common.utils.cache._clock', return_value=10 ** 9):
            async with api_client.get('/api/v1/leaderboard', headers=headers) as r:
                body = await r.json()

        self.assertEqual(len(body['leaderboard']['entries']), 2)

    async def test_cache_headers(self):
        api_client = await self.new_api_client('v1')
        headers = await self._login(api_client, 'PlayerA')

        async with api_client.get('/api/v1/leaderboard', headers=headers) as r:
            self.assertEqual(r.headers['Cache-Control'], 'private, max-age=600')
            self.assertEqual(r.headers['Vary'], 'Authorization')
