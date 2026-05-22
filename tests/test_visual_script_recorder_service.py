import shutil
import uuid
from pathlib import Path

import pytest

from war3_tool.tools.visual_script_recorder.service import (
    CLICK_ANCHOR,
    MATCH_TEMPLATE,
    TIMEOUT_RETRY_STEP,
    TIMEOUT_STOP,
    PlaybackError,
    RecordedAction,
    ScreenFrame,
    VisualAnchor,
    VisualScript,
    build_linear_workflow,
    click_point_from_match,
    crop_around_point,
    dry_run_script,
    load_script,
    match_orb,
    match_template,
    playback_script,
    point_in_regions,
    save_script,
)


@pytest.fixture
def workspace_tmp_path() -> Path:
    path = Path.cwd() / ".pytest-tmp" / f"visual-{uuid.uuid4().hex}"
    path.mkdir(parents=True)
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


def test_visual_script_json_round_trip(workspace_tmp_path: Path) -> None:
    script = VisualScript(
        anchors=[
            VisualAnchor(
                id="a1",
                name="Start",
                image_path="anchors/start.png",
                crop_size=(96, 80),
                click_offset_ratio=(0.25, 0.75),
                threshold=0.9,
            )
        ],
        actions=[
            RecordedAction(
                type=CLICK_ANCHOR,
                anchor_id="a1",
                delay_ms=120,
                timeout_policy=TIMEOUT_RETRY_STEP,
                timeout_target_index=0,
            )
        ],
        workflow={"nodes": [{"id": "action_1", "action_index": 0}], "edges": []},
    )

    path = save_script(script, workspace_tmp_path / "demo.war3vrec.json")
    loaded = load_script(path)

    assert loaded.anchors[0].name == "Start"
    assert loaded.anchors[0].crop_size == (96, 80)
    assert loaded.anchors[0].click_offset_ratio == (0.25, 0.75)
    assert loaded.actions[0].type == CLICK_ANCHOR
    assert loaded.actions[0].timeout_policy == TIMEOUT_RETRY_STEP
    assert loaded.actions[0].timeout_target_index == 0
    assert loaded.workflow["nodes"][0]["id"] == "action_1"


def test_build_linear_workflow_uses_anchor_alias() -> None:
    script = VisualScript(
        anchors=[
            VisualAnchor(
                id="a1",
                name="确认按钮",
                image_path="anchors/ok.png",
                crop_size=(10, 10),
                click_offset_ratio=(0.5, 0.5),
            )
        ],
        actions=[RecordedAction(type=CLICK_ANCHOR, anchor_id="a1")],
    )

    workflow = build_linear_workflow(script)

    assert workflow["nodes"][0]["name"] == "1. click_anchor: 确认按钮"


def test_click_offset_ratio_round_trip() -> None:
    point = click_point_from_match((20, 40, 100, 50), (0.25, 0.6))

    assert point == (45, 70)


def test_point_in_regions_detects_recorder_control_area() -> None:
    regions = [(12, 700, 176, 64)]

    assert point_in_regions((40, 720), regions)
    assert not point_in_regions((220, 720), regions)


def test_crop_around_point_returns_relative_click_ratio() -> None:
    np = pytest.importorskip("numpy")
    image = np.zeros((200, 300, 3), dtype=np.uint8)

    crop, ratio = crop_around_point(image, (150, 100), (100, 80))

    assert crop.shape[:2] == (80, 100)
    assert ratio == (0.5, 0.5)


def test_template_matching_finds_target() -> None:
    np = pytest.importorskip("numpy")
    cv2 = pytest.importorskip("cv2")
    source = np.zeros((140, 180, 3), dtype=np.uint8)
    template = np.zeros((30, 40, 3), dtype=np.uint8)
    template[:] = (30, 120, 220)
    cv2.line(template, (0, 0), (39, 29), (255, 255, 255), 2)
    source[50:80, 70:110] = template

    result = match_template(source, template, threshold=0.9)

    assert result.found
    assert result.bbox == (70, 50, 40, 30)
    assert result.click_point == (90, 65)


def test_template_matching_rejects_low_confidence() -> None:
    np = pytest.importorskip("numpy")
    source = np.zeros((100, 100, 3), dtype=np.uint8)
    template = np.full((20, 20, 3), 255, dtype=np.uint8)

    result = match_template(source, template, threshold=0.95)

    assert not result.found
    assert result.click_point is None


