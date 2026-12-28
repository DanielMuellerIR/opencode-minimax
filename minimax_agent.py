#!/usr/bin/env python3
"""Run MiniMax (or any Anthropic-compatible model) as an agentic coder via OpenCode.

Delegate well-specified coding tasks to a strong-but-cheap model to cut your bill for
frontier subscriptions, while keeping a review-before-merge safety loop.

Why this exists: OpenCode already supports custom providers, but pointing it at MiniMax
agentically has four non-obvious traps that make it look like "the model can't write
files" when the real cause is the harness. This script bakes in the fixes. See README.md.

API key for MiniMax: set the MINIMAX_API_KEY environment variable, or pass
    --key-command "<shell command that prints the key>"
For a custom --base-url, --key-command is required so a MiniMax credential is never
implicitly sent to another provider.

Quick start:
    export MINIMAX_API_KEY=...
    python3 minimax_agent.py --dir ./my-project "Extract the URL parser from utils.py into url.py."

Safety: OpenCode's `run` edits files under --dir WITHOUT asking. For read-only work
(audits, reviews) run against a throwaway git worktree; for write tasks add --sandbox
(macOS) to confine writes to --dir at the OS level. Never point --dir at your home dir.
"""
import argparse
import codecs
import contextlib
import io
import json
import os
import pwd
import queue
import selectors
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_MODEL = "MiniMax-M3"
DEFAULT_BASE_URL = "https://api.minimax.io/anthropic/v1"  # @ai-sdk/anthropic appends /messages
DEFAULT_CONTEXT = 1_000_000
DEFAULT_MAX_OUTPUT = 16_384
DEFAULT_TIMEOUT = 300
DEFAULT_RETRIES = 0
KEY_COMMAND_TIMEOUT = 30
OUTPUT_STALL_SECONDS = 2.0
OUTPUT_ERROR = 74
OUTPUT_CHUNK = 65536
DEFAULT_SYSTEM_PROMPT = os.path.join(_HERE, "system-prompt.md")
DEFAULT_KEYCHAIN_SERVICE = "minimax-api-key"  # macOS Keychain fallback (see get_api_key)


def _stream_fd(stream):
    try:
        return stream.fileno()
    except (AttributeError, OSError, ValueError):
        return None


def log(msg, stream=None):
    """Diagnostics must not hold up process or credential cleanup."""
    stream = sys.stderr if stream is None else stream
    fd = _stream_fd(stream)
    result = []
    if fd is None:
        def write_notice():
            try:
                if isinstance(stream, (io.BufferedIOBase, io.RawIOBase)):
                    data = (msg + "\n").encode("utf-8", "replace")
                    if stream.write(data) != len(data):
                        return
                    stream.flush()
                else:
                    print(msg, file=stream, flush=True)
                result.append(True)
            except (AttributeError, OSError, ValueError):
                pass
    else:
        # A daemon can block in the kernel without owning Python's buffered
        # stdout or stderr lock. The descriptor belongs to that writer.
        data = (msg + "\n").encode(getattr(stream, "encoding", None) or "utf-8", "replace")
        try:
            owned_fd = os.dup(fd)
        except OSError:
            return False

        def write_notice():
            try:
                result.append(os.write(owned_fd, data) == len(data))
            except OSError:
                pass
            finally:
                os.close(owned_fd)

    worker = threading.Thread(target=write_notice, daemon=True)
    worker.start()
    worker.join(0.2)
    return bool(result and result[0])


def uses_default_base_url(base_url):
    """Treat an optional trailing slash as the same MiniMax endpoint."""
    return base_url.rstrip("/") == DEFAULT_BASE_URL.rstrip("/")


def get_keychain_account():
    """Return the effective login account used for the Keychain entry."""
    try:
        return pwd.getpwuid(os.geteuid()).pw_name
    except KeyError:
        return (os.environ.get("USER") or "").strip()


def _key_from_output(stdout, source):
    lines = [line.strip(" ") for line in (stdout or "").split("\n") if line.strip(" ")]
    if len(lines) != 1:
        log(f"ERROR: {source} must print exactly one non-empty line; got {len(lines)}")
        return None
    key = lines[0]
    if any(ord(char) < 32 or ord(char) == 127 for char in key):
        log(f"ERROR: {source} output contains a control character")
        return None
    return key


