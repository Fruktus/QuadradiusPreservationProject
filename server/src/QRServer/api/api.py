import asyncio
import base64
from datetime import datetime, timezone
from enum import Enum
import logging
from urllib.parse import quote

from QRServer.achievements import Challenge, CHALLENGES
from QRServer.achievements.progress_view import build_challenge_views
from QRServer.api.auth import authenticated, decode_token, make_access_token, make_refresh_token
from QRServer.common.utils import utils
from QRServer.common.utils.cache import ttl_cache
from QRServer.config import Config
from QRServer.db.connector import DbConnector, timestamp_to_datetime
from QRServer.db.models import DbUser, MatchInvite, Tournament, TournamentDuel, TournamentMatch
from QRServer.game.gameserver import GameServer
from QRServer.lobby.lobbyserver import LobbyServer
from aiohttp import web

log = logging.getLogger('qr.api')

# How long a player profile is served from memory
PROFILE_CACHE_TTL_SEC = 10 * 60  # 10 minutes

# How long the leaderboard is served from memory
LEADERBOARD_CACHE_TTL_SEC = 10 * 60  # 10 minutes

# How long a single achievement definition is cached by browser
ACHIEVEMENT_MAX_AGE_SEC = 7 * 24 * 3600  # 7 days

_routes = web.RouteTableDef()


class HttpMethod(str, Enum):
    GET = "GET"
    POST = "POST"


