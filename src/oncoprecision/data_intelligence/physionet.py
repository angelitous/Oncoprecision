from __future__ import annotations

import json
import shutil
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path


class PhysioNetError(RuntimeError):
    """A safe, non-secret-bearing PhysioNet client error."""


@dataclass(frozen=True)
class AccessStatus:
    authenticated: bool
    can_download: bool
    username_present: bool
    requirements: tuple[dict[str, str], ...]
    raw_status: str


class PhysioNetCLI:
    """Thin wrapper around the official PhysioNet CLI.

    Authentication is deliberately delegated to the user's local physionet login
    session. Passwords and tokens are never accepted as arguments or written to logs.
    """

    def __init__(self, executable: str = "physionet", timeout_seconds: int = 3600) -> None:
        self.executable = executable
        self.timeout_seconds = timeout_seconds

    def available(self) -> bool:
        return shutil.which(self.executable) is not None

    def _run(
        self,
        args: Sequence[str],
        *,
        timeout_seconds: int | None = None,
    ) -> subprocess.CompletedProcess[str]:
        if not self.available():
            raise PhysioNetError(
                "PhysioNet CLI is not installed. Install the datasets extra and run "
                "physionet login locally."
            )
        command = [self.executable, *args]
        try:
            return subprocess.run(
                command,
                check=False,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout_seconds or self.timeout_seconds,
                shell=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise PhysioNetError("PhysioNet command timed out; no credentials were logged.") from exc
        except OSError as exc:
            raise PhysioNetError("PhysioNet CLI could not be started.") from exc

    def login(self) -> str:
        if not self.available():
            raise PhysioNetError("PhysioNet CLI is not installed. Install the datasets extra first.")
        try:
            result = subprocess.run(
                [self.executable, "login"],
                check=False,
                text=True,
                timeout=300,
                shell=False,
            )
        except (subprocess.TimeoutExpired, OSError) as exc:
            raise PhysioNetError("PhysioNet login could not be started or timed out.") from exc
        if result.returncode:
            raise PhysioNetError("PhysioNet login did not complete. Retry from the local terminal.")
        return "Login command completed. Confirm the browser authorization in the PhysioNet account."

    def whoami(self) -> str:
        result = self._run(["whoami"], timeout_seconds=30)
        if result.returncode:
            return "NO_LOCAL_SESSION"
        return "LOCAL_SESSION_PRESENT" if result.stdout.strip() else "NO_LOCAL_SESSION"

    def access(self, slug: str, version: str) -> AccessStatus:
        result = self._run(["access", slug, "--version", version, "--json"], timeout_seconds=120)
        if result.returncode:
            raise PhysioNetError(
                "PhysioNet access check failed. Verify network connectivity and local sign-in."
            )
        try:
            payload = json.loads(result.stdout)
        except json.JSONDecodeError as exc:
            raise PhysioNetError("PhysioNet access response was not valid JSON.") from exc

        requirements: list[dict[str, str]] = []
        for item in payload.get("requirements", []) or []:
            if isinstance(item, dict):
                requirements.append(
                    {
                        "label": str(item.get("label") or item.get("name") or "Requirement"),
                        "status": str(item.get("status") or "unknown"),
                        "url": str(item.get("url") or ""),
                    }
                )

        return AccessStatus(
            authenticated=bool(payload.get("authenticated", False)),
            can_download=bool(payload.get("can_download", False)),
            username_present=bool(payload.get("username") or payload.get("user")),
            requirements=tuple(requirements),
            raw_status=str(payload.get("status") or "UNKNOWN"),
        )

    def doctor(self, slug: str | None = None) -> bool:
        args = ["doctor"]
        if slug:
            args.append(slug)
        args.append("--json")
        result = self._run(args, timeout_seconds=180)
        return result.returncode == 0

    def download(
        self,
        *,
        slug: str,
        version: str,
        output_dir: Path,
        include: Sequence[str],
        jobs: int = 4,
        dry_run: bool = True,
    ) -> None:
        if not 1 <= jobs <= 8:
            raise ValueError("jobs must be between 1 and 8")
        args = ["download", slug, "--version", version, "--output", str(output_dir)]
        for pattern in include:
            args.extend(["--include", pattern])
        args.extend(["--jobs", str(jobs)])
        if dry_run:
            args.append("--dry-run")

        result = self._run(args)
        if result.returncode:
            raise PhysioNetError(
                "PhysioNet download did not complete. Check local access, free disk space "
                "and the dataset's access requirements; no credential values were recorded."
            )

    def verify(
        self,
        *,
        dataset_dir: Path,
        slug: str,
        version: str,
        include: Sequence[str],
        jobs: int = 4,
    ) -> None:
        args = ["verify", str(dataset_dir), slug, "--version", version, "--jobs", str(jobs)]
        for pattern in include:
            args.extend(["--include", pattern])
        result = self._run(args, timeout_seconds=self.timeout_seconds)
        if result.returncode:
            raise PhysioNetError(
                "PhysioNet checksum verification failed. The local dataset is not accepted."
            )
