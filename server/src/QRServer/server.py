import asyncio
import logging
import signal
from asyncio import Task, Server, CancelledError
from typing import Coroutine
import ipaddress
from proxyprotocol.detect import ProxyProtocolDetect
from proxyprotocol.reader import ProxyProtocolReader

from QRServer.api.api import ApiServer
from QRServer.common.clienthandler import ClientHandler
from QRServer.config import Config
from QRServer.db.connector import create_connector, DbConnector
from QRServer.discord import logger as discord_logger
from QRServer.discord.bot import DiscordBot
from QRServer.game.gameclient import GameClientHandler
from QRServer.game.gameserver import GameServer
from QRServer.lobby.lobbyclient import LobbyClientHandler
from QRServer.lobby.lobbyserver import LobbyServer
from QRServer.scheduler.scheduler import Scheduler
from QRServer.achievements.challenges.winter_2026 import WinterFinalizeTask
from QRServer.scheduler.tasks import MonthlyLeaderboardTask, EventEmbedTask

log = logging.getLogger('qr.server')


class QRServer:
    config: Config
    connector: DbConnector | None
    _tasks: list[Task]

    # servers
    _lobby_sock_server: Server
    _game_sock_server: Server
    _game_server: GameServer
    _lobby_server: LobbyServer
    _api_server: ApiServer | None

    # events
    _lobby_ready: asyncio.Event
    _game_ready: asyncio.Event
    _server_stopped: asyncio.Event

    _scheduler: Scheduler

    # extensions
    _discord_bot: DiscordBot | None

    def __init__(self, config):
        self.config = config
        self.connector = None
        self.loop = asyncio.get_event_loop()
        self._tasks = []
        self._lobby_ready = asyncio.Event()
        self._game_ready = asyncio.Event()
        self._lobby_port = None
        self._game_port = None
        self._server_stopped = asyncio.Event()
        self._api_server = None
        self._discord_bot = None

    @property
    def tasks(self):
        return self._tasks

    @property
    def lobby_socks(self):
        return self._lobby_sock_server.sockets

    @property
    def game_socks(self):
        return self._game_sock_server.sockets

    @property
    def api_socks(self):
        if self._api_server:
            return self._api_server.api_socks()
        else:
            return None

    @property
    def game_server(self):
        return self._game_server

    @property
    def lobby_server(self):
        return self._lobby_server

    @property
    def scheduler(self):
        return self._scheduler

    async def start(self):
        try:
            self.loop.add_signal_handler(signal.SIGINT, self.stop_sync)
            self.loop.add_signal_handler(signal.SIGTERM, self.stop_sync)
        except NotImplementedError:
            # Windows
            signal.signal(signal.SIGINT, self.stop_sync)
            signal.signal(signal.SIGTERM, self.stop_sync)

        await self.setup_connector()
        await self.start_tasks()
        await asyncio.gather(
            self._lobby_ready.wait(),
            self._game_ready.wait())

    async def run(self):
        await self.start()
        await self._server_stopped.wait()

    async def setup_connector(self):
        self.connector = await create_connector(self.config)

    async def stop(self):
        log.info('Terminating...')
        # stop in reversed order
        for task in reversed(self._tasks):
            log.debug(f'Canceling task "{task.get_name()}"...')
            task.cancel()
            try:
                await task
            except CancelledError:
                pass
            except Exception as e:
                log.exception(f'Error while canceling task "{task.get_name()}": {e}')
        self._lobby_sock_server.close()
        self._game_sock_server.close()
        await self._lobby_sock_server.wait_closed()
        await self._game_sock_server.wait_closed()
        await self.connector.close()
        self._server_stopped.set()

    def stop_sync(self, *args):
        self.loop.create_task(self.stop())

    def start_task(self, name: str, coroutine: Coroutine):
        task = self.loop.create_task(coroutine, name=name)
        self._tasks.append(task)

        async def task_remover():
            await task
            log.debug(f'Task "{task.get_name()}" finished')
            self._tasks.remove(task)

        self.loop.create_task(task_remover())
        log.debug(f'Task "{task.get_name()}" started')

    async def start_tasks(self):
        self.start_task("Discord Logger", discord_logger.get_daemon_task(self.config))
        self.start_task("Cron Logger", self._cron_logger())

        if self.config.discord_bot_enabled.get():
            self._discord_bot = DiscordBot(self.config, self.connector)
            self.start_task("Discord Bot", self._discord_bot.run_bot())

        self._scheduler = Scheduler(self.connector, self.config)
        if self._discord_bot is not None:
            self._scheduler.register(MonthlyLeaderboardTask(self.connector, self._discord_bot))
            self._scheduler.register(EventEmbedTask(self._discord_bot))
        self._scheduler.register(WinterFinalizeTask(self.connector))
        self.start_task("Scheduler", self._scheduler.run())

        self._game_server = GameServer(self.config, self.connector)
        await self._game_server.start()
        self._lobby_server = LobbyServer()

        if self.config.api_enabled.get():
            self._api_server = ApiServer(
                config=self.config,
                connector=self.connector,
                lobby_server=self._lobby_server,
                game_server=self._game_server
            )
            self.start_task("QR API", self._api_server.run())
        else:
            log.info('QR API disabled')

        await self._game_listener_task(self.config, self.connector, self._game_server)
        await self._lobby_listener_task(self.config, self.connector, self._lobby_server)

    async def _lobby_listener_task(self, config, connector, lobby_server):
        def handler_factory(reader, writer, addr):
            return LobbyClientHandler(config, connector, reader, writer, lobby_server, addr)

        try:
            await self._listen_for_connections(config.lobby_port.get(), handler_factory, True)
        except Exception:
            log.exception('Failed setting up the server')
            await self.stop()

    async def _game_listener_task(self, config, connector, game_server):
        def handler_factory(reader, writer, addr):
            return GameClientHandler(config, connector, reader, writer, game_server, addr)

        try:
            await self._listen_for_connections(config.game_port.get(), handler_factory, False)
        except Exception:
            log.exception('Failed setting up the server')
            await self.stop()

    async def _listen_for_connections(self, conn_port, handler_factory, is_lobby):
        conn_host = self.config.address.get()
        use_proxy = self.config.use_proxy_protocol.get()

        if is_lobby:
            log.info(f'Lobby starting on {conn_host}:{conn_port}')
        else:
            log.info(f'Game starting on {conn_host}:{conn_port}')

        def start_handler(reader, writer, addr):
            handler: ClientHandler = handler_factory(reader, writer, addr)
            name = f'Lobby client {addr}' if is_lobby else f'Game client {addr}'
            self.start_task(name, handler.run())

        async def on_direct_client_connection(reader, writer):
            start_handler(reader, writer, writer.get_extra_info('peername'))

        async def on_proxied_client_connection(reader, writer, info):
            if writer.is_closing():
                log.warning(f'Rejected loopback peer {writer.get_extra_info("peername")}: bad or missing PROXY header')
                return

            start_handler(reader, writer, (info.peername or writer.get_extra_info('peername'))[:2])

        if use_proxy:
            pp = ProxyProtocolReader(ProxyProtocolDetect()).get_callback(on_proxied_client_connection, timeout=5)

            def on_client_connected(reader, writer):
                peer = writer.get_extra_info('peername')
                if peer and self._is_loopback(peer[0]):
                    return pp(reader, writer)
                return on_direct_client_connection(reader, writer)
        else:
            on_client_connected = on_direct_client_connection

        server = await asyncio.start_server(on_client_connected, conn_host, conn_port)
        if is_lobby:
            self._lobby_sock_server = server
        else:
            self._game_sock_server = server

        for sock in server.sockets:
            host, port, *_ = sock.getsockname()
            if is_lobby:
                log.info(f'Lobby started on {host}:{port}')
                self._lobby_ready.set()
            else:
                log.info(f'Game started on {host}:{port}')
                self._game_ready.set()

        await server.start_serving()

    async def _cron_logger(self):
        delay = self.config.log_cron_delay.get()
        if delay == 0:
            log.debug('Cron logger disabled')
            return
        log.debug(f'Running cron logger with delay of {delay} seconds')
        while True:
            await asyncio.sleep(delay)
            lobby_count = self.lobby_server.get_player_count()
            game_count = self.game_server.get_player_count()
            if lobby_count > 0 or game_count > 0:
                log.info(f'There are currently {lobby_count} players in the lobby, '
                         f'and {game_count} players playing')

    @staticmethod
    def _is_loopback(host: str) -> bool:
        try:
            ip = ipaddress.ip_address(host)
        except ValueError:
            return False
        ip = getattr(ip, 'ipv4_mapped', None) or ip
        return ip.is_loopback
