#!/usr/bin/env python3
"""Führe den freigegebenen Demo-Test unter Seatbelt oder bubblewrap aus."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from minimax_agent import _sbpl_string


TEST = 'import runpy, sys\nsys.path.insert(0, ".")\nrunpy.run_path("test_calc.py", run_name="__main__")'


def seatbelt_profile(project, scratch, executable):
    # dyld braucht Zugriff auf die Wurzel selbst. Apples CPython 3.9 liest
    # Zufallsdaten aus /dev/urandom. Die Ausnahmen gelten für genau diese Pfade.
    readable = {
        str(project), str(scratch),
        os.path.realpath(sys.base_prefix), os.path.realpath(sys.base_exec_prefix),
    }
    readable.discard(os.sep)
    read_paths = "\n  ".join('(subpath %s)' % _sbpl_string(path) for path in sorted(readable))
    interpreter = _sbpl_string(str(executable))
    return (
        "(version 1)\n(deny default)\n"
        f'(allow process-exec (literal {interpreter}))\n'
        '(allow file-read-data (literal "/") (literal "/dev/urandom"))\n'
        f'(allow file-read* (literal {interpreter})\n  {read_paths})\n'
        f'(allow file-write* (subpath {_sbpl_string(str(scratch))}))\n'
    )


def run_protected(project):
    if sys.platform == "darwin":
        executable = Path(sys.executable).resolve()
        framework_app = Path(sys.base_prefix) / "Resources/Python.app/Contents/MacOS/Python"
        if framework_app.is_file():
            # Framework-Launcher würden den Interpreter erst per posix_spawn starten.
            executable = framework_app.resolve()
        with tempfile.TemporaryDirectory(prefix="minimax-demo-test-") as temporary:
            scratch = Path(temporary).resolve()
            home = scratch / "home"
            temp = scratch / "tmp"
            home.mkdir()
            temp.mkdir()
            env = {"PATH": os.defpath, "HOME": str(home), "TMPDIR": str(temp)}
            profile = seatbelt_profile(project, scratch, executable)
            command = ["/usr/bin/sandbox-exec", "-p", profile, str(executable),
                       "-I", "-S", "-B", "-c", TEST]
            return subprocess.run(command, cwd=project, env=env, stdin=subprocess.DEVNULL,
                                  timeout=30).returncode
    bwrap = shutil.which("bwrap", path=os.defpath)
    if sys.platform != "linux" or not bwrap or not os.access("/usr/bin/python3", os.X_OK):
        raise ValueError("the Linux demo test requires bubblewrap and /usr/bin/python3")
    env = {"PATH": os.defpath, "HOME": "/tmp/home", "TMPDIR": "/tmp/scratch"}
    command = [
        bwrap, "--unshare-all", "--die-with-parent", "--new-session", "--cap-drop", "ALL",
        "--ro-bind", "/usr", "/usr", "--ro-bind-try", "/lib", "/lib",
        "--ro-bind-try", "/lib64", "/lib64", "--dev", "/dev", "--proc", "/proc",
        "--ro-bind", str(project), "/demo", "--tmpfs", "/tmp",
        "--dir", env["HOME"], "--dir", env["TMPDIR"], "--chdir", "/demo",
        "/usr/bin/python3", "-I", "-S", "-B", "-c", TEST,
    ]
    return subprocess.run(command, env=env, timeout=30).returncode


def main(path):
    try:
        work = Path(path)
        if work.is_symlink():
            raise ValueError("the demo directory is a symbolic link")
        return run_protected(work.resolve(strict=True))
    except subprocess.TimeoutExpired:
        print("ERROR: protected demo test exceeded 30 seconds", file=sys.stderr)
        return 2
    except (OSError, ValueError) as exc:
        print("ERROR: could not start the protected demo test: %s" % exc, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
