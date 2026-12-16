"""Document management endpoints (/documents).

Who may do what
  HR + Admin   list, view, register, upload, archive/restore, set version data
  Admin only   delete, change role permissions, rebuild the index
  Any user     download a PDF their role is allowed to read (/{id}/file)

Every check runs on the server for each request; hiding a button in the
frontend is never relied on.
"""

import logging
from typing import Annotated, Optional

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    UploadFile,
    status,
)
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app.audit_service import write_audit_log
from app.auth import get_current_user
from app.document_service import (
    activate_document,
    archive_document,
    create_document,
    get_document_by_id,
    get_document_roles,
    list_documents,
    role_can_read_document,
    set_document_roles,
)
from app.document_version_service import (
    VersionConflictError,
    VersionError,
    VersionNotFoundError,
    VersionValidationError,
    get_version_by_document_id,
    list_versions,
    set_version_archived,
)
from app.ingestion import (
    IngestionError,
    UploadTooLargeError,
    adopt_existing_document,
    get_max_upload_bytes,
    ingest_pdf_upload,
    inspect_existing_pdf,
    refresh_index,
    remove_document,
    resolve_managed_path,
)

logger = logging.getLogger("policymind.documents")

router = APIRouter(
    prefix="/documents",
    tags=["Document Management"],
)


# ============================================================
# AUTHORIZATION
# ============================================================

def require_document_manager(
    current_user: Annotated[dict, Depends(get_current_user)],
):
    """HR and Admin can manage policy documents."""

    role_name = current_user.get("role_name")

    if role_name not in {"HR", "Admin"}:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to manage documents.",
        )

    return current_user


def require_document_admin(
    current_user: Annotated[dict, Depends(get_current_user)],
):
    """Destructive and access-control actions are Admin only."""

    if current_user.get("role_name") != "Admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Administrator access is required.",
        )

    return current_user


Manager = Annotated[dict, Depends(require_document_manager)]
AdminOnly = Annotated[dict, Depends(require_document_admin)]
CurrentUser = Annotated[dict, Depends(get_current_user)]


# ============================================================
# REQUEST MODELS
# ============================================================

class DocumentCreateRequest(BaseModel):
    """Register a PDF that already sits in the data folder."""

    filename: str = Field(min_length=1, max_length=255)
    title: str = Field(min_length=1, max_length=255)
    file_path: str = Field(min_length=1, max_length=1000)
    description: Optional[str] = Field(default=None, max_length=2000)
    roles: Optional[list[str]] = None


class VersionInfoRequest(BaseModel):
    policy_key: str = Field(min_length=1, max_length=100)
    version_label: str = Field(min_length=1, max_length=50)
    effective_from: str = Field(min_length=8, max_length=10)


class RolesRequest(BaseModel):
    roles: list[str] = Field(min_length=1, max_length=3)


# ============================================================
# ERROR TRANSLATION
# ============================================================

def _raise_http(error: Exception):
    """Convert service errors into HTTP errors."""

    if isinstance(error, VersionNotFoundError):
        code = status.HTTP_404_NOT_FOUND
    elif isinstance(error, VersionConflictError):
        code = status.HTTP_409_CONFLICT
    elif isinstance(error, UploadTooLargeError):
        code = 413
    elif isinstance(error, (VersionValidationError, IngestionError, ValueError)):
        code = status.HTTP_400_BAD_REQUEST
    else:
        raise error

    raise HTTPException(status_code=code, detail=str(error)) from error


def _parse_roles(value: Optional[str]) -> Optional[list[str]]:
    """Turn 'HR, Admin' from a form field into a list (None = default)."""

    if value is None or not value.strip():
        return None

    return [part.strip() for part in value.split(",") if part.strip()]


# ============================================================
# 1. LIST / REGISTER / UPLOAD
# ============================================================

