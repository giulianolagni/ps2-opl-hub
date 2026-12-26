"""Catálogo SQLite assíncrono.

Cada operação abre e fecha a própria conexão: não há estado a encerrar, e no
Windows nenhum handle fica preso no arquivo do banco.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path

import aiosqlite

from app.db.models import Game, InboxJob, JobStage, JobStatus

_SCHEMA = """
CREATE TABLE IF NOT EXISTS inbox_jobs (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    source_name     TEXT    NOT NULL,
    status          TEXT    NOT NULL,
    stage           TEXT    NOT NULL,
    progress        INTEGER NOT NULL DEFAULT 0 CHECK (progress BETWEEN 0 AND 100),
    error           TEXT,
    quarantine_path TEXT,
    created_at      TEXT    NOT NULL,
    updated_at      TEXT    NOT NULL
);
CREATE TABLE IF NOT EXISTS games (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    game_id         TEXT    NOT NULL,
    title           TEXT    NOT NULL,
    relative_path   TEXT    NOT NULL UNIQUE,
    media           TEXT    NOT NULL CHECK (media IN ('CD', 'DVD')),
    format          TEXT    NOT NULL CHECK (format IN ('iso', 'zso')),
    size_bytes      INTEGER NOT NULL,
    file_size_bytes INTEGER NOT NULL,
    vmode           TEXT    NOT NULL,
    version         TEXT,
    has_cover       INTEGER NOT NULL DEFAULT 0,
    art_pending     INTEGER NOT NULL DEFAULT 1,
    job_id          INTEGER REFERENCES inbox_jobs (id) ON DELETE SET NULL,
    created_at      TEXT    NOT NULL,
    updated_at      TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS games_game_id ON games (game_id);
"""

_GAME_COLUMNS = (
    "game_id",
    "title",
    "relative_path",
    "media",
    "format",
    "size_bytes",
    "file_size_bytes",
    "vmode",
    "version",
    "has_cover",
    "art_pending",
    "job_id",
)


def _to_game(row: aiosqlite.Row) -> Game:
    return Game(
        **{
            **dict(row),
            "has_cover": bool(row["has_cover"]),
            "art_pending": bool(row["art_pending"]),
        }
    )


def _now() -> str:
    return datetime.now(UTC).isoformat()


class Database:
    def __init__(self, path: Path) -> None:
        self.path = path

    @asynccontextmanager
    async def _connect(self) -> AsyncIterator[aiosqlite.Connection]:
        async with aiosqlite.connect(self.path, timeout=30) as connection:
            connection.row_factory = aiosqlite.Row
            await connection.execute("PRAGMA foreign_keys = ON")
            yield connection
            await connection.commit()

    async def initialize(self) -> None:
        """Cria o arquivo e as tabelas, se necessário."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        async with self._connect() as connection:
            await connection.executescript(_SCHEMA)

    async def create_job(self, source_name: str) -> int:
        now = _now()
        async with self._connect() as connection:
            cursor = await connection.execute(
                "INSERT INTO inbox_jobs (source_name, status, stage, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?)",
                (source_name, JobStatus.PROCESSING, JobStage.QUEUED, now, now),
            )
            return cursor.lastrowid

    async def update_job(
        self,
        job_id: int,
        *,
        status: JobStatus,
        stage: JobStage,
        progress: int,
        error: str | None = None,
        quarantine_path: str | None = None,
    ) -> None:
        async with self._connect() as connection:
            await connection.execute(
                "UPDATE inbox_jobs SET status = ?, stage = ?, progress = ?, error = ?,"
                " quarantine_path = ?, updated_at = ? WHERE id = ?",
                (status, stage, progress, error, quarantine_path, _now(), job_id),
            )

    async def reset_interrupted_jobs(self) -> int:
        """Marca como erro os trabalhos deixados em andamento por uma execução anterior."""
        async with self._connect() as connection:
            cursor = await connection.execute(
                "UPDATE inbox_jobs SET status = ?, stage = ?, error = ?, updated_at = ?"
                " WHERE status = ?",
                (
                    JobStatus.ERROR,
                    JobStage.FAILED,
                    "processamento interrompido",
                    _now(),
                    JobStatus.PROCESSING,
                ),
            )
            return cursor.rowcount

    async def list_jobs(self) -> list[InboxJob]:
        async with self._connect() as connection:
            rows = await connection.execute_fetchall("SELECT * FROM inbox_jobs ORDER BY id")
        return [
            InboxJob(
                **{
                    **dict(row),
                    "status": JobStatus(row["status"]),
                    "stage": JobStage(row["stage"]),
                }
            )
            for row in rows
        ]

    async def add_games(self, games: list[Game]) -> list[int]:
        """Insere os jogos em uma única transação: ou entram todos, ou nenhum.

        Um registro antigo do mesmo caminho é atualizado.
        """
        now = _now()
        columns = ", ".join(_GAME_COLUMNS)
        marks = ", ".join("?" * len(_GAME_COLUMNS))
        updates = ", ".join(f"{column} = excluded.{column}" for column in _GAME_COLUMNS)
        query = (
            f"INSERT INTO games ({columns}, created_at, updated_at)"
            f" VALUES ({marks}, ?, ?)"
            f" ON CONFLICT (relative_path) DO UPDATE SET {updates},"
            " updated_at = excluded.updated_at"
            " RETURNING id"
        )
        ids: list[int] = []
        async with self._connect() as connection:  # o commit só ocorre sem exceções
            for game in games:
                data = asdict(game)
                values = [data[column] for column in _GAME_COLUMNS]
                rows = await connection.execute_fetchall(query, (*values, now, now))
                ids.append(list(rows)[0]["id"])
        return ids

    async def list_games(
        self,
        *,
        media: str | None = None,
        file_format: str | None = None,
        art_pending: bool | None = None,
        search: str | None = None,
    ) -> list[Game]:
        """Jogos filtrados; `search` procura um trecho do título ou do Game ID."""
        clauses: list[str] = []
        values: list[object] = []
        for column, value in (("media", media), ("format", file_format),
                              ("art_pending", art_pending)):
            if value is not None:
                clauses.append(f"{column} = ?")
                values.append(value)
        if search:
            escaped = search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            clauses.append("(title LIKE ? ESCAPE '\\' OR game_id LIKE ? ESCAPE '\\')")
            values += [f"%{escaped}%"] * 2
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        async with self._connect() as connection:
            rows = await connection.execute_fetchall(
                f"SELECT * FROM games{where} ORDER BY id", values
            )
        return [_to_game(row) for row in rows]

    async def get_game(self, row_id: int) -> Game | None:
        async with self._connect() as connection:
            rows = await connection.execute_fetchall("SELECT * FROM games WHERE id = ?", (row_id,))
        return next((_to_game(row) for row in rows), None)

    async def get_games_by_game_id(self, game_id: str) -> list[Game]:
        """Todos os registros do Game ID (o mesmo jogo pode ter mais de uma imagem)."""
        async with self._connect() as connection:
            rows = await connection.execute_fetchall(
                "SELECT * FROM games WHERE game_id = ? ORDER BY id", (game_id,)
            )
        return [_to_game(row) for row in rows]

    async def update_game(
        self,
        row_id: int,
        *,
        title: str | None = None,
        vmode: str | None = None,
        version: str | None = None,
    ) -> None:
        """Atualiza os metadados informados (`None` mantém o valor atual)."""
        async with self._connect() as connection:
            await connection.execute(
                "UPDATE games SET title = COALESCE(?, title), vmode = COALESCE(?, vmode),"
                " version = COALESCE(?, version), updated_at = ? WHERE id = ?",
                (title, vmode, version, _now(), row_id),
            )

    async def delete_game(self, row_id: int) -> None:
        async with self._connect() as connection:
            await connection.execute("DELETE FROM games WHERE id = ?", (row_id,))

    async def count_games(self) -> tuple[int, int]:
        """`(total, com arte pendente)`."""
        async with self._connect() as connection:
            rows = await connection.execute_fetchall(
                "SELECT COUNT(*), COALESCE(SUM(art_pending), 0) FROM games"
            )
        total, pending = list(rows)[0]
        return total, pending

    async def set_art_status(self, game_id: str, *, has_cover: bool, art_pending: bool) -> None:
        async with self._connect() as connection:
            await connection.execute(
                "UPDATE games SET has_cover = ?, art_pending = ?, updated_at = ?"
                " WHERE game_id = ?",
                (has_cover, art_pending, _now(), game_id),
            )
