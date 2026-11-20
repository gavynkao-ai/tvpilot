"""Hand a feature request to a coding agent, check its work, and merge it only when asked.

The agent (Claude Code or Codex, whichever CLI is installed) works in its own git worktree on
the branch ``tvpilot/request-NNNN``, never in the running copy. Afterwards TVPilot commits what
it changed and runs the project's checks there (ruff, mypy, pytest). A change that passes is
"ready": the user reads the diff and merges it into the current branch, or discards it. Nothing
the agent writes runs in the server, or reaches the TV, before that.

The API key is passed to the agent's process in its environment only; it is never stored.
"""

import os
import shutil
import subprocess
import sys
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from tvpilot.growth.store import FeatureRequest, RequestError, RequestStore

AGENT_TIMEOUT = 45 * 60  # seconds a coding agent may work
CHECK_TIMEOUT = 20 * 60
BRANCH_PREFIX = "tvpilot/request-"


@dataclass(frozen=True)
class Agent:
    id: str
    label: str
    command: str  # the CLI on PATH
    key_env: str  # where its API key goes
    key_hint: str  # what a key looks like, for the dialog

    def args(self, prompt: str) -> list[str]:
        if self.id == "claude":
            # Edits are allowed in the worktree; the only commands are the checks and git reads.
            tools = "Read,Edit,Write,Glob,Grep,Bash(uv run:*),Bash(git status:*),Bash(git diff:*)"
            return [self.command, "-p", prompt, "--permission-mode", "acceptEdits",
                    "--allowedTools", tools]  # fmt: skip
        return [self.command, "exec", "--sandbox", "workspace-write", prompt]


AGENTS: tuple[Agent, ...] = (
    Agent("claude", "Claude Code", "claude", "ANTHROPIC_API_KEY", "sk-ant-…"),
    Agent("codex", "Codex", "codex", "OPENAI_API_KEY", "sk-…"),
)

# Runs a command in a folder with extra environment variables, passing each output line to the
# callback; returns the exit code. Tests swap it for a fake.
Runner = Callable[[Sequence[str], Path, Mapping[str, str], Callable[[str], None], float], int]


