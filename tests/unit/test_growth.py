"""Feature requests and the coding agent that implements them (a fake agent, a real git)."""

import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from tvpilot import cli
from tvpilot.cli import app
from tvpilot.devices import RokuDevice
from tvpilot.growth import RequestError, RequestStore
from tvpilot.growth.implement import Implementer, checks, prompt_for, run_command
from tvpilot.web import WebState, create_app
from tvpilot.web.growth import Growth

runner = CliRunner()


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=repo, check=True, capture_output=True, text=True
    ).stdout


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    folder = tmp_path / "repo"
    folder.mkdir()
    git(folder, "init", "-q", "-b", "main")
    git(folder, "config", "user.name", "Test")
    git(folder, "config", "user.email", "test@example.com")
    (folder / "app.py").write_text("print('hi')\n")
    git(folder, "add", "-A")
    git(folder, "commit", "-q", "-m", "start")
    return folder


class FakeTools:
    """Runs git for real; the agent writes a file; the checks pass unless told otherwise."""

    def __init__(self, *, agent_writes: bool = True, checks_pass: bool = True) -> None:
        self.agent_writes = agent_writes
        self.checks_pass = checks_pass
        self.agent_env: Mapping[str, str] = {}
        self.ran: list[list[str]] = []

    def which(self, name: str) -> str | None:
        return f"/bin/{name}" if name in ("claude", "uv") else None

    def __call__(
        self,
        args: Sequence[str],
        cwd: Path,
        env: Mapping[str, str],
        on_line: Callable[[str], None],
        timeout: float,
    ) -> int:
        self.ran.append(list(args))
        if args[0] == "git":
            return run_command(args, cwd, env, on_line, timeout)
        if args[0] == "claude":
            self.agent_env = env
            if self.agent_writes:
                (cwd / "feature.py").write_text("def feature() -> int:\n    return 1\n")
            on_line("added feature.py")
            return 0
        on_line("check output")
        return 0 if self.checks_pass else 1


def implementer(tmp_path: Path, repo: Path, tools: FakeTools) -> tuple[Implementer, RequestStore]:
    store = RequestStore(tmp_path / "data" / "requests.json")
    return (
        Implementer(store, repo, tmp_path / "data" / "worktrees", run=tools, which=tools.which),
        store,
    )


# --- requests -----------------------------------------------------------------------------


def test_store_add_update_remove(tmp_path: Path) -> None:
    store = RequestStore(tmp_path / "requests.json")
    first = store.add("  Record the  screen as a video ", "No video recording yet.", "錄影")
    assert (first.id, first.summary, first.status, first.asked) == (
        "0001",
        "Record the screen as a video",
        "open",
        "錄影",
    )
    second = store.add("Export a report as PDF")
    assert second.id == "0002"
    assert store.update("0001", status="closed").status == "closed"
    assert RequestStore(tmp_path / "requests.json").get("0001").status == "closed"  # on disk
    store.remove("0001")
    assert [r.id for r in store.all()] == ["0002"]
    assert store.add("Third").id == "0003"  # numbers are never reused


@pytest.mark.parametrize(
    ("summary", "detail", "error"),
    [("", "", "summary of 1-120"), ("x" * 121, "", "summary of 1-120"), ("ok", "x" * 2001, "2000")],
)
def test_store_rejects_bad_requests(tmp_path: Path, summary: str, detail: str, error: str) -> None:
    with pytest.raises(RequestError, match=error):
        RequestStore(tmp_path / "requests.json").add(summary, detail)


def test_store_errors(tmp_path: Path) -> None:
    store = RequestStore(tmp_path / "requests.json")
    with pytest.raises(RequestError, match="no request 0009"):
        store.get("0009")
    store.add("x")
    with pytest.raises(RequestError, match="unknown status"):
        store.update("0001", status="done")
    (tmp_path / "requests.json").write_text("{broken")
    with pytest.raises(RequestError, match="cannot read"):
        store.all()


# --- the coding agent ---------------------------------------------------------------------