def get_api_key(key_command, base_url=DEFAULT_BASE_URL):
    """Return the API key, trying three sources in order:

    1. `--key-command` output (exactly one non-empty line within 30 seconds; a failure is
       final and never falls back to an unrelated credential source);
    2. for the default MiniMax endpoint only, the `MINIMAX_API_KEY` environment variable;
    3. for the default endpoint on macOS, the current account's Keychain generic-password
       entry named `minimax-api-key` (create it once with:
       `security add-generic-password -a "$USER" -s minimax-api-key -U -w`).

    A custom endpoint deliberately accepts only `--key-command`: provider-specific
    credentials must be selected explicitly rather than inheriting a MiniMax key.
    """
    if key_command is not None:
        if not key_command.strip():
            log("ERROR: --key-command must not be empty")
            return None
        proc = None
        try:
            with _defer_termination_signals():
                proc = subprocess.Popen(
                    key_command, shell=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    text=True, start_new_session=True,
                )
            stdout, _stderr = proc.communicate(timeout=KEY_COMMAND_TIMEOUT)
        except subprocess.TimeoutExpired:
            kill_process_group(proc)
            log("ERROR: key-command did not finish within %d seconds" % KEY_COMMAND_TIMEOUT)
            return None
        except (OSError, UnicodeError):
            if proc is not None:
                kill_process_group(proc)
            log("ERROR: could not read key-command output")
            return None
        except BaseException:
            if proc is not None:
                kill_process_group(proc)
            raise
        finally:
            if proc is not None:
                with _defer_termination_signals():
                    proc.stdout.close()
                    proc.stderr.close()
        if proc.returncode != 0:
            # Credential helpers may put the key itself into diagnostics.
            log("ERROR: key-command failed with exit code %d" % proc.returncode)
            return None
        return _key_from_output(stdout, "key-command")
    if not uses_default_base_url(base_url):
        return None
    env = (os.environ.get("MINIMAX_API_KEY") or "").strip()
    if env:
        return env
    if sys.platform == "darwin":
        account = get_keychain_account()
        if not account:
            return None
        try:
            r = subprocess.run(
                ["security", "find-generic-password", "-a", account,
                 "-s", DEFAULT_KEYCHAIN_SERVICE, "-w"],
                capture_output=True, text=True, timeout=KEY_COMMAND_TIMEOUT)
        except subprocess.TimeoutExpired:
            log("ERROR: macOS Keychain lookup did not finish within %d seconds"
                % KEY_COMMAND_TIMEOUT)
            return None
        except OSError as exc:
            log("ERROR: could not start macOS Keychain lookup: %s" % exc)
            return None
        except UnicodeError:
            log("ERROR: could not read macOS Keychain output")
            return None
        if r.returncode != 0:
            return None
        key = _key_from_output(r.stdout, "macOS Keychain")
        if key:
            log("using API key from the macOS Keychain (account '%s', service '%s')"
                % (account, DEFAULT_KEYCHAIN_SERVICE))
            return key
    return None


def _sbpl_string(value):
    """Quote one path for an SBPL string without allowing rule injection."""
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise ValueError("sandbox paths must not contain control characters")
    return '"%s"' % value.replace("\\", "\\\\").replace('"', '\\"')


def account_homes():
    homes = {os.path.expanduser("~")}
    with contextlib.suppress(KeyError):
        homes.add(pwd.getpwuid(os.getuid()).pw_dir)
    return {os.path.realpath(home) for home in homes if os.path.isabs(home) and home != os.sep}


def protected_credential_paths():
    names = (".ssh", ".gnupg", ".aws", ".azure", ".kube", ".docker/config.json",
             ".config/gh/hosts.yml", ".config/gcloud", ".git-credentials", ".netrc",
             ".npmrc", ".pypirc", "Library/Keychains")
    return sorted({os.path.realpath(os.path.join(home, name))
                   for home in account_homes() for name in names})


def project_directory(path):
    if not os.path.isdir(path):
        raise ValueError("--dir does not exist: %s" % path)
    root = os.path.realpath(path)
    _sbpl_string(root)
    shared = ("/Users", "/home", "/Volumes", "/Applications", "/Library", "/System",
              "/private", "/var", "/etc", "/tmp", "/var/tmp", "/var/folders",
              "/usr", "/opt", "/mnt", "/media", "/dev", "/proc", "/sys")
    # Auf Dateisystemen ohne Unterscheidung der Schreibweise darf ein
    # abweichend geschriebenes Home kein freigegebener Arbeitsordner werden.
    forbidden = set(shared) | {os.sep}
    for home in account_homes():
        if os.path.isabs(home):
            parent = os.path.realpath(home)
            while parent != os.sep:
                forbidden.add(parent)
                parent = os.path.dirname(parent)
    if any(os.path.isdir(folder) and os.path.samefile(root, folder) for folder in forbidden):
        raise ValueError("--dir must be a project folder below shared system and home directories: %s"
                         % root)
    return root


