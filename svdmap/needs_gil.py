"""SVD ingestion that requires the GIL."""

from logging import getLogger
from pathlib import Path

from serstor import Storage

from .model import Address, AddressSpan, MemoryMap, Value
from .parallelization import Result

log = getLogger(__name__)

try:
    from concurrent.futures import ProcessPoolExecutor, as_completed

    from svdsuite import Process
    from svdsuite.model import AccessType, Device
except ImportError:
    log.critical(
        "svdmap requires the optional 'svdsuite' dependency to function. "
        "Install svdmap[gil] or ensure 'svdsuite' is installed."
    )
    raise

MAX_BASE_ADDRESS = 0xFFFF_FFFF


def build_memory_map(device: Device) -> MemoryMap:
    """Build the memory map from an SVD device."""
    memory_map = MemoryMap()
    for peripheral in device.peripherals:
        for register in peripheral.registers:
            if register.access not in (
                AccessType.READ_ONLY,
                AccessType.READ_WRITE,
                AccessType.READ_WRITE_ONCE,
            ):
                continue
            if register.base_address > MAX_BASE_ADDRESS:
                msg = (
                    f"Found a register with base address > {MAX_BASE_ADDRESS:#010x}. "
                    "This is likely an error."
                )
                raise AttributeError(msg)
            start = Address(register.base_address, 0)
            size = Address(0, register.size)
            value = Value(
                AddressSpan(start, size), register.reset_value, register.reset_mask
            )
            if register.access in (
                AccessType.READ_ONLY,
                AccessType.READ_WRITE,
                AccessType.READ_WRITE_ONCE,
            ):
                memory_map.add_read(value)
            if register.access in (
                AccessType.WRITE_ONLY,
                AccessType.READ_WRITE,
                AccessType.READ_WRITE_ONCE,
                AccessType.WRITE_ONCE,
            ):
                memory_map.add_written(value)
    return memory_map


def ingest_file(input_file: Path) -> Result[MemoryMap]:
    """Process an SVD file."""

    @Result.contained
    def build_map(input_file: Path) -> MemoryMap:
        """Build the memory map from the input file."""
        process = Process.from_svd_file(str(input_file))
        device = process.get_processed_device()
        return build_memory_map(device)

    return build_map(input_file)


def strhash(p: Path) -> int:
    """Hash a path to an integer in a device-independent way."""
    h = 0
    for c in str(p):
        h = (h * 31 + ord(c)) & 0xFFFFFFFF
    return h


def ingest(
    input_dir: Path,
    out: Path,
    timeout: int | None = None,
    *,
    part: tuple[int, int] = (0, 1),
) -> None:
    """
    Ingest a directory of SVD files.

    Argument part is used to divide the work into parts. A tuple (n, m) means to
    process the n-th part of m total parts. This is useful for parallelizing the
    ingestion across multiple machines. For example, if you have 4 machines, you can
    run ingest with part=(0, 4), part=(1, 4), part=(2, 4), and part=(3, 4) on each
    machine to divide the work into 4 parts.
    """
    if not input_dir.exists() or not input_dir.is_dir():
        msg = f"Input directory {input_dir} does not exist or is not a directory."
        raise FileNotFoundError(msg)

    storage = Storage(out)
    all_svds = {p for p in input_dir.glob("**/*") if p.suffix in {".svd", ".xml"}}
    uncached = {p for p in all_svds if str(p) not in storage}
    if len(all_svds) != len(uncached):
        log.info("Skipping %d cached SVDs.", len(all_svds) - len(uncached))
    svds = {p for p in uncached if strhash(p) % part[1] == part[0]}
    log.info("Processing %d SVD files in part %d/%d.", len(svds), part[0] + 1, part[1])

    for name in sorted(svds):
        log.debug("%d %d %r", strhash(name) % part[1], strhash(name), str(name))

    completed = 0
    errors = 0
    with_warnings = 0
    with ProcessPoolExecutor() as executor:
        futures = [executor.submit(ingest_file, svd) for svd in svds]
        try:
            for future in as_completed(futures, timeout=timeout):
                completed += 1
                result = future.result()
                if not result.success:
                    errors += 1
                elif result.warnings:
                    with_warnings += 1
                log.info(
                    "%d/%d, %d (%04.1f%%) with warnings, %d failed (%04.1f%%).",
                    completed,
                    len(svds),
                    with_warnings,
                    with_warnings / completed * 100,
                    errors,
                    errors / completed * 100,
                )
                svd = result.args[0]
                if not isinstance(svd, Path):
                    msg = "Expected Path"
                    raise TypeError(msg)
                storage[str(svd.relative_to(input_dir))] = result
        except TimeoutError:
            log.info("Timeout after %d seconds.", timeout)
            executor.shutdown(wait=False, cancel_futures=True)
        else:
            log.info("")

    log.info("Finalizing...")
    storage.export_tar()
    log.info(
        "Completed %d files with %d errors. %d timed out.",
        completed,
        errors,
        len(svds) - completed,
    )