def test_implement_check_and_merge(tmp_path: Path, repo: Path) -> None:
    tools = FakeTools()
    impl, store = implementer(tmp_path, repo, tools)
    request = store.add("Add a feature", "Nothing does it yet.", "please add it")
    assert [a.id for a in impl.agents()] == ["claude"]
    started = impl.start(request.id, "claude", " sk-ant-test ")
    assert (started.status, started.branch) == ("working", "tvpilot/request-0001")
    impl.wait(30)
    done = store.get(request.id)
    assert done.status == "ready", done.log
    assert done.files == ["feature.py"]
    assert tools.agent_env == {"ANTHROPIC_API_KEY": "sk-ant-test"}
    assert "all checks passed" in done.log
    assert [c for c in tools.ran if c[0] == "uv"] == checks(tools.which)
    assert "+def feature() -> int:" in impl.diff(request.id)
    assert not (repo / "feature.py").exists()  # nothing reaches the running copy yet
    merged = impl.merge(request.id)
    assert merged.status == "merged"
    assert (repo / "feature.py").exists()
    assert "Merge request 0001: Add a feature" in git(repo, "log", "-1", "--format=%s")
    assert "request-0001" not in git(repo, "worktree", "list")


def test_failed_checks_and_discard(tmp_path: Path, repo: Path) -> None:
    tools = FakeTools(checks_pass=False)
    impl, store = implementer(tmp_path, repo, tools)
    request = store.add("Add a feature")
    impl.start(request.id, "claude", "key")
    impl.wait(30)
    failed = store.get(request.id)
    assert failed.status == "failed"
    assert "did not pass this check" in failed.log
    with pytest.raises(RequestError, match="not ready to merge"):
        impl.merge(request.id)
    reopened = impl.discard(request.id)
    assert (reopened.status, reopened.branch) == ("open", "")
    assert "tvpilot/request-0001" not in git(repo, "branch", "--list")
    # It can be tried again.
    tools.checks_pass = True
    impl.start(request.id, "claude", "key")
    impl.wait(30)
    assert store.get(request.id).status == "ready"


def test_an_agent_that_changes_nothing_fails(tmp_path: Path, repo: Path) -> None:
    impl, store = implementer(tmp_path, repo, FakeTools(agent_writes=False))
    request = store.add("Add a feature")
    impl.start(request.id, "claude", "key")
    impl.wait(30)
    assert store.get(request.id).status == "failed"
    assert "changed nothing" in store.get(request.id).log


def test_start_refuses_what_it_cannot_do(tmp_path: Path, repo: Path) -> None:
    tools = FakeTools()
    impl, store = implementer(tmp_path, repo, tools)
    request = store.add("Add a feature")
    with pytest.raises(RequestError, match="not installed"):
        impl.start(request.id, "codex", "key")
    with pytest.raises(RequestError, match="needs an API key"):
        impl.start(request.id, "claude", "  ")
    no_repo = Implementer(store, None, tmp_path / "w", run=tools, which=tools.which)
    with pytest.raises(RequestError, match="not running from a git checkout"):
        no_repo.start(request.id, "claude", "key")


def test_merge_needs_a_clean_checkout(tmp_path: Path, repo: Path) -> None:
    impl, store = implementer(tmp_path, repo, FakeTools())
    request = store.add("Add a feature")
    impl.start(request.id, "claude", "key")
    impl.wait(30)
    (repo / "app.py").write_text("print('changed by hand')\n")
    with pytest.raises(RequestError, match="uncommitted changes"):
        impl.merge(request.id)


def test_prompt_carries_the_request_and_the_rules(tmp_path: Path) -> None:
    store = RequestStore(tmp_path / "requests.json")
    text = prompt_for(store.add("Count app launches", "No counter.", "幫我統計"))
    assert "Count app launches" in text
    assert "幫我統計" in text
    assert "Never add power or input-switching keys" in text
    assert "uv run pytest" in text


def test_run_command_reports_missing_programs_and_timeouts(tmp_path: Path) -> None:
    lines: list[str] = []
    assert run_command(["no-such-program-xyz"], tmp_path, {}, lines.append, 5) == 127
    assert "cannot run" in lines[0]
    lines.clear()
    sleeper = [sys.executable, "-c", "import time; time.sleep(10)"]
    assert run_command(sleeper, tmp_path, {}, lines.append, 0.3) == 124
    assert "ran out of time" in lines[-1]


# --- web ----------------------------------------------------------------------------------


@pytest.fixture
def web(tmp_path: Path, repo: Path, roku: RokuDevice) -> tuple[TestClient, WebState, FakeTools]:
    tools = FakeTools()
    state = WebState(
        device=roku,
        device_label="sim",
        screen=None,
        specs_dir=tmp_path,
        model_factory=lambda: None,
        growth=Growth(tmp_path / "data", repo=repo, run=tools, which=tools.which),
    )
    return TestClient(create_app(state)), state, tools