def build_seatbelt_profile(write_dirs, protected_paths=()):
    """Begrenze Schreibzugriffe und sperre bekannte Anmeldedateien zusätzlich zum Lesen.

    Callers pass exactly two directories: the work dir and this run's writable runtime tree
    (see run(), which also points TMPDIR/TMP/TEMP at it). The system temp dirs as a whole
    are deliberately NOT writable — that would let a confined run change or delete the
    scratch and cache files of every other process running under the same account, which
    is not what "writes are confined to --dir" promises."""
    system_writable = [
        '(literal "/dev/null")', '(literal "/dev/zero")',
        '(literal "/dev/stdout")', '(literal "/dev/stderr")',
        '(subpath "/dev/fd")', '(literal "/dev/random")',
        '(literal "/dev/tty")', '(regex #"^/dev/ttys[0-9]*$")',
    ]
    allow = "\n  ".join(["(subpath %s)" % _sbpl_string(d) for d in write_dirs]
                         + system_writable)
    profile = (
        "(version 1)\n"
        "(allow default)\n"
        "(deny file-write*)\n"     # ... but no writing/deleting
        "(allow file-write*\n  %s)\n" % allow  # ... except here
    )
    if protected_paths:
        paths = "\n  ".join("(subpath %s)" % _sbpl_string(path) for path in protected_paths)
        # Die Regel gilt auch für Anmeldedateien, die im Arbeitsordner liegen.
        profile += "(deny file-read-data file-write*\n  %s)\n" % paths
    return profile


def install_termination_handlers():
    """Let SIGTERM/SIGHUP unwind the program instead of ending it on the spot.

    Python's default action for those signals stops the process immediately: no `finally`
    runs, so temporary runtime data stays on disk and OpenCode keeps working in the
    background. Raising SystemExit from the handler unwinds through the
    cleanup paths instead. Keep the first interruption throughout cleanup."""
    previous = {}
    stopping = False

    def bail_out(signum, _frame):
        nonlocal stopping
        if stopping:
            return
        stopping = True
        if signum == signal.SIGINT:
            raise KeyboardInterrupt
        raise SystemExit(128 + signum)  # shell convention for "killed by signal N"

    for name in ("SIGTERM", "SIGHUP", "SIGINT"):
        sig = getattr(signal, name, None)
        if sig is None:
            continue                       # not available on this platform
        try:
            previous[sig] = signal.getsignal(sig)
            signal.signal(sig, bail_out)
        except (OSError, ValueError):
            previous.pop(sig, None)
            pass                           # e.g. imported and called off the main thread
    return previous


def restore_termination_handlers(previous):
    """Restore handlers changed by install_termination_handlers()."""
    for sig, handler in previous.items():
        try:
            signal.signal(sig, handler)
        except (OSError, ValueError):
            pass


@contextlib.contextmanager
def _defer_termination_signals():
    """Let bounded cleanup finish while preserving the original interruption."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return

    previous = {}
    pending = None

    def remember(signum, frame):
        nonlocal pending
        if pending is None:
            pending = signum, frame

    try:
        for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            handler = signal.getsignal(sig)
            if callable(handler):
                signal.signal(sig, remember)
                previous[sig] = handler
        yield
    finally:
        interrupted = isinstance(sys.exc_info()[1], (KeyboardInterrupt, SystemExit))
        for sig, handler in previous.items():
            signal.signal(sig, handler)
        if pending is not None and not interrupted:
            sig, frame = pending
            previous[sig](sig, frame)


@_defer_termination_signals()
def kill_process_group(proc, grace=5):
    """Kill one attempt's whole process group and wait for it to be gone.

    start_new_session (see run_with_timeout) puts OpenCode and its children (bun) in their
    own process group, so a signal aimed at this wrapper never reaches them — they have to
    be shot down explicitly, or the model keeps editing files after the abort. SIGTERM
    first so OpenCode can shut down cleanly; whatever survives the grace period gets
    SIGKILL."""
    pgid = proc.pid  # start_new_session=True guarantees PID == process-group ID.
    proc.poll()       # collect the direct child, but do not mistake that for an empty group
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return
    except PermissionError:
        pass
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(pgid, sig)
        except ProcessLookupError:
            proc.poll()                    # already gone: collect it so no zombie is left
            return
        except OSError as exc:
            log("could not send %s to process group %d: %s"
                % (signal.Signals(sig).name, pgid, exc))
            continue
        deadline = time.monotonic() + grace
        while time.monotonic() < deadline:
            proc.poll()                    # reap the direct child as soon as it exits
            try:
                os.killpg(pgid, 0)         # the whole group, not just the direct child
            except ProcessLookupError:
                return
            except PermissionError:
                pass                       # it still exists; SIGKILL gets one attempt below
            time.sleep(0.05)
    log("process group still not gone after SIGKILL; continuing anyway")


# Only a dedicated pipe carries acknowledgements for bytes written to the
# destination. The relay's own diagnostics never enter that protocol.
_OUTPUT_RELAY = """
import os
import select
import sys
ack_fd = int(sys.argv[1])
try:
    while data := os.read(0, 4096):
        while data:
            try:
                written = os.write(1, data)
            except BlockingIOError:
                # The destination may be nonblocking by its caller's choice.
                # The supervisor still owns the deadline and can kill this relay.
                select.select([], [1], [])
                continue
            os.write(ack_fd, written.to_bytes(4, "little"))
            data = data[written:]
