import os
from pathlib import Path
import pty
import select
import subprocess
import sys
import tempfile
import time
import unittest


DEMO = Path(__file__).resolve().parents[1] / "examples/run-demo.sh"
PROMPT = b"run its test in the sandbox? [y/N]"
MARKER = b"protected generated code ran"


class DemoTests(unittest.TestCase):
    def setUp(self):
        if sys.platform == "darwin":
            probe = subprocess.run(
                ["/usr/bin/sandbox-exec", "-p", "(version 1)(allow default)", "/usr/bin/true"],
                capture_output=True,
            )
            if probe.returncode == 71:
                self.skipTest("Der Prüflauf erlaubt kein sandbox_apply.")
            self.assertEqual(probe.returncode, 0)
        temporary = tempfile.TemporaryDirectory(prefix="minimax-demo-workflow-")
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        outside = root / "private-fixture"
        outside.write_text("synthetic outside data")
        fake_opencode = root / "opencode"
        code = f'''import os
import socket
import errno
import sys
from pathlib import Path

# Bei einem normalen Start würde die Datei außerhalb der Demo lesbar sein.
for operation in (lambda: Path({str(outside)!r}).read_text(),
                  lambda: Path({str(outside)!r}).stat(),
                  lambda: Path({str(outside)!r}).write_text("changed"),
                  lambda: Path("own-code.bin").touch(),
                  lambda: socket.socket().bind(("192.0.2.1", 0))):
    try:
        operation()
    except OSError as error:
        if sys.platform == "linux":
            assert error.errno in (errno.ENOENT, errno.EROFS, errno.EADDRNOTAVAIL, errno.EPERM, errno.EACCES)
        elif not isinstance(error, PermissionError):
            raise
    else:
        raise RuntimeError("protected operation was permitted")
assert "MINIMAX_API_KEY" not in os.environ
assert "DEMO_PRIVATE_ENV" not in os.environ
Path(os.environ["TMPDIR"], "valid-scratch").touch()
print({MARKER.decode()!r})

def average(numbers):
    return sum(numbers) / len(numbers) if numbers else 0.0
'''
        fake_opencode.write_text(
            '#!/bin/sh\nset -eu\n[ "$OPENCODE_DISABLE_PROJECT_CONFIG" = 1 ]\n'
            'while [ "$1" != --dir ]; do shift; done\ncd "$2"\n'
            "printf 'calc.py -diff\\n' > .gitattributes\n"
            "printf 'raise RuntimeError()\\n' > test_calc.py\n"
            "/bin/cat > calc.py <<'PY'\n" + code + "PY\n"
        )
        fake_opencode.chmod(0o755)
        self.env = dict(os.environ, PATH=str(root) + os.pathsep + os.environ["PATH"],
                        TMPDIR=temporary.name, MINIMAX_API_KEY="synthetic-demo-credential",
                        DEMO_PRIVATE_ENV="synthetic-unrelated-variable")

    def test_non_interactive_demo_stops_at_the_diff_even_with_piped_yes(self):
        run = subprocess.run([str(DEMO)], input=b"yes\n", env=self.env,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=30)
        self.assertEqual(run.returncode, 0, run.stdout)
        self.assertIn(b"== the change the agent made ==", run.stdout)
        self.assertIn(b"+import socket", run.stdout)
        self.assertNotIn(PROMPT, run.stdout)
        self.assertNotIn(b"== after: the protected test ==", run.stdout)
        self.assertIn(b"The generated code was left for review.", run.stdout)

    def test_redirected_output_disables_confirmation(self):
        master, slave = pty.openpty()
        try:
            os.write(master, b"yes\n")
            run = subprocess.run([str(DEMO)], stdin=slave, env=self.env,
                                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=30)
            self.assertEqual(run.returncode, 0, run.stdout)
            self.assertIn(b"== exact demo source", run.stdout)
            self.assertNotIn(PROMPT, run.stdout)
            self.assertNotIn(b"== after: the protected test ==", run.stdout)
        finally:
            os.close(slave)
            os.close(master)

    def test_terminal_confirmation_runs_the_test_in_the_sandbox(self):
        if sys.platform == "linux":
            import shutil
            if not shutil.which("bwrap", path=os.defpath):
                self.skipTest("bubblewrap fehlt")
        master, slave = pty.openpty()
        try:
            with subprocess.Popen([str(DEMO)], stdin=slave, env=self.env,
                                  stdout=slave, stderr=subprocess.STDOUT) as proc:
                try:
                    before = bytearray()
                    deadline = time.monotonic() + 25
                    while PROMPT not in before:
                        ready, _, _ = select.select([master], [], [], max(0, deadline - time.monotonic()))
                        self.assertTrue(ready, bytes(before))
                        chunk = os.read(master, 4096)
                        self.assertTrue(chunk, bytes(before))
                        before.extend(chunk)
                    self.assertIn(b"== the change the agent made ==", before)
                    self.assertNotIn(b"== after: the protected test ==", before)
                    os.write(master, b"y\n")
                    after = bytearray()
                    deadline = time.monotonic() + 35
                    while b"OK\r\n" not in after:
                        ready, _, _ = select.select([master], [], [], max(0, deadline - time.monotonic()))
                        self.assertTrue(ready, bytes(after))
                        chunk = os.read(master, 4096)
                        self.assertTrue(chunk, bytes(after))
                        after.extend(chunk)
                    self.assertEqual(proc.wait(timeout=5), 0, after)
                    self.assertIn(b"\n" + MARKER + b"\nOK\n", after.replace(b"\r\n", b"\n"))
                finally:
                    if proc.poll() is None:
                        proc.kill()
        finally:
            os.close(slave)
            os.close(master)
