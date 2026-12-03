from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from QRServer.achievements.challenge import Challenge

from . import QuadradiusIntegrationTestCase

PASSWORD = 'ff585d509bf09ce1d2ff5d4226b7dacb'


class ApiChallenge(Challenge):
    reward_key = 'reward'

    def __init__(self, key, display_name, expires_at=None):
        self.key = key
        self.display_name = display_name
        self.expires_at = expires_at

    def pretty_print_progress(self, progress):
        return f'Done: {progress}'


class ApiPlayerProgressIT(QuadradiusIntegrationTestCase):
    async def itSetUpConfig(self, config):
        config.set('api.enabled', True)
        config.set('auth.auto_register', True)

    async def _login(self, api_client, username):
        await self.connector.authenticate_user(username, PASSWORD.encode(), auto_create=True)
        data = {'username': username, 'password': PASSWORD, 'grant_type': 'password'}
        async with api_client.post('/api/oauth/token', json=data) as r:
            self.assertEqual(r.status, 200)
            return {'Authorization': f'Bearer {(await r.json())["access_token"]}'}

    def _use_challenges(self, *challenges):
        # the real ones are tied to their events, the tests need to control what exists
        api_server = self.server._api_server
        patcher = patch.object(api_server, 'challenges', list(challenges))
        patcher.start()
        self.addCleanup(patcher.stop)

    async def test_requires_authentication(self):
        api_client = await self.new_api_client('v1')
        async with api_client.get('/api/v1/players/PlayerA/progress') as r:
            self.assertEqual(r.status, 401)

    async def test_other_players_progress_is_forbidden(self):
        api_client = await self.new_api_client('v1')
        headers = await self._login(api_client, 'PlayerA')
        player_b = await self.connector.authenticate_user('PlayerB', PASSWORD.encode(), auto_create=True)
        self._use_challenges(ApiChallenge('c', 'Challenge'))
        await self.connector.save_challenge_progress(player_b.user_id, 'c', '5')

        for name in ('PlayerB', 'Nobody'):
            async with api_client.get(f'/api/v1/players/{name}/progress', headers=headers) as r:
                self.assertEqual(r.status, 403, name)
                body = await r.json()
                self.assertEqual(body['error_code'], 'progress_forbidden')
                self.assertNotIn('challenge_progresses', body)

    async def test_usernames_are_case_sensitive(self):
        api_client = await self.new_api_client('v1')
        headers = await self._login(api_client, 'Player A')
        await self._login(api_client, 'player a')  # a different account
        self._use_challenges(ApiChallenge('c', 'Challenge'))

        async with api_client.get('/api/v1/players/Player%20A/progress', headers=headers) as r:
            self.assertEqual(r.status, 200)

        for name in ('player%20a', 'PLAYER%20A'):
            async with api_client.get(f'/api/v1/players/{name}/progress', headers=headers) as r:
                self.assertEqual(r.status, 403, name)

    async def test_progress_of_a_fresh_player(self):
        api_client = await self.new_api_client('v1')
        headers = await self._login(api_client, 'PlayerA')
        self._use_challenges(ApiChallenge('c', 'Challenge'))

        async with api_client.get('/api/v1/players/PlayerA/progress', headers=headers) as r:
            self.assertEqual(r.status, 200)
            self.assertEqual(r.headers['Cache-Control'], 'private, max-age=600')
            self.assertEqual(r.headers['Vary'], 'Authorization')
            body = await r.json()

        self.assertEqual(body, {'challenge_progresses': []})

    async def test_progress_lists_states_and_only_own_progress(self):
        api_client = await self.new_api_client('v1')
        headers = await self._login(api_client, 'PlayerA')
        player_a = await self.connector.get_user_by_username('PlayerA')
        player_b = await self.connector.authenticate_user('PlayerB', PASSWORD.encode(), auto_create=True)

        now = datetime.now(timezone.utc).replace(microsecond=0)
        ends = now + timedelta(days=3)
        gone = now - timedelta(days=3)

        self._use_challenges(
            ApiChallenge('open', 'Open'),
            ApiChallenge('going', 'Going', expires_at=ends),
            ApiChallenge('done', 'Done'),
            ApiChallenge('late', 'Late', expires_at=gone),
            ApiChallenge('missed', 'Missed', expires_at=gone),
        )

        await self.connector.save_challenge_progress(player_a.user_id, 'going', '4', expires_at=ends)
        await self.connector.save_challenge_progress(player_a.user_id, 'done', '9', completed_at=now)
        await self.connector.save_challenge_progress(player_a.user_id, 'late', '1', expires_at=gone)
        await self.connector.save_challenge_progress(player_b.user_id, 'open', '7')

        async with api_client.get('/api/v1/players/PlayerA/progress', headers=headers) as r:
            self.assertEqual(r.status, 200)
            body = await r.json()

        # Only PlayerA's started challenges are listed.
        # Unstarted challenges and other players' progress are excluded.
        self.assertEqual(body['challenge_progresses'], [
            {'key': 'going', 'name': 'Going', 'status': 'in_progress', 'summary': 'Done: 4',
             'completed_at': None, 'expires_at': ends.isoformat()},
            {'key': 'done', 'name': 'Done', 'status': 'completed', 'summary': 'Done: 9',
             'completed_at': now.isoformat(), 'expires_at': None},
            {'key': 'late', 'name': 'Late', 'status': 'expired', 'summary': 'Done: 1',
             'completed_at': None, 'expires_at': gone.isoformat()},
        ])

    async def test_progress_is_cached_per_player(self):
        api_client = await self.new_api_client('v1')
        headers_a = await self._login(api_client, 'PlayerA')
        headers_b = await self._login(api_client, 'PlayerB')
        player_a = await self.connector.get_user_by_username('PlayerA')

        self._use_challenges(ApiChallenge('c', 'Challenge'))

        now = [1000.0]
        with patch('QRServer.common.utils.cache._clock', lambda: now[0]):
            async with api_client.get('/api/v1/players/PlayerA/progress', headers=headers_a) as r:
                self.assertEqual(
                    (await r.json())['challenge_progresses'],
                    [],
                )

            await self.connector.save_challenge_progress(player_a.user_id, 'c', '1')

            now[0] += 599
            async with api_client.get('/api/v1/players/PlayerA/progress', headers=headers_a) as r:
                # Still cached: progress has not appeared yet.
                self.assertEqual(
                    (await r.json())['challenge_progresses'],
                    [],
                )

            # PlayerB must not receive PlayerA's cached progress.
            async with api_client.get('/api/v1/players/PlayerB/progress', headers=headers_b) as r:
                self.assertEqual(
                    (await r.json())['challenge_progresses'],
                    [],
                )

            now[0] += 2
            async with api_client.get('/api/v1/players/PlayerA/progress', headers=headers_a) as r:
                body = await r.json()

                self.assertEqual(
                    body['challenge_progresses'],
                    [{
                        'key': 'c',
                        'name': 'Challenge',
                        'status': 'in_progress',
                        'summary': 'Done: 1',
                        'completed_at': None,
                        'expires_at': None,
                    }],
                )

    async def test_cached_progress_does_not_touch_the_database(self):
        api_client = await self.new_api_client('v1')
        headers = await self._login(api_client, 'PlayerA')
        self._use_challenges(ApiChallenge('c', 'Challenge'))

        with patch('QRServer.common.utils.cache._clock', lambda: 1000.0), \
                patch.object(self.connector, 'get_user_challenge_progress',
                             wraps=self.connector.get_user_challenge_progress) as query:
            for _ in range(5):
                async with api_client.get('/api/v1/players/PlayerA/progress', headers=headers) as r:
                    self.assertEqual(r.status, 200)
            self.assertEqual(query.call_count, 1)
