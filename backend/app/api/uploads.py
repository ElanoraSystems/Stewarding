import io
import re
import uuid
from datetime import timedelta
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, UploadFile, status
from fastapi.responses import FileResponse
from PIL import Image, ImageOps, UnidentifiedImageError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import timeutil
from ..config import settings
from ..db import get_db
from ..deps import current_user, scoped_locations
from ..models import Employee, EmployeeLocation, Upload, User
from ..permissions import MANAGER

router = APIRouter(prefix="/api/uploads", tags=["uploads"])

MAX_BYTES = 5 * 1024 * 1024
MAX_PIXELS = 40_000_000
PER_DAY = 300  # uploads one person may make in a day
NAME_RE = re.compile(r"^[0-9a-f]{32}\.(jpg|png|webp|pdf)$")
FORMAT = {"jpg": "JPEG", "png": "PNG", "webp": "WEBP"}


def file_kind(head: bytes) -> str | None:
    if head.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "webp"
    if head.startswith(b"%PDF"):
        return "pdf"
    return None


def upload_path(name: str) -> Path:
    return Path(settings.upload_dir) / name


def is_valid_evidence(name: str | None) -> bool:
    return bool(name and NAME_RE.match(name) and upload_path(name).is_file())


def clean_image(kind: str, data: bytes) -> bytes:
    """Re-encodes a picture without its metadata (where it was taken, the device), turned upright first; a file that is not really a picture is refused."""
    try:
        with Image.open(io.BytesIO(data)) as picture:
            if picture.width * picture.height > MAX_PIXELS:
                raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "The picture is too large")
            picture = ImageOps.exif_transpose(picture)
            if kind == "jpg" and picture.mode not in ("RGB", "L"):
                picture = picture.convert("RGB")
            out = io.BytesIO()
            picture.save(out, FORMAT[kind], **({"quality": 90} if kind != "png" else {}))
            return out.getvalue()
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "That is not a readable picture") from None


@router.post("", status_code=201)
async def upload(file: UploadFile, user: User = Depends(current_user), db: Session = Depends(get_db)):
    now = timeutil.utc_now()
    if db.scalar(select(func.count(Upload.name)).where(Upload.user_id == user.id, Upload.created_at >= now - timedelta(days=1))) >= PER_DAY:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many files today, try again tomorrow")
    data = await file.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise HTTPException(413, "File exceeds 5 MB")
    kind = file_kind(data[:16])
    if not kind:
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "Only JPEG, PNG, WebP or PDF files are accepted")
    if kind != "pdf":
        data = clean_image(kind, data)
    name = f"{uuid.uuid4().hex}.{kind}"
    Path(settings.upload_dir).mkdir(parents=True, exist_ok=True)
    upload_path(name).write_bytes(data)
    db.add(Upload(name=name, user_id=user.id, size=len(data), created_at=now))
    db.commit()
    return {"name": name}


def _outlets(db: Session, user_id: int) -> set[int]:
    return set(db.scalars(select(EmployeeLocation.location_id).join(Employee, Employee.id == EmployeeLocation.employee_id).where(Employee.user_id == user_id)))


def may_open(db: Session, user: User, row: Upload | None) -> bool:
    """The uploader, managers, anyone not tied to an outlet, and people who share an outlet with the uploader. A file from before uploads were recorded stays open to staff."""
    if row is None or row.user_id == user.id or user.role.tier == MANAGER:
        return True
    mine = scoped_locations(user, db)
    theirs = _outlets(db, row.user_id)
    return mine is None or not theirs or bool(mine & theirs)


@router.get("/{name}")
def download(name: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if not NAME_RE.match(name) or not upload_path(name).is_file() or not may_open(db, user, db.get(Upload, name)):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "File not found")
    return FileResponse(upload_path(name))
