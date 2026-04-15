"""Script run by CI to do everything. This way we just have to run one command in CI and it will do all the steps."""

import subprocess
import sys
from argparse import ArgumentParser
from enum import Enum
from logging import INFO, basicConfig, getLogger
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import svdmap
    import svdmap.needs_gil

    def install_deps() -> None: ...  # noqa: D103
else:

    class SVDMapProxy:
        """A proxy for the svdmap module that lazily loads it when accessed."""

        # ruff: noqa: PLC0415

        _svdmap: ModuleType | None
        _needs_gil: ModuleType | None
        _deps_installed: bool

        def install_deps(self) -> None:
            """Install dependencies."""
            if not self._deps_installed:
                log.info("Installing dependencies...")
                run_command("pip", "install", "-r", "requirements.txt")
                self._deps_installed = True

        @property
        def svdmap(self) -> ModuleType:
            """Get the svdmap module."""
            if self._svdmap is None:
                self.install_deps()
                import svdmap

                self._svdmap = svdmap
            return self._svdmap

        @property
        def needs_gil(self) -> ModuleType:
            """Get the needs_gil module."""
            if self._needs_gil is None:
                self.install_deps()
                import svdmap.needs_gil

                self._needs_gil = svdmap.needs_gil
            return self._needs_gil

        def __init__(self) -> None:
            """Initialize lazy-loaded module references."""
            self._svdmap = None
            self._needs_gil = None
            self._deps_installed = False

        def __getattr__(self, item: str) -> object:
            """Delegate attribute access to the svdmap module."""
            if item == "needs_gil":
                return self.needs_gil
            return getattr(self.svdmap, item)

    svdmap = SVDMapProxy()
    install_deps = svdmap.install_deps

log = getLogger()
basicConfig(level=INFO)


def run_command(*args: str, check: bool = True) -> str:
    # ruff: noqa: S603
    """Run a command and return its output."""
    log.info("Running command: %s", " ".join(args))
    result = subprocess.run(args, capture_output=True, text=True, check=False)
    stdout = result.stdout.strip()
    stderr = result.stderr.strip()
    if stdout:
        log.info("%s", stdout)
    if stderr:
        log.warning("%s", stderr)
    if check and result.returncode != 0:
        raise subprocess.CalledProcessError(
            result.returncode, args, output=stdout, stderr=stderr
        )
    return stdout


def get_last_commit_message() -> str:
    """Get the last commit message."""
    return run_command("git", "log", "-1", "--pretty=%B")


class Stage(Enum):
    """The stages of the CI pipeline."""

    UPDATE_DEPENDENCIES = 0
    TEST = 1
    COLLECT = 2
    PARSE = 3
    MERGE = 4
    VERIFY = 5

    def commit_prefix(self) -> str:
        """Get the commit prefix for this stage."""
        return f"[auto: {self.value}]"


