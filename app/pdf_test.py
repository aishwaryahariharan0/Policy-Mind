
from pathlib import Path
import pymupdf

# Locate the PolicyMind project folder
PROJECT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_DIR / "data"

# Find PDF files in the data folder
pdf_files = list(DATA_DIR.glob("*.pdf"))

if not pdf_files:
    print("No PDF files found in the data folder.")
else:
    pdf_path = pdf_files[0]

    print(f"Reading PDF: {pdf_path.name}")

    with pymupdf.open(pdf_path) as document:
        print(f"Total pages: {len(document)}")

        for page_number, page in enumerate(document, start=1):
            text = page.get_text()

            print(f"\n--- Page {page_number} ---")
            print(text[:2000])