def test_web_requests_lifecycle(web: tuple[TestClient, WebState, FakeTools]) -> None:
    client, state, _ = web
    listing = client.get("/api/requests").json()
    assert listing == {
        "requests": [],
        "agents": [{"id": "claude", "label": "Claude Code", "key_hint": "sk-ant-…"}],
        "busy": False,
        "can_change": True,
    }
    made = client.post(
        "/api/requests", json={"summary": "Record video", "detail": "No recorder.", "asked": "錄影"}
    ).json()
    assert (made["id"], made["status"], made["asked"]) == ("0001", "open", "錄影")
    assert client.post("/api/requests", json={"summary": ""}).status_code == 422
    assert (
        client.patch("/api/requests/0001", json={"status": "closed"}).json()["status"] == "closed"
    )
    assert client.patch("/api/requests/0009", json={"status": "open"}).status_code == 404
    assert client.patch("/api/requests/0001", json={"status": "merged"}).status_code == 422

    client.patch("/api/requests/0001", json={"status": "open"})
    bad_agent = client.post("/api/requests/0001/implement", json={"agent": "codex", "api_key": "k"})
    assert bad_agent.status_code == 400
    started = client.post(
        "/api/requests/0001/implement", json={"agent": "claude", "api_key": "sk-ant-x"}
    ).json()
    assert started["status"] == "working"
    assert state.growth is not None
    state.growth.implementer.wait(30)
    ready = client.get("/api/requests").json()["requests"][0]
    assert ready["status"] == "ready", ready["log"]
    assert "sk-ant-x" not in client.get("/api/requests").text  # the key is never kept
    assert "+def feature() -> int:" in client.get("/api/requests/0001/diff").text
    assert client.post("/api/requests/0001/merge").json()["status"] == "merged"
    feed = client.get("/api/events?since=0&follow=false").text
    assert '"type": "request"' in feed
    assert client.delete("/api/requests/0001").json() == {"ok": True}
    assert client.delete("/api/requests/0001").status_code == 404


def test_web_requests_off_without_growth(tmp_path: Path, roku: RokuDevice) -> None:
    state = WebState(
        device=roku, device_label="sim", screen=None, specs_dir=tmp_path, model_factory=lambda: None
    )
    assert TestClient(create_app(state)).get("/api/requests").status_code == 404


# --- cli ----------------------------------------------------------------------------------


def test_cli_requests(tmp_path: Path, repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    tools = FakeTools()
    monkeypatch.setattr(
        cli, "_growth", lambda _: Growth(tmp_path / "data", repo=repo, run=tools, which=tools.which)
    )
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-env")
    assert "No requests yet" in runner.invoke(app, ["requests", "list"]).output
    added = runner.invoke(app, ["requests", "add", "Export a PDF report", "--detail", "None yet."])
    assert "Added request 0001." in added.output
    assert "0001  [open]  Export a PDF report" in runner.invoke(app, ["requests", "list"]).output
    done = runner.invoke(app, ["requests", "implement", "0001"])
    assert done.exit_code == 0, done.output
    assert "all checks passed" in done.output
    assert tools.agent_env == {"ANTHROPIC_API_KEY": "sk-ant-env"}
    assert "+def feature() -> int:" in runner.invoke(app, ["requests", "diff", "0001"]).output
    assert "Merged request 0001" in runner.invoke(app, ["requests", "merge", "0001"]).output
    assert runner.invoke(app, ["requests", "implement", "0001"]).exit_code == cli.EXIT_USAGE
    assert runner.invoke(app, ["requests", "implement", "1", "--agent", "x"]).exit_code == 2
    assert "Removed request 0001." in runner.invoke(app, ["requests", "remove", "0001"]).output
    assert runner.invoke(app, ["requests", "remove", "0001"]).exit_code == cli.EXIT_USAGE


def test_cli_implement_failure_exits_1(
    tmp_path: Path, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tools = FakeTools(checks_pass=False)
    monkeypatch.setattr(
        cli, "_growth", lambda _: Growth(tmp_path / "data", repo=repo, run=tools, which=tools.which)
    )
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    runner.invoke(app, ["requests", "add", "X"])
    failed = runner.invoke(app, ["requests", "implement", "0001"])
    assert failed.exit_code == 1
    assert "did not pass this check" in failed.output
    assert "Discarded" in runner.invoke(app, ["requests", "discard", "0001"]).output
