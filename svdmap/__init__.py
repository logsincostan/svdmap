"""Build a memory map from an SVD file."""

from collections.abc import Iterable
from logging import getLogger
from pathlib import Path

from serstor import Storage

from .model import MemoryMap, Shadow
from .parallelization import Result

log = getLogger(__name__)


def check_storage(prefix: Path) -> None:
    """Check the storage for errors."""
    errors = 0
    total = 0

    storage = Storage(prefix)
    for svd in storage:
        result = Result[MemoryMap].unserialize(storage[svd], MemoryMap)
        total += 1
        if result.error is not None:
            errors += 1
            continue

    log.info("Initial parser found %d errors in %d files.", errors, total)
    log.info("Storage has been read successfully.")


def make_shadows(prefix: Path, output_prefix: Path, output_dir: Path | None) -> None:
    """Create shadow files for all memory maps in storage."""
    storage = Storage(prefix)
    output_storage = Storage(output_prefix)
    for svd in storage:
        result = Result[MemoryMap].unserialize(storage[svd], MemoryMap)
        if result.error is not None:
            continue
        memory_map = result.unwrap()
        shadow = Shadow(read=set(), write=set(), name=svd)
        for value in memory_map.read_values:
            first_word = value.location.start.byte_offset & ~0x3
            last_word = value.location.last_bit.byte_offset & ~0x3

            for addr in range(first_word, last_word + 1, 4):
                shadow.read.add(addr)
        for value in memory_map.written_values:
            first_word = value.location.start.byte_offset & ~0x3
            last_word = value.location.last_bit.byte_offset & ~0x3
            for addr in range(first_word, last_word + 1, 4):
                shadow.write.add(addr)
        output_storage[svd] = shadow
    output_storage.export_tar()

    if output_dir is None:
        return

    output_dir.mkdir(parents=True, exist_ok=True)
    for svd in output_storage:
        entry = output_storage.getraw(svd)
        destination = (output_dir / svd).with_suffix(".json")
        if not destination.resolve().is_relative_to(output_dir.resolve()):
            msg = "Output directory traversal detected."
            raise ValueError(msg)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(entry)


def merge(storages: Iterable[Path], output: Path) -> None:
    """Merge multiple storages together."""
    output_storage = Storage(output)

    for storage_path in storages:
        storage = Storage(storage_path)
        for svd in storage:
            log.debug("%s\t %s", storage_path, svd)
            if svd in output_storage:
                msg = f"Duplicate entry {svd} found in storage {storage_path}."
                raise ValueError(msg)
            output_storage[svd] = storage[svd]

    output_storage.export_tar()
