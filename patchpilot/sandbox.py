"""Execution backends for running untrusted target-repo code.

Two backends:

- DockerExecutor: strong risk reduction (not a complete security boundary
  for deliberately hostile code). Runs commands inside a throwaway
  container as a non-root user with no network, no credentials, no host or
  socket mounts, read-only rootfs, all capabilities dropped,
  no-new-privileges, and capped CPU/RAM/PIDs. Only a scratch copy of the
  target files is mounted. This is the only backend that should run code
  whose provenance is not fully trusted. Requires a docker CLI on PATH.

- LocalExecutor: DEVELOPMENT MODE ONLY, NOT A SECURITY BOUNDARY.
  Copies the repo to a fresh temp dir, scrubs the environment down to an
  allowlist, applies POSIX rlimits (CPU seconds, address space, file size,
  open files) and kills the whole process group on timeout. It reduces
  accidental damage but cannot contain a malicious program: no network
  isolation, no syscall filtering, rlimits are POSIX-only. Use it only with
  self-authored fixtures you trust. On Windows the rlimits are unavailable
  and it degrades further to timeout + temp dir only.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field

IS_POSIX = os.name == "posix"

# Environment given to sandboxed commands: a minimal allowlist, never the
# parent process env, so API keys and tokens cannot leak into target code.
SAFE_ENV_KEYS = ("PATH", "LANG", "LC_ALL", "TZ")


@dataclass
class RunResult:
    command: list
    exit_code: int
    stdout: str
    stderr: str
    timed_out: bool
    duration_s: float
    backend: str

    @property
    def ok(self):
        return self.exit_code == 0 and not self.timed_out


class SandboxError(Exception):
    pass


def _safe_env(workdir: str) -> dict:
    env = {}
    for k in SAFE_ENV_KEYS:
        if k in os.environ:
            env[k] = os.environ[k]
    env.setdefault("PATH", "/usr/local/bin:/usr/bin:/bin")
    env["HOME"] = workdir
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONUNBUFFERED"] = "1"
    # Make pip/pytest caches point inside the sandbox, never at the host home.
    env["PYTHONUSERBASE"] = os.path.join(workdir, ".pyuser")
    env["XDG_CACHE_HOME"] = os.path.join(workdir, ".cache")
    return env


class LocalExecutor:
    """Dev-mode executor. NOT A SECURITY BOUNDARY - see module docstring."""

    name = "local"
    security_boundary = False
    python_cmd = None  # use sys.executable (see repotools.run_pytest)

    def __init__(self, cpu_seconds: int = 30, mem_mb: int = 512,
                 max_file_mb: int = 64, max_files: int = 256,
                 default_timeout: int = 60):
        self.cpu_seconds = cpu_seconds
        self.mem_mb = mem_mb
        self.max_file_mb = max_file_mb
        self.max_files = max_files
        self.default_timeout = default_timeout
        self.workdir = None

    def __enter__(self):
        self.workdir = tempfile.mkdtemp(prefix="patchpilot-local-")
        return self

    def __exit__(self, *exc):
        self.cleanup()
        return False

    def cleanup(self):
        if self.workdir and os.path.isdir(self.workdir):
            shutil.rmtree(self.workdir, ignore_errors=True)
        self.workdir = None

    def materialize(self, files: dict) -> str:
        """Write a dict of {relpath: content} into the sandbox workdir."""
        assert self.workdir, "use as context manager"
        for rel, content in files.items():
            dest = os.path.normpath(os.path.join(self.workdir, rel))
            if not (dest + os.sep).startswith(os.path.normpath(self.workdir) + os.sep) \
                    and dest != os.path.normpath(self.workdir):
                raise SandboxError(f"path escapes sandbox: {rel!r}")
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with open(dest, "w", encoding="utf-8") as f:
                f.write(content)
        return self.workdir

    def _posix_limits(self):  # pragma: no cover - platform specific
        import resource

        cpu = self.cpu_seconds
        mem = self.mem_mb * 1024 * 1024
        fsize = self.max_file_mb * 1024 * 1024
        nof = self.max_files

        def apply():
            os.setsid()
            resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu + 5))
            resource.setrlimit(resource.RLIMIT_AS, (mem, mem))
            resource.setrlimit(resource.RLIMIT_FSIZE, (fsize, fsize))
            resource.setrlimit(resource.RLIMIT_NOFILE, (nof, nof))
            try:
                resource.setrlimit(resource.RLIMIT_NPROC, (128, 128))
            except (ValueError, OSError):
                pass
        return apply

    def run(self, command: list, timeout: int = None, cwd: str = None) -> RunResult:
        assert self.workdir, "use as context manager"
        timeout = timeout or self.default_timeout
        cwd = cwd or self.workdir
        t0 = time.time()
        timed_out = False
        kwargs = dict(
            cwd=cwd, env=_safe_env(self.workdir),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        if IS_POSIX:
            kwargs["preexec_fn"] = self._posix_limits()
            kwargs["start_new_session"] = False  # setsid happens in preexec
        proc = subprocess.Popen(command, **kwargs)
        try:
            out, err = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            if IS_POSIX:
                try:
                    os.killpg(os.getpgid(proc.pid), 9)
                except (ProcessLookupError, PermissionError):
                    proc.kill()
            else:
                proc.kill()
            out, err = proc.communicate()
        return RunResult(
            command=list(command), exit_code=proc.returncode if proc.returncode is not None else -1,
            stdout=out or "", stderr=err or "", timed_out=timed_out,
            duration_s=time.time() - t0, backend=self.name,
        )


class DockerExecutor:
    """Runs commands in a throwaway, network-less, resource-capped container.

    The runner image must already exist locally (build it with
    `docker build -t patchpilot-runner images/runner` while online).
    At run time the container gets: non-root user, --network none,
    --read-only rootfs, --cap-drop ALL, --security-opt no-new-privileges,
    --memory/--cpus/--pids-limit caps, no host env or secrets, a bounded
    writable tmpfs at /tmp (nosuid,nodev; exec allowed because test
    tooling may need it), and only the scratch copy of the target files
    mounted read-write at /work. Test output comes back on stdout/stderr.
    """

    name = "docker"
    security_boundary = True
    python_cmd = "python"  # interpreter inside the runner image

    def __init__(self, image: str = "patchpilot-runner:latest",
                 mem: str = "512m", cpus: str = "1", pids: int = 128,
                 default_timeout: int = 120):
        self.image = image
        self.mem = mem
        self.cpus = cpus
        self.pids = pids
        self.default_timeout = default_timeout
        self.hostdir = None

    def __enter__(self):
        if shutil.which("docker") is None:
            raise SandboxError("docker CLI not found on PATH")
        self.hostdir = tempfile.mkdtemp(prefix="patchpilot-docker-")
        return self

    def __exit__(self, *exc):
        if self.hostdir and os.path.isdir(self.hostdir):
            shutil.rmtree(self.hostdir, ignore_errors=True)
        self.hostdir = None
        return False

    def materialize(self, files: dict) -> str:
        assert self.hostdir, "use as context manager"
        for rel, content in files.items():
            dest = os.path.normpath(os.path.join(self.hostdir, rel))
            if not (dest + os.sep).startswith(os.path.normpath(self.hostdir) + os.sep):
                raise SandboxError(f"path escapes staging dir: {rel!r}")
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with open(dest, "w", encoding="utf-8") as f:
                f.write(content)
        return self.hostdir

    def run(self, command: list, timeout: int = None, cwd: str = "/work") -> RunResult:
        assert self.hostdir, "use as context manager"
        timeout = timeout or self.default_timeout
        # The runner image's non-root user must be able to write the mounted
        # scratch copy (pytest cache, __pycache__). The staging dir is a
        # private tempdir; opening it up is safe because it holds only the
        # scratch copy and is deleted afterwards.
        subprocess.run(["chmod", "-R", "a+rwX", self.hostdir], check=False)
        docker_cmd = [
            "docker", "run", "--rm",
            "--user", "runner",
            "--network", "none",
            "--memory", self.mem, "--cpus", self.cpus,
            "--pids-limit", str(self.pids),
            "--read-only", "--tmpfs", "/tmp:rw,nosuid,nodev,size=64m",
            "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges",
            "-v", f"{self.hostdir}:/work",
            "-w", cwd,
            "-e", "PYTHONDONTWRITEBYTECODE=1", "-e", "PYTHONUNBUFFERED=1",
            "-e", "HOME=/tmp",
            self.image, *command,
        ]
        t0 = time.time()
        timed_out = False
        try:
            proc = subprocess.run(docker_cmd, capture_output=True, text=True,
                                  timeout=timeout)
            code, out, err = proc.returncode, proc.stdout, proc.stderr
        except subprocess.TimeoutExpired as e:
            timed_out = True
            code, out, err = -1, e.stdout or "", (e.stderr or "") + "\n[docker run timed out]"
        return RunResult(
            command=list(command), exit_code=code, stdout=out or "",
            stderr=err or "", timed_out=timed_out,
            duration_s=time.time() - t0, backend=self.name,
        )


def get_executor(kind: str = "local", **kw):
    if kind == "local":
        return LocalExecutor(**kw)
    if kind == "docker":
        return DockerExecutor(**kw)
    raise SandboxError(f"unknown executor {kind!r}")
