"""Storage abstraction. Swap LocalStorage for an object-store backend without touching callers."""
from pathlib import Path
from typing import BinaryIO, Protocol

from app.config import get_settings


class Storage(Protocol):
    def path_for(self, key: str) -> Path: ...
    def delete(self, key: str) -> None: ...


class LocalStorage:
    def __init__(self, root: Path):
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def path_for(self, key: str) -> Path:
        p = (self.root / key).resolve()
        if self.root not in p.parents:  # block path traversal
            raise ValueError("invalid storage key")
        return p

    def write_stream(self, key: str, src: BinaryIO, max_bytes: int) -> int:
        """Copy src to key; raise OverflowError (and remove the partial file) past max_bytes."""
        dest = self.path_for(key)
        dest.parent.mkdir(parents=True, exist_ok=True)
        written = 0
        try:
            with dest.open("wb") as out:
                while chunk := src.read(1024 * 1024):
                    written += len(chunk)
                    if written > max_bytes:
                        raise OverflowError
                    out.write(chunk)
        except BaseException:
            dest.unlink(missing_ok=True)
            raise
        return written

    def write_bytes(self, key: str, data: bytes) -> None:
        dest = self.path_for(key)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)

    def read_bytes(self, key: str) -> bytes:
        return self.path_for(key).read_bytes()

    def delete(self, key: str) -> None:
        self.path_for(key).unlink(missing_ok=True)


def get_storage() -> LocalStorage:
    return LocalStorage(get_settings().storage_dir)