except OSError:
    raise SystemExit(1)
"""


class _OutputChannel:
    """One bounded pipe plus at most one chunk pending in the supervisor."""

    def __init__(self, stream, name):
        self.name = name
        self.pending = b""
        self.paused_pipe = None
        self.outstanding = 0
        self.last_progress = None
        self.closed_at = None
        self.worker = None
        self.ack_reader = None
        if _stream_fd(stream) is not None:
            # The relay can be killed while its destination is blocked. Only
            # its private input is nonblocking, never the caller's descriptor.
            read_fd, write_fd = os.pipe()
            self.ack_reader = read_fd
            try:
                os.set_blocking(read_fd, False)
                self.worker = subprocess.Popen(
                    [sys.executable, "-I", "-S", "-c", _OUTPUT_RELAY, str(write_fd)],
                    stdin=subprocess.PIPE, stdout=stream, stderr=subprocess.DEVNULL,
                    bufsize=0, env={}, pass_fds=(write_fd,),
                )
                self.writer = self.worker.stdin
                os.set_blocking(self.writer.fileno(), False)
            except BaseException:
                if self.worker is None:
                    os.close(read_fd)
                else:
                    self.stop()
                raise
            finally:
                os.close(write_fd)
        else:
            # Keep redirected text/binary streams usable by Python callers.
            read_fd, write_fd = os.pipe()
            self.writer = os.fdopen(write_fd, "wb", buffering=0)
            os.set_blocking(write_fd, False)
            self.feedback = queue.Queue()
            self.done = threading.Event()
            self.error = None
            threading.Thread(target=self._copy_to_stream, args=(read_fd, stream), daemon=True).start()

    def _copy_to_stream(self, read_fd, stream):
        sink = getattr(stream, "buffer", stream)
        binary = sink is not stream or isinstance(sink, (io.BufferedIOBase, io.RawIOBase))
        decoder = None if binary else codecs.getincrementaldecoder("utf-8")("replace")
        try:
            with os.fdopen(read_fd, "rb", buffering=0) as source:
                while chunk := source.read(OUTPUT_CHUNK):
                    data = decoder.decode(chunk) if decoder is not None else chunk
                    count = sink.write(data)
                    if (binary or count is not None) and count != len(data):
                        raise OSError("short write")
                    sink.flush()
                    self.feedback.put(len(chunk))
                if decoder is not None:
                    sink.write(decoder.decode(b"", final=True))
                    sink.flush()
        except Exception as exc:
            self.error = exc
        finally:
            self.done.set()

    def submit(self, chunk):
        if not self.outstanding:
            self.last_progress = time.monotonic()
        self.outstanding += len(chunk)
        self.pending = chunk
        self.pump()

    def pump(self):
        if not self.pending:
            return
        try:
            written = os.write(self.writer.fileno(), self.pending)
        except BlockingIOError:
            return
        except OSError as exc:
            raise OSError(f"{self.name}: {exc}") from exc
        self.pending = self.pending[written:]

    def _acknowledged_bytes(self):
        if self.worker is None:
            count = 0
            while True:
                try:
                    count += self.feedback.get_nowait()
                except queue.Empty:
                    return count
        # The relay writes fixed four-byte records, atomically, on a private
        # pipe. The read size is also a multiple of that record length.
        try:
            data = os.read(self.ack_reader, OUTPUT_CHUNK)
        except BlockingIOError:
            return 0
        if len(data) % 4:
            raise OSError(f"{self.name}: incomplete relay acknowledgement")
        return sum(int.from_bytes(data[offset:offset + 4], "little")
                   for offset in range(0, len(data), 4))

    def check(self, now):
        count = self._acknowledged_bytes()
        if count > self.outstanding:
            raise OSError(f"{self.name}: invalid relay acknowledgement")
        if count:
            self.outstanding -= count
            self.last_progress = now
        if self.worker is None:
            if self.error is not None:
                raise OSError(f"{self.name}: {self.error}")
            finished = self.done.is_set()
        else:
            rc = self.worker.poll()
            if rc is not None and rc != 0:
                raise OSError(f"{self.name}: output relay exited with status {_normalise_returncode(rc)}")
            finished = rc is not None
        if self.outstanding and now - self.last_progress >= OUTPUT_STALL_SECONDS:
            raise OSError(f"{self.name}: output destination stopped accepting data")
        if not finished and not self.outstanding and self.closed_at is not None:
            if now - self.closed_at >= OUTPUT_STALL_SECONDS:
                raise OSError(f"{self.name}: output destination did not finish")
        return finished and not self.outstanding

    def close(self):
        if self.closed_at is None:
            self.writer.close()
            self.closed_at = time.monotonic()

    def stop(self):
        try:
            self.close()
        finally:
            if self.worker is not None:
                try:
                    if self.worker.poll() is None:
                        self.worker.kill()
                    self.worker.wait()
                finally:
                    os.close(self.ack_reader)


def _drain_ready(selector, seen, wait):
    total = 0
    for key, _mask in selector.select(wait):
        pipe, channel = key.fileobj, key.data
        chunk = os.read(key.fd, OUTPUT_CHUNK)
        if not chunk:
            selector.unregister(pipe)
            continue
        seen["at"] = time.monotonic()
        seen["any"] = True
        channel.submit(chunk)
        total += len(chunk)
        if channel.pending:
            selector.unregister(pipe)
            channel.paused_pipe = pipe
    return total


def _normalise_returncode(rc):
    """Map Python's negative signal return codes to the shell's 128+signal form."""
    return 128 - rc if rc < 0 else rc


def _one_attempt(cmd, env, timeout):
    """Return (exit code, produced output) with bounded downstream forwarding."""
    proc = None
    channels = []
    group_cleaned = False
    rc = None
    tail_remaining = 16 * OUTPUT_CHUNK
    silent = False
    failure = None
    seen = {"at": time.monotonic(), "any": False}
    try:
        with _defer_termination_signals():
            proc = subprocess.Popen(cmd, env=env, start_new_session=True,
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        with selectors.DefaultSelector() as selector:
            for pipe, stream, name in ((proc.stdout, sys.stdout, "stdout"),
                                       (proc.stderr, sys.stderr, "stderr")):
                with _defer_termination_signals():
                    channel = _OutputChannel(stream, name)
                    channels.append(channel)
                selector.register(pipe, selectors.EVENT_READ, channel)
            while True:
                was_backpressured = any(channel.paused_pipe is not None for channel in channels)
                for channel in channels:
                    channel.check(time.monotonic())
                    if channel.paused_pipe is not None:
                        channel.pump()
                        if not channel.pending:
                            selector.register(channel.paused_pipe, selectors.EVENT_READ, channel)
                            channel.paused_pipe = None

                pending = any(channel.pending for channel in channels)
                # After the child exits, finish buffered output but do not
                # remain attached to an escaped process that owns a write end.
                if rc is not None and ((not selector.get_map() and not pending) or tail_remaining <= 0):
                    break
                received = _drain_ready(selector, seen, 0.02 if pending else 0.05)
                if rc is not None:
                    tail_remaining -= received
                    if not received and not pending:
                        break
                else:
                    rc = proc.poll()
                    if rc is not None:
                        # Descendants must stop even if they inherited a child pipe.
                        kill_process_group(proc)
                        group_cleaned = True
                    else:
                        now = time.monotonic()
                        # A full relay pipe can suspend reads from the child.
                        # Restart the silence clock even on the iteration that
                        # resumes reading. The sink keeps its own progress limit.
                        if was_backpressured or any(channel.paused_pipe is not None for channel in channels):
                            seen["at"] = now
                        elif now - seen["at"] >= timeout:
                            silent = True
                            break

        if silent:
            kill_process_group(proc)
            group_cleaned = True
        # Resolve one final bounded flush before reporting success or silence.
        for channel in channels:
            if not channel.pending:
                channel.close()
        # No global flush deadline: a slow reader may keep making progress.
        while True:
            unfinished = []
            for channel in channels:
                if channel.pending:
                    channel.pump()
                    if not channel.pending:
                        channel.close()
                if not channel.check(time.monotonic()):
                    unfinished.append(channel.name)
            if not unfinished:
                break
            time.sleep(0.02)
    except OSError as exc:
        if proc is None:
            raise
        failure = exc
    finally:
        if proc is not None:
            with _defer_termination_signals(), contextlib.ExitStack() as cleanup:
                cleanup.callback(proc.stdout.close)
                cleanup.callback(proc.stderr.close)
                for channel in channels:
                    cleanup.callback(channel.stop)
                if not group_cleaned:
                    kill_process_group(proc)

    if failure is not None:
        message = f"ERROR: could not forward process output: {failure} (exit {OUTPUT_ERROR})"
        if not log(message):
            log(message, stream=sys.stdout)
        return OUTPUT_ERROR, None
    if silent:
        return None, seen["any"]
    return _normalise_returncode(rc), None


def run_with_timeout(cmd, env, timeout, retries):
    """Run OpenCode while limiting output silence rather than total runtime.

    Output is not a reliable boundary for tool side effects: a completely silent attempt
    may already have changed something. Retries are therefore disabled by default. A caller
    may opt in only when its startup is independently known to be side-effect-free. Once any
    output appeared, a timeout always returns 124 without retrying.

    Each attempt runs in its own process group (start_new_session) so a kill also gets
    OpenCode's child processes (bun); otherwise the model outlives the killed parent.
    timeout == 0 disables timeout and retry and connects standard streams directly. The child
    still has its own session for reliable cleanup, so commands must remain non-interactive
    and must not open /dev/tty."""
    if not timeout or timeout <= 0:
        proc = None
        try:
            with _defer_termination_signals():
                proc = subprocess.Popen(cmd, env=env, start_new_session=True)
            return _normalise_returncode(proc.wait())
        except OSError as exc:
            if proc is not None:
                raise
            log("ERROR: could not start %s: %s" % (cmd[0], exc))
            return 2
        finally:
            if proc is not None:
                kill_process_group(proc)
    attempts = retries + 1
    for i in range(1, attempts + 1):
        try:
            rc, produced_output = _one_attempt(cmd, env, timeout)
        except OSError as exc:
            log("ERROR: could not start %s: %s" % (cmd[0], exc))
            return 2
        if rc is not None:
            return rc
        if produced_output:
            log("no output for %ds, but the run had already started — killed without a "
                "retry (exit 124); check the work dir before starting over" % timeout)
            return 124
        log("attempt %d/%d aborted after %ds without any output%s"
            % (i, attempts, timeout, " — retrying" if i < attempts else " — giving up"))
    return 124


def run(task, work_dir, key, *, model, base_url, context, max_output,
        system_prompt, timeout, retries, sandbox, variant=None, edit_only=False):
    """Run one agentic task and return OpenCode's exit code."""
    try:
        work_dir = project_directory(work_dir)
    except ValueError as exc:
        log("ERROR: %s" % exc)
        return 2
    # Isolated OpenCode home (config/data/cache/state) under the system temp dir. Three
    # reasons, all hard-won:
    #  1) Sandbox compatibility: OpenCode keeps its SQLite state DB under
    #     ~/.local/share/opencode by default. If you confine writes to the work dir only
    #     (see --sandbox), that DB write is denied and OpenCode crashes IMMEDIATELY
    #     (PRAGMA wal_checkpoint) before the model even runs — the classic "it won't write"
    #     trap. This directory is one of the two paths the sandbox profile makes writable
    #     (the other is the work dir), so putting the XDG home here makes that path work.
    #  2) Plugin immunity: a global ~/.config/opencode may load an "@latest" plugin that
    #     revalidates against npm on every start and blocks OpenCode when npm is slow. An
    #     isolated XDG_CONFIG_HOME bypasses the global config completely.
    #  3) Clean system prompt: inject a short task-focused prompt instead of whatever global
    #     instructions your normal OpenCode setup carries.
    instructions = [system_prompt] if system_prompt else []
    cfg = {
        "$schema": "https://opencode.ai/config.json",
        "instructions": instructions,
        "provider": {"minimax": {
            "npm": "@ai-sdk/anthropic",
            "options": {
                "baseURL": base_url,
                # @ai-sdk/anthropic turns apiKey into x-api-key. MiniMax also expects the
                # same credential as a Bearer token; anthropic-version is required too.
                "apiKey": key,
                "headers": {"Authorization": "Bearer " + key,
                            "anthropic-version": "2023-06-01"},
            },
            # Declare the context window explicitly: OpenCode pulls NO limits from
            # models.dev for a custom provider and would otherwise assume a conservative
            # default and compact the history far too early instead of using the full window.
            "models": {model: {"limit": {"context": context, "output": max_output}}},
        }},
    }
    home = None
    try:
        with _defer_termination_signals():
            home = tempfile.mkdtemp(prefix="opencode-minimax-")
        runtime = os.path.join(home, "runtime")
        os.makedirs(os.path.join(runtime, "config"), exist_ok=True)  # empty -> global config off
        scratch = os.path.join(runtime, "tmp")
        os.makedirs(scratch, exist_ok=True)
        # OpenCode expandiert diese Platzhalter vor dem JSON-Parsing. Die Werte
        # stammen bereits aus dem Wrapper und sollen als Literale erhalten bleiben.
        content = json.dumps(cfg).replace("{env:", r"\u007benv:").replace("{file:", r"\u007bfile:")
        env = dict(os.environ)
        if edit_only:
            allowed = {"PATH", "LANG", "LC_ALL", "LC_CTYPE", "SSL_CERT_FILE", "SSL_CERT_DIR"}
            env = {name: value for name, value in env.items() if name in allowed}
            env.update(
                HOME=runtime,
                OPENCODE_DISABLE_PROJECT_CONFIG="1",
                OPENCODE_DISABLE_LSP="1",
                OPENCODE_DISABLE_AUTOUPDATE="1",
                OPENCODE_DISABLE_MODELS_FETCH="1",
                OPENCODE_PERMISSION=json.dumps({
                    "*": "deny", "read": "allow", "grep": "allow", "glob": "allow",
                    "list": "allow", "edit": "allow", "external_directory": "deny",
                }),
            )
        env.pop("OPENCODE_CONFIG", None)
        env.pop("MINIMAX_API_KEY", None)
        env.update(OPENCODE_CONFIG_CONTENT=content,
                   XDG_CONFIG_HOME=os.path.join(runtime, "config"),
                   XDG_DATA_HOME=os.path.join(runtime, "data"),
                   XDG_CACHE_HOME=os.path.join(runtime, "cache"),
                   XDG_STATE_HOME=os.path.join(runtime, "state"),
                   # Tools that honour TMPDIR/TMP/TEMP write scratch files inside this run's
                   # temp home. macOS confstr paths deliberately remain closed: opening them
                   # would expose other processes' shared temp/cache files to writes.
                   # codereview-ok: Keep that stricter boundary and document the limitation
                   # instead of weakening write confinement (2026-08-20).
                   TMPDIR=scratch, TMP=scratch, TEMP=scratch)
        cmd = ["opencode", "run", "-m", "minimax/" + model, "--dir", work_dir]
        if variant:
            cmd += ["--variant", variant]
        cmd.append(task)
        if sandbox:
            if sys.platform != "darwin":
                log("ERROR: --sandbox uses macOS seatbelt and only works on macOS. "
                    "On Linux, wrap this command with bubblewrap/firejail instead.")
                return 2
            # realpath: the temp home lives under /var/folders, which is a symlink to
            # /private/var/folders — seatbelt only understands the resolved path.
            try:
                profile = build_seatbelt_profile(
                    [work_dir, os.path.realpath(runtime)],
                    protected_credential_paths())
            except ValueError as exc:
                log("ERROR: cannot build sandbox profile: %s" % exc)
                return 2
            prof_path = os.path.join(home, "profile.sb")
            with open(prof_path, "w") as pf:
                pf.write(profile)
            cmd = ["/usr/bin/sandbox-exec", "-f", prof_path] + cmd
        log("-> MiniMax agentic: model %s, dir %s%s"
            % (model, work_dir, " [sandboxed]" if sandbox else ""))
        result = run_with_timeout(cmd, env, timeout, retries)
    finally:
        with _defer_termination_signals():
            cleanup_ok = home is None or remove_temp_home(home)
    if not cleanup_ok:
        return 2
    return result


