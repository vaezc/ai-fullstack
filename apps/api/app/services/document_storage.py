import shutil
import uuid
from pathlib import Path

from app.core.config import get_settings


def document_directory(user_id: uuid.UUID, document_id: uuid.UUID) -> Path:
    return Path(get_settings().document_storage_dir).resolve() / str(user_id) / str(document_id)


def source_path(user_id: uuid.UUID, document_id: uuid.UUID) -> Path:
    return document_directory(user_id, document_id) / "source.bin"


def store_source(user_id: uuid.UUID, document_id: uuid.UUID, content: bytes) -> None:
    directory = document_directory(user_id, document_id)
    directory.mkdir(parents=True, exist_ok=False, mode=0o700)
    try:
        path = directory / "source.bin"
        with path.open("xb") as target:
            target.write(content)
        path.chmod(0o600)
    except OSError:
        shutil.rmtree(directory)
        raise


def remove_document_files(user_id: uuid.UUID, document_id: uuid.UUID) -> None:
    directory = document_directory(user_id, document_id)
    if directory.exists():
        shutil.rmtree(directory)
