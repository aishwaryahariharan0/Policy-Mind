import logging
import os
import threading
from functools import lru_cache
from pathlib import Path

import numpy as np
import pymupdf

from app.database import get_db_connection
from app.document_version_service import (
    get_effective_filenames,
    sync_version_statuses,
)

logger = logging.getLogger("policymind.rag")

PROJECT_DIR = Path(__file__).resolve().parent.parent

CHUNK_SIZE = 1000
CHUNK_OVERLAP = 200
MODEL_NAME = "all-MiniLM-L6-v2"
TOP_K = 3
SIMILARITY_THRESHOLD = 0.30


def get_data_dir() -> Path:
    """Folder with the policy PDFs.

    ``POLICY_DATA_DIR`` overrides the default ``<project>/data`` folder.
    """

    configured = os.getenv("POLICY_DATA_DIR")

    return Path(configured).resolve() if configured else PROJECT_DIR / "data"


# Kept for older scripts that import DATA_DIR.
DATA_DIR = PROJECT_DIR / "data"


def create_chunks(text):
    text = " ".join(text.split())

    if not text:
        return []

    chunks = []
    start = 0

    while start < len(text):
        end = min(start + CHUNK_SIZE, len(text))
        chunks.append(text[start:end])

        if end == len(text):
            break

        start = end - CHUNK_OVERLAP

    return chunks


def load_document_chunks():
    data_dir = get_data_dir()
    pdf_files = sorted(data_dir.glob("*.pdf"))

    if not pdf_files:
        raise FileNotFoundError(
            f"No PDF files found in {data_dir}"
        )

    all_chunks = []
    metadata = []

    for pdf_path in pdf_files:
        logger.info("Reading PDF: %s", pdf_path.name)

        with pymupdf.open(pdf_path) as document:
            for page_number, page in enumerate(document, start=1):
                page_chunks = create_chunks(page.get_text())

                for chunk_number, chunk_text in enumerate(
                    page_chunks, start=1
                ):
                    all_chunks.append(chunk_text)
                    metadata.append({
                        "source": pdf_path.name,
                        "page": page_number,
                        "chunk": chunk_number,
                    })

    if not all_chunks:
        raise ValueError(
            "No readable text chunks were found in the PDF files."
        )

    return all_chunks, metadata


def get_allowed_documents(role_name: str):
    """Filenames the role may read right now (active documents only)."""

    connection = get_db_connection()

    try:
        cursor = connection.cursor()

        cursor.execute(
            """
            SELECT d.filename
            FROM documents AS d
            JOIN role_document_permissions AS rdp
                ON d.document_id = rdp.document_id
            JOIN roles AS r
                ON r.role_id = rdp.role_id
            WHERE r.role_name = %s
              AND d.is_active = TRUE
            """,
            (role_name,),
        )

        return {row[0] for row in cursor.fetchall()}

    finally:
        connection.close()


@lru_cache(maxsize=1)
def get_embedding_model():
    """Load the embedding model once (imported lazily: it is slow)."""

    from sentence_transformers import SentenceTransformer

    logger.info("Loading embedding model...")

    return SentenceTransformer(MODEL_NAME)


def _build_search_index():
    model = get_embedding_model()

    logger.info("Loading policy PDF chunks...")
    chunks, metadata = load_document_chunks()

    logger.info("Creating embeddings for %s chunks...", len(chunks))

    embeddings = model.encode(
        chunks,
        convert_to_numpy=True,
        normalize_embeddings=True,
        show_progress_bar=False,
    )

    logger.info("Policy search index is ready.")

    return model, chunks, metadata, embeddings


_index = None
_index_lock = threading.Lock()


def load_search_index():
    """Return the cached index, building it on first use."""

    global _index

    if _index is None:
        with _index_lock:
            if _index is None:
                _index = _build_search_index()

    return _index


def refresh_search_index():
    """Rebuild the index from the PDFs now on disk.

    The new index is built first and swapped in afterwards, so questions
    asked during the rebuild are still answered from the previous index.
    (Which documents may be used is always decided by the database, so a
    stale index can never expose an archived or deleted document.)
    """

    global _index

    try:
        new_index = _build_search_index()

    except (FileNotFoundError, ValueError):
        # The data folder has no readable PDFs any more.
        with _index_lock:
            _index = None
        return None

    with _index_lock:
        _index = new_index

    return new_index


def clear_search_index():
    """Forget the cached index (it is rebuilt on the next question)."""

    global _index

    with _index_lock:
        _index = None


def retrieve(question, role_name, top_k=TOP_K, as_of_date=None):
    """Find the passages that best match a question.

    Only documents the role may read are searched. By default that means
    the policy versions in force today. If ``as_of_date`` is given, the
    versions that were in force on that date are searched instead (for
    historical questions).
    """

    try:
        sync_version_statuses()
    except Exception:  # noqa: BLE001 - never block an answer on this
        logger.exception("Could not synchronise policy version statuses.")

    if as_of_date is not None:
        allowed_documents = get_effective_filenames(role_name, as_of_date)
    else:
        allowed_documents = get_allowed_documents(role_name)

    if not allowed_documents:
        return []

    model, chunks, metadata, embeddings = load_search_index()

    # Keep only chunks from documents the role can access.
    allowed_indices = [
        index
        for index, item in enumerate(metadata)
        if item["source"] in allowed_documents
    ]

    if not allowed_indices:
        return []

    question_embedding = model.encode(
        [question],
        convert_to_numpy=True,
        normalize_embeddings=True,
    )[0]

    # Score only authorized document chunks.
    allowed_embeddings = embeddings[allowed_indices]
    scores = allowed_embeddings @ question_embedding

    # Rank chunks by semantic similarity.
    ranked_positions = np.argsort(scores)[::-1]

    results = []

    for position in ranked_positions:
        if len(results) >= top_k:
            break

        similarity = float(scores[position])

        # Ignore weakly relevant matches.
        if similarity < SIMILARITY_THRESHOLD:
            break

        index = allowed_indices[position]

        results.append({
            "text": chunks[index],
            "source": metadata[index]["source"],
            "page": metadata[index]["page"],
            "chunk": metadata[index]["chunk"],
            "similarity": similarity,
        })

    return results