def test_orb_matching_finds_scaled_target() -> None:
    np = pytest.importorskip("numpy")
    cv2 = pytest.importorskip("cv2")
    template = np.zeros((120, 120, 3), dtype=np.uint8)
    for index in range(10, 110, 20):
        cv2.circle(template, (index, 20 + index // 2), 5, (255, 255, 255), -1)
        cv2.rectangle(
            template,
            (index // 2, index),
            (index // 2 + 10, index + 8),
            (80, 180, 250),
            -1,
        )
    cv2.putText(template, "A7", (35, 70), cv2.FONT_HERSHEY_SIMPLEX, 1.2, (255, 255, 255), 2)
    scaled = cv2.resize(template, (150, 150))
    source = np.zeros((260, 300, 3), dtype=np.uint8)
    source[60:210, 90:240] = scaled

    result = match_orb(source, template, threshold=0.25, min_matches=6)

    assert result.found
    assert result.click_point is not None
    assert 80 <= result.click_point[0] <= 250
    assert 50 <= result.click_point[1] <= 220


def test_dry_run_resolves_click_anchor(workspace_tmp_path: Path) -> None:
    np = pytest.importorskip("numpy")
    cv2 = pytest.importorskip("cv2")
    anchors_dir = workspace_tmp_path / "anchors"
    anchors_dir.mkdir()
    template = np.zeros((24, 24, 3), dtype=np.uint8)
    template[:] = (200, 40, 90)
    cv2.circle(template, (12, 12), 6, (255, 255, 255), -1)
    cv2.imwrite(str(anchors_dir / "target.png"), template)
    screen = np.zeros((80, 80, 3), dtype=np.uint8)
    screen[30:54, 20:44] = template
    script = VisualScript(
        anchors=[
            VisualAnchor(
                id="target",
                name="Target",
                image_path="anchors/target.png",
                crop_size=(24, 24),
                click_offset_ratio=(0.5, 0.5),
                match_method=MATCH_TEMPLATE,
                threshold=0.9,
            )
        ],
        actions=[RecordedAction(type=CLICK_ANCHOR, anchor_id="target")],
    )

    results = dry_run_script(
        script,
        ScreenFrame(screen, origin=(100, 200)),
        project_dir=workspace_tmp_path,
    )

    assert results == [
        {
            "index": 0,
            "type": CLICK_ANCHOR,
            "ok": True,
            "confidence": pytest.approx(1.0),
            "method": MATCH_TEMPLATE,
            "click_point": (132, 242),
            "message": "",
        }
    ]


class _FakeInputController:
    def __init__(self) -> None:
        self.pressed: list[str] = []

    def press_key(self, key: str) -> None:
        self.pressed.append(key)

    def hotkey(self, keys: list[str]) -> None:
        self.pressed.append("+".join(keys))

    def click(self, point: tuple[int, int], button: str = "left") -> None:
        self.pressed.append(f"{button}@{point}")

    def scroll(self, amount: int) -> None:
        self.pressed.append(f"scroll:{amount}")


def _timeout_script(workspace_tmp_path: Path, timeout_policy: str) -> VisualScript:
    np = pytest.importorskip("numpy")
    cv2 = pytest.importorskip("cv2")
    anchors_dir = workspace_tmp_path / "anchors"
    anchors_dir.mkdir(exist_ok=True)
    template = np.full((20, 20, 3), 255, dtype=np.uint8)
    cv2.imwrite(str(anchors_dir / "missing.png"), template)
    target_index = 1 if timeout_policy == TIMEOUT_RETRY_STEP else None
    return VisualScript(
        anchors=[
            VisualAnchor(
                id="missing",
                name="Missing",
                image_path="anchors/missing.png",
                crop_size=(20, 20),
                click_offset_ratio=(0.5, 0.5),
                match_method=MATCH_TEMPLATE,
                threshold=0.99,
            )
        ],
        actions=[
            RecordedAction(
                type=CLICK_ANCHOR,
                anchor_id="missing",
                timeout_ms=1,
                retry_ms=1,
                timeout_policy=timeout_policy,
                timeout_target_index=target_index,
            ),
            RecordedAction(type="press_key", key="x"),
        ],
    )


def test_playback_timeout_defaults_to_next(workspace_tmp_path: Path) -> None:
    np = pytest.importorskip("numpy")
    controller = _FakeInputController()
    screen = ScreenFrame(np.zeros((80, 80, 3), dtype=np.uint8))

    playback_script(
        _timeout_script(workspace_tmp_path, "next"),
        project_dir=workspace_tmp_path,
        screen_provider=lambda: screen,
        input_controller=controller,
    )

    assert controller.pressed == ["x"]


def test_playback_timeout_can_stop(workspace_tmp_path: Path) -> None:
    np = pytest.importorskip("numpy")
    controller = _FakeInputController()
    screen = ScreenFrame(np.zeros((80, 80, 3), dtype=np.uint8))

    with pytest.raises(PlaybackError):
        playback_script(
            _timeout_script(workspace_tmp_path, TIMEOUT_STOP),
            project_dir=workspace_tmp_path,
            screen_provider=lambda: screen,
            input_controller=controller,
        )

    assert controller.pressed == []


def test_playback_timeout_can_jump_to_step(workspace_tmp_path: Path) -> None:
    np = pytest.importorskip("numpy")
    controller = _FakeInputController()
    screen = ScreenFrame(np.zeros((80, 80, 3), dtype=np.uint8))

    playback_script(
        _timeout_script(workspace_tmp_path, TIMEOUT_RETRY_STEP),
        project_dir=workspace_tmp_path,
        screen_provider=lambda: screen,
        input_controller=controller,
    )

    assert controller.pressed == ["x"]
