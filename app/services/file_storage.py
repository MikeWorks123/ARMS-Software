from pathlib import Path
from uuid import uuid4
from zipfile import BadZipFile, ZipFile

from flask import current_app
from werkzeug.utils import secure_filename

from app.models import RequestAttachment
from app.services.events import record
from extensions import db

SIGNATURES = {
    "pdf": b"%PDF-",
    "png": b"\x89PNG\r\n\x1a\n",
    "jpg": b"\xff\xd8\xff",
    "jpeg": b"\xff\xd8\xff",
}
OFFICE_CONTENT = {"docx": "word/document.xml", "xlsx": "xl/workbook.xml"}
ALLOWED_EXTENSIONS = set(SIGNATURES) | set(OFFICE_CONTENT)


def validate_attachment(file, extension):
    """Check that the upload has the expected format before retaining it."""
    stream = file.stream
    try:
        if extension in SIGNATURES:
            signature = SIGNATURES[extension]
            valid = stream.read(len(signature)) == signature
        else:
            with ZipFile(stream) as archive:
                names = set(archive.namelist())
                valid = {"[Content_Types].xml", OFFICE_CONTENT[extension]} <= names
    except (BadZipFile, OSError, ValueError):
        valid = False
    finally:
        stream.seek(0)
    if not valid:
        raise ValueError("The file content does not match its extension.")


def save_attachment(request_id, user_id, file):
    if not file or not file.filename:
        raise ValueError("Choose a file to upload.")
    original = secure_filename(file.filename)
    extension = Path(original).suffix.lower().removeprefix(".")
    if extension not in ALLOWED_EXTENSIONS or len(original) > 255:
        raise ValueError("Upload a PDF, PNG, JPEG, Word (.docx), or Excel (.xlsx) file with a short name.")
    validate_attachment(file, extension)

    filename = f"{uuid4().hex}.{extension}"
    folder = Path(current_app.config["UPLOAD_FOLDER"])
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / filename
    attachment = RequestAttachment(
        request_id=request_id,
        uploaded_by=user_id,
        original_filename=original,
        stored_filename=filename,
        content_type="application/octet-stream",
    )
    saved = False
    try:
        with path.open("xb") as target:
            saved = True
            file.save(target)
        db.session.add(attachment)
        record("ATTACHMENT_ADDED", original, request_id, actor=user_id)
        db.session.commit()
    except Exception:
        db.session.rollback()
        if saved:
            path.unlink(missing_ok=True)
        raise
    return attachment
