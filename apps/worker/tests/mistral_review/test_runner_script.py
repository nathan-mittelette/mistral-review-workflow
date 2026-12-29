import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID

import pytest

RUNNER_PATH = (
    Path(__file__).resolve().parents[4]
    / ".agents/skills/capability-workflows/scripts/test_workflow.py"
)


def _load_runner():
    spec = importlib.util.spec_from_file_location("_capability_test_runner", RUNNER_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


runner = _load_runner()


class FakeStartError(Exception):
    def __init__(self, status_code, code):
        super().__init__(code)
        self.status_code = status_code
        self.body = json.dumps({"code": code})


def _fake_client(outcomes):
    calls = []

    async def execute_workflow_async(**kwargs):
        calls.append(kwargs)
        outcome = outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    client = SimpleNamespace(
        workflows=SimpleNamespace(execute_workflow_async=execute_workflow_async)
    )
    return client, calls


@pytest.fixture(autouse=True)
def _no_retry_delay(monkeypatch):
    async def no_sleep(_seconds):
        return None

    monkeypatch.setattr(runner.asyncio, "sleep", no_sleep)


async def test_execute_with_retry_uses_stable_id_for_registration_retries():
    expected = SimpleNamespace(execution_id="stable-id", status="RUNNING")
    client, calls = _fake_client(
        [
            FakeStartError(404, "WF_1100"),
            FakeStartError(404, "WF_1113"),
            expected,
        ]
    )

    result = await runner._execute_with_retry(
        client,
        "example",
        {"value": 1},
        retries=3,
        execution_id="stable-id",
    )

    assert result is expected
    assert [call["execution_id"] for call in calls] == ["stable-id"] * 3


@pytest.mark.parametrize(
    "error",
    [
        TimeoutError("ambiguous start"),
        FakeStartError(401, "WF_1000"),
        FakeStartError(422, "WF_1001"),
        FakeStartError(404, "WF_9999"),
        FakeStartError(500, "WF_1103"),
    ],
    ids=["ambiguous", "auth", "validation", "unknown-404", "platform"],
)
async def test_execute_with_retry_does_not_retry_other_errors(error):
    client, calls = _fake_client([error])

    with pytest.raises(type(error)):
        await runner._execute_with_retry(
            client,
            "example",
            None,
            retries=10,
            execution_id="stable-id",
        )

    assert len(calls) == 1


async def test_run_workflow_generates_execution_id_before_start(monkeypatch):
    captured = {}
    workflow_class = type("ExampleWorkflow", (), {})

    async def fake_create_client():
        return SimpleNamespace(), "deployment", "api-key"

    async def fake_run_worker(*_args, **_kwargs):
        return SimpleNamespace(done=lambda: True)

    async def fake_execute(_client, _name, _input, _deployment, *, execution_id):
        captured["execution_id"] = execution_id
        return SimpleNamespace(execution_id=execution_id, status="RUNNING")

    async def fake_await(_client, _execution_id, _interactions, _interactive, _timeout):
        return {"ok": True}

    monkeypatch.setattr(runner, "_create_capability_client", fake_create_client)
    monkeypatch.setattr(
        runner,
        "_discover_workflow",
        lambda *_args: (workflow_class, "example", False, [workflow_class]),
    )
    monkeypatch.setattr(
        runner,
        "workflows",
        SimpleNamespace(run_worker=fake_run_worker),
    )
    monkeypatch.setattr(runner, "_execute_with_retry", fake_execute)
    monkeypatch.setattr(runner, "_await_result", fake_await)

    result = await runner.run_workflow(Path("workflow.py"), {}, 30, None)

    assert result == {"ok": True}
    execution_id = captured["execution_id"]
    assert execution_id.startswith("test-")
    assert UUID(execution_id.removeprefix("test-"))


def test_import_module_supports_package_relative_imports(tmp_path):
    source_root = tmp_path / "src"
    package = source_root / "runner_demo" / "workflows"
    package.mkdir(parents=True)
    (source_root / "runner_demo" / "__init__.py").write_text("")
    (package / "__init__.py").write_text("")
    (package / "helpers.py").write_text("VALUE = 'from helper'\n")
    workflow = package / "workflow.py"
    workflow.write_text("from .helpers import VALUE\nRESULT = VALUE\n")

    try:
        module = runner._import_module(workflow)

        assert module.__name__ == "runner_demo.workflows.workflow"
        assert module.RESULT == "from helper"
    finally:
        for name in list(sys.modules):
            if name == "runner_demo" or name.startswith("runner_demo."):
                del sys.modules[name]
        while str(source_root) in sys.path:
            sys.path.remove(str(source_root))


def test_import_module_keeps_standalone_sibling_imports(tmp_path):
    (tmp_path / "runner_standalone_helper.py").write_text("VALUE = 42\n")
    workflow = tmp_path / "standalone_workflow.py"
    workflow.write_text(
        "import runner_standalone_helper\nRESULT = runner_standalone_helper.VALUE\n"
    )

    try:
        module = runner._import_module(workflow)

        assert module.RESULT == 42
    finally:
        sys.modules.pop("standalone_workflow", None)
        sys.modules.pop("runner_standalone_helper", None)
        while str(tmp_path) in sys.path:
            sys.path.remove(str(tmp_path))
