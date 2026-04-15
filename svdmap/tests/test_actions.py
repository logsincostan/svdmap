"""Test CLI actions."""

import json
from logging import INFO, getLogger
from pathlib import Path
from random import sample
from tempfile import TemporaryDirectory
from unittest import TestCase

from .. import make_shadows, merge
from ..needs_gil import ingest

SVD_PATH = Path("svds")
SHADOWS_PATH = Path("shadows")
SAMPLE_SIZE = 100

# ruff: noqa: S101 # assert statements are fine in tests

log = getLogger(__name__)
log.setLevel(INFO)

TEST_OUTPUT_FILE = Path("test_output.json")


class TestActions(TestCase):
    """Test CLI actions."""

    def compare_shadows(self, shadowfile: Path, expected_shadowfile: Path) -> None:
        """Compare generated shadows to expected shadows."""
        log.info(
            "Comparing shadows in %s to expected shadows in %s",
            shadowfile,
            expected_shadowfile,
        )
        for shadow in shadowfile.rglob("*"):
            if shadow.is_file():
                relative_path = shadow.relative_to(shadowfile)
                expected_shadow = expected_shadowfile / relative_path
                log.info(
                    "Comparing shadow %s to expected shadow %s",
                    shadow,
                    expected_shadow,
                )
                assert expected_shadow.exists(), (
                    f"Missing expected shadow: {expected_shadow}"
                )
                with shadow.open("r") as f:
                    shadow_data = json.load(f)
                    shadow_data["name"] = "REDACTED"
                    with TEST_OUTPUT_FILE.open("w") as test_file:
                        json.dump(shadow_data, test_file, indent=4)

                with expected_shadow.open("r") as f:
                    expected_shadow_data = json.load(f)
                    expected_shadow_data["name"] = "REDACTED"

                assert shadow_data == expected_shadow_data, (
                    f"Mismatch in {shadow} vs {expected_shadow}. "
                    "Generated file written to "
                    f"{TEST_OUTPUT_FILE} for debugging."
                )
                TEST_OUTPUT_FILE.unlink()

    def test_full_run(self) -> None:
        """Test running all actions."""
        with TemporaryDirectory() as temp_dir:
            sample_dir = Path(temp_dir) / "sample"
            sample_dir.mkdir()
            for svd_file in sample(
                [p for p in SVD_PATH.rglob("*") if p.is_file()], k=SAMPLE_SIZE
            ):
                dest = sample_dir / svd_file.relative_to(SVD_PATH.parent)
                dest.parent.mkdir(parents=True, exist_ok=True)
                svd_file.copy(dest)

            mapfile = Path(temp_dir) / "map"
            log.info("Ingesting SVDs from %s to %s", sample_dir, mapfile)
            ingest(sample_dir, mapfile)

            shadowfile = Path(temp_dir) / "shadows"
            log.info("Creating shadows from %s to %s", mapfile, shadowfile)
            make_shadows(mapfile, shadowfile, shadowfile)
            self.compare_shadows(shadowfile, SHADOWS_PATH)

            log.info("Ingesting shadows in parts.")
            for part in range(4):
                log.info("Ingesting part %d/4", part + 1)
                mapfile_part = Path(temp_dir) / f"mapfile_part_{part}"
                ingest(sample_dir, mapfile_part, part=(part, 4))
            log.info("Merging ingested parts.")
            merged_mapfile = Path(temp_dir) / "merged_mapfile"
            merge(
                [Path(temp_dir) / f"mapfile_part_{i}" for i in range(4)],
                merged_mapfile,
            )
            log.info("Creating shadows from merged mapfile.")
            merged_shadowfile = Path(temp_dir) / "merged_shadows"
            make_shadows(merged_mapfile, merged_shadowfile, merged_shadowfile)
            self.compare_shadows(merged_shadowfile, SHADOWS_PATH)
