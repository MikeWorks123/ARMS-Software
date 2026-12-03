
import os
import uuid

from flask import current_app
from werkzeug.utils import secure_filename

from extensions import db
from app.models import RequestAttachment

ALLOWED_EXTENSIONS = {
    "pdf", "png", "jpg", "jpeg", "docx", "xlsx"
}


def save_attachment(request_id, user_id, file):
    if not file or not file.filename:
        raise ValueError("No file selected.")

    original = secure_filename(file.filename)

    if "." not in original:
        raise ValueError("Invalid file extension.")

    extension = original.rsplit(".", 1)[1].lower()

    if extension not in ALLOWED_EXTENSIONS:
        raise ValueError("File type not allowed.")

    filename = f"{uuid.uuid4().hex}.{extension}"

    folder = current_app.config["UPLOAD_FOLDER"]
    os.makedirs(folder, exist_ok=True)

    path = os.path.join(folder, filename)

    record = RequestAttachment(
        request_id=request_id,
        uploaded_by=user_id,
        original_filename=original,
        stored_filename=filename,
        content_type=file.mimetype
    )

    try:
        file.save(path)
        db.session.add(record)
        db.session.commit()
    except Exception:
        db.session.rollback()
        if os.path.isfile(path):
            os.remove(path)
        raise

    return record