class Runner:
    """A runner for a CI stage."""

    stage: Stage
    push_url: str
    ci_commit_ref_name: str

    git_setup_done: bool

    def __init__(self, stage: Stage, push_url: str, ci_commit_ref_name: str) -> None:
        """Initialize CI runner configuration and git setup state."""
        self.stage = stage
        self.push_url = push_url
        self.ci_commit_ref_name = ci_commit_ref_name
        self.git_setup_done = False

    def git_add(self, files: list[str]) -> None:
        """Add files to git."""
        self.git_setup()
        run_command("git", "add", "--no-all", *files)

    def git_setup(self) -> None:
        """Set up git for committing changes."""
        if self.git_setup_done:
            return

        run_command("git", "config", "user.name", "SVDMap CI")
        run_command("git", "config", "user.email", "noreply@git.sit.fraunhofer.de")
        run_command(
            "git",
            "remote",
            "set-url",
            "origin",
            self.push_url,
        )
        run_command("git", "lfs", "install")
        run_command(
            "git",
            "config",
            "lfs.https://git.sit.fraunhofer.de/pip_packages/svdmap.git/info/lfs.locksverify",
            "true",
        )
        run_command("git", "lfs", "pull")
        self.git_setup_done = True

    def git_commit_if_changes(self, commit_message: str) -> None:
        """Commit changes if there are any."""
        self.git_setup()

        try:
            run_command("git", "diff", "--cached", "--exit-code")
            log.info("No changes to commit.")
        except subprocess.CalledProcessError:
            log.info("Committing changes...")
            self.git_setup()
            run_command(
                "git", "commit", "-m", f"{self.stage.commit_prefix()} {commit_message}"
            )
            run_command("git", "push", "origin", f"HEAD:{self.ci_commit_ref_name}")
            log.info(
                "Changes committed and pushed. Failing pipeline to prevent double execution."
            )
            sys.exit(1)

    def run(self, total_runners: int, runner_index: int) -> None:  # noqa: C901,PLR0912
        """Run the current stage."""
        log.info("Runner index: %d, total runners: %d", runner_index, total_runners)

        log.info("Running stage: %s", self.stage.name)
        match self.stage:
            case Stage.UPDATE_DEPENDENCIES:
                if runner_index != 0:
                    return
                run_command("make_requirements")
                self.git_add(["requirements.txt"])
                run_command("pip", "install", "prek")
                run_command("prek", "autoupdate")
                self.git_add([".pre-commit-config.yaml"])
                self.git_commit_if_changes("Updated dependencies.")
            case Stage.TEST:
                install_deps()
                if runner_index == 0:
                    run_command("prek", "run", "--all-files")
                if runner_index == 1:
                    run_command("pytest")
            case Stage.COLLECT:
                if runner_index != 0:
                    return
                install_deps()
                run_command("./collect_svds.sh")
                self.git_commit_if_changes("Collected new SVDs.")
            case Stage.PARSE:
                svdmap.needs_gil.ingest(
                    Path("svds"),
                    Path(f"map{runner_index}"),
                    part=(runner_index, total_runners),
                )
                if not Path(f"map{runner_index}.tar.gz").exists():
                    msg = "Failed to create artifact."
                    raise RuntimeError(msg)
            case Stage.MERGE:
                if runner_index != 0:
                    return
                svdmap.merge(Path().glob("map*.tar.gz"), Path("map"))
                svdmap.make_shadows(
                    Path("map.tar.gz"), Path("shadows"), Path("shadows")
                )
                self.git_add(["shadows"])
                run_command("prek", "run", check=False)
                self.git_add(["shadows"])
                run_command("prek", "run", check=True)
                shadowbase = Path("shadows.tar.gz")
                if not shadowbase.exists():
                    msg = "Failed to create shadows artifact."
                    raise RuntimeError(msg)
                shadowbase.rename("artifacts/shadows.tar.gz")
                self.git_add(["artifacts/shadows.tar.gz"])
                self.git_commit_if_changes("Updated shadows.")
            case Stage.VERIFY:
                if runner_index != 0:
                    return
                svdmap.check_storage(Path("map"))


def main() -> None:
    """Run main routine."""
    parser = ArgumentParser(description="CI script to run all stages.")
    parser.add_argument(
        "stage", help="The index of the stage to run (0-based).", type=int
    )
    parser.add_argument(
        "runner_index",
        help="The index of this runner in the total runners (0-based).",
        type=int,
    )
    parser.add_argument(
        "total_runners",
        help="The total number of runners in this CI pipeline.",
        type=int,
    )
    parser.add_argument("push_url", help="The URL to push changes to.")
    parser.add_argument(
        "ci_commit_ref_name", help="The name of the commit ref to push to."
    )
    args = parser.parse_args()

    log.info("Running CI script...")
    commit_message = get_last_commit_message()
    log.info("Last commit message: %s", commit_message)
    push_url = args.push_url
    log.info("Push URL: %s", push_url)
    ci_commit_ref_name = args.ci_commit_ref_name
    log.info("CI commit ref name: %s", ci_commit_ref_name)
    current_stage = Stage(args.stage)
    log.info("Current stage: %s", current_stage.name)

    for stage in Stage:
        if commit_message.startswith(stage.commit_prefix()):
            last_stage = stage
            break
    else:
        last_stage = None
    if last_stage is not None and last_stage.value >= current_stage.value:
        log.info("Already at or past current stage, nothing to do.")
        return

    runner = Runner(current_stage, push_url, ci_commit_ref_name)
    runner.run(args.total_runners, args.runner_index)


if __name__ == "__main__":
    main()
