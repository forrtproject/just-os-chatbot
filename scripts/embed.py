import re
from datetime import datetime
from pathlib import Path

import faiss
import pandas as pd
from llama_index.core import Document, Settings, StorageContext, VectorStoreIndex
from llama_index.embeddings.huggingface import HuggingFaceEmbedding
from llama_index.vector_stores.faiss import FaissVectorStore

from config import settings as justos_settings
from just_os.manifest import write_manifest
from scripts.audit_metadata import prepare_table

from config.settings import CREDENTIALS_FILE, GDRIVE_FOLDER_ID


REFERENCE_PATTERN = re.compile(r"\[(\d+)\]")


def cleanup_markdown(text):
    return REFERENCE_PATTERN.sub("", text)


def excluded_keys(metadata: pd.DataFrame) -> list:
    """Every metadata column except the title, as a sorted list: llama-index stores these keys in the docstore
    (JSON), so a set fails to persist and its order would change between builds."""
    return sorted(set(metadata.columns).difference(("title",)))


def unique_metadata(metadata: pd.DataFrame) -> pd.DataFrame:
    """One row per doi_hash. With duplicate rows, metadata.loc[hash] is a frame and
    .to_dict() turns every value into a {hash: value} dict (issue #24)."""
    return metadata[~metadata.index.duplicated(keep="first")]


if __name__ == "__main__":
    Settings.chunk_size = justos_settings.CHUNK_SIZE
    markdown_dir = Path("data/markdown/justos_marker")

    # Google Drive upload needs the optional "ingest" dependency group
    from ingest.drive import authenticate, upload_folder

    metadata = unique_metadata(
        pd.read_csv(justos_settings.URL_JUST_OS_DB, dtype={"doi_hash": str, "pub_year": str, "year": str}).set_index("doi_hash")
    )

    metadata = prepare_table(metadata)
    markdown_files = list(markdown_dir.glob("**/*.md"))
    excluded_metadata_keys = excluded_keys(metadata)

    documents = [
        Document(
            text=cleanup_markdown(mdf.read_text(encoding="utf-8")),
            metadata=metadata.loc[mdf.stem].to_dict(),
            text_template="{content}",
            excluded_llm_metadata_keys=excluded_metadata_keys,
            excluded_embed_metadata_keys=excluded_metadata_keys,
        )
        for mdf in markdown_files
        if mdf.stem in metadata.index
    ]

    embed_model = HuggingFaceEmbedding(model_name=justos_settings.EMBEDDING_MODEL)
    probe = embed_model.get_text_embedding("Why is the sky blue?")
    faiss_index = faiss.IndexFlatL2(len(probe))

    vector_store = FaissVectorStore(faiss_index=faiss_index)
    storage_context = StorageContext.from_defaults(vector_store=vector_store)
    index = VectorStoreIndex.from_documents(
        documents,
        storage_context=storage_context,
        embed_model=embed_model,
        show_progress=True,
    )
    model = justos_settings.EMBEDDING_MODEL.split('/')[-1]
    dated_path = f"data/indexes_other/{model}/vs_{datetime.now().strftime('%y%m%d')}_{model}"
    output_path = f"data/indexes_other/{model}/vs_latest_{model}"
    for path in (dated_path, output_path):
        index.storage_context.persist(path)
        write_manifest(path, justos_settings.EMBEDDING_MODEL, len(probe), justos_settings.CHUNK_SIZE,
                       len(documents), faiss_index.ntotal)
    print(f"wrote {output_path}")

    if not Path(CREDENTIALS_FILE).exists():
        # Optional: the team shares the index with scripts/make_share_bundle.py instead
        print(f"No {CREDENTIALS_FILE}: skipping the Google Drive upload")
        raise SystemExit(0)
    creds = authenticate(
        CREDENTIALS_FILE, justos_settings.GDRIVE_AUTHENTICATION_SERVER_PORT
    )

    upload_folder(
        output_path,
        GDRIVE_FOLDER_ID,
        creds,
        exists_ok=True,
    )
