"""In-browser executor for the hosted Pyodide demo (docs/).

Implements the same Executor duck-type contract that patchpilot.agent.repair
uses (materialize/run/context manager), but instead of subprocesses it runs
pytest in-process inside the browser's WebAssembly sandbox. This module only
ever runs in the demo page, never on a server: the demo accepts only the
bundled self-authored fixtures, and the executed code never leaves the
visitor's browser tab.

Differences from the server executors, by design:
- Only pytest invocations are supported; any other command is refused.
- Tests run in-process (pytest.main) with --import-mode=importlib so
  repeated repairs of same-named fixture modules stay isolated.
- There is no resource limiting here; the isolation boundary is the
  browser's WASM sandbox itself, which the demo page states plainly.
"""

from __future__ import annotations

import contextlib
import io
import os
import shutil
import sys
import time

from patchpilot.sandbox import RunResult


class PyodideExecutor:
    name = "pyodide-browser"
    python_cmd = "python"  # label only; run() interprets pytest commands

    def __init__(self, workdir: str = "/tmp/patchpilot-demo"):
        self.workdir = workdir

    def __enter__(self):
        shutil.rmtree(self.workdir, ignore_errors=True)
        os.makedirs(self.workdir, exist_ok=True)
        return self

    def __exit__(self, *exc):
        self._purge_workdir_modules()
        shutil.rmtree(self.workdir, ignore_errors=True)
        return False

    def materialize(self, files: dict) -> str:
        shutil.rmtree(self.workdir, ignore_errors=True)
        os.makedirs(self.workdir, exist_ok=True)
        for rel, content in files.items():
            path = os.path.join(self.workdir, rel)
            parent = os.path.dirname(path)
            if parent:
                os.makedirs(parent, exist_ok=True)
            with open(path, "w") as fh:
                fh.write(content)
        return self.workdir

    def run(self, command: list, timeout: int = None, cwd: str = None) -> RunResult:
        t0 = time.time()
        if "-m" in command and "pytest" in command:
            args = command[command.index("pytest") + 1:]
            res = self._run_pytest(list(args))
            res.duration_s = round(time.time() - t0, 2)
            return res
        return RunResult(command=list(command), exit_code=2, stdout="",
                         stderr="pyodide executor only runs pytest",
                         timed_out=False, duration_s=0.0, backend=self.name)

    def _run_pytest(self, args: list) -> RunResult:
        import pytest

        self._purge_workdir_modules()
        buf = io.StringIO()
        full = (args + ["--import-mode=importlib", "--rootdir", self.workdir,
                        self.workdir])
        sys.path.insert(0, self.workdir)
        try:
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                code = pytest.main(full)
        finally:
            with contextlib.suppress(ValueError):
                sys.path.remove(self.workdir)
        out = buf.getvalue()
        return RunResult(command=["pytest"] + full, exit_code=int(code),
                         stdout=out, stderr="", timed_out=False,
                         duration_s=0.0, backend=self.name)

    def _purge_workdir_modules(self):
        prefix = self.workdir + os.sep
        for name, mod in list(sys.modules.items()):
            f = getattr(mod, "__file__", None)
            if f and (f.startswith(prefix) or f == self.workdir):
                del sys.modules[name]
