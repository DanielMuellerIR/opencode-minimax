**🌐 Sprache / Language:** [English](README.md) · [Deutsch](README.de.md)

# opencode-minimax

opencode-minimax runs a coding task with MiniMax through [OpenCode](https://opencode.ai). Give it a folder and a task, then review what changed. The default model is `MiniMax-M3`.

## Setup

1. **OpenCode** on your PATH. Install it from [opencode.ai](https://opencode.ai) and check it with `opencode --version`.
2. **Python 3.8 or later.** The wrapper uses the standard library. The examples also need Bash and Git.
3. **A MiniMax API key.** Check [MiniMax M Plan documentation](https://platform.minimax.io/docs/m-plan/intro) for current plans and model access.

   **Store it securely (recommended, macOS).** Keep the persistent copy in your Keychain —
   it stays encrypted at rest and out of your shell history:
   ```bash
   # Prompts for the key; paste it in — the input stays hidden; -U also updates an old entry.
   security add-generic-password -a "$USER" -s minimax-api-key -U -w
   ```
   The wrapper and the examples read this entry automatically.

   **Runtime exposure:** The wrapper passes the generated configuration in OpenCode's
   `OPENCODE_CONFIG_CONTENT` environment variable. It creates no credential file. The key is
   available to OpenCode and can also be visible to its child processes through their inherited
   environment. The private `opencode-minimax-*` runtime directory holds OpenCode's state and
   is removed on normal exit, Ctrl-C, `SIGTERM` or `SIGHUP`.

   You can also supply `MINIMAX_API_KEY` in the process environment or use `--key-command` with a credential helper.

Then get this repository:

```bash
git clone https://github.com/DanielMuellerIR/opencode-minimax.git
cd opencode-minimax
```

## Try the demo

The demo copies a small project to a temporary worktree, asks OpenCode to fix a deliberately broken function with its file tools and shows the diff.

```bash
examples/run-demo.sh
```

A successful run looks like this.

```console
$ python3 test_calc.py
FAIL: ZeroDivisionError: division by zero

$ python3 ./minimax_agent.py --dir ./demo --sandbox --edit-only \
    "Fix average(): return 0.0 on empty input instead of raising. Keep it minimal."
-> MiniMax agentic: model MiniMax-M3, dir ./demo [sandboxed]
→ Read calc.py
→ Read test_calc.py
← Edit calc.py

== the change the agent made ==
 def average(numbers):
     # Return the mean of a list of numbers.
+    if not numbers:
+        return 0.0
     return sum(numbers) / len(numbers)

After reviewing the change above, run its test in the sandbox? [y/N] y
OK
```

Review the diff and listed paths before confirming the test at the terminal prompt. The test uses a read-only copy of the displayed `calc.py` and the original test, private temporary directories, a minimal environment and no network access. It runs under Seatbelt on macOS and requires working `bubblewrap` and `/usr/bin/python3` on Linux. Without confirmation, the demo leaves the worktree for inspection.

## Use it on your own code

The [example scripts](examples) work on a Git worktree created from committed `HEAD`.

```bash
# Ask for a review of the worktree
examples/review-repo.sh /path/to/your/repo

# Ask for a fix and inspect the resulting worktree
examples/fix-in-sandbox.sh /path/to/your/repo "Fix the crash when the input list is empty."
```

On macOS both scripts add `--sandbox`. On Linux they run in the worktree without OS-level isolation. The review and fix scripts stop if the original checkout contains uncommitted changes.

Or call the tool directly:

```bash
# --sandbox is macOS-only; on other systems drop it and work in a throwaway copy.
python3 ./minimax_agent.py --dir ./my-project --sandbox "Add a --verbose flag to cli.py."
```

Describe the goal, files in scope and how to verify the result. The [task templates](examples/briefs) can also be passed on standard input.

```bash
python3 ./minimax_agent.py --dir ./my-project --sandbox < examples/briefs/fix-failing-test.md
```

## From another assistant

The [assistant instructions](examples/assistant-instructions.md) contain a template for an assistant that runs shell commands. Configure the path to your checkout and review the resulting changes.

## Access and data

- The review example gives OpenCode a read-only task in a temporary Git worktree. On macOS, the sandbox makes the shared Git directory read-only. Git commands that write there fail.
- On macOS, `--sandbox` confines file writes to the selected folder and the run’s private runtime folder. Seatbelt also denies reading and writing common credential locations in your home directory, including SSH, GnuPG, AWS and Keychain files. OpenCode can still read other files outside the worktree and use the network.
- Inspect the full diff and new files before applying a change or running generated code. The fix and demo scripts compare tracked files to the captured base commit, disable external diff and text conversion and list untracked and ignored paths.
- Point `--dir` at the project folder. The wrapper resolves symbolic links and rejects the filesystem root, home and its ancestors, and common shared system directories.
- By default OpenCode inherits the caller’s environment. In `--edit-only` mode, including the demo, only `PATH`, `LANG`, `LC_ALL`, `LC_CTYPE`, `SSL_CERT_FILE` and `SSL_CERT_DIR` are inherited. The wrapper supplies a private home directory and runtime settings. Start the wrapper with the variables needed by the task. OpenCode sends the task and code or other content it includes in requests to the configured model provider.

<details>
<summary><b>Under the hood — the four setup traps this solves</b> (optional; you don't need
this to use the tool)</summary>

<br>

OpenCode already supports custom providers, so in principle you just point it at MiniMax. In
practice, four non-obvious things make it look like "the model can't write files" when the
real cause is the setup. `minimax_agent.py` handles all four for you:

1. **Declare the context window explicitly.** OpenCode pulls no limits from `models.dev` for
   a *custom* provider, so without `models.<name>.limit.context` it assumes a conservative
   default and shortens the conversation far too early — you never get the model's full
   window. The wrapper sets it (default `1000000`).
2. **Put OpenCode's state under the system temp dir.** OpenCode keeps its SQLite state DB
   under `~/.local/share/opencode`. If you confine writes to your work directory (the
   sandbox), that database write is denied and OpenCode crashes *immediately*
   (`PRAGMA wal_checkpoint`) — before the model runs. This is the classic "MiniMax can't
   write" symptom. The fix: give each run an isolated `XDG_*` home under the system temp
   dir and allow writes to exactly that directory (plus `--dir`) in the sandbox. `TMPDIR`
   points there too, so tools that honour `TMPDIR` find scratch space without the shared temp
   dirs being open. macOS APIs that use `DARWIN_USER_TEMP_DIR` or `DARWIN_USER_CACHE_DIR`
   directly remain read-only under the sandbox; opening those shared directories would also
   let the agent alter other processes' temporary and cache files.
3. **Bypass the global config to dodge plugin hangs.** A global `~/.config/opencode` can load
   an `@latest` plugin that revalidates against npm on every start and blocks OpenCode when
   npm is slow. An isolated `XDG_CONFIG_HOME` sidesteps it entirely.
4. **Time out silence without guessing whether work started.** The wrapper counts output
   silence, not total runtime: a run that keeps printing is never cut off. A silent timeout
   can still happen after a tool side effect, so automatic retry is disabled by default.
   `--retries` is an explicit opt-in only for tasks whose startup cannot have side effects.
   Every attempt gets its own process group, and completion or abort — timeout, Ctrl-C,
   `SIGTERM`, `SIGHUP`, or even an exited OpenCode parent — removes remaining descendants
   before the temporary runtime directory is removed.

When timeout supervision is enabled, stdout and stderr have separate, bounded
forwarding. When a full buffer stops reads from the child, the silence timer
starts again when reads resume. A broken destination or two seconds without
forwarding progress ends the run with exit code 74 and no retry. If stderr
cannot receive the diagnostic, the wrapper tries stdout.
With `--timeout 0`, standard streams connect directly to OpenCode.

The less common controls are explicit CLI flags:

| Flag | Default | Effect |
| --- | --- | --- |
| `--timeout` | `300` | Seconds of output silence; `0` disables timeout and retry. |
| `--retries` | `0` | Explicit restarts after a completely silent run; use only for side-effect-free starts. |
| `--context` | `1000000` | Context-window limit declared to OpenCode. |
| `--max-output` | `16384` | Output-token limit declared to OpenCode. |
| `--system-prompt` | bundled `system-prompt.md` | Instruction file injected into the run. |
| `--variant` | unset | Optional OpenCode agent variant. |
| `--edit-only` | off | Allow project file tools and disable shell tools, project config and language servers. |

</details>

<details>
<summary><b>Using a different provider</b>, or a different key source</summary>

<br>

**Other providers.** Nothing here is MiniMax-specific except the defaults. Point `--base-url`
at any Anthropic-compatible endpoint and pass `--model` accordingly; check that provider's docs
for the exact model id.

**Key sources.** For the default MiniMax endpoint, the tool looks for the key in this order:
`--key-command` (a command that must print exactly one non-empty line within 30 seconds), then
`$MINIMAX_API_KEY`, then — on macOS — the current account's Keychain entry named
`minimax-api-key`. An explicitly supplied key command is authoritative: an error, timeout, or
multi-line result stops the run instead of falling back to another credential. A custom
`--base-url` requires
`--key-command`; the MiniMax environment variable and Keychain fallback are deliberately
ignored so their credential cannot leak to another provider. Use a provider-specific entry or
password manager command:
```bash
python3 ./minimax_agent.py --dir ./my-project --sandbox \
  --base-url https://api.example.com/v1 --model example-model \
  --key-command "security find-generic-password -a \"$USER\" -s my-other-key -w" "..."
```

</details>

## EU AI Act role

As of 2026-08-24, this repository is an open-source integration component, not a
complete generative AI system offered under this project's name. It provides no
model, OpenCode runtime, or hosted endpoint. Users install OpenCode separately,
choose a compatible model provider, obtain their own API credentials, and remain
customers of those providers. The wrapper only writes the configuration for that
combination, starts OpenCode, and supervises the local process.

This classification should be reviewed if the project later bundles the runtime
and model access, operates a hosted service, or is offered as a complete AI system
under a separate name or trademark. See the EU Commission's
[Article 50 guidelines](https://digital-strategy.ec.europa.eu/en/policies/guidelines-ai-transparency-obligations)
and the AI Act's [provider definition](https://ai-act-service-desk.ec.europa.eu/en/ai-act/article-3).

## Good to know

- Built and tested on **macOS** with **OpenCode 1.16–1.17.x**. The `--sandbox` confinement is
  macOS-only. On Linux, the examples use a throwaway worktree to separate working files, but
  that is not an OS sandbox: the agent can still reach shared Git metadata and absolute paths.
  Use an approved `bubblewrap`/`firejail` setup when you need enforced confinement.
- OpenCode changes quickly. Treat this as a **working recipe**, not a maintained product — if
  a future OpenCode release changes behavior, read the short script and adjust.
- Many MiniMax plans have a **rolling usage window**; when you exceed it you get a generic
  server error rather than a clear quota message. Wait a bit and retry.

## License

MIT — see [LICENSE](LICENSE).

[Change history](CHANGELOG.md)
