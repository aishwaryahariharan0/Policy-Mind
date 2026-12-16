
from pathlib import Path

import pymupdf
from sentence_transformers import SentenceTransformer

PROJECT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_DIR / "data"

CHUNK_SIZE = 1000
CHUNK_OVERLAP = 200

# Load a small, general-purpose embedding model.
print("Loading embedding model...")
model = SentenceTransformer("all-MiniLM-L6-v2")


def create_chunks(text, chunk_size=CHUNK_SIZE, overlap=CHUNK_OVERLAP):
    text = " ".join(text.split())

    if not text:
        return []

    chunks = []
    start = 0

    while start < len(text):
        end = min(start + chunk_size, len(text))
        chunks.append(text[start:end])

        if end == len(text):
            break

        start = end - overlap

    return chunks


def main():
    pdf_files = sorted(DATA_DIR.glob("*.pdf"))

    if not pdf_files:
        print("No PDF files found in the data folder.")
        return

    pdf_path = pdf_files[0]
    all_chunks = []
    metadata = []

    print(f"Processing: {pdf_path.name}")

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
        print("No readable text chunks found.")
        return

    embeddings = model.encode(
        all_chunks,
        convert_to_numpy=True,
        normalize_embeddings=True,
        show_progress_bar=True,
    )

    print("\nEmbedding generation successful!")
    print(f"PDF: {pdf_path.name}")
    print(f"Total chunks: {len(all_chunks)}")
    print(f"Embedding shape: {embeddings.shape}")
    print(f"First chunk metadata: {metadata[0]}")
    print(f"First chunk preview: {all_chunks[0][:200]}")


if __name__ == "__main__":
    main()
