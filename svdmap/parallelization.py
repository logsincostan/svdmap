"""Parallelization utilities."""

from __future__ import annotations

import json
from dataclasses import dataclass
from logging import getLogger
from time import sleep
from typing import TYPE_CHECKING, Self, TypedDict
from warnings import WarningMessage, catch_warnings, warn

import psutil
from pydantic import BaseModel
from serstor.abstract import (
    ExtendedSerializable,
    NativeSerializable,
    Serializable,
    is_native_serializable,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence


log = getLogger()


@dataclass
class Result[T: Serializable](ExtendedSerializable):
    """Parallelization-friendly result container."""

    class Serialized(TypedDict):
        """Serializable version of Result. Keep updated with serialize()."""

        args: list[str]
        kwargs: dict[str, str]
        returned: str
        error: str | None
        warnings: list[str]

    args: Sequence[object]
    kwargs: Mapping[str, object]
    returned: T | None
    error: Exception | None
    warnings: list[WarningMessage]

    @property
    def success(self) -> bool:
        """Return True if the function did not crash."""
        return self.error is None

    @staticmethod
    def contained[**P, S: Serializable](
        func: Callable[P, S],
    ) -> Callable[P, Result[S]]:
        """Decorate a function to return a Result."""

        def wrapper(*args: P.args, **kwargs: P.kwargs) -> Result[S]:
            with catch_warnings(record=True) as w:
                try:
                    returned = func(*args, **kwargs)
                    return Result(args, kwargs, returned, None, w)
                except Exception as e:  # noqa: BLE001 # intentionally broad to catch all exceptions in parallelized code.
                    return Result(args, kwargs, None, e, w)

        return wrapper

    def _serialize(self) -> Serialized:
        """Return a serializable version of the result."""
        if isinstance(self.returned, ExtendedSerializable):
            returned = json.dumps(self.returned.serialize())
        elif isinstance(self.returned, BaseModel):
            returned = self.returned.model_dump_json()
        else:
            returned = json.dumps(self.returned)

        return {
            "args": [str(a) for a in self.args],
            "kwargs": {k: str(v) for k, v in self.kwargs.items()},
            "returned": returned,
            "error": str(self.error) if self.error is not None else None,
            "warnings": [str(w) for w in self.warnings],
        }

    def unwrap(self) -> T:
        """Return the contained value, or raise the contained error."""
        if self.error is not None:
            raise self.error
        if self.returned is None:
            msg = "Result does not contain a value."
            raise ValueError(msg)
        return self.returned

    def serialize(self) -> NativeSerializable:
        """Return a serializable version of the result."""
        serialized = self._serialize()
        if not is_native_serializable(serialized):
            msg = "Serialized result is not native serializable."
            raise TypeError(msg)
        return serialized

    @classmethod
    def unserialize(cls, data: NativeSerializable, hint: type[T] | None = None) -> Self:
        """Unserialize a result from a serialized version. Drops typing nuance."""
        # ruff: noqa: PLR0912,C901 # too many branches. expected for unserialization logic.

        if hint is None:
            msg = "Type hint required for unserialization."
            raise ValueError(msg)

        if not isinstance(data, dict):
            msg = "Expected dict"
            raise TypeError(msg)

        args = data["args"]
        if not isinstance(args, list):
            msg = "Expected list"
            raise TypeError(msg)

        kwargs = data["kwargs"]
        if not isinstance(kwargs, dict):
            msg = "Expected dict"
            raise TypeError(msg)

        returned_str = data["returned"]
        if not isinstance(returned_str, str):
            msg = "Expected str"
            raise TypeError(msg)

        returned: T | None
        loaded_json = json.loads(returned_str)
        if loaded_json is None:
            returned = None
        elif issubclass(hint, ExtendedSerializable):
            returned = hint.unserialize(loaded_json)
        elif issubclass(hint, BaseModel):
            returned = hint.model_validate(loaded_json)
        else:
            returned = loaded_json

        match data["error"]:
            case None:
                error = None
            case "None":
                warn(
                    "Incorrectly serialized error message. Use newer tarball.",
                    stacklevel=2,
                )
                error = None
            case _:
                error = Exception(data["error"])

        raw_warnings = data["warnings"]
        if not isinstance(raw_warnings, list):
            msg = "Expected list"
            raise TypeError(msg)
        warnings: list[WarningMessage] = []
        for warning in raw_warnings:
            if not isinstance(warning, str):
                msg = "Expected str"
                raise TypeError(msg)
            warnings.append(WarningMessage(warning, Warning, "", 0))

        return cls(args, kwargs, returned, error, warnings)


def die() -> None:
    """Kill all children and die."""
    process = psutil.Process()

    if not process.children():
        return

    while children := process.children(recursive=True):
        sleep(0.1)
        try:
            if running := [c for c in children if c.status() == psutil.STATUS_RUNNING]:
                log.warning(
                    "Child processes %s still running. Attempting to kill.",
                    ", ".join(str(c.pid) for c in running),
                )
                for child in running:
                    child.kill()
                continue
            if sleeping := [
                c for c in children if c.status() == psutil.STATUS_SLEEPING
            ]:
                log.warning(
                    "Child processes %s still sleeping. Attempting to kill.",
                    ", ".join(str(c.pid) for c in sleeping),
                )
                for child in sleeping:
                    child.kill()
                continue
            if zombies := [c for c in children if c.status() == psutil.STATUS_ZOMBIE]:
                log.warning(
                    "Child processes %s still zombies. Attempting to reap.",
                    ", ".join(str(c.pid) for c in zombies),
                )
                for child in zombies:
                    child.wait()
                continue
        except psutil.NoSuchProcess:
            pass

    log.info("Wrapping up main process.")
    process.kill()
