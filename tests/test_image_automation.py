from pathlib import Path

import pytest

from war3_tool.automation import (
    STEP_CLICK,
    STEP_FIND,
    AutomationStep,
    FindOptions,
    ImageAutomation,
    SearchRegion,
    SourceFrame,
    StepRunner,
    TemplateTarget,
    template_target_from_step,
)
from war3_tool.tools.image_finder.service import ImageFindStepConfig


class _FakeInputController:
    def __init__(self) -> None:
        self.events: list[str] = []

    def click(self, point: tuple[int, int], button: str = "left") -> None:
        self.events.append(f"{button}@{point}")

    def move_to(self, point: tuple[int, int]) -> None:
        self.events.append(f"move@{point}")


def _write_template(path: Path) -> object:
    np = pytest.importorskip("numpy")
    cv2 = pytest.importorskip("cv2")
    template = np.zeros((18, 24, 3), dtype=np.uint8)
    template[:] = (30, 90, 150)
    cv2.rectangle(template, (4, 4), (19, 13), (230, 230, 40), 2)
    cv2.imwrite(str(path), template)
    return template


def test_search_region_percent_scales_to_source_size() -> None:
    region = SearchRegion.percent(25, 10, 50, 40)

    assert region.to_rect((200, 100)) == (50, 10, 100, 40)


def test_image_automation_finds_template_inside_region(tmp_path: Path) -> None:
    np = pytest.importorskip("numpy")
    template_path = tmp_path / "target.png"
    template = _write_template(template_path)
    image = np.zeros((120, 160, 3), dtype=np.uint8)
    image[70:88, 90:114] = template
    target = TemplateTarget(
        name="target",
        image_path=template_path,
        region=SearchRegion.percent(40, 45, 50, 50),
        options=FindOptions(threshold=0.95),
    )
    client = ImageAutomation(
        source_provider=lambda: [SourceFrame(image=image, origin=(300, 200), method="test")]
    )

    result = client.find(target)

    assert result.found
    assert result.center == (102, 79)
    assert result.screen_center == (402, 279)
    assert result.search_rect == (64, 54, 80, 60)


def test_image_automation_clicks_screen_center(tmp_path: Path) -> None:
    np = pytest.importorskip("numpy")
    template_path = tmp_path / "target.png"
    template = _write_template(template_path)
    image = np.zeros((80, 100, 3), dtype=np.uint8)
    image[20:38, 40:64] = template
    controller = _FakeInputController()
    target = TemplateTarget(
        name="target",
        image_path=template_path,
        options=FindOptions(threshold=0.95, timeout_s=0),
    )
    client = ImageAutomation(
        input_controller=controller,
        source_provider=lambda: [SourceFrame(image=image, origin=(10, 20), method="test")],
    )

    client.click(target)

    assert controller.events == ["left@(62, 49)"]


def test_image_automation_does_not_activate_window_each_step(monkeypatch, tmp_path: Path) -> None:
    np = pytest.importorskip("numpy")
    template_path = tmp_path / "target.png"
    template = _write_template(template_path)
    image = np.zeros((80, 100, 3), dtype=np.uint8)
    image[20:38, 40:64] = template
    controller = _FakeInputController()
    calls: list[int] = []

    def activate(hwnd: int) -> bool:
        calls.append(hwnd)
        return True

    monkeypatch.setattr("war3_tool.automation.vision.activate_window", activate)
    target = TemplateTarget(
        name="target",
        image_path=template_path,
        options=FindOptions(threshold=0.95, timeout_s=0),
    )
    client = ImageAutomation(
        hwnd=123,
        input_controller=controller,
        source_provider=lambda: [SourceFrame(image=image, origin=(10, 20), method="test")],
    )

    client.find(target)
    client.click(target)

    assert calls == []
    assert controller.events == ["left@(62, 49)"]


def test_image_automation_can_activate_once_on_start(monkeypatch) -> None:
    calls: list[int] = []

    def activate(hwnd: int) -> bool:
        calls.append(hwnd)
        return True

    monkeypatch.setattr("war3_tool.automation.vision.activate_window", activate)

    ImageAutomation(hwnd=123, activate_on_start=True, sleep=lambda _seconds: None)

    assert calls == [123]


def test_template_target_from_step_uses_template_dir_and_percent_region(tmp_path: Path) -> None:
    target = template_target_from_step(
        ImageFindStepConfig(
            template="F:/other/难度49.png",
            region="20%,30%,40%,50%",
            interval_ms=100,
            loop_count=5,
        ),
        template_dir=tmp_path,
    )

    assert target.image_path == tmp_path / "难度49.png"
    assert target.region.to_rect((200, 100)) == (40, 30, 80, 50)
    assert target.options.timeout_s == 0.5
    assert target.options.interval_s == 0.1


def test_step_runner_runs_only_requested_step(tmp_path: Path) -> None:
    np = pytest.importorskip("numpy")
    template_path = tmp_path / "target.png"
    template = _write_template(template_path)
    image = np.zeros((80, 100, 3), dtype=np.uint8)
    image[20:38, 40:64] = template
    controller = _FakeInputController()
    client = ImageAutomation(
        input_controller=controller,
        source_provider=lambda: [SourceFrame(image=image, origin=(10, 20), method="test")],
    )
    find_step = AutomationStep(
        id="find_target",
        target=TemplateTarget(
            name="find_target",
            image_path=template_path,
            options=FindOptions(threshold=0.95, timeout_s=0),
        ),
        action=STEP_FIND,
    )
    click_step = AutomationStep(
        id="click_target",
        target=TemplateTarget(
            name="click_target",
            image_path=template_path,
            options=FindOptions(threshold=0.95, timeout_s=0),
        ),
        action=STEP_CLICK,
    )
    runner = StepRunner(
        client,
        [find_step, click_step],
        debug_dir=tmp_path / "debug",
        on_log=lambda _message: None,
    )

    result = runner.run_step("find_target")

    assert result.ok
    assert result.preview_path == tmp_path / "debug" / "find_target.png"
    assert controller.events == []


def test_step_runner_full_run_executes_later_click_step(tmp_path: Path) -> None:
    np = pytest.importorskip("numpy")
    template_path = tmp_path / "target.png"
    template = _write_template(template_path)
    image = np.zeros((80, 100, 3), dtype=np.uint8)
    image[20:38, 40:64] = template
    controller = _FakeInputController()
    client = ImageAutomation(
        input_controller=controller,
        source_provider=lambda: [SourceFrame(image=image, origin=(10, 20), method="test")],
    )
    target = TemplateTarget(
        name="target",
        image_path=template_path,
        options=FindOptions(threshold=0.95, timeout_s=0),
    )
    runner = StepRunner(
        client,
        [
            AutomationStep(id="check_target", target=target, action=STEP_FIND),
            AutomationStep(id="click_target", target=target, action=STEP_CLICK),
        ],
        debug_dir=tmp_path / "debug",
        on_log=lambda _message: None,
    )

    results = runner.run_all()

    assert [result.ok for result in results] == [True, True]
    assert controller.events == ["left@(62, 49)"]
