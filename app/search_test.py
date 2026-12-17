
from pathlib import Path

import pymupdf
import numpy as np
from sentence_transformers import SentenceTransformer

PROJECT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_DIR / "data"

CHUNK_SIZE = 1000
CHUNK_OVERLAP = 200
MODEL_NAME = "all-MiniLM-L6-v2"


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
    pdf_files = sorted(DATA_DIR.glob("*.pdf"))

    if not pdf_files:
        raise FileNotFoundError(
            f"No PDF files found in {DATA_DIR}"
        )

    all_chunks = []
    metadata = []

    for pdf_path in pdf_files:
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

    return all_chunks, metadata


def main():
    print("Loading embedding model...")
    model = SentenceTransformer(MODEL_NAME)

    print("Loading PDF chunks...")
    chunks, metadata = load_document_chunks()

    if not chunks:
        print("No readable text chunks found.")
        return

    print(f"Total chunks indexed for this test: {len(chunks)}")

    document_embeddings = model.encode(
        chunks,
        convert_to_numpy=True,
        normalize_embeddings=True,
        show_progress_bar=True,
    )

    question = input("\nEnter your question: ").strip()

    if not question:
        print("Please enter a question.")
        return

    question_embedding = model.encode(
        [question],
        convert_to_numpy=True,
        normalize_embeddings=True,
    )[0]

    # Cosine similarity: higher scores indicate closer
    # semantic similarity between normalized embeddings.
    scores = document_embeddings @ question_embedding

    top_indices = np.argsort(scores)[::-1][:3]

    print("\nTop matching passages:\n")

    for rank, index in enumerate(top_indices, start=1):
        print(f"--- Result {rank} ---")
        print(f"Source: {metadata[index]['source']}")
        print(f"Page: {metadata[index]['page']}")
        print(f"Chunk: {metadata[index]['chunk']}")
        print(f"Similarity: {scores[index]:.4f}")
        print(f"Text: {chunks[index]}")
        print()


if __name__ == "__main__":
    main()
