import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import scripts.image_step_runner as image_step_runner  # noqa: E402
from scripts.image_step_runner import _FlowRuntime, _run_flow_actions  # noqa: E402
from war3_tool.automation import (  # noqa: E402
    FindOptions,
    ImageAutomation,
    SearchRegion,
    SourceFrame,
    TemplateTarget,
)


class _FakeAutomation:
    hwnd = None

    def __init__(self) -> None:
        self.events: list[str] = []

    def press_key(self, key: str) -> None:
        self.events.append(f"key:{key}")

    def move_to_region(self, region: SearchRegion) -> tuple[int, int]:
        rect = region.to_rect((1000, 1000))
        point = (rect[0] + rect[2] // 2, rect[1] + rect[3] // 2)
        self.events.append(f"move_region:{point}")
        return point

    def scroll(self, amount: int) -> None:
        self.events.append(f"scroll:{amount}")


class _FakeRunner:
    debug_dir = Path("debug")
    on_log = staticmethod(lambda message: None)


class _RetryStepRunner:
    debug_dir = Path("debug")

    def __init__(self, failures_before_success: int) -> None:
        self.failures_before_success = failures_before_success
        self.calls: list[str] = []
        self.logs: list[str] = []

    def on_log(self, message: str) -> None:
        self.logs.append(message)

    def run_step(self, step_name: str) -> object:
        self.calls.append(step_name)
        if len(self.calls) <= self.failures_before_success:
            raise RuntimeError(f"{step_name} missing")
        return object()


class _FakeInputController:
    def __init__(self) -> None:
        self.events: list[str] = []

    def click(
        self,
        point: tuple[int, int],
        button: str = "left",
        settle_ms: int | None = None,
    ) -> None:
        self.events.append(f"{button}@{point}:{settle_ms}")


def test_time_anchor_waits_only_when_flow_reaches_anchor(tmp_path: Path) -> None:
    automation = _FakeAutomation()
    runtime = _FlowRuntime()
    started_at = time.monotonic()

    _run_flow_actions(
        automation,
        _FakeRunner(),
        {},
        [
            {
                "type": "set_time_anchor",
                "name": "clear_game",
                "delay_ms": 180,
            },
            {
                "type": "key",
                "key": "a",
                "delay_ms": 20,
            },
            {
                "type": "wait_time_anchor",
                "name": "clear_game",
            },
            {
                "type": "key",
                "key": "b",
            },
        ],
        {},
        {},
        default_delay_ms=0,
        template_dir=tmp_path,
        flow_dir=tmp_path,
        runtime=runtime,
    )

    assert automation.events == ["key:a", "key:b"]
    assert time.monotonic() - started_at >= 0.15


def test_process_exists_action_can_jump(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    automation = _FakeAutomation()
    monkeypatch.setattr(
        image_step_runner,
        "_process_exists_by_name",
        lambda name: name == "War3.exe",
    )

    _run_flow_actions(
        automation,
        _FakeRunner(),
        {},
        [
            {
                "type": "if_process_exists",
                "pname": "War3.exe",
                "on_exists": "quit",
            },
            {
                "type": "key",
                "key": "a",
            },
            {
                "id": "quit",
                "type": "key",
                "key": "b",
            },
        ],
        {},
        {},
        default_delay_ms=0,
        template_dir=tmp_path,
        flow_dir=tmp_path,
    )

    assert automation.events == ["key:b"]


def test_move_region_and_scroll_are_single_flow_actions(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    automation = _FakeAutomation()
    sleeps: list[float] = []
    monkeypatch.setattr(image_step_runner.time, "sleep", lambda seconds: sleeps.append(seconds))

    _run_flow_actions(
        automation,
        _FakeRunner(),
        {},
        [
            {
                "type": "move_region",
                "region": "33.82%,15.15%,31.32%,71.88%",
                "delay_ms": 0,
            },
            {
                "type": "scroll",
                "amount": -1,
                "times": 6,
                "interval_ms": 80,
                "delay_ms": 0,
            },
            {
                "type": "key",
                "key": "a",
            },
        ],
        {},
        {},
        default_delay_ms=0,
        template_dir=tmp_path,
        flow_dir=tmp_path,
    )

    assert automation.events == [
        "move_region:(494, 511)",
        "scroll:-1",
        "scroll:-1",
        "scroll:-1",
        "scroll:-1",
        "scroll:-1",
        "scroll:-1",
        "key:a",
    ]
    assert sleeps == [0.08, 0.08, 0.08, 0.08, 0.08]


def test_click_region_step_clicks_step_region_center(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    np = pytest.importorskip("numpy")
    image = np.zeros((40, 100, 3), dtype=np.uint8)
    controller = _FakeInputController()
    automation = ImageAutomation(
        input_controller=controller,
        source_provider=lambda: [SourceFrame(image=image, origin=(0, 0), method="test")],
    )
    target = TemplateTarget(
        name="slot",
        image_path=tmp_path / "target.png",
        region=SearchRegion.percent(0, 0, 50, 100),
        options=FindOptions(threshold=0.95, timeout_s=0),
    )
    class _FoundRunner:
        debug_dir = Path("debug")
        retry_mouse_region = None

        def __init__(self) -> None:
            self.calls: list[str] = []

        def on_log(self, _message: str) -> None:
            return

        def run_step(self, step_name: str) -> object:
            self.calls.append(step_name)
            return SimpleNamespace(
                ok=True,
                located=SimpleNamespace(match=SimpleNamespace(confidence=1.0)),
            )

    runner = _FoundRunner()
    monkeypatch.setattr(image_step_runner, "StepRunner", lambda *_args, **_kwargs: runner)

    _run_flow_actions(
        automation,
        runner,
        {
            "slot": SimpleNamespace(
                id="slot",
                target=target,
                action="click",
                button="left",
                click_settle_ms=None,
            )
        },
        [
            {
                "type": "click_region_step",
                "step": "slot",
            }
        ],
        {},
        {},
        default_delay_ms=0,
        template_dir=tmp_path,
        flow_dir=tmp_path,
    )

    assert runner.calls == ["slot"]
    assert controller.events == ["left@(25, 20):None"]


def test_loop_step_stops_after_first_success(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    automation = _FakeAutomation()
    runner = _RetryStepRunner(failures_before_success=2)
    sleeps: list[float] = []
    monkeypatch.setattr(image_step_runner.time, "sleep", lambda seconds: sleeps.append(seconds))

    _run_flow_actions(
        automation,
        runner,
        {"claim": object()},
        [
            {
                "type": "loop_step",
                "step": "claim",
                "attempts": 20,
                "interval_ms": 10_000,
            },
            {
                "type": "key",
                "key": "a",
            },
        ],
        {},
        {},
        default_delay_ms=0,
        template_dir=tmp_path,
        flow_dir=tmp_path,
    )

    assert runner.calls == ["claim", "claim", "claim"]
    assert sleeps == [10.0, 10.0]
    assert automation.events == ["key:a"]


def test_retry_step_with_recovery_limits_attempts(
    tmp_path: Path,
) -> None:
    automation = _FakeAutomation()
    runner = _RetryStepRunner(failures_before_success=2)

    _run_flow_actions(
        automation,
        runner,
        {"save_npc": object()},
        [
            {
                "type": "retry_step_with_recovery",
                "step": "save_npc",
                "attempts": 3,
                "recovery_group": "recover_menu",
                "on_failure": "stop",
            },
            {
                "type": "key",
                "key": "a",
            },
        ],
        {
            "recover_menu": [
                {"type": "key", "key": "F2"},
                {"type": "key", "key": "F1"},
            ],
        },
        {},
        default_delay_ms=0,
        template_dir=tmp_path,
        flow_dir=tmp_path,
    )

    assert runner.calls == ["save_npc", "save_npc", "save_npc"]
    assert automation.events == ["key:F2", "key:F1", "key:F2", "key:F1", "key:a"]


def test_action_max_visits_can_jump_to_next_section(tmp_path: Path) -> None:
    automation = _FakeAutomation()

    _run_flow_actions(
        automation,
        _FakeRunner(),
        {},
        [
            {
                "id": "repeat_a",
                "type": "key",
                "key": "a",
                "max_visits": 2,
                "on_limit": "goto:done",
            },
            {
                "type": "goto",
                "target": "repeat_a",
            },
            {
                "id": "done",
                "type": "key",
                "key": "b",
            },
        ],
        {},
        {},
        default_delay_ms=0,
        template_dir=tmp_path,
        flow_dir=tmp_path,
    )

    assert automation.events == ["key:a", "key:a", "key:b"]


def test_kill_process_action_uses_process_name(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    automation = _FakeAutomation()
    killed: list[str] = []
    monkeypatch.setattr(
        image_step_runner,
        "_kill_process_by_name",
        lambda name: killed.append(name) or True,
    )

    _run_flow_actions(
        automation,
        _FakeRunner(),
        {},
        [
            {
                "type": "kill_process",
                "pname": "War3.exe",
            },
        ],
        {},
        {},
        default_delay_ms=0,
        template_dir=tmp_path,
        flow_dir=tmp_path,
    )

    assert killed == ["War3.exe"]


def test_process_missing_can_stop_without_refreshing_window(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    automation = _FakeAutomation()
    monkeypatch.setattr(image_step_runner, "_process_exists_by_name", lambda name: False)

    def fail_if_called(*args, **kwargs) -> None:
        raise AssertionError("stop should not require a live target window")

    monkeypatch.setattr(image_step_runner, "_ensure_current_window", fail_if_called)

    _run_flow_actions(
        automation,
        _FakeRunner(),
        {},
        [
            {
                "type": "if_process_exists",
                "pname": "War3.exe",
                "on_missing": "done",
            },
            {
                "type": "key",
                "key": "a",
            },
            {
                "id": "done",
                "type": "stop",
            },
        ],
        {},
        {},
        default_delay_ms=0,
        template_dir=tmp_path,
        flow_dir=tmp_path,
        window_context={"pname": "War3.exe", "window_role": "main"},
    )

    assert automation.events == []


def test_flow_action_error_defaults_to_next(tmp_path: Path) -> None:
    automation = _FakeAutomation()

    _run_flow_actions(
        automation,
        _FakeRunner(),
        {},
        [
            {
                "type": "key",
            },
            {
                "type": "key",
                "key": "b",
            },
        ],
        {},
        {},
        default_delay_ms=0,
        template_dir=tmp_path,
        flow_dir=tmp_path,
    )

    assert automation.events == ["key:b"]


def test_flow_action_error_can_use_fallback_goto(tmp_path: Path) -> None:
    automation = _FakeAutomation()

    _run_flow_actions(
        automation,
        _FakeRunner(),
        {},
        [
            {
                "type": "key",
                "on_failure": "goto:recover",
            },
            {
                "type": "key",
                "key": "a",
            },
            {
                "id": "recover",
                "type": "key",
                "key": "b",
            },
        ],
        {},
        {},
        default_delay_ms=0,
        template_dir=tmp_path,
        flow_dir=tmp_path,
    )

    assert automation.events == ["key:b"]


def test_image_wait_falls_back_to_lower_threshold(monkeypatch: pytest.MonkeyPatch) -> None:
    automation = ImageAutomation()
    target = TemplateTarget(
        name="sample",
        image_path=Path("missing.png"),
        options=FindOptions(threshold=0.9, timeout_s=0, interval_s=0.01),
    )
    thresholds: list[float] = []

    def fake_find(current_target: TemplateTarget):
        thresholds.append(current_target.options.threshold)
        found = current_target.options.threshold <= 0.75
        confidence = 0.8 if found else 0.7
        return SimpleNamespace(
            found=found,
            match=SimpleNamespace(confidence=confidence),
        )

    monkeypatch.setattr(automation, "find", fake_find)

    result = automation.wait(target)

    assert result.found
    assert thresholds[-1] == 0.75
    assert thresholds.count(0.75) == 1


def test_wanjie_equipment_select_uses_rule_priority(tmp_path: Path) -> None:
    np = pytest.importorskip("numpy")
    cv2 = pytest.importorskip("cv2")
    star = np.zeros((8, 8, 3), dtype=np.uint8)
    ss = np.zeros((8, 8, 3), dtype=np.uint8)
    cv2.line(star, (0, 0), (7, 7), (0, 220, 255), 2)
    cv2.rectangle(ss, (1, 1), (6, 6), (255, 40, 40), 2)
    star_path = tmp_path / "star.png"
    ss_path = tmp_path / "ss.png"
    cv2.imwrite(str(star_path), star)
    cv2.imwrite(str(ss_path), ss)
    image = np.zeros((40, 100, 3), dtype=np.uint8)
    image[10:18, 10:18] = ss
    image[10:18, 70:78] = star
    controller = _FakeInputController()
    automation = ImageAutomation(
        input_controller=controller,
        source_provider=lambda: [SourceFrame(image=image, origin=(0, 0), method="test")],
    )

    _run_flow_actions(
        automation,
        _FakeRunner(),
        {},
        [
            {
                "type": "wanjie_equipment_select",
                "rounds": 1,
                "left_region": "0%,0%,50%,100%",
                "right_region": "50%,0%,50%,100%",
                "select_delay_ms": 0,
            }
        ],
        {},
        {},
        default_delay_ms=0,
        template_dir=tmp_path,
        flow_dir=tmp_path,
        rules=[
            {
                "id": "star",
                "priority": 10,
                "enabled": "true",
                "template": star_path.name,
                "threshold": 0.95,
                "loop_count": 1,
                "match_mode": "color",
            },
            {
                "id": "ss",
                "priority": 20,
                "enabled": "true",
                "template": ss_path.name,
                "threshold": 0.95,
                "loop_count": 1,
                "match_mode": "color",
            },
        ],
    )

    assert controller.events == ["left@(75, 20):None"]


def test_wanjie_equipment_select_requires_combined_rules(tmp_path: Path) -> None:
    np = pytest.importorskip("numpy")
    cv2 = pytest.importorskip("cv2")
    ss = np.zeros((8, 8, 3), dtype=np.uint8)
    double_ss = np.zeros((8, 8, 3), dtype=np.uint8)
    cv2.rectangle(ss, (1, 1), (6, 6), (255, 40, 40), 2)
    cv2.line(double_ss, (0, 7), (7, 0), (0, 255, 180), 2)
    ss_path = tmp_path / "ss.png"
    double_ss_path = tmp_path / "double_ss.png"
    cv2.imwrite(str(ss_path), ss)
    cv2.imwrite(str(double_ss_path), double_ss)
    image = np.zeros((40, 100, 3), dtype=np.uint8)
    image[10:18, 10:18] = double_ss
    image[10:18, 70:78] = ss
    controller = _FakeInputController()
    automation = ImageAutomation(
        input_controller=controller,
        source_provider=lambda: [SourceFrame(image=image, origin=(0, 0), method="test")],
    )

    _run_flow_actions(
        automation,
        _FakeRunner(),
        {},
        [
            {
                "type": "wanjie_equipment_select",
                "rounds": 1,
                "left_region": "0%,0%,50%,100%",
                "right_region": "50%,0%,50%,100%",
                "select_delay_ms": 0,
            }
        ],
        {},
        {},
        default_delay_ms=0,
        template_dir=tmp_path,
        flow_dir=tmp_path,
        rules=[
            {
                "id": "double_ss",
                "priority": 10,
                "enabled": "true",
                "requires": ["ss"],
                "template": double_ss_path.name,
                "threshold": 0.95,
                "loop_count": 1,
                "match_mode": "color",
            },
            {
                "id": "ss",
                "priority": 20,
                "enabled": "true",
                "template": ss_path.name,
                "threshold": 0.95,
                "loop_count": 1,
                "match_mode": "color",
            },
        ],
    )

    assert controller.events == ["left@(75, 20):None"]
