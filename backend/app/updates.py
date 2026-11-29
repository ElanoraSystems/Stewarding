"""Shared handling of update requests and of values the database cannot hold, so a bad request gets a clear 4xx instead of a server error."""
from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy.exc import DataError, IntegrityError, StatementError

MAX_INT = 2 ** 31 - 1


def changes(body: BaseModel, model) -> dict:
    """The fields the caller sent. An explicit null clears a field only where the table allows it: a required field is refused with 422, and a key that is not a column
    (a list of ids, a role) is treated as not sent."""
    data = body.model_dump(exclude_unset=True)
    columns = model.__table__.columns
    for key in [k for k, v in data.items() if v is None]:
        column = columns.get(key)
        if column is None:
            del data[key]
        elif not column.nullable:
            raise HTTPException(422, f"{key.replace('_', ' ').capitalize()} cannot be empty")
    return data


def _refuse(message: str, code: int = 422) -> JSONResponse:
    return JSONResponse({"detail": message}, status_code=code)


def too_large(request: Request, exc: OverflowError) -> JSONResponse:
    return _refuse("A number is too large")


def bad_value(request: Request, exc: Exception) -> JSONResponse:
    """A value the database refuses: a missing required field, a reference to something that does not exist, a number out of range."""
    if isinstance(exc, StatementError) and isinstance(exc.orig, OverflowError):
        return too_large(request, exc.orig)
    if isinstance(exc, IntegrityError) and any(word in str(exc.orig).lower() for word in ("unique", "duplicate")):
        return _refuse("That already exists", 409)
    if isinstance(exc, (DataError, IntegrityError)):
        return _refuse("A value is missing, out of range, or refers to something that does not exist")
    raise exc


def install(app) -> None:
    app.add_exception_handler(OverflowError, too_large)
    for kind in (DataError, IntegrityError, StatementError):
        app.add_exception_handler(kind, bad_value)
