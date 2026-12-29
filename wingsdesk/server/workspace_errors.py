"""Translate owner-side workspace failures without exposing internal error text."""
import logging
import sqlite3

from fastapi import HTTPException

log = logging.getLogger(__name__)


def public_error(error):
    if isinstance(error, HTTPException):
        status, message = error.status_code, error.detail
    else:
        status, message = getattr(error, "status", None), str(error)
    if type(status) is int and status in (400, 403, 404, 409, 413, 422, 429, 503) and isinstance(message, str) and message:
        return status, message[:1000]
    if isinstance(error, sqlite3.OperationalError) and getattr(error, "sqlite_errorcode", 0) & 255 in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
        return 503, "The workspace database is busy. Try again in a moment."
    log.error("Workspace operation failed", exc_info=error)
    return 409, "The other app could not do this."
