"""Shared secure file upload helper with extension and magic-byte validation."""

import os
import uuid
from flask_babel import gettext as _

MAGIC_SIGNATURES = {
    "jpg": (b"\xff\xd8\xff",),
    "jpeg": (b"\xff\xd8\xff",),
    "png": (b"\x89PNG\r\n\x1a\n",),
    "pdf": (b"%PDF-",),
}


def _is_valid_webp(file_bytes):
    """Validate WEBP RIFF header."""
    return len(file_bytes) >= 12 and file_bytes[:4] == b"RIFF" and file_bytes[8:12] == b"WEBP"


def validate_and_save_upload(
    file_storage,
    upload_folder,
    prefix="file",
    allowed_exts=None,
    max_bytes=5 * 1024 * 1024,
    optional=True,
):
    """Validate extension + magic bytes and save with a randomized UUID filename.

    Returns (saved_filename_or_None, error_message_or_None).
    """
    if not file_storage or not getattr(file_storage, "filename", ""):
        if optional:
            return None, None
        return None, _("Please select a file to upload.")

    raw_name = file_storage.filename.strip()
    if "." not in raw_name:
        return None, _("Uploaded file must have a valid extension.")

    ext = raw_name.rsplit(".", 1)[1].lower()
    allowed = allowed_exts or {"jpg", "jpeg", "png", "pdf"}
    if ext not in allowed:
        allowed_str = ", ".join(sorted(e.upper() for e in allowed))
        return None, _("Only %(exts)s files are allowed.", exts=allowed_str)

    file_bytes = file_storage.read()
    if not file_bytes:
        return None, _("Uploaded file is empty.")
    if len(file_bytes) > max_bytes:
        mb = round(max_bytes / (1024 * 1024))
        return None, _("Uploaded file exceeds the %(mb)s MB limit.", mb=mb)

    if ext == "webp":
        if not _is_valid_webp(file_bytes):
            return None, _("The uploaded file contents do not match a valid WEBP image.")
    else:
        sigs = MAGIC_SIGNATURES.get(ext, ())
        if not any(file_bytes.startswith(sig) for sig in sigs):
            return None, _("The uploaded file contents do not match a valid %(ext)s file.", ext=ext.upper())

    os.makedirs(upload_folder, exist_ok=True)
    safe_name = f"{prefix}_{uuid.uuid4().hex}.{ext}"
    dest_path = os.path.join(upload_folder, safe_name)
    with open(dest_path, "wb") as fh:
        fh.write(file_bytes)

    return safe_name, None
