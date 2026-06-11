from pathlib import Path
from types import SimpleNamespace

import pytest

from war3_tool.automation import (
    STEP_CLICK,
    STEP_FIND,
    AutomationStep,
    FindOptions,
    ImageAutomation,
    LocatedImage,
    SearchRegion,
    SourceFrame,
    StepRunner,
    TemplateTarget,
    template_target_from_step,
)
from war3_tool.automation.vision import _windows_virtual_key
from war3_tool.tools.image_finder.service import ImageFindStepConfig, ImageMatch, WindowTarget


class _FakeInputController:
    def __init__(self) -> None:
        self.events: list[str] = []
        self.position = (200, 200)

    def click(
        self,
        point: tuple[int, int],
        button: str = "left",
        settle_ms: int | None = None,
    ) -> None:
        self.events.append(f"{button}@{point}")

    def move_to(self, point: tuple[int, int]) -> None:
        self.position = point
        self.events.append(f"move@{point}")

    def scroll(self, amount: int) -> None:
        self.events.append(f"scroll:{amount}")

    def current_position(self) -> tuple[int, int]:
        return self.position

    def type_text(self, text: str) -> None:
        self.events.append(f"text:{text}")

    def press_key(self, key: str) -> None:
        self.events.append(f"key:{key}")

    def press_combo(self, keys: list[str]) -> None:
        self.events.append(f"combo:{'+'.join(keys)}")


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


