"""main routine."""

import argparse
from pathlib import Path

from . import check_storage, make_shadows, merge
from .needs_gil import ingest
from .parallelization import die


def _run() -> None:
    parser = argparse.ArgumentParser(description="Extract memory maps from SVD files.")
    subparsers = parser.add_subparsers()
    parser_ingest = subparsers.add_parser(
        "ingest", help="ingest a directory of SVD files"
    )
    parser_ingest.add_argument(
        "input_dir", type=Path, help="Path to directory containing SVD files."
    )
    parser_ingest.add_argument("out", type=Path, help="Name of the output file.")
    parser_ingest.add_argument(
        "--timeout", type=int, default=None, help="Timeout in seconds."
    )
    parser_ingest.add_argument(
        "--part",
        type=int,
        nargs=2,
        default=(0, 1),
        metavar=("N", "M"),
        help=(
            "Process the N-th part of M total parts. This is useful for "
            "parallelizing ingestion across multiple machines. For example, "
            "with 4 machines run ingest with --part 0 4, --part 1 4, "
            "--part 2 4, and --part 3 4 to divide the work into 4 parts."
        ),
    )
    parser_ingest.set_defaults(func=ingest)

    parser_check = subparsers.add_parser(
        "check", help="check generated SVD storage for errors"
    )
    parser_check.add_argument("prefix", type=Path, help="Path to the storage file.")
    parser_check.set_defaults(func=check_storage)

    parser_make_shadows = subparsers.add_parser(
        "make-shadows", help="create shadow files for all memory maps in storage"
    )
    parser_make_shadows.add_argument(
        "prefix", type=Path, help="Path to the storage file."
    )
    parser_make_shadows.add_argument(
        "output_prefix", type=Path, help="Path to the output storage file."
    )
    parser_make_shadows.add_argument(
        "output_dir",
        type=Path,
        nargs="?",
        default=None,
        help="Path to the output directory.",
    )
    parser_make_shadows.set_defaults(func=make_shadows)

    parser_merge = subparsers.add_parser(
        "merge", help="merge multiple storage files into one"
    )
    parser_merge.add_argument(
        "storages", type=Path, nargs="+", help="Paths to the storage files."
    )
    parser_merge.add_argument(
        "output", type=Path, help="Path to the output storage file."
    )
    parser_merge.set_defaults(func=merge)

    args = parser.parse_args()

    if not hasattr(args, "func"):
        parser.print_help()
        return

    func = args.func
    params = vars(args)
    del params["func"]
    func(**params)

    die()


_run()
