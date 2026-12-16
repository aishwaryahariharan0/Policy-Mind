"""Safe PDF ingestion: validate, store, register and index policy PDFs.

Upload pipeline (``ingest_pdf_upload``)
  1. Check the size, the real file type (PDF header + a successful parse),
     that it is not password protected, has readable text and a sane page
     count.
  2. Compute a SHA-256 content hash (used to refuse duplicate files).
  3. Save the file under a name WE generate (the user-supplied name is never
     used on disk, so path tricks such as ``../../x.pdf`` cannot work).
  4. Register document, version and permissions in ONE database transaction;
     if that fails the stored file is removed again.
  5. Rebuild the search index so the new policy becomes searchable.

Settings (environment variables, all optional)
  POLICY_DATA_DIR   folder that holds the PDFs (default: <project>/data)
  MAX_UPLOAD_MB     largest accepted upload in MB (default 20)
  MAX_PDF_PAGES     largest accepted page count (default 300)
"""

import hashlib
import logging
import os
import re
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path

import pymupdf

from app.document_version_service import (
    VersionNotFoundError,
    VersionValidationError,
    adopt_legacy_document,
    create_policy_version,
    delete_document_record,
    normalise_policy_key,
    normalise_version_label,
)

logger = logging.getLogger("policymind.ingestion")

PROJECT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_MAX_UPLOAD_MB = 20
DEFAULT_MAX_PAGES = 300
MIN_TEXT_CHARACTERS = 20

_index_lock = threading.Lock()


class IngestionError(ValueError):
    """The PDF was rejected (wrong type, too large, unreadable, ...)."""


class UploadTooLargeError(IngestionError):
    """The upload exceeds the configured size limit."""


@dataclass(frozen=True)
class PdfInfo:
    page_count: int
    text_characters: int
    content_hash: str
    size_bytes: int


# ----------------------------------------------------------------------
# Settings
# ----------------------------------------------------------------------

def get_data_dir() -> Path:
    """Folder that holds the policy PDFs (also read by rag.py)."""

    configured = os.getenv("POLICY_DATA_DIR")
    return Path(configured).resolve() if configured else PROJECT_DIR / "data"


def _env_int(name: str, default: int, minimum: int = 1) -> int:
    try:
        return max(minimum, int(os.getenv(name, default)))
    except ValueError:
        return default


def get_max_upload_bytes() -> int:
    return _env_int("MAX_UPLOAD_MB", DEFAULT_MAX_UPLOAD_MB) * 1024 * 1024


def get_max_pages() -> int:
    return _env_int("MAX_PDF_PAGES", DEFAULT_MAX_PAGES)


# ----------------------------------------------------------------------
# Validation
# ----------------------------------------------------------------------

def sanitize_filename(filename: str) -> str:
    """Return a safe file name: no folders, only ``[A-Za-z0-9._-]``."""

    name = (filename or "").replace("\\", "/").split("/")[-1].strip()
    name = re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip(".-_")

    if not name:
        raise IngestionError("A file name is required.")

    if not name.lower().endswith(".pdf"):
        raise IngestionError("Only PDF files (.pdf) are accepted.")

    stem = re.sub(r"\.pdf$", "", name, flags=re.IGNORECASE)[:100]
    stem = stem.strip(".-_") or "document"

    return f"{stem}.pdf"


def validate_pdf_bytes(data: bytes) -> PdfInfo:
    """Check that ``data`` is a readable, unencrypted PDF with real text."""

    if not data:
        raise IngestionError("The uploaded file is empty.")

    if len(data) > get_max_upload_bytes():
        raise UploadTooLargeError(
            f"The file is larger than {get_max_upload_bytes() // (1024 * 1024)} MB."
        )

    if not data.lstrip(b"\x00\t\r\n ")[:5] == b"%PDF-":
        raise IngestionError("The file is not a valid PDF document.")

    try:
        document = pymupdf.open(stream=data, filetype="pdf")
    except Exception as error:  # noqa: BLE001 - parser errors vary
        raise IngestionError("The PDF could not be read.") from error

    try:
        if document.needs_pass or document.is_encrypted:
            raise IngestionError("Password-protected PDFs are not supported.")

        page_count = document.page_count

        if page_count < 1:
            raise IngestionError("The PDF has no pages.")

        if page_count > get_max_pages():
            raise IngestionError(
                f"The PDF has more than {get_max_pages()} pages."
            )

        text_characters = 0

        try:
            for page in document:
                text_characters += len("".join(page.get_text().split()))
        except Exception as error:  # noqa: BLE001
            raise IngestionError("The PDF text could not be extracted.") from error

    finally:
        document.close()

    if text_characters < MIN_TEXT_CHARACTERS:
        raise IngestionError(
            "The PDF contains no readable text. Scanned (image-only) PDFs "
            "are not supported because OCR is not available."
        )

    return PdfInfo(
        page_count=page_count,
        text_characters=text_characters,
        content_hash=hashlib.sha256(data).hexdigest(),
        size_bytes=len(data),
    )


def build_storage_filename(
    policy_key: str,
    version_label: str,
    content_hash: str,
) -> str:
    """Generate the on-disk name, e.g. ``leave-policy_v2_1a2b3c4d.pdf``."""

    label = re.sub(r"[^a-z0-9]+", "-", version_label.lower()).strip("-") or "v"

    return f"{policy_key}_{label}_{content_hash[:8]}.pdf"