@router.get("")
def get_all_documents(
    current_user: Manager,
    include_archived: bool = Query(default=False),
):
    documents = list_documents(include_archived=include_archived)

    return {
        "total": len(documents),
        "documents": documents,
    }


@router.post("", status_code=status.HTTP_201_CREATED)
def add_document(request: DocumentCreateRequest, current_user: Manager):
    """Register a PDF that is already in the data folder."""

    try:
        path, _ = inspect_existing_pdf(request.file_path)

        if path.name != request.filename.strip():
            raise ValueError("The filename must match the PDF file name.")

        document_id = create_document(
            filename=path.name,
            title=request.title,
            file_path=f"data/{path.name}",
            description=request.description,
            uploaded_by=current_user["user_id"],
            role_names=request.roles,
        )

    except (IngestionError, ValueError) as error:
        _raise_http(error)

    write_audit_log(
        "document.register",
        actor_user_id=current_user["user_id"],
        target_type="document",
        target_id=document_id,
    )
    refresh_index()

    return {
        "message": "Document registered successfully.",
        "document_id": document_id,
    }


@router.post("/upload", status_code=status.HTTP_201_CREATED)
def upload_document(
    current_user: Manager,
    file: UploadFile = File(...),
    title: str = Form(..., max_length=255),
    policy_key: str = Form(..., max_length=100),
    version_label: str = Form(..., max_length=50),
    effective_from: str = Form(..., max_length=10),
    description: Optional[str] = Form(default=None, max_length=2000),
    roles: Optional[str] = Form(default=None, max_length=100),
):
    """Upload a PDF as a (new version of a) policy."""

    limit = get_max_upload_bytes()
    data = file.file.read(limit + 1)  # never read more than the limit + 1

    if len(data) > limit:
        raise HTTPException(
            status_code=413,
            detail=f"The file is larger than {limit // (1024 * 1024)} MB.",
        )

    try:
        version = ingest_pdf_upload(
            data=data,
            original_filename=file.filename or "",
            title=title,
            policy_key=policy_key,
            version_label=version_label,
            effective_from=effective_from,
            uploaded_by=current_user["user_id"],
            description=description,
            role_names=_parse_roles(roles),
        )

    except (VersionError, IngestionError, ValueError) as error:
        _raise_http(error)

    return {
        "message": "Document uploaded successfully.",
        "document": version,
    }


# ============================================================
# 2. VERSIONS AND INDEX (declared before /{document_id})
# ============================================================

@router.get("/versions")
def get_versions(
    current_user: Manager,
    policy_key: Optional[str] = Query(default=None, max_length=100),
):
    try:
        versions = list_versions(policy_key)
    except VersionValidationError as error:
        _raise_http(error)

    return {"total": len(versions), "versions": versions}


@router.post("/reindex")
def rebuild_search_index(current_user: AdminOnly):
    """Rebuild the search index from the PDFs in the data folder."""

    if not refresh_index():
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="The search index could not be rebuilt. See the server log.",
        )

    write_audit_log(
        "index.rebuild",
        actor_user_id=current_user["user_id"],
    )

    return {"message": "Search index rebuilt.", "index_refreshed": True}


# ============================================================
# 3. SINGLE DOCUMENT
# ============================================================

@router.get("/{document_id}")
def get_document(document_id: int, current_user: Manager):
    document = get_document_by_id(document_id)

    if document is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Document not found.",
        )

    return document


@router.get("/{document_id}/file")
def download_document(document_id: int, current_user: CurrentUser):
    """Return the PDF if the caller's role is allowed to read it."""

    document = get_document_by_id(document_id)
    role_name = current_user["role_name"]

    is_manager = role_name in {"HR", "Admin"}
    allowed = is_manager or role_can_read_document(role_name, document_id)

    # The same answer for "missing" and "not allowed" avoids revealing
    # which documents exist.
    if document is None or not allowed:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Document not found.",
        )

    try:
        path = resolve_managed_path(document["file_path"] or document["filename"])
    except IngestionError as error:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Document file not found.",
        ) from error

    if not path.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Document file not found.",
        )

    return FileResponse(
        path,
        media_type="application/pdf",
        filename=document["filename"],
        content_disposition_type="inline",
    )


