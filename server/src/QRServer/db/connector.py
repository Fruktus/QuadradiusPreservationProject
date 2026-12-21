from asyncio import Lock
import contextlib
import json
import logging
import os
import random
import uuid
from datetime import datetime, timedelta, timezone

from QRServer.config import Config
import aiosqlite

from QRServer.common.classes import GameResultHistory, MonthlySummary, RankingEntry
from QRServer.common.utils import utils
from QRServer.db.migrations import db_migrations, setup_metadata, achievements_migrations
from QRServer.db.models import Achievement, ChallengeProgress, DbUser, DbMatchReport, MatchInvite, \
    ScheduledTaskStatus, UserAchievement, DbRecordedMessage, TournamentDuel, TournamentMatch, \
    TournamentParticipant, Tournament, Trophy, UserRating, Nemesis, PlayerStats, ScheduledTask
from QRServer.db.password import password_verify, password_hash

log = logging.getLogger('qr.dbconnector')


class DbConnector:
    conn: aiosqlite.Connection

    def __init__(self, file, config: Config):
        self.file = file
        self.config = config
        self._db_write_lock = Lock()  # A way to enforce that only one transaction is active at a time

    @contextlib.asynccontextmanager
    async def _transaction(self, mode: str = "r"):
        if mode == "r":
            yield await self.conn.cursor()
        else:
            async with self._db_write_lock:
                await self.conn.execute("BEGIN")
                try:
                    yield await self.conn.cursor()
                except BaseException:
                    await self.conn.execute("ROLLBACK")
                    raise
                else:
                    await self.conn.execute("COMMIT")

    async def connect(self):
        self.conn = await aiosqlite.connect(self.file, autocommit=True)
        async with self._transaction("w") as c:
            await setup_metadata(c)

        await db_migrations.execute_migrations(self._transaction, self.config)
        await achievements_migrations.execute_migrations(self._transaction, self.config)
        achievement_keys_without_svg = await self.get_achievement_keys_without_svg()
        if achievement_keys_without_svg:
            log.warning(f'{len(achievement_keys_without_svg)} achievements (by key) do not yet have image: '
                        f'{achievement_keys_without_svg}')

    async def close(self):
        await self.conn.close()

    async def get_user(self, user_id: str) -> DbUser | None:
        async with self._transaction("r") as c:
            await c.execute(
                "select id, username, password, created_at, discord_user_id,"
                " banned_at, ban_reason"
                " from users u"
                " left join bans b on u.id = b.user_id where u.id = ?", (
                    user_id,
                ))
            row = await c.fetchone()
            if row is None:
                return None

            return DbUser(
                user_id=row[0],
                username=row[1],
                password=row[2],
                created_at=row[3],
                discord_user_id=row[4],
                banned_at=timestamp_to_datetime(row[5]),
                ban_reason=row[6],
            )

    async def get_user_by_username(self, username) -> DbUser | None:
        async with self._transaction("r") as c:
            await c.execute(
                "select id, username, password, created_at, discord_user_id,"
                " banned_at, ban_reason"
                " from users u"
                " left join bans b on u.id = b.user_id"
                " where username = ?", (
                    username,
                ))
            row = await c.fetchone()
            if row is None:
                return None
            return DbUser(
                user_id=row[0],
                username=row[1],
                password=row[2],
                created_at=row[3],
                discord_user_id=row[4],
                banned_at=timestamp_to_datetime(row[5]),
                ban_reason=row[6],
            )

    async def get_users_by_discord_id(self, discord_user_id: str) -> list[DbUser]:
        async with self._transaction("r") as c:
            await c.execute(
                "select id, username, password, created_at, discord_user_id,"
                " banned_at, ban_reason"
                " from users u"
                " left join bans b on u.id = b.user_id"
                " where discord_user_id = ?", (
                    discord_user_id,
                ))
            rows = await c.fetchall()
            if rows is None:
                return []
            result = []

            for row in rows:
                result.append(
                    DbUser(
                        user_id=row[0],
                        username=row[1],
                        password=row[2],
                        created_at=row[3],
                        discord_user_id=row[4],
                        banned_at=timestamp_to_datetime(row[5]),
                        ban_reason=row[6],
                    )
                )
            return result

    async def create_member(self, username: str, password: bytes, discord_user_id: str | None = None) -> str:
        id_ = str(uuid.uuid4())
        async with self._transaction("w") as c:
            await c.execute(
                "insert into users("
                "  id, username, password, created_at, discord_user_id"
                ") values (?, ?, ?, ?, ?)", (
                    id_,
                    username,
                    password_hash(password) if password else None,
                    datetime.now(timezone.utc).timestamp(),
                    discord_user_id,
                ))
            return id_

    async def authenticate_user(self, username: str, password: bytes | None, auto_create=False,
                                verify_password=True) -> DbUser | None:
        if auto_create:
            async with self._transaction("w") as c:
                await c.execute(
                    "insert or ignore into users("
                    "  id, username, password, created_at, discord_user_id"
                    ") values (?, ?, ?, ?, ?)", (
                        str(uuid.uuid4()),
                        username,
                        password_hash(password) if password else None,
                        datetime.now(timezone.utc).timestamp(),
                        None
                    )
                )

        async with self._transaction("r") as c:
            await c.execute(
                "select id, username, password, created_at, discord_user_id,"
                " banned_at, ban_reason"
                " from users u"
                " left join bans b on u.id = b.user_id"
                " where username = ?",
                (username,))

            row = await c.fetchone()
            if row is None:
                return None

            db_user = DbUser(
                user_id=row[0],
                username=row[1],
                password=row[2],
                created_at=row[3],
                discord_user_id=row[4],
                banned_at=timestamp_to_datetime(row[5]),
                ban_reason=row[6],
            )

            if not db_user.is_guest and verify_password and not password_verify(password, db_user.password):
                return None

            return db_user

    async def change_user_password(self, user_id: str, password: bytes | None):
        async with self._transaction("w") as c:
            await c.execute(
                "update users set password = ? where id = ?", (
                    password_hash(password) if password else None,
                    user_id
                ))

    async def claim_member(self, user_id: str, password: bytes | None, discord_user_id: str):
        async with self._transaction("w") as c:
            await c.execute(
                "update users set password = ?, discord_user_id = ? where id = ? and password is null", (
                    password_hash(password) if password else None,
                    discord_user_id,
                    user_id,
                ))

    async def create_match_and_add_result(self, match_result: DbMatchReport):
        await self.create_match(
            match_result.match_id, match_result.started_at, match_result.winner_id, match_result.loser_id,
            match_result.is_ranked,
        )
        await self.add_match_result(match_result)

    async def create_match(self, match_id: str, started_at: datetime, user_1_id: str, user_2_id: str, is_ranked: bool):
        async with self._transaction("w") as c:
            user_1_id, user_2_id = sorted((user_1_id, user_2_id))

            await c.execute(
                "insert into matches ("
                "  id,"
                "  user_1_id,"
                "  user_2_id,"
                "  is_ranked,"
                "  started_at"
                ") values ("
                "?, ?, ?, ?, ?"
                ")", (
                    match_id,
                    user_1_id,
                    user_2_id,
                    is_ranked,
                    int(started_at.timestamp()),
                ))

    async def add_match_result(self, match_result: DbMatchReport):
        async with self._transaction("w") as c:
            await c.execute(
                "insert into match_results ("
                "  match_id,"
                "  winner_id,"
                "  loser_id,"
                "  winner_pieces_left,"
                "  loser_pieces_left,"
                "  move_counter,"
                "  grid_size,"
                "  squadron_size,"
                "  finished_at,"
                "  is_void"
                ") values ("
                "?, ?, ?, ?, ?,"
                "?, ?, ?, ?, ?"
                ")", (
                    match_result.match_id,
                    match_result.winner_id,
                    match_result.loser_id,
                    match_result.winner_pieces_left,
                    match_result.loser_pieces_left,
                    match_result.move_counter,
                    match_result.grid_size,
                    match_result.squadron_size,
                    match_result.finished_at.timestamp(),
                    match_result.is_void,
                ))

        await self._post_match(match_result)

    async def _post_match(self,  match_result: DbMatchReport):
        start_date, end_date = utils.make_month_dates(
            month=match_result.finished_at.month, year=match_result.finished_at.year)

        ranked_only = self.config.leaderboards_ranked_only.get()
        include_void = self.config.leaderboards_include_void.get()

        if (match_result.is_ranked or not ranked_only) and (not match_result.is_void or include_void):
            await self._update_users_rating(
                match_result.winner_id, match_result.loser_id,
                match_result.finished_at.month, match_result.finished_at.year,
                match_id=match_result.match_id)

        new_ranking = await self._generate_ranking(
            start_date, end_date)

        await self._update_ranking(new_ranking, year=start_date.year, month=start_date.month)

    async def get_match(self, match_id: str) -> DbMatchReport | None:
        async with self._transaction("r") as c:
            await c.execute(
                "select id, winner_id, loser_id, winner_pieces_left,"
                " loser_pieces_left, move_counter, grid_size,"
                " squadron_size, m.started_at, finished_at, m.is_ranked,"
                " is_void"
                " from matches m"
                " inner join match_results r on m.id = r.match_id"
                " where id = ?", (
                    match_id,
                ))
            row = await c.fetchone()
            if row is None:
                return None
            return DbMatchReport(
                match_id=row[0],
                winner_id=row[1],
                loser_id=row[2],
                winner_pieces_left=row[3],
                loser_pieces_left=row[4],
                move_counter=row[5],
                grid_size=row[6],
                squadron_size=row[7],
                started_at=datetime.fromtimestamp(row[8], tz=timezone.utc),
                finished_at=datetime.fromtimestamp(row[9], tz=timezone.utc),
                is_ranked=bool(row[10]),
                is_void=bool(row[11]),
            )

    async def add_match_recording(self, match_id: str, messages: list[DbRecordedMessage]) -> str:
        """
        Saves the messages of a match in the given order.

        Returns:
            str: id of the created recording
        """
        recording_id = str(uuid.uuid4())
        async with self._transaction("w") as c:
            await c.execute(
                "insert into match_recordings ("
                "  id,"
                "  match_id"
                ") values ("
                "?, ?"
                ")", (
                    recording_id,
                    match_id,
                ))

            await c.executemany(
                "insert into match_recording_messages ("
                "  recording_id,"
                "  seq,"
                "  timestamp,"
                "  sender_id,"
                "  receiver_id,"
                "  message_type,"
                "  message"
                ") values ("
                "?, ?, ?, ?, ?, ?, ?"
                ")", [(
                    recording_id,
                    seq,
                    int(msg.timestamp.timestamp()),
                    msg.sender_id,
                    msg.receiver_id,
                    msg.message_type,
                    msg.message,
                ) for seq, msg in enumerate(messages)])

        return recording_id

    async def get_match_recording(self, match_id: str) -> list[DbRecordedMessage]:
        """
        Returns:
            list[DbRecordedMessage]: messages in the order they were recorded,
            empty if the match has no recording or doesn't exist
        """
        async with self._transaction("r") as c:
            await c.execute(
                "select m.timestamp, m.sender_id, m.receiver_id, m.message_type, m.message"
                " from match_recordings r"
                " inner join match_recording_messages m on r.id = m.recording_id"
                " where r.match_id = ?"
                " order by m.seq", (
                    match_id,
                ))
            return [
                DbRecordedMessage(
                    timestamp=datetime.fromtimestamp(row[0], tz=timezone.utc),
                    sender_id=row[1],
                    receiver_id=row[2],
                    message_type=row[3],
                    message=row[4],
                ) for row in await c.fetchall()
            ]

    async def get_match_result(self, match_id: str) -> GameResultHistory | None:
        async with self._transaction("r") as c:
            await c.execute(
                "select"
                " u1.username,"
                " u2.username,"
                " r.winner_pieces_left,"
                " r.loser_pieces_left,"
                " m.started_at,"
                " r.finished_at,"
                " r.move_counter"
                " from matches m"
                " inner join match_results r on m.id = r.match_id"
                " left join users u1 on r.winner_id = u1.id"
                " left join users u2 on r.loser_id = u2.id"
                " where m.id = ?", (match_id,))

            row = await c.fetchone()
            if row is None:
                return None
            return GameResultHistory(
                player_won=row[0],
                player_lost=row[1],
                won_score=row[2],
                lost_score=row[3],
                start=datetime.fromtimestamp(row[4], tz=timezone.utc),
                finish=datetime.fromtimestamp(row[5], tz=timezone.utc),
                moves=row[6],
            )

    async def get_recent_matches(self, count=15) -> list[GameResultHistory]:
        async with self._transaction("r") as c:
            # Gets all recent matches, minus void ones
            await c.execute("select"
                            " u1.username,"
                            " u2.username,"
                            " r.winner_pieces_left,"
                            " r.loser_pieces_left,"
                            " m.started_at,"
                            " r.finished_at,"
                            " r.move_counter"
                            " from matches m"
                            " inner join match_results r on m.id = r.match_id"
                            " left join users u1 on r.winner_id = u1.id"
                            " left join users u2 on r.loser_id = u2.id"
                            " where r.is_void = 0"
                            " order by r.finished_at desc"
                            " limit ?", (count,))

            recent_matches = []
            rows = await c.fetchall()
            for row in rows:
                recent_matches.append(GameResultHistory(
                    player_won=row[0],
                    player_lost=row[1],
                    won_score=row[2],
                    lost_score=row[3],
                    start=datetime.fromtimestamp(row[4], tz=timezone.utc),
                    finish=datetime.fromtimestamp(row[5], tz=timezone.utc),
                    moves=row[6],
                ))
            return recent_matches

    async def get_ranking(self, start_date: datetime, end_date: datetime, ranked_only=True,
                          include_void=False) -> list[RankingEntry]:
        async with self._transaction("r") as c:
            # Gets matches sort
            await c.execute(
                "select"
                " u.username,"
                " r.user_id,"
                " wins,"
                " total_games,"
                " ur.rating"
                " from rankings r"
                " inner join users u on u.id = r.user_id"
                " left join user_ratings ur on u.id = ur.user_id"
                "  and ur.year = r.year and ur.month = r.month"
                " where r.year == ?"
                " and r.month == ?"
                " order by r.position asc"  # Lower position - higher in leaderboards
                " limit 100", (
                    start_date.year,
                    start_date.month,
                )
            )

            ranking_entries = []
            rows = await c.fetchall()
            for row in rows:
                ranking_entries.append(RankingEntry(
                    username=row[0],
                    user_id=row[1],
                    wins=row[2],
                    games=row[3],
                    rating=row[4],
                ))
            return ranking_entries

    async def _update_ranking(self, ranking_entries: list[RankingEntry], year: int, month: int) -> None:
        async with self._transaction("w") as c:
            for position, entry in enumerate(ranking_entries):
                await c.execute(
                    "insert or replace into rankings ("
                    "  year,"
                    "  month,"
                    "  position,"
                    "  user_id,"
                    "  wins,"
                    "  total_games"
                    ") values ("
                    "?, ?, ?, ?, ?, ?"
                    ")", (
                        year,
                        month,
                        position+1,
                        entry.user_id,
                        entry.wins,
                        entry.games,
                    ))

    async def _generate_ranking(self, start_date: datetime, end_date: datetime) -> list[RankingEntry]:
        ranked_only = self.config.leaderboards_ranked_only.get()
        include_void = self.config.leaderboards_include_void.get()

        async with self._transaction("r") as c:
            # Gets matches sort
            await c.execute(
                "select"
                " u.username,"
                " u.id,"
                " sum(mr.winner_id = u.id) as total_wins,"
                " count(*) as total_games"
                " from users u"
                " inner join match_results mr on (u.id = mr.winner_id or u.id = mr.loser_id)"
                " inner join matches m on m.id = mr.match_id"
                " inner join user_ratings r on (u.id = r.user_id) and r.month = ? and r.year = ?"
                " where mr.finished_at >= ?"
                " and mr.finished_at < ?"
                " and (case when ? = 1 then m.is_ranked = 1 else 1=1 end)"
                " and (case when ? = 0 then mr.is_void = 0 else 1=1 end)"
                " group by u.username"
                " order by rating desc, total_games desc, total_wins desc, u.id desc"
                " limit 100", (
                    start_date.month,
                    start_date.year,
                    start_date.timestamp(),
                    end_date.timestamp(),
                    1 if ranked_only else 0,
                    1 if include_void else 0
                )
            )

            ranking_entries = []
            rows = await c.fetchall()
            for row in rows:
                ranking_entries.append(RankingEntry(
                    username=row[0],
                    user_id=row[1],
                    wins=row[2],
                    games=row[3],
                ))
            return ranking_entries

    async def get_user_rating(self, user_id: str, month: int, year: int) -> UserRating | None:
        async with self._transaction("r") as c:
            await c.execute(
                "select"
                " rating,"
                " revision"
                " from user_ratings"
                " where user_id = ?"
                " and month = ?"
                " and year = ?",
                (user_id, month, year)
                )
            row = await c.fetchone()
            if row:
                return UserRating(user_id, month, year, rating=row[0], revision=row[1])
            return None

    async def _count_pair_wins(self, c, month: int, year: int, user_a_id: str, user_b_id: str,
                               exclude_match_id: str | None = None) -> tuple[int, int]:
        """
        Counts wins of each of the two users against the other in the given month.
        Only non-void ranked games are counted.
        Skip the newest match passed via exclude_match_id.

        Returns:
            a tuple of (wins of user_a, wins of user_b)
        """
        start_date, end_date = utils.make_month_dates(month, year)
        ranked_only = self.config.leaderboards_ranked_only.get()
        include_void = self.config.leaderboards_include_void.get()

        await c.execute(
            "select"
            " coalesce(sum(mr.winner_id = :user_a_id), 0),"
            " coalesce(sum(mr.winner_id = :user_b_id), 0)"
            " from match_results mr"
            " inner join matches m on m.id = mr.match_id"
            " where mr.finished_at >= :start"
            " and mr.finished_at < :end"
            " and (case when :ranked_only = 1 then m.is_ranked = 1 else 1=1 end)"
            " and (case when :include_void = 0 then mr.is_void = 0 else 1=1 end)"
            " and ((mr.winner_id = :user_a_id and mr.loser_id = :user_b_id)"
            " or (mr.winner_id = :user_b_id and mr.loser_id = :user_a_id))"
            " and (:exclude_match_id is null or mr.match_id != :exclude_match_id)", {
                "user_a_id": user_a_id,
                "user_b_id": user_b_id,
                "start": start_date.timestamp(),
                "end": end_date.timestamp(),
                "ranked_only": 1 if ranked_only else 0,
                "include_void": 1 if include_void else 0,
                "exclude_match_id": exclude_match_id,
            }
        )

        row = await c.fetchone()
        return row[0], row[1]

    async def _update_users_rating(self, winner_id: str, loser_id: str, month: int, year: int, on_before_update=None,
                                   match_id: str | None = None):
        async with self._transaction("w") as c:
            winner = await self.get_user_rating(winner_id, month, year)
            winner_exists = True
            if winner is None:
                winner_exists = False
                winner = UserRating(winner_id, month, year)

            loser = await self.get_user_rating(loser_id, month, year)
            loser_exists = True
            if loser is None:
                loser_exists = False
                loser = UserRating(loser_id, month, year)

            winner_wins, loser_wins = await self._count_pair_wins(
                c, month, year, winner_id, loser_id, exclude_match_id=match_id)
            new_winner_rating, new_loser_rating = utils.calculate_new_ratings(
                winner.rating, loser.rating, k_factor=utils.get_k_factor(winner_wins - loser_wins))

            if on_before_update:
                await on_before_update()

            await self._update_or_insert_rating(c, winner, new_winner_rating, winner_exists, month, year)
            await self._update_or_insert_rating(c, loser, new_loser_rating, loser_exists, month, year)

    async def _update_or_insert_rating(self, c, user: UserRating, new_rating: float, user_exists: bool, month: int,
                                       year: int):
        if not user_exists:
            await c.execute(
                "insert into user_ratings (user_id, month, year, revision, rating) values (?, ?, ?, ?, ?)", (
                    user.user_id, month, year, user.revision, new_rating
                )
            )
        else:
            await c.execute(
                "update user_ratings set rating = ?, revision = ?"
                " where user_id = ? and month = ? and year = ? and revision = ?", (
                    new_rating, user.revision + 1, user.user_id, month, year, user.revision
                )
            )

    async def create_match_invite(self, challenger_id: str, challenged_id: str) -> str | None:
        """
        Returns:
            str: invite id if successfully created invite
        """
        invite_id = str(uuid.uuid4())
        now = datetime.now()
        async with self._transaction('w') as c:
            await c.execute(
                "insert or ignore into match_invites ("
                " id,"
                " challenger_id,"
                " challenged_id,"
                " challenger_auth,"
                " challenged_auth,"
                " challenger_tmp_pass,"
                " challenged_tmp_pass,"
                " issued_at_timestamp,"
                " active_until_timestamp"
                ")"
                "values (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    invite_id,
                    challenger_id,
                    challenged_id,
                    random.randint(-65536, -1),
                    random.randint(-65536, -1),
                    str(uuid.uuid4()),
                    str(uuid.uuid4()),
                    int(now.timestamp()),
                    int((now + timedelta(minutes=int(self.config.challenge_invite_duration.get()))).timestamp())
                )
            )
            if bool(c.rowcount):
                return invite_id
            return None

    async def get_match_invite(self, invite_id: str) -> MatchInvite | None:
        async with self._transaction('r') as c:
            await c.execute(
                "select id, challenger_id, challenged_id, challenger_auth, challenged_auth, challenger_tmp_pass,"
                " challenged_tmp_pass, issued_at_timestamp, active_until_timestamp, is_used, used_at, match_id"
                " from match_invites"
                " where match_invites.id = ?",
                (
                    invite_id,
                ))
            row = await c.fetchone()
            if row is None:
                return None

            return MatchInvite(
                invite_id=row[0],
                challenger_id=row[1],
                challenged_id=row[2],
                challenger_auth=row[3],
                challenged_auth=row[4],
                challenger_tmp_pass=row[5],
                challenged_tmp_pass=row[6],
                issued_at=datetime.fromtimestamp(row[7], tz=timezone.utc),
                active_until=datetime.fromtimestamp(row[8], tz=timezone.utc),
                is_used=bool(row[9]),
                used_at=timestamp_to_datetime(row[10]),
                match_id=row[11],
            )

    async def get_match_invite_by_tmp_pass(self, tmp_pass: str) -> MatchInvite | None:
        async with self._transaction('r') as c:
            await c.execute(
                "select id, challenger_id, challenged_id, challenger_auth, challenged_auth, challenger_tmp_pass,"
                " challenged_tmp_pass, issued_at_timestamp, active_until_timestamp, is_used, used_at, match_id"
                " from match_invites"
                " where ? in (challenger_tmp_pass, challenged_tmp_pass)",
                (
                    tmp_pass,
                ))
            row = await c.fetchone()
            if row is None:
                return None

            return MatchInvite(
                invite_id=row[0],
                challenger_id=row[1],
                challenged_id=row[2],
                challenger_auth=row[3],
                challenged_auth=row[4],
                challenger_tmp_pass=row[5],
                challenged_tmp_pass=row[6],
                issued_at=datetime.fromtimestamp(row[7], tz=timezone.utc),
                active_until=datetime.fromtimestamp(row[8], tz=timezone.utc),
                is_used=bool(row[9]),
                used_at=timestamp_to_datetime(row[10]),
                match_id=row[11],
            )

    async def use_match_invite(self, match_invite_id: str, match_id: str) -> bool:
        """
        Returns:
            bool: True if successfully used up the invite
        """
        async with self._transaction("w") as c:
            now_ts = int(datetime.now(timezone.utc).timestamp())  # current datetime as integer timestamp
            await c.execute(
                "update match_invites"
                " set is_used = ?, used_at = ?, match_id = ?"
                " where id = ? and is_used is null",
                (True, now_ts, match_id, match_invite_id)
            )
            return bool(c.rowcount)

    async def get_latest_match_invite_between(self, user_a_id: str, user_b_id: str) -> MatchInvite | None:
        async with self._transaction('r') as c:
            await c.execute(
                "select id, challenger_id, challenged_id, challenger_auth, challenged_auth, challenger_tmp_pass,"
                " challenged_tmp_pass, issued_at_timestamp, active_until_timestamp, is_used, used_at, match_id"
                " from match_invites"
                " where (challenger_id = ? and challenged_id = ?) or (challenger_id = ? and challenged_id = ?)"
                " order by issued_at_timestamp desc"
                " limit 1",
                (user_a_id, user_b_id, user_b_id, user_a_id)
            )
            row = await c.fetchone()
            if row is None:
                return None

            return MatchInvite(
                invite_id=row[0],
                challenger_id=row[1],
                challenged_id=row[2],
                challenger_auth=row[3],
                challenged_auth=row[4],
                challenger_tmp_pass=row[5],
                challenged_tmp_pass=row[6],
                issued_at=datetime.fromtimestamp(row[7], tz=timezone.utc),
                active_until=datetime.fromtimestamp(row[8], tz=timezone.utc),
                is_used=bool(row[9]),
                used_at=timestamp_to_datetime(row[10]),
                match_id=row[11],
            )

    async def create_tournament(self, tournament_name: str, created_by_dc_id: str, tournament_msg_dc_id: str,
                                required_matches_per_duel: int) -> str | None:
        """
        Returns:
            str: Id of the created tournament
        """
        id_ = str(uuid.uuid4())
        async with self._transaction("w") as c:
            await c.execute(
                "insert or ignore into tournaments ("
                " id,"
                " name,"
                " created_by_dc_id,"
                " tournament_msg_dc_id,"
                " created_at,"
                " required_matches_per_duel"
                ")"
                " values (?, ?, ?, ?, ?, ?)", (
                    id_,
                    tournament_name,
                    created_by_dc_id,
                    tournament_msg_dc_id,
                    int(datetime.now(timezone.utc).timestamp()),
                    required_matches_per_duel,
                )
            )
            if bool(c.rowcount):
                return id_
            return None

    async def get_tournament(self, tournament_id: str) -> Tournament | None:
        async with self._transaction("r") as c:
            await c.execute(
                "select id, name, created_by_dc_id, tournament_msg_dc_id,"
                " required_matches_per_duel, created_at,"
                " started_at, finished_at, cancelled_at, cancelled_reason, cancelled_by_dc_id"
                " from tournaments"
                " where id = ?",
                (tournament_id,)
            )

            row = await c.fetchone()
            if row is None:
                return None
            return Tournament(
                tournament_id=row[0],
                name=row[1],
                created_by_dc_id=row[2],
                tournament_msg_dc_id=row[3],
                required_matches_per_duel=row[4],
                created_at=datetime.fromtimestamp(row[5], tz=timezone.utc),
                started_at=timestamp_to_datetime(row[6]),
                finished_at=timestamp_to_datetime(row[7]),
                cancelled_at=timestamp_to_datetime(row[8]),
                cancelled_reason=row[9],
                cancelled_by_dc_id=row[10],
            )

    async def list_tournaments(self) -> list[Tournament] | None:
        async with self._transaction("r") as c:
            await c.execute(
                "select id, name, created_by_dc_id, tournament_msg_dc_id,"
                " required_matches_per_duel, created_at,"
                " started_at, finished_at, cancelled_at, cancelled_reason, cancelled_by_dc_id"
                " from tournaments"
            )

            rows = await c.fetchall()
            if rows is None:
                return None

            result: list[Tournament] = []
            for row in rows:
                result.append(Tournament(
                    tournament_id=row[0],
                    name=row[1],
                    created_by_dc_id=row[2],
                    tournament_msg_dc_id=row[3],
                    required_matches_per_duel=row[4],
                    created_at=datetime.fromtimestamp(row[5], tz=timezone.utc),
                    started_at=timestamp_to_datetime(row[6]),
                    finished_at=timestamp_to_datetime(row[7]),
                    cancelled_at=timestamp_to_datetime(row[8]),
                    cancelled_reason=row[9],
                    cancelled_by_dc_id=row[10],
                ))
            return result

    async def list_tournament_users(self, tournament_id: str) -> list[DbUser] | None:
        async with self._transaction("r") as c:
            await c.execute(
                "select users.id, username, password, users.created_at, discord_user_id,"
                " banned_at, ban_reason"
                " from tournaments"
                " left join tournament_participants on tournaments.id = tournament_participants.tournament_id"
                " left join users on users.id = tournament_participants.user_id"
                " left join bans on users.id = bans.user_id"
                " where tournaments.id = ?",
                (tournament_id,)
            )

            rows = list(await c.fetchall())
            if not rows:
                # Tournament does not exist.
                return None

            if rows[0][0] is None:
                # Tournament does exist but has no participants.
                return []

            result = []
            for row in rows:
                result.append(DbUser(
                    user_id=row[0],
                    username=row[1],
                    password=row[2],
                    created_at=row[3],
                    discord_user_id=row[4],
                    banned_at=timestamp_to_datetime(row[5]),
                    ban_reason=row[6],
                ))
            return result

    async def start_tournament(self, tournament_id: str) -> bool:
        """
        Returns:
            bool: True if succesfully started the tournament
        """
        async with self._transaction("w") as c:
            now_ts = int(datetime.now(timezone.utc).timestamp())  # current datetime as integer timestamp
            await c.execute(
                "update tournaments"
                " set started_at = ?"
                " where id = ? and started_at is null",
                (now_ts, tournament_id)
            )
            return bool(c.rowcount)

    async def cancel_tournament(self, tournament_id: str, reason: str, discord_id: str) -> bool:
        async with self._transaction("w") as c:
            now_ts = int(datetime.now(timezone.utc).timestamp())
            await c.execute(
                "update tournaments"
                " set cancelled_at = ?,"
                " cancelled_reason = ?,"
                " cancelled_by_dc_id = ?"
                " where id = ? and started_at is null and cancelled_at is null",
                (now_ts, reason, discord_id, tournament_id)
            )
            return bool(c.rowcount)

    async def get_active_tournament(self) -> Tournament | None:
        async with self._transaction("r") as c:
            await c.execute(
                "select id, name, created_by_dc_id, tournament_msg_dc_id,"
                " required_matches_per_duel, created_at,"
                " started_at, finished_at, cancelled_at, cancelled_reason, cancelled_by_dc_id"
                " from tournaments"
                " where finished_at is null and cancelled_at is null"
                " order by created_at limit 1"
            )

            row = await c.fetchone()
            if not row:
                # There is no active tournament
                return None

            return Tournament(
                tournament_id=row[0],
                name=row[1],
                created_by_dc_id=row[2],
                tournament_msg_dc_id=row[3],
                required_matches_per_duel=row[4],
                created_at=row[5],
                started_at=timestamp_to_datetime(row[6]),
                finished_at=timestamp_to_datetime(row[7]),
                cancelled_at=timestamp_to_datetime(row[8]),
                cancelled_reason=row[9],
                cancelled_by_dc_id=row[10],
            )

    async def add_participant(self, tournament_id: str, user_id: str) -> bool:
        """
        Returns:
            bool: True if successfully added the participant
        """
        async with self._transaction("w") as c:
            await c.execute(
                "insert into tournament_participants (tournament_id, user_id)"
                "select ?, ?"
                "where exists ("
                "    select 1 from tournaments"
                "    where id = ? and started_at is null"
                ")",
                (tournament_id, user_id, tournament_id)
            )
            return bool(c.rowcount)

    async def list_participants(self, tournament_id: str) -> list[TournamentParticipant]:
        async with self._transaction("r") as c:
            await c.execute(
                "select tournament_id, user_id from tournament_participants where tournament_id = ?",
                (tournament_id,)
            )
            rows = await c.fetchall()
            if not rows:
                return []
            return [TournamentParticipant(row[0], row[1]) for row in rows]

    async def remove_participant(self, tournament_id, user_id) -> bool:
        """
        Returns:
            bool: True if row deleted, False if tournament or user id does not exist or tournament already began.
        """
        async with self._transaction("w") as c:
            await c.execute(
                "delete from tournament_participants"
                " where tournament_id = ? and user_id = ? and exists ("
                "    select 1 from tournaments"
                "    where id = tournament_participants.tournament_id"
                "    and started_at is null"
                ")",
                (tournament_id, user_id)
            )
            return bool(c.rowcount)

    async def add_duel(self, tournament_id: str, duel_idx: int, active_until: datetime | None,
                       user1_id: str | None, user2_id: str | None) -> bool:
        """
        Returns:
            bool: True if succesfully added the duel
        """
        async with self._transaction("w") as c:
            await c.execute(
                "insert or ignore into tournament_duels ("
                " tournament_id,"
                " duel_idx,"
                " active_until,"
                " user1_id,"
                " user2_id"
                ")"
                " values (?, ?, ?, ?, ?)",
                (
                    tournament_id,
                    duel_idx,
                    int(active_until.timestamp()) if active_until else None,
                    user1_id,
                    user2_id,
                )
            )
            return bool(c.rowcount)

    async def update_duel(self, tournament_id: str, duel_idx: int, active_until: datetime | None,
                          user1_id: str | None, user2_id: str | None) -> bool:
        """
        Returns:
            bool: True if succesfully updated the duel
        """
        async with self._transaction("w") as c:
            await c.execute(
                "update tournament_duels"
                " set active_until = ?,"
                " user1_id = ?,"
                " user2_id = ?"
                " where tournament_id = ? and duel_idx = ?",
                (
                    int(active_until.timestamp()) if active_until else None,
                    user1_id,
                    user2_id,
                    tournament_id,
                    duel_idx,
                )
            )
            return bool(c.rowcount)

    async def list_duels(self, tournament_id: str) -> list[TournamentDuel] | None:
        async with self._transaction("r") as c:
            await c.execute(
                "select tournament_id, duel_idx, active_until, user1_id, user2_id"
                " from tournaments"
                " left join tournament_duels"
                " on tournaments.id = tournament_duels.tournament_id"
                " where tournaments.id = ? order by duel_idx",
                (tournament_id,)
            )

            rows = list(await c.fetchall())
            if not rows:
                # Tournament does not exist.
                return None

            if rows[0][0] is None:
                # Tournament does exist but no participants.
                return []

            return [TournamentDuel(
                        tournament_id=row[0],
                        duel_idx=row[1],
                        active_until=timestamp_to_datetime(row[2]),
                        user1_id=row[3],
                        user2_id=row[4],
                    ) for row in rows]

    async def get_duel(self, tournament_id: str, duel_idx: int) -> TournamentDuel | None:
        async with self._transaction("r") as c:
            await c.execute(
                "select tournament_id, duel_idx, active_until, user1_id, user2_id"
                " from tournament_duels where tournament_id = ? and duel_idx = ?",
                (tournament_id, duel_idx)
            )
            row = await c.fetchone()
            if not row:
                return None

            return TournamentDuel(
                tournament_id=row[0],
                duel_idx=row[1],
                active_until=timestamp_to_datetime(row[2]),
                user1_id=row[3],
                user2_id=row[4],
            )

    async def get_duel_matches(self, tournament_id: str, duel_idx: int) -> list[DbMatchReport] | None:
        async with self._transaction("r") as c:
            await c.execute(
                "select id, winner_id, loser_id, winner_pieces_left,"
                " loser_pieces_left, move_counter, grid_size,"
                " squadron_size, m.started_at, finished_at, m.is_ranked,"
                " r.is_void"
                " from matches m"
                " right join tournament_matches"
                " on m.id = tournament_matches.match_id"
                " inner join match_results r on m.id = r.match_id"
                " where tournament_matches.tournament_id = ? and tournament_matches.duel_idx = ?",
                (
                    tournament_id,
                    duel_idx,
                ))
            rows = await c.fetchall()
            if not rows:
                return None

            result = []
            for row in rows:
                result.append(DbMatchReport(
                    match_id=row[0],
                    winner_id=row[1],
                    loser_id=row[2],
                    winner_pieces_left=row[3],
                    loser_pieces_left=row[4],
                    move_counter=row[5],
                    grid_size=row[6],
                    squadron_size=row[7],
                    started_at=datetime.fromtimestamp(row[8], tz=timezone.utc),
                    finished_at=datetime.fromtimestamp(row[9], tz=timezone.utc),
                    is_ranked=bool(row[10]),
                    is_void=bool(row[11]),
                ))
            return result

    async def list_tournament_matches(self, tournament_id: str) -> list[TournamentMatch] | None:
        async with self._transaction("r") as c:
            await c.execute(
                "select m.id, winner_id, loser_id, winner_pieces_left,"
                " loser_pieces_left, move_counter, grid_size,"
                " squadron_size, m.started_at, r.finished_at, m.is_ranked,"
                " r.is_void, duel_idx"
                " from tournaments"
                " left join tournament_matches"
                " on tournaments.id = tournament_matches.tournament_id"
                " left join matches m"
                " on m.id = tournament_matches.match_id"
                " left join match_results r on m.id = r.match_id"
                " where tournaments.id = ?",
                (tournament_id,)
            )
            rows = list(await c.fetchall())
            if not rows:
                # Tournament does not exist.
                return None

            if rows[0][0] is None:
                # Tournament does exist but has no matches.
                return []

            result = []
            for row in rows:
                if row[9] is None:  # Match does exist but has no result
                    continue
                tournament_match = TournamentMatch(
                    match=DbMatchReport(
                        match_id=row[0],
                        winner_id=row[1],
                        loser_id=row[2],
                        winner_pieces_left=row[3],
                        loser_pieces_left=row[4],
                        move_counter=row[5],
                        grid_size=row[6],
                        squadron_size=row[7],
                        started_at=datetime.fromtimestamp(row[8], tz=timezone.utc),
                        finished_at=datetime.fromtimestamp(row[9], tz=timezone.utc),
                        is_ranked=bool(row[10]),
                        is_void=bool(row[11]),
                    ),
                    duel_idx=row[12]
                )
                result.append(tournament_match)
            return result

    async def add_duel_match(self, tournament_id: str, duel_idx: int, match_id: str) -> bool:
        """
        Returns:
            bool: True if successfully added the match to duel
        """
        async with self._transaction("w") as c:
            await c.execute(
                "insert or ignore into tournament_matches ("
                " tournament_id,"
                " duel_idx,"
                " match_id"
                ")"
                "values (?, ?, ?)",
                (
                    tournament_id,
                    duel_idx,
                    match_id,
                )
            )
            return bool(c.rowcount)

    async def ban_user(self, user_id: str, source_discord_id: str, ban_reason: str) -> bool:
        """
        Returns:
            bool: True if succesfully banned
        """

        async with self._transaction("w") as c:
            await c.execute(
                "insert into bans ("
                " user_id, banned_at, ban_reason"
                ") values (?, ?, ?)"
                "on conflict(user_id) do update set"
                " banned_at = excluded.banned_at,"
                " ban_reason = excluded.ban_reason",
                (
                    user_id,
                    int(datetime.now(timezone.utc).timestamp()),
                    ban_reason,
                ),
            )

            if not bool(c.rowcount):
                return False

            await c.execute(
                "insert into bans_audit_log ("
                " timestamp, user_id, action, source_discord_id, ban_reason"
                ") values (?, ?, ?, ?, ?)",
                (
                    int(datetime.now(timezone.utc).timestamp()),
                    user_id,
                    'ban',
                    source_discord_id,
                    ban_reason,
                )
            )

        return True

    async def unban_user(self, user_id: str, source_discord_id: str) -> bool:
        """
        Returns:
            bool: True if succesfully unbanned
        """

        async with self._transaction("w") as c:
            await c.execute(
                "delete from bans"
                " where user_id = ?",
                (user_id, )
            )
            if not bool(c.rowcount):
                return False

            await c.execute(
                "insert into bans_audit_log ("
                " timestamp, user_id, action, source_discord_id"
                ") values (?, ?, ?, ?)",
                (
                    int(datetime.now(timezone.utc).timestamp()),
                    user_id,
                    'unban',
                    source_discord_id,
                )
            )

        return True

    async def create_trophy(self, name: str, svg: bytes, tournament_id: str | None) -> str | None:
        trophy_id = str(uuid.uuid4())
        async with self._transaction("w") as c:
            try:
                await c.execute(
                    "insert into trophies ("
                    " id, name, tournament_id, svg"
                    ") values (?, ?, ?, ?)",
                    (
                        trophy_id,
                        name,
                        tournament_id,
                        svg,
                    ),
                )

                return trophy_id
            except aiosqlite.IntegrityError:
                return None

    async def award_trophy(self, trophy_id: str, user_id: str) -> bool:
        async with self._transaction("w") as c:
            await c.execute(
                "update trophies"
                " set user_id = ?,"
                " awarded_at = ?"
                " where id = ? and user_id is null",
                (
                    user_id,
                    int(datetime.now(timezone.utc).timestamp()),
                    trophy_id
                )
            )
            return bool(c.rowcount)

    async def update_trophy_svg(self, trophy_id: str, svg: bytes) -> bool:
        async with self._transaction("w") as c:
            await c.execute(
                "update trophies set svg = ? where id = ?",
                (svg, trophy_id))
            return bool(c.rowcount)

    async def get_user_trophies(self, user_id: str) -> list[Trophy]:
        async with self._transaction("r") as c:
            await c.execute(
                "select id, user_id, tournament_id, name, svg, awarded_at"
                " from trophies"
                " where user_id = ?",
                (user_id,)
            )
            rows = list(await c.fetchall())
            if not rows:
                return []

            result = []
            for row in rows:
                trophy = Trophy(
                    trophy_id=row[0],
                    user_id=row[1],
                    tournament_id=row[2],
                    name=row[3],
                    svg=row[4],
                    awarded_at=timestamp_to_datetime(row[5]),
                )
                result.append(trophy)
            return result

    async def get_trophy_by_name(self, name: str) -> Trophy | None:
        async with self._transaction("r") as c:
            await c.execute(
                "select id, user_id, tournament_id, name, svg, awarded_at"
                " from trophies"
                " where name = ? collate nocase",
                (name,)
            )
            row = await c.fetchone()
            if not row:
                return None

            return Trophy(
                trophy_id=row[0],
                user_id=row[1],
                tournament_id=row[2],
                name=row[3],
                svg=row[4],
                awarded_at=timestamp_to_datetime(row[5]),
            )

    async def get_trophy_names(self, search: str = '', unawarded_only: bool = False,
                               limit: int = 25) -> list[str]:
        """Trophy names containing `search` (case-insensitive).
        With `unawarded_only`, only trophies that can still be awarded manually are returned."""
        async with self._transaction("r") as c:
            await c.execute(
                "select"
                " name"
                " from trophies"
                " where instr(lower(name), lower(?)) > 0"
                " and (case when ? = 1 then user_id is null and tournament_id is null else 1=1 end)"
                " order by lower(name), name"
                " limit ?",
                (
                    search,
                    1 if unawarded_only else 0,
                    limit
                )
            )
            return [row[0] for row in await c.fetchall()]

    async def get_tournament_trophy(self, tournament_id: str) -> Trophy | None:
        async with self._transaction("r") as c:
            await c.execute(
                "select id, user_id, tournament_id, name, svg, awarded_at"
                " from trophies"
                " where tournament_id = ?",
                (tournament_id,)
            )
            row = await c.fetchone()
            if not row:
                return None

            return Trophy(
                trophy_id=row[0],
                user_id=row[1],
                tournament_id=row[2],
                name=row[3],
                svg=row[4],
                awarded_at=timestamp_to_datetime(row[5]),
            )

    async def get_player_stats(self, user_id: str, nemesis_min_losses: int = 5) -> PlayerStats:
        """Lifetime stats of a player. Only finished, ranked and non-void matches are counted."""
        async with self._transaction("r") as c:
            await c.execute(
                "select"
                " count(*),"
                " coalesce(sum(r.winner_id = :uid), 0),"
                " coalesce(sum(r.loser_id = :uid), 0),"
                " max(cast(r.finished_at as integer) - m.started_at),"
                " max(r.move_counter),"
                " max(case when r.winner_id = :uid then r.winner_pieces_left - r.loser_pieces_left end)"
                " from match_results r"
                " inner join matches m on m.id = r.match_id"
                " where (r.winner_id = :uid or r.loser_id = :uid)"
                " and r.is_void = 0 and m.is_ranked = 1",
                {'uid': user_id})
            row = await c.fetchone()

            # Get nonbanned, nonguest user who beat the current one most times (at least min)
            await c.execute(
                "select u.username, count(*) as losses"
                " from match_results r"
                " inner join matches m on m.id = r.match_id"
                " inner join users u on u.id = r.winner_id"
                " left join bans b on b.user_id = u.id"
                " where r.loser_id = ? and r.is_void = 0 and m.is_ranked = 1"
                " and b.user_id is null and lower(u.username) not like '% guest'"
                " group by r.winner_id"
                " having count(*) >= ?"
                " order by losses desc, max(r.finished_at) desc"
                " limit 1",
                (user_id, nemesis_min_losses))
            nemesis_row = await c.fetchone()

            return PlayerStats(
                total_matches=row[0],
                wins=row[1],
                losses=row[2],
                longest_match_seconds=row[3],
                most_moves=row[4],
                biggest_win_margin=row[5],
                nemesis=Nemesis(username=nemesis_row[0], losses=nemesis_row[1]) if nemesis_row else None,
            )

    async def get_monthly_summary(self, year: int, month: int) -> MonthlySummary:
        """
        Everything the monthly summary needs.
        Only ranked non-void matches are used, same as in ranking.
        """
        start_date, end_date = utils.make_month_dates(month, year)
        ranking = await self.get_ranking(start_date, end_date)

        async with self._transaction("r") as c:
            # Consecutive months the no. 1 was no. 1, the given one included
            await c.execute(
                "with recursive streak(month_index, user_id) as ("
                "  select year * 12 + month, user_id from rankings"
                "  where year = ? and month = ? and position = 1"
                "  union all"
                "  select r.year * 12 + r.month, r.user_id from rankings r"
                "  inner join streak s on r.user_id = s.user_id and r.position = 1"
                "   and r.year * 12 + r.month = s.month_index - 1"
                ") select count(*) from streak", (year, month))
            champion_streak = (await c.fetchone())[0]

            # The longest and the busiest match of those finished in the month, both in a single pass
            await c.execute(
                "with finished as ("
                "  select"
                "   r.match_id as match_id,"
                "   u1.username as player_won,"
                "   u2.username as player_lost,"
                "   r.winner_pieces_left as won_score,"
                "   r.loser_pieces_left as lost_score,"
                "   m.started_at as started_at,"
                "   r.finished_at as finished_at,"
                "   r.move_counter as moves"
                "  from matches m"
                "  inner join match_results r on m.id = r.match_id"
                "  left join users u1 on r.winner_id = u1.id"
                "  left join users u2 on r.loser_id = u2.id"
                "  where r.finished_at >= ? and r.finished_at < ?"
                "  and (? = 0 or m.is_ranked = 1)"
                "  and (? = 1 or r.is_void = 0)"
                ")"
                " select * from ("
                "  select 'longest' as kind, player_won, player_lost, won_score, lost_score,"
                "   started_at, finished_at, moves from finished"
                "  order by finished_at - started_at desc, match_id limit 1)"
                " union all"
                " select * from ("
                "  select 'most_moves' as kind, player_won, player_lost, won_score, lost_score,"
                "   started_at, finished_at, moves from finished"
                "  order by moves desc, match_id limit 1)", (
                    start_date.timestamp(),
                    end_date.timestamp(),
                    1 if self.config.leaderboards_ranked_only.get() else 0,
                    1 if self.config.leaderboards_include_void.get() else 0,
                ))
            matches = {row[0]: GameResultHistory(
                player_won=row[1],
                player_lost=row[2],
                won_score=row[3],
                lost_score=row[4],
                start=datetime.fromtimestamp(row[5], tz=timezone.utc),
                finish=datetime.fromtimestamp(row[6], tz=timezone.utc),
                moves=row[7],
            ) for row in await c.fetchall()}

        return MonthlySummary(
            ranking=ranking,
            champion_streak=champion_streak,
            longest_match=matches.get('longest'),
            most_moves_match=matches.get('most_moves'),
        )

    async def get_scheduled_tasks(self) -> list[ScheduledTask]:
        async with self._transaction("r") as c:
            await c.execute(
                "select id, handler, payload, run_at, status, error, created_at, started_at, finished_at"
                " from scheduled_tasks order by run_at, created_at")
            return [
                ScheduledTask(
                    id=row[0],
                    handler=row[1],
                    payload=json.loads(row[2]) if row[2] else {},
                    run_at=datetime.fromtimestamp(row[3], tz=timezone.utc),
                    status=ScheduledTaskStatus(row[4]),
                    error=row[5],
                    created_at=datetime.fromtimestamp(row[6], tz=timezone.utc),
                    started_at=timestamp_to_datetime(row[7]),
                    finished_at=timestamp_to_datetime(row[8]),
                )
                for row in await c.fetchall()
            ]

    async def create_scheduled_task(self, task_id: str, handler: str, run_at: datetime,
                                    payload: dict | None = None) -> bool:
        """
        Returns:
            bool: False if a task with the given id already exists, True otherwise
        """
        async with self._transaction("w") as c:
            await c.execute(
                "insert or ignore into scheduled_tasks (id, handler, payload, run_at, status, created_at)"
                " values (?, ?, ?, ?, ?, ?)", (
                    task_id,
                    handler,
                    json.dumps(payload) if payload is not None else None,
                    int(run_at.timestamp()),
                    ScheduledTaskStatus.PENDING.value,
                    int(datetime.now(timezone.utc).timestamp()),
                )
            )
            return bool(c.rowcount)

    async def upsert_scheduled_task(self, task_id: str, handler: str, run_at: datetime,
                                    payload: dict | None = None) -> bool:
        """
        Creates the task, or overwrites handler, payload and time of the existing one while it is still pending.
        A task which already started (running, done or failed) will not be modified to avoid accidental rescheduling.

        Returns:
            bool: True if the task was created or updated, False if it exists and is no longer pending
        """
        async with self._transaction("w") as c:
            await c.execute(
                "insert into scheduled_tasks (id, handler, payload, run_at, status, created_at)"
                " values (?, ?, ?, ?, ?, ?)"
                " on conflict (id) do update set"
                " handler = excluded.handler, payload = excluded.payload, run_at = excluded.run_at"
                " where scheduled_tasks.status = ?", (
                    task_id,
                    handler,
                    json.dumps(payload) if payload is not None else None,
                    int(run_at.timestamp()),
                    ScheduledTaskStatus.PENDING.value,
                    int(datetime.now(timezone.utc).timestamp()),
                    ScheduledTaskStatus.PENDING.value,
                )
            )
            return bool(c.rowcount)

    async def update_scheduled_task_status(self, task_id: str, status: ScheduledTaskStatus,
                                           error: str | None = None) -> None:
        """
        Moves the task to the given status, recording when it started or finished.
        """
        async with self._transaction("w") as c:
            await c.execute(
                "update scheduled_tasks set"
                " status = :status,"
                " error = :error,"
                " started_at = case when :status = 'running' then :now else started_at end,"
                " finished_at = case when :status in ('done', 'failed') then :now else finished_at end"
                " where id = :task_id", {
                    'status': status.value,
                    'error': error,
                    'now': int(datetime.now(timezone.utc).timestamp()),
                    'task_id': task_id,
                })

    async def delete_scheduled_task(self, task_id: str) -> bool:
        async with self._transaction("w") as c:
            await c.execute("delete from scheduled_tasks where id = ?", (task_id,))
            return bool(c.rowcount)

    async def get_achievement(self, achievement_key: str) -> Achievement | None:
        async with self._transaction("r") as c:
            await c.execute(
                "select key, name, description, created_at, svg"
                " from achievements"
                " where key = ?",
                (achievement_key,)
            )
            row = await c.fetchone()
            if not row:
                return None

            return Achievement(
                key=row[0],
                name=row[1],
                description=row[2],
                created_at=datetime.fromtimestamp(row[3], tz=timezone.utc),
                svg=row[4],
            )

    async def update_achievement_svg(self, achievement_key: str, new_svg: bytes) -> bool:
        async with self._transaction("w") as c:
            await c.execute(
                "update achievements set svg = ? where key = ?",
                (
                    new_svg,
                    achievement_key,
                )
            )
            return bool(c.rowcount)

    async def get_user_achievements(self, user_id: str) -> list[UserAchievement]:
        async with self._transaction("r") as c:
            await c.execute(
                "select achievement_key, awarded_at"
                " from user_achievements"
                " where user_id = ?"
                " order by awarded_at desc",
                (user_id,)
            )
            rows = list(await c.fetchall())
            if not rows:
                return []

            result = []
            for row in rows:
                user_achievement = UserAchievement(
                    achievement_key=row[0],
                    awarded_at=datetime.fromtimestamp(row[1], tz=timezone.utc),
                )
                result.append(user_achievement)
            return result

    async def award_achievement(self, achievement_key: str, user_id: str) -> bool:
        async with self._transaction("w") as c:
            await c.execute(
                "insert into user_achievements (user_id, achievement_key, awarded_at)"
                " select ?, key, ? from achievements where key = ?"
                " on conflict (user_id, achievement_key) do nothing",
                (
                    user_id,
                    int(datetime.now(timezone.utc).timestamp()),
                    achievement_key,
                )
            )
            return bool(c.rowcount)

    async def get_achievement_keys_without_svg(self) -> list[str]:
        """Utility function to help operators figure out which achievements don't have image yet"""
        async with self._transaction("r") as c:
            await c.execute(
                "select key from achievements"
                " where svg is null or length(svg) = 0"
                " order by created_at, key"
            )
            rows = await c.fetchall()
            return [row[0] for row in rows]

    async def get_challenge_progress(self, user_id: str, challenge_key: str) -> ChallengeProgress | None:
        async with self._transaction("r") as c:
            await c.execute(
                "select user_id, challenge_key, progress, completed_at,"
                " updated_at, expires_at"
                " from challenge_progress"
                " where user_id = ?"
                " and challenge_key = ?",
                (
                    user_id,
                    challenge_key,
                )
            )
            row = await c.fetchone()
            if not row:
                return None

            return ChallengeProgress(
                user_id=row[0],
                challenge_key=row[1],
                progress=row[2],
                completed_at=timestamp_to_datetime(row[3]),
                updated_at=datetime.fromtimestamp(row[4], tz=timezone.utc),
                expires_at=timestamp_to_datetime(row[5]),
            )

    async def get_user_challenge_progress(self, user_id: str) -> list[ChallengeProgress]:
        """All of the user's challenge progress rows, whatever their state (started, completed or expired).
        Unlike `get_open_challenge_progress` this is meant for display, not for dispatching."""
        async with self._transaction("r") as c:
            await c.execute(
                "select user_id, challenge_key, progress, completed_at,"
                " updated_at, expires_at"
                " from challenge_progress"
                " where user_id = ?"
                " order by challenge_key",
                (user_id,)
            )
            rows = await c.fetchall()
            return [
                ChallengeProgress(
                    user_id=row[0],
                    challenge_key=row[1],
                    progress=row[2],
                    completed_at=timestamp_to_datetime(row[3]),
                    updated_at=datetime.fromtimestamp(row[4], tz=timezone.utc),
                    expires_at=timestamp_to_datetime(row[5]),
                )
                for row in rows
            ]

    async def get_all_challenge_progress(self, challenge_key: str,
                                         completed: bool | None = None) -> list[ChallengeProgress]:
        """All users' progress rows of the challenge, whatever their state (started, completed or expired).
        `completed` narrows them down to the completed (True) or not completed (False) ones,
        None returns both."""
        query = (
            "select user_id, challenge_key, progress, completed_at,"
            " updated_at, expires_at"
            " from challenge_progress"
            " where challenge_key = ?"
        )
        if completed is not None:
            query += " and completed_at is not null" if completed else " and completed_at is null"

        async with self._transaction("r") as c:
            await c.execute(query + " order by user_id", (challenge_key,))
            rows = await c.fetchall()
            return [
                ChallengeProgress(
                    user_id=row[0],
                    challenge_key=row[1],
                    progress=row[2],
                    completed_at=timestamp_to_datetime(row[3]),
                    updated_at=datetime.fromtimestamp(row[4], tz=timezone.utc),
                    expires_at=timestamp_to_datetime(row[5]),
                )
                for row in rows
            ]

    async def get_open_challenge_progress(self, user_id: str,
                                          challenge_keys: list[str]) -> dict[str, ChallengeProgress | None]:
        """Using the provided list of challenges (defined statically in manager) build a list of
        all the challenges that the user can progress in (or already did).
        Uses left join to account for not started challenges, filters out completed or expired challenges."""
        if not challenge_keys:
            return {}

        values = ", ".join("(?)" for _ in challenge_keys)
        async with self._transaction("r") as c:
            await c.execute(
                f"with keys (challenge_key) as (values {values})"
                " select cp.user_id, keys.challenge_key, cp.progress, cp.completed_at,"
                " cp.updated_at, cp.expires_at"
                " from keys"
                " left join challenge_progress cp"
                "  on cp.user_id = ? and cp.challenge_key = keys.challenge_key"
                " where cp.user_id is null"
                "  or (cp.completed_at is null and (cp.expires_at is null or cp.expires_at >= ?))",
                (
                    *challenge_keys,
                    user_id,
                    int(datetime.now(timezone.utc).timestamp()),
                )
            )

            rows = await c.fetchall()
            res: dict[str, ChallengeProgress | None] = {}

            for row in rows:
                challenge_key = row[1]
                if row[0] is None:
                    res[challenge_key] = None
                else:
                    res[challenge_key] = ChallengeProgress(
                        user_id=row[0],
                        challenge_key=row[1],
                        progress=row[2],
                        completed_at=timestamp_to_datetime(row[3]),
                        updated_at=datetime.fromtimestamp(row[4], tz=timezone.utc),
                        expires_at=timestamp_to_datetime(row[5]),
                    )

            return res

    async def save_challenge_progress(self, user_id: str, challenge_key: str, progress: str,
                                      completed_at: datetime | None = None,
                                      expires_at: datetime | None = None) -> None:
        async with self._transaction("w") as c:
            await c.execute(
                "insert into challenge_progress"
                " (user_id, challenge_key, progress, completed_at, updated_at, expires_at)"
                " values (?, ?, ?, ?, ?, ?)"
                " on conflict (user_id, challenge_key) do update set"
                " progress = excluded.progress,"
                " completed_at = excluded.completed_at,"
                " updated_at = excluded.updated_at,"
                " expires_at = excluded.expires_at",
                (
                    user_id,
                    challenge_key,
                    progress,
                    int(completed_at.timestamp()) if completed_at else None,
                    int(datetime.now(timezone.utc).timestamp()),
                    int(expires_at.timestamp()) if expires_at else None,
                ),
            )

    async def get_unrewarded_challenge_user_ids(self, challenge_key: str, achievement_key: str) -> list[str]:
        """returns all user_ids who have completed the given challenge but did not receive an award.
        Used for reconciliation"""
        async with self._transaction("r") as c:
            await c.execute(
                "select cp.user_id from challenge_progress cp"
                " left join user_achievements ua"
                "  on ua.user_id = cp.user_id and ua.achievement_key = ?"
                " where cp.challenge_key = ? and cp.completed_at is not null"
                "  and ua.user_id is null",
                (achievement_key, challenge_key),
            )
            return [row[0] for row in await c.fetchall()]


async def create_connector(config) -> DbConnector:
    data_dir = os.path.abspath(config.data_dir.get())
    os.makedirs(data_dir, exist_ok=True)
    dbfile = os.path.join(data_dir, 'database.sqlite3')
    log.debug(f'Opening database: {dbfile}')
    c = DbConnector(dbfile, config)
    await c.connect()
    return c


def timestamp_to_datetime(timestamp: int | None) -> datetime | None:
    try:
        return datetime.fromtimestamp(timestamp, tz=timezone.utc) if timestamp else None
    except ValueError:
        return None
