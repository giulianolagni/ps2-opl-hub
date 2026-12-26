"""Tradução das exceções de domínio em respostas HTTP.

Só tipos próprios do projeto: um `ValueError` qualquer continua sendo erro 500.
"""

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.ps2 import mc_backup, opl_updater, paths
from app.ps2.ftp_client import Ps2FtpError, Ps2NotFoundError
from app.services import mx4sio_sync
from app.services.ps2_ftp_service import Ps2BusyError, Ps2NotConfiguredError

# Vale a classe mais específica (ordem de herança), não a ordem desta tabela.
STATUS_CODES: dict[type[Exception], int] = {
    paths.ForbiddenPs2PathError: 403,
    paths.Ps2PathError: 400,
    mc_backup.ConfirmationRequiredError: 400,
    mc_backup.BackupNotFoundError: 404,
    mc_backup.BackupIntegrityError: 409,
    opl_updater.InvalidElfError: 400,
    Ps2NotFoundError: 404,
    Ps2BusyError: 409,
    Ps2NotConfiguredError: 503,
    Ps2FtpError: 502,
    mx4sio_sync.MissingMx4sioMarkerError: 403,
    mx4sio_sync.ForbiddenMountError: 403,
    mx4sio_sync.InvalidMountError: 400,
    mx4sio_sync.UnknownGameError: 404,
    mx4sio_sync.Mx4sioError: 409,
}


def register_error_handlers(app: FastAPI) -> None:
    def handler_for(status: int):
        async def handler(request: Request, exc: Exception) -> JSONResponse:
            content: dict[str, object] = {"detail": str(exc)}
            if isinstance(exc, opl_updater.OplUpdateError):
                content["rollback_succeeded"] = exc.rollback_succeeded
                content["backup_id"] = exc.backup_id
            return JSONResponse(content, status_code=status)

        return handler

    for error, status in STATUS_CODES.items():
        app.add_exception_handler(error, handler_for(status))