@contextlib.contextmanager
def _writable_directory(name, parent_fd):
    """Sicher an einem Verzeichnis arbeiten, auch wenn ihm Leserechte fehlen."""
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    try:
        fd = os.open(name, flags, dir_fd=parent_fd)
    except PermissionError:
        if sys.platform == "linux":
            # O_PATH öffnet auch Modus 000. Nur der Kernel-Verweis auf diesen
            # gehaltenen Deskriptor wird verfolgt, kein Pfad aus dem Laufbaum.
            # Das funktioniert auch ohne fchmodat2 auf älteren Linux-Systemen.
            pinned = os.open(name, os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent_fd)
            try:
                os.chmod(f"/proc/self/fd/{pinned}", 0o700)
                fd = os.open(".", flags, dir_fd=pinned)
            finally:
                os.close(pinned)
        else:
            os.chmod(name, 0o700, dir_fd=parent_fd, follow_symlinks=False)
            fd = os.open(name, flags, dir_fd=parent_fd)
    try:
        os.fchmod(fd, 0o700)
        yield fd
    finally:
        os.close(fd)


def remove_temp_home(home):
    """Entferne auch Laufzeitverzeichnisse mit geänderten Zugriffsrechten."""
    if os.path.islink(home):
        with contextlib.suppress(OSError):
            os.unlink(home)
    else:
        parent, name = os.path.split(os.path.abspath(home))
        with contextlib.suppress(OSError, RecursionError):
            parent_fd = os.open(parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                with _writable_directory(name, parent_fd) as root_fd:
                    for _path, dirs, _files, directory_fd in os.fwalk(".", dir_fd=root_fd):
                        for child in dirs:
                            # O_NOFOLLOW rejects symlinks before any mode change.
                            with contextlib.suppress(OSError), _writable_directory(child, directory_fd):
                                pass
            finally:
                os.close(parent_fd)
        with contextlib.suppress(OSError, RecursionError):
            shutil.rmtree(home)
    if os.path.lexists(home):
        log("ERROR: could not remove temporary runtime directory: %s" % home)
        return False
    return True


def main(argv=None):
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("task", nargs="?",
                    help="the task for the agent; if omitted, read from stdin")
    ap.add_argument("--dir", required=True,
                    help="project directory OpenCode works in (never your home directory)")
    ap.add_argument("--model", default=DEFAULT_MODEL, help="default %s" % DEFAULT_MODEL)
    ap.add_argument("--base-url", default=DEFAULT_BASE_URL,
                    help="Anthropic-compatible endpoint (default MiniMax; works with any "
                         "such provider)")
    ap.add_argument("--context", type=int, default=DEFAULT_CONTEXT,
                    help="context window to declare (default %d)" % DEFAULT_CONTEXT)
    ap.add_argument("--max-output", type=int, default=DEFAULT_MAX_OUTPUT,
                    help="max output tokens to declare (default %d)" % DEFAULT_MAX_OUTPUT)
    ap.add_argument("--system-prompt", default=DEFAULT_SYSTEM_PROMPT,
                    help="instructions file injected into every run (default: bundled)")
    ap.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT,
                    help="seconds of silence before a stalled run is killed; a run that "
                         "keeps printing is never cut off (0 = off)")
    ap.add_argument("--retries", type=int, default=DEFAULT_RETRIES,
                    help="explicit restarts after a completely silent run (default %d); "
                         "leave disabled unless the task cannot have side effects before "
                         "its first output" % DEFAULT_RETRIES)
    ap.add_argument("--sandbox", action="store_true",
                    help="macOS only: confine writes/deletes at the OS level to --dir and "
                         "the run's own temp dir (removed when the run ends)")
    ap.add_argument("--edit-only", action="store_true",
                    help="allow OpenCode to read and edit project files without shell tools")
    ap.add_argument("--key-command",
                    help="shell command that prints the API key (required for custom "
                         "--base-url; default MiniMax endpoint also tries $MINIMAX_API_KEY)")
    ap.add_argument("--variant", help="OpenCode agent variant (optional)")
    args = ap.parse_args(argv)
    try:
        args.dir = project_directory(args.dir)
    except ValueError as exc:
        ap.error(str(exc))
    if args.retries < 0:
        ap.error("--retries must be at least 0")
    if args.timeout < 0:
        ap.error("--timeout must be at least 0")
    if args.context <= 0:
        ap.error("--context must be greater than 0")
    if args.max_output <= 0:
        ap.error("--max-output must be greater than 0")
    if args.system_prompt:
        args.system_prompt = os.path.abspath(args.system_prompt)
        if not os.path.isfile(args.system_prompt):
            ap.error("--system-prompt does not exist or is not a file: %s" % args.system_prompt)
    if args.sandbox and sys.platform != "darwin":
        ap.error("--sandbox uses macOS seatbelt; use bubblewrap/firejail on this platform")
    if shutil.which("opencode") is None:
        log("ERROR: opencode was not found on PATH; install it and run 'opencode --version'")
        return 2
    if args.sandbox and not os.access("/usr/bin/sandbox-exec", os.X_OK):
        log("ERROR: /usr/bin/sandbox-exec is not executable")
        return 2
    task = args.task if args.task is not None else sys.stdin.read().strip()
    if not task:
        ap.error("no task given (pass it as an argument or via stdin)")

    previous_handlers = install_termination_handlers()
    try:
        key = get_api_key(args.key_command, args.base_url)
        if not key:
            if uses_default_base_url(args.base_url):
                log("ERROR: no API key. Set MINIMAX_API_KEY, pass --key-command, or (macOS) "
                    "store it in the Keychain: security add-generic-password -a \"$USER\" "
                    "-s minimax-api-key -U -w")
            else:
                log("ERROR: a custom --base-url requires an explicit provider credential via "
                    "--key-command; MINIMAX_API_KEY and the MiniMax Keychain entry are ignored")
            return 2
        return run(task, args.dir, key,
                   model=args.model, base_url=args.base_url, context=args.context,
                   max_output=args.max_output, system_prompt=args.system_prompt,
                   timeout=args.timeout, retries=args.retries, sandbox=args.sandbox,
                   variant=args.variant, edit_only=args.edit_only)
    finally:
        restore_termination_handlers(previous_handlers)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        # Ctrl-C: the cleanup already ran on the way out, so report it plainly
        # instead of dumping a traceback.
        log("aborted (Ctrl-C)")
        sys.exit(130)
