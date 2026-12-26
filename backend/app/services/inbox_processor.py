"""Processa um arquivo da inbox até a biblioteca do OPL.

Ordem: preparar tudo em um diretório de trabalho, conferir colisões, instalar na
biblioteca e só então remover os originais. Conteúdo inválido vai para
`inbox/erro/`; falhas do ambiente (disco cheio, permissão) mantêm o arquivo na inbox.
"""

import asyncio
import inspect
import logging
import os
import shutil
import sqlite3
import stat
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from pathlib import Path

from app.config import Settings
from app.core import archive, bincue, iso_reader, zso
from app.core.library import ensure_opl_directories
from app.db.database import Database
from app.db.models import Game, JobStage, JobStatus
from app.services.art_service import ArtService

logger = logging.getLogger(__name__)

ARCHIVE_SUFFIXES = (".zip", ".7z")
IMAGE_SUFFIXES = (".iso", ".zso", ".cue")
SUPPORTED_SUFFIXES = IMAGE_SUFFIXES + ARCHIVE_SUFFIXES
QUARANTINE_DIR_NAME = "erro"
WORK_DIR_NAME = ".tmp"
# Metadados que o macOS grava ao lado de cada arquivo ("._Jogo.iso").
APPLE_DOUBLE_PREFIX = "._"


class InboxError(Exception):
    """Arquivo que não pode entrar na biblioteca."""


@dataclass(frozen=True)
class InboxEvent:
    job_id: int
    source_name: str
    status: JobStatus
    stage: JobStage
    progress: int
    error: str | None = None


EventCallback = Callable[[InboxEvent], Awaitable[None] | None]


@dataclass(frozen=True)
class ProcessResult:
    job_id: int
    status: JobStatus
    games: tuple[Game, ...] = ()
    error: str | None = None
    retained: bool = False
    """O arquivo continua na inbox apesar do erro."""


@dataclass(frozen=True)
class _Prepared:
    image: Path
    info: iso_reader.IsoInfo
    title: str

    @property
    def extension(self) -> str:
        return self.image.suffix.lower().removeprefix(".")