def run_command(
    args: Sequence[str],
    cwd: Path,
    env: Mapping[str, str],
    on_line: Callable[[str], None],
    timeout: float,
) -> int:
    """Run a command, streaming its output; 124 when it runs out of time, 127 if missing."""
    try:
        process = subprocess.Popen(  # fixed programs; the arguments never go through a shell
            list(args),
            cwd=cwd,
            env={**os.environ, **env},
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except OSError as e:
        on_line(f"cannot run {args[0]}: {e}")
        return 127
    timed_out = threading.Event()

    def kill() -> None:
        timed_out.set()
        process.kill()

    timer = threading.Timer(timeout, kill)
    timer.start()
    try:
        assert process.stdout is not None
        for line in process.stdout:
            on_line(line.rstrip("\n"))
        code = process.wait()
    finally:
        timer.cancel()
    if timed_out.is_set():
        on_line(f"{args[0]} ran out of time ({timeout:.0f} s)")
        return 124
    return code


def available_agents(which: Callable[[str], str | None] = shutil.which) -> list[Agent]:
    return [agent for agent in AGENTS if which(agent.command)]


def checks(which: Callable[[str], str | None] = shutil.which) -> list[list[str]]:
    """The project's checks, the same as CI: through uv when it is installed."""
    tool = ["uv", "run"] if which("uv") else [sys.executable, "-m"]
    return [
        [*tool, "ruff", "check", "."],
        [*tool, "ruff", "format", "--check", "."],
        [*tool, "mypy"],
        [*tool, "pytest", "-q", "-p", "no:cacheprovider", "--no-cov"],
    ]


def prompt_for(request: FeatureRequest) -> str:
    return f"""\
Add this feature to TVPilot, the Python project in the current folder (a git worktree).

Feature: {request.summary}
Why it cannot be done today, and what is needed: {request.detail or "(not given)"}
The user asked: {request.asked or "(not given)"}

Work in this folder only. Follow the project's rules:
- Put the capability in the library (src/tvpilot) first, then expose it in both the CLI
  (cli.py) and the web UI (web/), and the chat if the user would ask for it there.
- Model output is untrusted: validate anything a model returns before it reaches the TV.
- Never add power or input-switching keys to what an agent or the chat may press.
- Tests need no hardware and no API key: use the fixtures in tests/conftest.py and
  ScriptedModel. Add tests for the new behavior.
- Ruff line length 100, mypy strict. Add an entry to CHANGELOG.md under Unreleased.
- Keep the change as small as the feature allows; do not reformat unrelated code.
- Do not commit, push, or change git settings; TVPilot commits your change afterwards.

When done, these must all pass:
  uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run pytest -q
"""


class Implementer:
    """Runs one coding agent at a time on a request. Thread-safe."""

    def __init__(
        self,
        store: RequestStore,
        repo: Path | None,
        worktrees: Path,
        *,
        run: Runner = run_command,
        which: Callable[[str], str | None] = shutil.which,
        on_change: Callable[[FeatureRequest], None] | None = None,
    ) -> None:
        self.store = store
        self.repo = repo
        self.worktrees = worktrees
        self._run = run
        self._which = which
        self.on_change = on_change
        self._busy = threading.Lock()
        self._thread: threading.Thread | None = None

    @property
    def busy(self) -> bool:
        return self._busy.locked()

    def agents(self) -> list[Agent]:
        return available_agents(self._which)

    def start(self, request_id: str, agent_id: str, api_key: str) -> FeatureRequest:
        """Start the agent on its own thread; returns the request, now "working"."""
        if self.repo is None:
            raise RequestError("TVPilot is not running from a git checkout, so it cannot change")
        agent = next((a for a in self.agents() if a.id == agent_id), None)
        if agent is None:
            raise RequestError(f"{agent_id!r} is not installed: install its CLI first")
        if not api_key.strip():
            raise RequestError(f"{agent.label} needs an API key")
        request = self.store.get(request_id)
        if request.status in ("working", "merged"):
            raise RequestError(f"request {request_id} is {request.status}")
        if not self._busy.acquire(blocking=False):
            raise RequestError("a coding agent is already working; wait for it to finish")
        try:
            request = self._set(request_id, status="working", branch=BRANCH_PREFIX + request_id,
                                log="", files=[])  # fmt: skip
        except BaseException:
            self._busy.release()
            raise
        self._thread = threading.Thread(
            target=self._work,
            args=(request, agent, api_key.strip()),
            name="tvpilot-implement",
            daemon=True,
        )
        self._thread.start()
        return request

    def wait(self, timeout: float | None = None) -> None:
        if self._thread is not None:
            self._thread.join(timeout)

    def diff(self, request_id: str) -> str:
        request = self.store.get(request_id)
        if not request.branch or self.repo is None:
            return ""
        out: list[str] = []
        code = self._git(["diff", f"HEAD...{request.branch}"], self.repo, out.append)
        return "\n".join(out) if code == 0 else ""

    def merge(self, request_id: str) -> FeatureRequest:
        """Merge a ready change into the repository's current branch."""
        request = self.store.get(request_id)
        if request.status != "ready" or self.repo is None:
            raise RequestError(f"request {request_id} is {request.status}, not ready to merge")
        status: list[str] = []
        self._git(["status", "--porcelain", "--untracked-files=no"], self.repo, status.append)
        if any(line.strip() for line in status):
            raise RequestError("the TVPilot folder has uncommitted changes: commit them first")
        out: list[str] = []
        message = f"Merge request {request_id}: {request.summary}"
        if self._git(["merge", "--no-ff", "-m", message, request.branch], self.repo, out.append):
            self._git(["merge", "--abort"], self.repo, lambda _: None)
            raise RequestError("the merge failed: " + " ".join(out)[-500:])
        self._remove_worktree(request)
        return self._set(request_id, status="merged")

    def discard(self, request_id: str) -> FeatureRequest:
        """Drop the agent's change; the request is open again."""
        request = self.store.get(request_id)
        if request.status == "working":
            raise RequestError(f"request {request_id} is still being worked on")
        if request.status == "merged":
            raise RequestError(f"request {request_id} is already merged")
        if self.repo is not None and request.branch:
            self._remove_worktree(request)
            self._git(["branch", "-D", request.branch], self.repo, lambda _: None)
        return self._set(request_id, status="open", branch="", files=[])

    # --- the work -------------------------------------------------------------------------

    def _work(self, request: FeatureRequest, agent: Agent, api_key: str) -> None:
        log: list[str] = []

        def say(line: str) -> None:
            log.append(line)

        try:
            ok = self._attempt(request, agent, api_key, say)
            files = self._changed_files(request) if ok else []
            self._set(request.id, status="ready" if ok else "failed", log="\n".join(log),
                      files=files)  # fmt: skip
        except Exception as e:  # whatever went wrong belongs on the request
            say(f"error: {e}")
            self._set(request.id, status="failed", log="\n".join(log))
        finally:
            self._busy.release()

    def _attempt(
        self, request: FeatureRequest, agent: Agent, api_key: str, say: Callable[[str], None]
    ) -> bool:
        assert self.repo is not None
        folder = self.worktrees / f"request-{request.id}"
        self._remove_worktree(request)
        self._git(["branch", "-D", request.branch], self.repo, lambda _: None)  # a retry
        self.worktrees.mkdir(parents=True, exist_ok=True)
        if self._git(["worktree", "add", "-b", request.branch, str(folder), "HEAD"], self.repo,
                     say):  # fmt: skip
            say("could not make a git worktree for the change")
            return False
        say(f"== {agent.label} is working in {folder}")
        code = self._run(agent.args(prompt_for(request)), folder, {agent.key_env: api_key}, say,
                         AGENT_TIMEOUT)  # fmt: skip
        if code != 0:
            say(f"== {agent.label} stopped with exit code {code}")
            return False
        self._git(["add", "-A"], folder, say)
        changed: list[str] = []
        self._git(["diff", "--cached", "--name-only"], folder, changed.append)
        if not any(name.strip() for name in changed):
            say(f"== {agent.label} changed nothing")
            return False
        message = f"Request {request.id}: {request.summary}\n\nWritten by {agent.label}."
        if self._git(["-c", "user.name=TVPilot", "-c", "user.email=tvpilot@localhost",
                      "commit", "-q", "-m", message], folder, say):  # fmt: skip
            return False
        for check in checks(self._which):
            say("== " + " ".join(check))
            if self._run(check, folder, {}, say, CHECK_TIMEOUT) != 0:
                say("== the change did not pass this check")
                return False
        say("== all checks passed: read the change, then merge or discard it")
        return True

    def _changed_files(self, request: FeatureRequest) -> list[str]:
        assert self.repo is not None
        out: list[str] = []
        self._git(["diff", "--name-only", f"HEAD...{request.branch}"], self.repo, out.append)
        return [line.strip() for line in out if line.strip()]

    def _remove_worktree(self, request: FeatureRequest) -> None:
        if self.repo is None:
            return
        folder = self.worktrees / f"request-{request.id}"
        if folder.exists():
            self._git(["worktree", "remove", "--force", str(folder)], self.repo, lambda _: None)
        self._git(["worktree", "prune"], self.repo, lambda _: None)

    def _git(self, args: list[str], cwd: Path, on_line: Callable[[str], None]) -> int:
        return self._run(["git", *args], cwd, {}, on_line, 120)

    def _set(self, request_id: str, **changes: object) -> FeatureRequest:
        request = self.store.update(request_id, **changes)
        if self.on_change is not None:
            self.on_change(request)
        return request


def find_repo(start: Path | None = None) -> Path | None:
    """The git checkout TVPilot runs from, if it runs from one."""
    here = start or Path(__file__).resolve().parent
    out: list[str] = []
    code = run_command(["git", "rev-parse", "--show-toplevel"], here, {}, out.append, 30)
    return Path(out[0].strip()) if code == 0 and out else None
