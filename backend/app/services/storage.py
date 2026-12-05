import hashlib
import re
import zipfile
from pathlib import Path

from fastapi import HTTPException, UploadFile

from app.config import get_settings

ALLOWED_EXTENSIONS = {".pdf", ".xlsx", ".csv", ".eml", ".png", ".jpg", ".jpeg", ".tif", ".tiff"}


def safe_filename(value: str) -> str:
    name = Path(value.replace("\\", "/")).name
    clean = re.sub(r"[^A-Za-z0-9._ -]", "_", name).strip(" .")
    return clean[:240] or "upload"


async def store_upload(upload: UploadFile) -> tuple[str, bytes, str, int]:
    content = await upload.read(get_settings().max_upload_bytes + 1)
    if not content:
        raise HTTPException(status_code=422, detail="Uploaded file is empty.")
    if len(content) > get_settings().max_upload_bytes:
        raise HTTPException(status_code=413, detail="Uploaded file exceeds the configured size limit.")
    return store_content(upload.filename or "upload", content, upload.content_type or "application/octet-stream")


def store_content(filename: str, content: bytes, content_type: str) -> tuple[str, bytes, str, int]:
    filename = safe_filename(filename)
    extension = Path(filename).suffix.lower()
    if extension not in ALLOWED_EXTENSIONS:
        raise HTTPException(status_code=415, detail=f"Unsupported file type: {extension or 'unknown'}.")
    if not content:
        raise HTTPException(status_code=422, detail="Uploaded file is empty.")
    if len(content) > get_settings().max_upload_bytes:
        raise HTTPException(status_code=413, detail="Uploaded file exceeds the configured size limit.")
    if extension == ".pdf" and not content.startswith(b"%PDF-"):
        raise HTTPException(status_code=415, detail="File content does not match PDF format.")
    if extension in {".xlsx", ".xls"}:
        if not content.startswith(b"PK"):
            raise HTTPException(status_code=415, detail="Spreadsheet content is not a valid XLSX archive.")
        try:
            import io

            with zipfile.ZipFile(io.BytesIO(content)) as archive:
                total_uncompressed = 0
                for member in archive.infolist():
                    if member.filename.startswith(("/", "\\")) or ".." in Path(member.filename).parts:
                        raise HTTPException(status_code=415, detail="Unsafe path in spreadsheet archive.")
                    total_uncompressed += member.file_size
                if total_uncompressed > get_settings().max_upload_bytes * 20:
                    raise HTTPException(status_code=413, detail="Spreadsheet archive expands beyond the safety limit.")
        except zipfile.BadZipFile:
            raise HTTPException(status_code=415, detail="Spreadsheet archive is corrupt.")
    if extension in {".png"} and not content.startswith(b"\x89PNG\r\n\x1a\n"):
        raise HTTPException(status_code=415, detail="File content does not match PNG format.")
    if extension in {".jpg", ".jpeg"} and not content.startswith(b"\xff\xd8"):
        raise HTTPException(status_code=415, detail="File content does not match JPEG format.")
    digest = hashlib.sha256(content).hexdigest()
    storage_key = f"{digest[:2]}/{digest}"
    target = get_settings().storage_path / storage_key
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.exists():
        target.write_bytes(content)
    return filename, content, content_type, len(content)