def _remove(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except PermissionError:  # o Windows não apaga arquivos somente leitura
        path.chmod(stat.S_IWRITE)
        path.unlink(missing_ok=True)


def _unique_path(path: Path) -> Path:
    candidate, number = path, 1
    while candidate.exists() or candidate.is_symlink():
        candidate = path.with_name(f"{path.stem}.{number}{path.suffix}")
        number += 1
    return candidate


def _install_file(source: Path, destination: Path) -> bool:
    """Põe `source` em `destination` passando por um `.part` na pasta de destino.

    Devolve `True` se a origem foi movida. Em outro volume ela é copiada e fica
    onde está: quem chama a apaga depois de concluir tudo.
    """
    partial = destination.parent / f".{uuid.uuid4().hex}.part"
    try:
        os.rename(source, partial)
        moved = True
    except OSError:  # outro volume
        moved = False
    try:
        if not moved:
            shutil.copyfile(source, partial)
            if partial.stat().st_size != source.stat().st_size:
                raise OSError("cópia incompleta")
        if destination.exists():
            raise InboxError(f"já existe na biblioteca: {destination.name}")
        os.replace(partial, destination)
    except BaseException:
        if moved:
            os.rename(partial, source)
        else:
            partial.unlink(missing_ok=True)
        raise
    return moved


def _rollback_install(installed: list[tuple[Path, Path, bool]]) -> None:
    """Desfaz, na ordem inversa, os `(origem, destino, movido)` já instalados."""
    for source, destination, moved in reversed(installed):
        try:
            if moved:
                # O rename preserva a data; não sobrescreve um arquivo recém-chegado.
                os.rename(destination, _unique_path(source))
            else:
                _remove(destination)
        except OSError as exc:
            logger.error("não foi possível desfazer a instalação de %s: %s", destination, exc)


class InboxProcessor:
    def __init__(
        self,
        settings: Settings,
        database: Database,
        *,
        on_event: EventCallback | None = None,
        art_service: ArtService | None = None,
    ) -> None:
        self.art_service = art_service
        self.settings = settings
        self.database = database
        self.on_event = on_event
        self.inbox_dir = settings.inbox_dir.resolve()
        self.smb_dir = settings.smb_dir.resolve()
        # O watcher e a API podem pedir o processamento ao mesmo tempo.
        self._lock = asyncio.Lock()

    async def prepare(self) -> None:
        """Cria diretórios e banco e limpa restos de uma execução anterior."""
        self.inbox_dir.mkdir(parents=True, exist_ok=True)
        ensure_opl_directories(self.smb_dir)
        await self.database.initialize()
        await self.database.reset_interrupted_jobs()
        shutil.rmtree(self.inbox_dir / WORK_DIR_NAME, ignore_errors=True)

    async def process(self, path: Path) -> ProcessResult:
        """Processa um arquivo completo que está diretamente na inbox."""
        async with self._lock:
            return await self._process(path)

    async def process_if_present(self, path: Path) -> ProcessResult | None:
        """Como `process`, mas `None` se outro pedido já tirou o arquivo da inbox."""
        async with self._lock:
            if not (path.is_symlink() or path.is_file()):
                return None
            return await self._process(path)

    async def _process(self, path: Path) -> ProcessResult:
        if path.parent.resolve() != self.inbox_dir:
            raise ValueError(f"arquivo fora da inbox: {path}")
        path = self.inbox_dir / path.name
        suffix = path.suffix.lower()
        if suffix not in SUPPORTED_SUFFIXES:
            raise ValueError(f"extensão não suportada: {suffix!r}")

        job_id = await self.database.create_job(path.name)
        sources = [path]
        work_dir = self.inbox_dir / WORK_DIR_NAME / uuid.uuid4().hex
        try:
            if path.is_symlink():
                raise InboxError("links simbólicos não são aceitos")
            if not path.is_file():
                raise FileNotFoundError(f"arquivo não encontrado: {path.name}")
            work_dir.mkdir(parents=True)

            if suffix == ".cue":
                sheet = bincue.parse_cue(path)  # só depois de validado os .bin entram
                sources.extend(sheet.files)
            items = await self._prepare_items(job_id, path, work_dir)
            games, moved = await self._install(job_id, path.name, items)
        except (OSError, sqlite3.Error) as exc:
            logger.warning("falha de ambiente ao processar %s: %s", path.name, exc)
            return await self._fail(job_id, path.name, str(exc), quarantine=())
        except Exception as exc:
            logger.warning("arquivo rejeitado %s: %s", path.name, exc)
            return await self._fail(job_id, path.name, str(exc), quarantine=sources)
        else:
            # O que foi movido já saiu da inbox; um arquivo novo com o mesmo
            # nome não pode ser apagado por engano.
            for source in sources:
                if source in moved:
                    continue
                try:
                    _remove(source)
                except OSError as exc:
                    logger.warning("não foi possível remover %s: %s", source.name, exc)
            await self._report(job_id, path.name, JobStage.DONE, 100, JobStatus.DONE)
            # Só depois de concluído: uma falha aqui não desfaz nem rejeita o jogo.
            games = await self._enrich(games)
            return ProcessResult(job_id, JobStatus.DONE, games=games)
        finally:
            shutil.rmtree(work_dir, ignore_errors=True)

    async def _enrich(self, games: tuple[Game, ...]) -> tuple[Game, ...]:
        """Metadados, artes e CFG, quando há um `ArtService`."""
        if self.art_service is None:
            return games
        enriched: list[Game] = []
        for game in games:
            try:
                game = await self.art_service.enrich_game(game)
            except Exception as exc:
                logger.warning("não foi possível enriquecer %s: %s", game.game_id, exc)
            enriched.append(game)
        return tuple(enriched)

    async def _prepare_items(self, job_id: int, path: Path, work_dir: Path) -> list[_Prepared]:
        if path.suffix.lower() not in ARCHIVE_SUFFIXES:
            return [await self._prepare_image(job_id, path.name, path, work_dir)]

        await self._report(job_id, path.name, JobStage.EXTRACTING, 10)
        extracted = await asyncio.to_thread(
            archive.extract_archive,
            path,
            work_dir / "extracted",
            max_total_bytes=self.settings.archive_max_extracted_bytes,
        )
        images = sorted(
            file
            for file in extracted
            if file.suffix.lower() in IMAGE_SUFFIXES
            and not file.name.startswith(APPLE_DOUBLE_PREFIX)
        )
        if not images:
            raise InboxError("o arquivo compactado não contém imagem (.iso, .zso ou .cue)")
        return [await self._prepare_image(job_id, path.name, image, work_dir) for image in images]

    async def _prepare_image(
        self, job_id: int, source_name: str, image: Path, work_dir: Path
    ) -> _Prepared:
        """Converte, valida e (se configurado) comprime uma imagem."""
        title = iso_reader.title_from_filename(image.stem)
        suffix = image.suffix.lower()

        if suffix == ".cue":
            await self._report(job_id, source_name, JobStage.CONVERTING, 30)
            sheet = bincue.parse_cue(image)
            converted = work_dir / f"{uuid.uuid4().hex}.iso"
            await asyncio.to_thread(bincue.convert_bin_to_iso, image, converted)
            info = await asyncio.to_thread(
                iso_reader.read_iso_info, converted, check_truncation=False
            )
            if sheet.mode is not bincue.TrackMode.MODE1_2048:
                info = replace(info, media=iso_reader.MediaType.CD)  # setores raw: é CD
            image = converted
        else:
            await self._report(job_id, source_name, JobStage.READING, 40)
            if suffix == ".zso":
                await asyncio.to_thread(zso.verify_zso, image)
            info = await asyncio.to_thread(iso_reader.read_iso_info, image)

        if self.settings.zso_auto_compress and image.suffix.lower() == ".iso":
            await self._report(job_id, source_name, JobStage.COMPRESSING, 60)
            compressed = work_dir / f"{uuid.uuid4().hex}.zso"
            await asyncio.to_thread(zso.compress_iso_to_zso, image, compressed)
            await asyncio.to_thread(zso.validate_zso_header, compressed)
            image = compressed

        return _Prepared(image, info, title)

    async def _install(
        self, job_id: int, source_name: str, items: list[_Prepared]
    ) -> tuple[tuple[Game, ...], set[Path]]:
        """Instala e cataloga todos os itens, ou nenhum.

        Devolve os jogos e as imagens de origem que foram movidas.
        """
        await self._report(job_id, source_name, JobStage.INSTALLING, 85)
        ensure_opl_directories(self.smb_dir)

        # Todas as colisões são conferidas antes de instalar o primeiro item.
        planned: dict[str, tuple[_Prepared, Path]] = {}
        for item in items:
            name = iso_reader.opl_filename(
                item.title, item.info.game_id, self.settings.naming_format, item.extension
            )
            destination = self.smb_dir / item.info.media / name
            if not destination.resolve().is_relative_to(self.smb_dir):
                raise InboxError("destino fora da biblioteca")
            variants = [destination.with_name(f"{Path(name).stem}.{ext}") for ext in ("iso", "zso")]
            key = variants[0].relative_to(self.smb_dir).as_posix().casefold()
            if key in planned or any(variant.exists() for variant in variants):
                raise InboxError(f"já existe na biblioteca: {name}")
            planned[key] = (item, destination)

        games: list[Game] = []
        installed: list[tuple[Path, Path, bool]] = []
        try:
            for item, destination in planned.values():
                file_size = item.image.stat().st_size
                moved = await asyncio.to_thread(_install_file, item.image, destination)
                installed.append((item.image, destination, moved))
                games.append(
                    Game(
                        game_id=item.info.game_id,
                        title=iso_reader.sanitize_title(item.title) or item.info.game_id,
                        relative_path=destination.relative_to(self.smb_dir).as_posix(),
                        media=item.info.media.value,
                        format=item.extension,
                        size_bytes=item.info.size_bytes,
                        file_size_bytes=file_size,
                        vmode=item.info.vmode.value,
                        version=item.info.version,
                        job_id=job_id,
                    )
                )
            ids = await self.database.add_games(games)
        except BaseException:
            _rollback_install(installed)
            raise

        recorded = tuple(replace(game, id=row) for game, row in zip(games, ids, strict=True))
        return recorded, {source for source, _, moved in installed if moved}

    def _quarantine(self, files: list[Path]) -> tuple[list[Path], bool]:
        """Move para `inbox/erro/`. Devolve os novos caminhos e se algo ficou para trás."""
        folder = self.inbox_dir / QUARANTINE_DIR_NAME
        moved: list[Path] = []
        retained = False
        for file in files:
            if not (file.exists() or file.is_symlink()):
                continue
            try:
                folder.mkdir(exist_ok=True)
                target = _unique_path(folder / file.name)
                os.rename(file, target)
                moved.append(target)
            except OSError as exc:
                logger.error("não foi possível pôr %s em quarentena: %s", file.name, exc)
                retained = True
        return moved, retained

    async def _fail(
        self, job_id: int, source_name: str, error: str, *, quarantine: list[Path] | tuple[()]
    ) -> ProcessResult:
        moved, retained = self._quarantine(list(quarantine))
        retained = retained or not quarantine
        stage = JobStage.FAILED if retained else JobStage.QUARANTINED
        await self._report(
            job_id,
            source_name,
            stage,
            100,
            JobStatus.ERROR,
            error=error,
            quarantine_path=str(moved[0]) if moved else None,
        )
        return ProcessResult(job_id, JobStatus.ERROR, error=error, retained=retained)

    async def _report(
        self,
        job_id: int,
        source_name: str,
        stage: JobStage,
        progress: int,
        status: JobStatus = JobStatus.PROCESSING,
        *,
        error: str | None = None,
        quarantine_path: str | None = None,
    ) -> None:
        await self.database.update_job(
            job_id,
            status=status,
            stage=stage,
            progress=progress,
            error=error,
            quarantine_path=quarantine_path,
        )
        if self.on_event is None:
            return
        try:
            result = self.on_event(
                InboxEvent(job_id, source_name, status, stage, progress, error)
            )
            if inspect.isawaitable(result):
                await result
        except Exception:
            logger.exception("callback de eventos falhou")