class ApiServer:
    app: web.Application
    runner: web.AppRunner
    site: web.TCPSite
    config: Config
    connector: DbConnector
    lobby_server: LobbyServer
    game_server: GameServer

    def __init__(self, config: Config, connector: DbConnector, lobby_server: LobbyServer, game_server: GameServer):
        self.config = config
        self.connector = connector
        self.app = web.Application()
        self.lobby_server = lobby_server
        self.game_server = game_server
        self.challenges: list[Challenge] = [c() for c in CHALLENGES]
        self.runner = web.AppRunner(self.app)
        self.origin = self.config.origin.get()
        self.api_token_secret = self.config.api_token_secret.get()
        self.api_access_token_lifetime_sec = self.config.api_access_token_lifetime_sec.get()
        self.api_refresh_token_lifetime_sec = self.config.api_refresh_token_lifetime_sec.get()

    def api_socks(self):
        if self.site:
            return self.site._server.sockets
        else:
            return None

    async def run(self):
        self._add_routes()

        await self.runner.setup()

        host = self.config.address.get()
        port = self.config.api_port.get()
        log.info(f'Serving API on {host}:{port}')
        self.site = web.TCPSite(self.runner, host, port)
        await self.site.start()

        try:
            while True:
                await asyncio.sleep(3600)
        finally:
            await self.runner.cleanup()

    def _add_routes(self):
        self.app.add_routes([
            web.get('/api/v1/game/stats', self._v1_game_stats),
            web.get('/api/v1/health', self._v1_health),
            web.get('/api/v1/lobby/stats', self._v1_lobby_stats),

            # Tournaments
            web.get('/api/v1/tournaments/{id}', self._v1_tournaments),
            web.get('/api/v1/tournaments/{id}/duels', self._v1_tournament_duels),
            web.get('/api/v1/tournaments/{id}/matches', self._v1_tournament_matches),
            web.get('/api/v1/tournaments/{id}/users', self._v1_tournament_users),

            # Players
            web.get('/api/v1/players/{username}', self._v1_player_profile),
            web.get('/api/v1/players/{username}/progress', self._v1_player_progress),

            # Leaderboard
            web.get('/api/v1/leaderboard', self._v1_leaderboard),

            # Achievements (there is deliberately no endpoint listing all of them)
            web.get('/api/v1/achievements/{key}', self._v1_achievement),

            # Invites
            web.get('/api/v1/invites/{id}/make-params', self._v1_invites_make_params),

            # OAuth2
            web.get('/.well-known/openid-configuration', self._wellknown_openid_config),
            web.post('/api/oauth/token', self._oauth_token),
            web.get('/api/oauth/userinfo', self._oauth_userinfo),
        ])

    async def _v1_game_stats(self, _request: web.Request) -> web.Response:
        player_count = self.game_server.get_player_count()
        return web.json_response({
            'player_count': player_count,
        })

    async def _v1_health(self, _request: web.Request) -> web.Response:
        return web.json_response({})

    async def _v1_lobby_stats(self, _request: web.Request):
        player_count = self.lobby_server.get_player_count()
        return web.json_response({
            'player_count': player_count,
        })

    async def _v1_tournament_users(self, request) -> web.Response:
        tournament_id = request.match_info['id']
        users: list[DbUser] | None = await self.connector.list_tournament_users(tournament_id)

        if users is None:
            return web.json_response(data=None, status=404)

        users_view: list[object] = []

        for user in users:
            users_view.append({
                'id': user.user_id,
                'username': user.username,
            })
        return web.json_response(data={'users': users_view}, status=200)

    async def _v1_tournaments(self, request) -> web.Response:
        tournament_id = request.match_info['id']
        tournament: Tournament | None = await self.connector.get_tournament(tournament_id)
        if not tournament:
            return web.json_response(data=None, status=404)

        tournament_view = {
            'id': tournament.tournament_id,
            'name': tournament.name,
            'required_matches_per_duel': tournament.required_matches_per_duel,
            'created_at': tournament.created_at.isoformat(),
            'started_at': tournament.started_at.isoformat() if tournament.started_at else None,
            'finished_at': tournament.finished_at.isoformat() if tournament.finished_at else None,
        }
        return web.json_response(data={'tournament': tournament_view}, status=200)

    async def _v1_tournament_duels(self, request) -> web.Response:
        tournament_id = request.match_info['id']
        duels: list[TournamentDuel] | None = await self.connector.list_duels(tournament_id)

        if duels is None:
            return web.json_response(data=None, status=404)

        duels_view: list[object] = []
        for duel in duels:
            duels_view.append({
                'idx': duel.duel_idx,
                'active_until': duel.active_until.isoformat() if duel.active_until else None,
                'user1_id': duel.user1_id,
                'user2_id': duel.user2_id,
            })

        return web.json_response(data={'duels': duels_view}, status=200)

    async def _v1_tournament_matches(self, request) -> web.Response:
        tournament_id = request.match_info['id']
        tournament_matches: list[TournamentMatch] | None = await self.connector.list_tournament_matches(tournament_id)

        if tournament_matches is None:
            return web.json_response(data=None, status=404)

        tournament_matches_view: list[object] = []
        for tournament_match in tournament_matches:
            tournament_matches_view.append({
                'duel_idx': tournament_match.duel_idx,
                'match': {
                    'id': tournament_match.match.match_id,
                    'winner_id': tournament_match.match.winner_id,
                    'loser_id': tournament_match.match.loser_id,
                    'winner_pieces_left': tournament_match.match.winner_pieces_left,
                    'loser_pieces_left': tournament_match.match.loser_pieces_left,
                    'started_at': tournament_match.match.started_at.isoformat(),
                    'finished_at': tournament_match.match.finished_at.isoformat(),
                    'is_ranked': tournament_match.match.is_ranked,
                    'is_void': tournament_match.match.is_void,
                },
            })

        return web.json_response(data={'tournament_matches': tournament_matches_view}, status=200)

    @authenticated
    async def _v1_player_profile(self, request: web.Request, _user: DbUser) -> web.Response:
        # We want to auth first, then cache, hence no decorator here
        status, body = await self._player_profile(request.match_info['username'])
        if status != 200:
            return web.json_response(body, status=status)

        return web.json_response(
            body,
            status=200,
            headers={
                # private so only the user's browser may cache the response (and not intermediaries)
                'Cache-Control': f'private, max-age={PROFILE_CACHE_TTL_SEC}',
                'Vary': 'Authorization',
            },
        )

    @ttl_cache(ttl=PROFILE_CACHE_TTL_SEC, maxsize=1000)
    async def _player_profile(self, username: str) -> tuple[int, dict]:
        player: DbUser | None = await self.connector.get_user_by_username(username)
        if player is None or player.is_guest or player.is_banned:
            return 404, {'error': 'this player does not exist', 'error_code': 'player_not_found'}

        stats = await self.connector.get_player_stats(player.user_id)
        trophies = await self.connector.get_user_trophies(player.user_id)
        achievements = await self.connector.get_user_achievements(player.user_id)

        created_at = timestamp_to_datetime(player.created_at)  # type: ignore[arg-type]
        return 200, {
            'player': {
                'username': player.username,
                'member_since': created_at.isoformat() if created_at else None,
            },
            'stats': {
                'total_matches': stats.total_matches,
                'wins': stats.wins,
                'losses': stats.losses,
                'win_rate': stats.win_rate,
                'longest_match_seconds': stats.longest_match_seconds,
                'most_moves': stats.most_moves,
                'biggest_win_margin': stats.biggest_win_margin,
                'nemesis': {
                    'username': stats.nemesis.username,
                    'losses': stats.nemesis.losses,
                } if stats.nemesis else None,
            },
            'trophies': [
                {
                    'id': trophy.trophy_id,
                    'name': trophy.name,
                    'awarded_at': trophy.awarded_at.isoformat() if trophy.awarded_at else None,
                    'image': 'data:image/svg+xml;base64,' + base64.b64encode(trophy.svg).decode('ascii'),
                }
                for trophy in sorted(trophies, key=lambda t: t.awarded_at or datetime.min.replace(tzinfo=timezone.utc))
            ],
            # Newest first
            'achievements': [
                {
                    'key': achievement.achievement_key,
                    'awarded_at': achievement.awarded_at.isoformat(),
                }
                for achievement in achievements
            ],
        }

    @authenticated
    async def _v1_leaderboard(self, _request: web.Request, _user: DbUser) -> web.Response:
        now = datetime.now(timezone.utc)
        return web.json_response(
            await self._leaderboard(now.year, now.month),
            status=200,
            headers={
                'Cache-Control': f'private, max-age={LEADERBOARD_CACHE_TTL_SEC}',
                'Vary': 'Authorization',
            },
        )

    @ttl_cache(ttl=LEADERBOARD_CACHE_TTL_SEC, maxsize=2)
    async def _leaderboard(self, year: int, month: int) -> dict:
        start_date, end_date = utils.make_month_dates(month, year)
        ranking = await self.connector.get_ranking(
            start_date=start_date,
            end_date=end_date,
            ranked_only=self.config.leaderboards_ranked_only.get(),
            include_void=self.config.leaderboards_include_void.get(),
        )
        leaderboard_view = {
            'year': year,
            'month': month,
            # get_ranking already returns the entries ordered, best first
            'entries': [
                {
                    'position': position,
                    'username': entry.username,
                    'rating': entry.rating,
                }
                for position, entry in enumerate(ranking, start=1)
            ],
        }
        return {'leaderboard': leaderboard_view}

    @authenticated
    async def _v1_player_progress(self, request: web.Request, user: DbUser) -> web.Response:
        # Progress is private.
        # Usernames are case-sensitive.
        if request.match_info['username'] != user.username:
            return web.json_response(
                {'error': 'progress is only visible to its owner', 'error_code': 'progress_forbidden'},
                status=403,
            )

        challenges = await self._player_progress(user.user_id)
        return web.json_response(
            {'challenge_progresses': challenges},
            status=200,
            headers={
                'Cache-Control': f'private, max-age={PROFILE_CACHE_TTL_SEC}',
                'Vary': 'Authorization',
            },
        )

    @ttl_cache(ttl=PROFILE_CACHE_TTL_SEC, maxsize=1000)
    async def _player_progress(self, user_id: str) -> list[dict]:
        rows = await self.connector.get_user_challenge_progress(user_id)
        views = build_challenge_views(self.challenges, rows, datetime.now(timezone.utc))
        return [
            {
                'key': view.key,
                'name': view.name,
                'status': view.status.value,
                'summary': view.summary,
                'completed_at': view.completed_at.isoformat() if view.completed_at else None,
                'expires_at': view.expires_at.isoformat() if view.expires_at else None,
            }
            for view in views
        ]

    @authenticated
    async def _v1_achievement(self, request: web.Request, _user: DbUser) -> web.Response:
        achievement_key = request.match_info['key']
        achievement = await self.connector.get_achievement(achievement_key)

        if achievement is None:
            return web.json_response({
                'error': 'this achievement does not exist', 'error_code': 'achievement_not_found'},
                status=404,
                headers={
                    'Cache-Control': f'private, max-age={3600 * 24}',  # Cache for a day
            })

        achievement_view = {
            'key': achievement.key,
            'name': achievement.name,
            'description': achievement.description,
            # data: URI of an SVG, or None if not yet uploaded
            'image': 'data:image/svg+xml;base64,' + base64.b64encode(achievement.svg).decode('ascii')
            if achievement.svg else None,
        }

        max_age = ACHIEVEMENT_MAX_AGE_SEC if achievement.svg else 3600 * 24

        return web.json_response(
            {'achievement': achievement_view},
            status=200,
            headers={
                'Cache-Control': f'private, max-age={max_age}',
            },
        )

    @authenticated
    async def _v1_invites_make_params(self, request, user: DbUser) -> web.Response:
        invite_id = request.match_info['id']
        match_invite: MatchInvite | None = await self.connector.get_match_invite(invite_id)
        if not match_invite:
            return web.json_response(
                data={'error': 'this invite does not exist', 'error_code': 'invite_not_found'}, status=404)

        if not match_invite.is_active:
            return web.json_response({'error': 'this invite has expired', 'error_code': 'invite_expired'}, status=410)

        if match_invite.is_used:
            return web.json_response({'error': 'this invite was already used', 'error_code': 'invite_used'}, status=410)

        challenger: DbUser | None = await self.connector.get_user(match_invite.challenger_id)
        challenged: DbUser | None = await self.connector.get_user(match_invite.challenged_id)
        if not (challenger and challenged):
            return web.json_response({'error': 'one or more users do not exist'}, status=400)

        if challenger.user_id == user.user_id:
            my_name = challenger.username
            my_authentication = match_invite.challenger_auth
            opponent_name = challenged.username
            opponent_authentication = match_invite.challenged_auth
            my_pass = match_invite.challenger_tmp_pass
        elif challenged.user_id == user.user_id:
            my_name = challenged.username
            my_authentication = match_invite.challenged_auth
            opponent_name = challenger.username
            opponent_authentication = match_invite.challenger_auth
            my_pass = match_invite.challenged_tmp_pass
        else:
            log.warning(f'user {user.username} tried joining invite {invite_id}')
            return web.json_response(
                data={
                    'error': 'this user does not belong to this invite',
                    'error_code': 'invite_wrong_user',
                },
                status=403,
            )

        return web.json_response({
            'params': f'myName={quote(my_name)}&myAuthentication={my_authentication}'
                      f'&opponentName={quote(opponent_name)}&opponentAuthentication={opponent_authentication}'
                      f'&myPass={my_pass}'
            },
            status=200,
            headers={
                'Cache-Control': 'no-store, no-cache, must-revalidate',
                'Pragma': 'no-cache',
                'Expires': '0',
            },
        )

    async def _wellknown_openid_config(self, request: web.Request) -> web.Response:
        """Endpoint for oidc client autodiscovery"""
        base = f'{self.origin}'
        return web.json_response({
            'issuer': base,
            'token_endpoint': f'{base}/api/oauth/token',
            'userinfo_endpoint': f'{base}/api/oauth/userinfo',
            'response_types_supported': ['token'],
            'grant_types_supported': ['password', 'refresh_token'],
            'token_endpoint_auth_methods_supported': ['none'],
        })

    async def _oauth_token(self, request: web.Request) -> web.Response:
        content_type = request.content_type

        if 'application/json' in content_type:
            # json sent when using raw requests
            try:
                body = await request.json()
            except Exception:
                return web.json_response({'error': 'invalid_request'}, status=400)
        elif 'application/x-www-form-urlencoded' in content_type:
            # form-encoded, which is what oidc-client-ts sends
            body = await request.post()
        else:
            return web.json_response({'error': 'unsupported_media_type'}, status=400)

        if not body:
            return web.json_response({'error': 'invalid_request'}, status=400)

        grant_type = body.get('grant_type')

        match grant_type:
            case 'password':
                username = body.get('username') or ''
                password = body.get('password') or ''
                return await self._oauth_password_grant(username, password)

            case 'refresh_token':
                refresh_token = body.get('refresh_token') or ''
                return await self._oauth_refresh_token_grant(refresh_token)
            case _: return web.json_response({'error': 'unsupported_grant_type'}, status=400)

    async def _oauth_password_grant(self, username: str, password: str) -> web.Response:
        """password is expected in swf format, provided by frontend"""
        if not username or not password:
            return web.json_response({'error': 'invalid_request'}, status=400)
        if username.lower().endswith(' guest'):
            return web.json_response({'error': 'invalid_grant'}, status=401)

        user: DbUser | None = await self.connector.authenticate_user(
            username=username,
            password=password.encode()
        )
        if user is None:
            return web.json_response({'error': 'invalid_grant'}, status=401)

        access = make_access_token(
            self.api_token_secret,
            user.user_id,
            user.username,
            self.api_access_token_lifetime_sec,
        )
        refresh = make_refresh_token(
            self.api_token_secret,
            user.user_id,
            self.api_refresh_token_lifetime_sec
        )

        return web.json_response({
            'access_token': access,
            'refresh_token': refresh,
            'token_type': 'Bearer',
            'expires_in': self.api_access_token_lifetime_sec,
        })

    async def _oauth_refresh_token_grant(self, refresh_token: str) -> web.Response:
        if not refresh_token:
            return web.json_response({'error': 'invalid_request'}, status=400)

        try:
            claims = decode_token(self.api_token_secret, refresh_token)
        except Exception:
            return web.json_response({'error': 'invalid_grant'}, status=401)

        if claims.get('type') != 'refresh':
            return web.json_response({'error': 'invalid_grant'}, status=401)

        user: DbUser | None = await self.connector.get_user(claims['sub'])
        if user is None:
            return web.json_response({'error': 'invalid_grant'}, status=401)

        access = make_access_token(
            self.api_token_secret,
            user.user_id,
            user.username,
            self.api_access_token_lifetime_sec,
        )
        return web.json_response({
            'access_token': access,
            'token_type': 'Bearer',
            'expires_in': self.api_access_token_lifetime_sec,
        })

    @authenticated
    async def _oauth_userinfo(self, _request: web.Request, user: DbUser) -> web.Response:
        """oidc userinfo endpoint. Provides extra user data, which is accessible from UserManager in web, like username.
        Only called after successful login."""
        return web.json_response({
            'sub': user.user_id,
            'username': user.username,
        })