def test_image_automation_skips_debug_preview_when_frozen(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    np = pytest.importorskip("numpy")
    template_path = tmp_path / "target.png"
    template = _write_template(template_path)
    image = np.zeros((80, 100, 3), dtype=np.uint8)
    image[20:38, 40:64] = template
    target = TemplateTarget(
        name="target",
        image_path=template_path,
        options=FindOptions(threshold=0.95, timeout_s=0),
    )
    client = ImageAutomation(
        source_provider=lambda: [SourceFrame(image=image, origin=(0, 0), method="test")]
    )
    result = client.find(target)
    preview_path = tmp_path / "preview.png"

    monkeypatch.setattr("war3_tool.automation.vision.sys.frozen", True, raising=False)
    monkeypatch.delenv("WAR3_TOOL_DEBUG_PREVIEWS", raising=False)

    assert client.save_preview(result, preview_path) is None
    assert not preview_path.exists()


def test_image_automation_moves_to_region_center_and_scrolls() -> None:
    np = pytest.importorskip("numpy")
    image = np.zeros((200, 300, 3), dtype=np.uint8)
    input_controller = _FakeInputController()
    client = ImageAutomation(
        input_controller=input_controller,
        source_provider=lambda: [SourceFrame(image=image, origin=(1000, 500), method="test")],
    )

    point = client.move_to_region(SearchRegion.percent(10, 20, 40, 50))
    client.scroll(-1)

    assert point == (1090, 590)
    assert input_controller.events == ["move@(1090, 590)", "scroll:-1"]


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


def test_image_automation_can_displace_mouse() -> None:
    controller = _FakeInputController()
    client = ImageAutomation(input_controller=controller, sleep=lambda _seconds: None)

    assert client.displace_mouse(100, -100)

    assert controller.events == ["move@(300, 100)"]
    assert controller.position == (300, 100)


def test_image_automation_displace_mouse_reverses_at_window_edge(monkeypatch) -> None:
    controller = _FakeInputController()
    controller.position = (295, 105)

    def window_from_handle(hwnd: int) -> WindowTarget:
        return WindowTarget(
            hwnd=hwnd,
            title="test",
            class_name="TestWindow",
            process_name="Test.exe",
            rect=(100, 100, 300, 300),
            client_origin=(100, 100),
            client_size=(200, 200),
            visible=True,
            minimized=False,
        )

    monkeypatch.setattr("war3_tool.automation.vision.window_from_handle", window_from_handle)
    client = ImageAutomation(hwnd=123, input_controller=controller, sleep=lambda _seconds: None)

    assert client.displace_mouse(100, -100)

    assert controller.events == ["move@(195, 205)"]
    assert controller.position == (195, 205)


def test_image_automation_excludes_remembered_match_region(tmp_path: Path) -> None:
    np = pytest.importorskip("numpy")
    template_path = tmp_path / "target.png"
    template = _write_template(template_path)
    image = np.zeros((80, 120, 3), dtype=np.uint8)
    image[20:38, 15:39] = template
    image[20:38, 70:94] = template
    target = TemplateTarget(
        name="target",
        image_path=template_path,
        options=FindOptions(threshold=0.95, timeout_s=0),
    )
    client = ImageAutomation(
        source_provider=lambda: [SourceFrame(image=image, origin=(0, 0), method="test")]
    )

    first = client.find(target)
    client.remember_match_exclusion("target", first, padding=3)
    second = client.find(target)

    assert first.screen_center == (27, 29)
    assert second.screen_center == (82, 29)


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


def test_image_automation_uses_resolved_interaction_window(monkeypatch, tmp_path: Path) -> None:
    np = pytest.importorskip("numpy")
    template_path = tmp_path / "target.png"
    template = _write_template(template_path)
    image = np.zeros((80, 100, 3), dtype=np.uint8)
    image[20:38, 40:64] = template
    captured_hwnds: list[int] = []

    def resolve(_hwnd: int):
        return SimpleNamespace(hwnd=456)

    def capture(hwnd: int):
        captured_hwnds.append(hwnd)
        return [("test", image, (10, 20, 100, 80))]

    monkeypatch.setattr("war3_tool.automation.vision.resolve_interaction_window", resolve)
    monkeypatch.setattr("war3_tool.automation.vision.capture_window_client_candidates", capture)
    target = TemplateTarget(
        name="target",
        image_path=template_path,
        options=FindOptions(threshold=0.95, timeout_s=0),
    )
    client = ImageAutomation(hwnd=123, use_interaction_window=True)

    result = client.find(target)

    assert result.found
    assert result.screen_center == (62, 49)
    assert captured_hwnds == [456]


def test_image_automation_can_activate_once_on_start(monkeypatch) -> None:
    calls: list[int] = []

    def activate(hwnd: int) -> bool:
        calls.append(hwnd)
        return True

    monkeypatch.setattr("war3_tool.automation.vision.activate_window", activate)

    ImageAutomation(hwnd=123, activate_on_start=True, sleep=lambda _seconds: None)

    assert calls == [123]


def test_image_automation_supports_keyboard_actions() -> None:
    controller = _FakeInputController()
    client = ImageAutomation(input_controller=controller)

    client.type_text("abc")
    client.press_key("enter")
    client.press_combo(["ctrl", "a"])

    assert controller.events == ["text:abc", "key:enter", "combo:ctrl+a"]


def test_windows_virtual_key_supports_function_and_numpad_keys() -> None:
    assert _windows_virtual_key("7") == 0x37
    assert _windows_virtual_key("num7") == 0x67
    assert _windows_virtual_key("numpad7") == 0x67
    assert _windows_virtual_key("F1") == 0x70
    assert _windows_virtual_key("f12") == 0x7B
    assert _windows_virtual_key("f13") is None


def test_template_target_from_step_uses_template_dir_and_percent_region(tmp_path: Path) -> None:
    target = template_target_from_step(
        ImageFindStepConfig(
            template="difficulty.png",
            region="20%,30%,40%,50%",
            interval_ms=100,
            loop_count=5,
        ),
        template_dir=tmp_path,
    )

    assert target.image_path == tmp_path / "difficulty.png"
    assert target.region.to_rect((200, 100)) == (40, 30, 80, 50)
    assert target.options.timeout_s == 0.5
    assert target.options.interval_s == 0.1


def test_template_target_from_step_keeps_absolute_template_path(tmp_path: Path) -> None:
    template_path = tmp_path / "custom" / "difficulty.png"
    target = template_target_from_step(
        ImageFindStepConfig(template=str(template_path)),
        template_dir=tmp_path / "templates",
    )

    assert target.image_path == template_path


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


def test_step_runner_moves_mouse_to_retry_region_and_retries_once(tmp_path: Path) -> None:
    np = pytest.importorskip("numpy")
    target = TemplateTarget(
        name="target",
        image_path=tmp_path / "target.png",
        options=FindOptions(threshold=0.95, timeout_s=0),
    )
    located = LocatedImage(
        target=target,
        source=SourceFrame(image=np.zeros((20, 20, 3), dtype=np.uint8), origin=(10, 20)),
        match=ImageMatch(found=True, confidence=0.99, bbox=(1, 2, 3, 4), center=(5, 6), scale=1.0),
        search_rect=(0, 0, 20, 20),
    )

    class _RetryAutomation:
        def __init__(self) -> None:
            self.events: list[str] = []
            self.calls = 0

        def click(
            self,
            _target: TemplateTarget,
            button: str = "left",
            settle_ms: int | None = None,
        ) -> LocatedImage:
            self.calls += 1
            if self.calls == 1:
                raise RuntimeError("mouse blocked target")
            self.events.append(f"{button}@{located.screen_center}:{settle_ms}")
            return located

        def move_to_region(self, region: SearchRegion) -> tuple[int, int]:
            rect = region.to_rect((1000, 1000))
            point = (rect[0] + rect[2] // 2, rect[1] + rect[3] // 2)
            self.events.append(f"move_region@{point}")
            return point

        def save_preview(self, _located: LocatedImage, path: Path) -> Path:
            return path

    client = _RetryAutomation()
    runner = StepRunner(
        client,
        [AutomationStep(id="click_target", target=target, action=STEP_CLICK)],
        debug_dir=tmp_path / "debug",
        on_log=lambda _message: None,
        retry_mouse_region=SearchRegion.percent(8.88, 61.45, 12.43, 11.88),
    )

    result = runner.run_step("click_target", save_preview=False)

    assert result.ok
    assert client.events == ["move_region@(151, 673)", "left@(15, 26):None"]


def test_step_runner_passes_click_settle_ms(tmp_path: Path) -> None:
    np = pytest.importorskip("numpy")
    target = TemplateTarget(
        name="target",
        image_path=tmp_path / "target.png",
        options=FindOptions(threshold=0.95, timeout_s=0),
    )
    located = LocatedImage(
        target=target,
        source=SourceFrame(image=np.zeros((20, 20, 3), dtype=np.uint8), origin=(10, 20)),
        match=ImageMatch(found=True, confidence=0.99, bbox=(1, 2, 3, 4), center=(5, 6), scale=1.0),
        search_rect=(0, 0, 20, 20),
    )

    class _ClickAutomation:
        def __init__(self) -> None:
            self.settle_ms: int | None = None

        def click(
            self,
            _target: TemplateTarget,
            button: str = "left",
            settle_ms: int | None = None,
        ) -> LocatedImage:
            self.settle_ms = settle_ms
            return located

        def save_preview(self, _located: LocatedImage, path: Path) -> Path:
            return path

    client = _ClickAutomation()
    runner = StepRunner(
        client,
        [
            AutomationStep(
                id="click_target",
                target=target,
                action=STEP_CLICK,
                click_settle_ms=350,
            )
        ],
        debug_dir=tmp_path / "debug",
        on_log=lambda _message: None,
    )

    result = runner.run_step("click_target", save_preview=False)

    assert result.ok
    assert client.settle_ms == 350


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
