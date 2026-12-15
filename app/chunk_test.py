
from pathlib import Path
import pymupdf

PROJECT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_DIR / "data"

CHUNK_SIZE = 1000
CHUNK_OVERLAP = 200


def create_chunks(text, chunk_size=CHUNK_SIZE, overlap=CHUNK_OVERLAP):
    """Split text into overlapping character-based chunks."""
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
    print(f"Processing: {pdf_path.name}")

    total_chunks = 0

    with pymupdf.open(pdf_path) as document:
        for page_number, page in enumerate(document, start=1):
            text = page.get_text()

            page_chunks = create_chunks(text)

            for chunk_number, chunk_text in enumerate(
                page_chunks, start=1
            ):
                total_chunks += 1

                print(
                    f"\nChunk ID: {total_chunks} | "
                    f"Page: {page_number} | "
                    f"Chunk on page: {chunk_number}"
                )
                print(chunk_text[:250])

    print(f"\nTotal chunks created: {total_chunks}")


if __name__ == "__main__":
    main()