# ============================================================
# 4. ARCHIVE / ACTIVATE
# ============================================================

@router.patch("/{document_id}/archive")
def archive_existing_document(document_id: int, current_user: Manager):
    try:
        if get_version_by_document_id(document_id):
            set_version_archived(document_id, True, current_user["user_id"])
            archived = True
        else:
            archived = archive_document(document_id)

            if archived:
                write_audit_log(
                    "document.archive",
                    actor_user_id=current_user["user_id"],
                    target_type="document",
                    target_id=document_id,
                )

    except VersionError as error:
        _raise_http(error)

    if not archived:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Document not found or already archived.",
        )

    return {
        "message": "Document archived successfully.",
        "document_id": document_id,
        "is_active": False,
    }


@router.patch("/{document_id}/activate")
def activate_existing_document(document_id: int, current_user: Manager):
    try:
        version = get_version_by_document_id(document_id)

        if version:
            version = set_version_archived(
                document_id, False, current_user["user_id"]
            )
            activated = True
            is_active = bool(version["is_active"])
        else:
            activated = activate_document(document_id)
            is_active = True

            if activated:
                write_audit_log(
                    "document.restore",
                    actor_user_id=current_user["user_id"],
                    target_type="document",
                    target_id=document_id,
                )

    except VersionError as error:
        _raise_http(error)

    if not activated:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Document not found or already active.",
        )

    return {
        "message": "Document activated successfully.",
        "document_id": document_id,
        "is_active": is_active,
    }


# ============================================================
# 5. VERSION DATA FOR AN EXISTING DOCUMENT
# ============================================================

@router.put("/{document_id}/version")
def set_document_version(
    document_id: int,
    request: VersionInfoRequest,
    current_user: Manager,
):
    """Attach policy key / version label / effective date to a document."""

    document = get_document_by_id(document_id)

    if document is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Document not found.",
        )

    try:
        return adopt_existing_document(
            document_id=document_id,
            file_path=document["file_path"] or document["filename"],
            policy_key=request.policy_key,
            version_label=request.version_label,
            effective_from=request.effective_from,
            actor_user_id=current_user["user_id"],
        )

    except (VersionError, IngestionError, ValueError) as error:
        _raise_http(error)


# ============================================================
# 6. ROLE PERMISSIONS
# ============================================================

@router.get("/{document_id}/permissions")
def read_document_permissions(document_id: int, current_user: Manager):
    if get_document_by_id(document_id) is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Document not found.",
        )

    return {
        "document_id": document_id,
        "roles": get_document_roles(document_id),
    }


@router.put("/{document_id}/permissions")
def update_document_permissions(
    document_id: int,
    request: RolesRequest,
    current_user: AdminOnly,
):
    try:
        roles = set_document_roles(document_id, request.roles)
    except ValueError as error:
        _raise_http(error)

    if roles is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Document not found.",
        )

    write_audit_log(
        "document.permissions_change",
        actor_user_id=current_user["user_id"],
        target_type="document",
        target_id=document_id,
        details="roles=" + ",".join(roles),
    )

    return {"document_id": document_id, "roles": roles}


# ============================================================
# 7. DELETE
# ============================================================

@router.delete("/{document_id}")
def delete_existing_document(document_id: int, current_user: AdminOnly):
    """Permanently delete a document, its versions and its PDF file."""

    try:
        removed = remove_document(document_id, current_user["user_id"])
    except VersionNotFoundError as error:
        _raise_http(error)

    return {
        "message": "Document deleted successfully.",
        "document_id": document_id,
        "file_removed": removed["file_removed"],
        "index_refreshed": removed["index_refreshed"],
    }