def resolve_managed_path(file_path: str) -> Path:
    """Resolve a stored path and ensure it lies inside the data folder.

    Raises IngestionError otherwise, so a manipulated database value can
    never make the application read or delete files elsewhere.
    """

    data_dir = get_data_dir().resolve()
    candidate = Path(file_path)

    if not candidate.is_absolute():
        # Stored paths are relative to the project (e.g. "data/x.pdf") or
        # simply a file name inside the data folder.
        by_project = (PROJECT_DIR / candidate).resolve()
        candidate = by_project if by_project.is_relative_to(data_dir) else data_dir / candidate.name

    resolved = candidate.resolve()

    if not resolved.is_relative_to(data_dir):
        raise IngestionError("The file is outside the policy data folder.")

    return resolved


def _write_file_atomically(directory: Path, filename: str, data: bytes) -> Path:
    """Write bytes to ``directory/filename`` without a half-written file."""

    directory.mkdir(parents=True, exist_ok=True)
    target = directory / filename

    if target.exists():
        raise IngestionError("A file with this name already exists.")

    handle, temporary_name = tempfile.mkstemp(
        dir=directory, prefix=".upload-", suffix=".tmp"
    )

    try:
        with os.fdopen(handle, "wb") as temporary_file:
            temporary_file.write(data)

        os.replace(temporary_name, target)

    except Exception:
        Path(temporary_name).unlink(missing_ok=True)
        raise

    return target


# ----------------------------------------------------------------------
# Search index
# ----------------------------------------------------------------------

def refresh_index() -> bool:
    """Rebuild the retrieval index. Returns True on success.

    Failures are logged, not raised: a policy that was saved correctly
    should not look like a failed upload because indexing hiccuped. The
    index also refreshes on the next server start.
    """

    with _index_lock:
        try:
            from app.rag import refresh_search_index

            refresh_search_index()
            return True

        except Exception:  # noqa: BLE001
            logger.exception("The search index could not be rebuilt.")
            return False


# ----------------------------------------------------------------------
# Public operations
# ----------------------------------------------------------------------

def ingest_pdf_upload(
    *,
    data: bytes,
    original_filename: str,
    title: str,
    policy_key: str,
    version_label: str,
    effective_from,
    uploaded_by: int | None,
    description: str | None = None,
    role_names=None,
) -> dict:
    """Validate, store, register and index one uploaded PDF version."""

    sanitize_filename(original_filename)  # rejects non-PDF names early
    policy_key = normalise_policy_key(policy_key)
    version_label = normalise_version_label(version_label)

    info = validate_pdf_bytes(data)

    storage_name = build_storage_filename(
        policy_key, version_label, info.content_hash
    )
    data_dir = get_data_dir()
    stored_path = _write_file_atomically(data_dir, storage_name, data)

    try:
        version = create_policy_version(
            policy_key=policy_key,
            version_label=version_label,
            title=title,
            effective_from=effective_from,
            filename=storage_name,
            file_path=f"data/{storage_name}",
            content_hash=info.content_hash,
            page_count=info.page_count,
            uploaded_by=uploaded_by,
            description=description,
            role_names=role_names,
        )

    except Exception:
        stored_path.unlink(missing_ok=True)
        raise

    version["index_refreshed"] = refresh_index()

    return version


def inspect_existing_pdf(file_path: str) -> tuple[Path, PdfInfo]:
    """Validate a PDF that is already inside the data folder."""

    path = resolve_managed_path(file_path)

    if not path.is_file():
        raise IngestionError("The PDF file was not found in the data folder.")

    return path, validate_pdf_bytes(path.read_bytes())


def adopt_existing_document(
    *,
    document_id: int,
    file_path: str,
    policy_key: str,
    version_label: str,
    effective_from,
    actor_user_id: int | None,
) -> dict:
    """Attach version data to a document that was registered earlier."""

    _, info = inspect_existing_pdf(file_path)

    return adopt_legacy_document(
        document_id=document_id,
        policy_key=policy_key,
        version_label=version_label,
        effective_from=effective_from,
        content_hash=info.content_hash,
        page_count=info.page_count,
        actor_user_id=actor_user_id,
    )


def remove_document(document_id: int, actor_user_id: int | None) -> dict:
    """Delete a document's records and its PDF, then refresh the index.

    The database change is committed first; the file is deleted only if it
    is inside the data folder.
    """

    removed = delete_document_record(document_id, actor_user_id)

    file_removed = False

    try:
        path = resolve_managed_path(removed["file_path"] or removed["filename"])
        path.unlink(missing_ok=True)
        file_removed = True

    except (IngestionError, OSError):
        logger.warning(
            "The PDF for document %s was not removed from disk.", document_id
        )

    removed["file_removed"] = file_removed
    removed["index_refreshed"] = refresh_index()

    return removed


__all__ = [
    "IngestionError",
    "PdfInfo",
    "UploadTooLargeError",
    "VersionNotFoundError",
    "VersionValidationError",
    "adopt_existing_document",
    "build_storage_filename",
    "get_data_dir",
    "ingest_pdf_upload",
    "inspect_existing_pdf",
    "refresh_index",
    "remove_document",
    "resolve_managed_path",
    "sanitize_filename",
    "validate_pdf_bytes",
]
