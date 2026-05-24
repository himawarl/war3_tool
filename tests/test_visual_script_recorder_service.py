import shutil
import sys
import time
import types
import uuid
from pathlib import Path

import pytest

from war3_tool.tools.visual_script_recorder import service as recorder_service
from war3_tool.tools.visual_script_recorder.service import (
    CLICK_ANCHOR,
    HOTKEY,
    KEY_DOWN,
    KEY_UP,
    KEYPRESS,
    MATCH_TEMPLATE,
    MOVE_ANCHOR,
    NODE_ACTION,
    NODE_CONDITION,
    NODE_END,
    NODE_SET_VARIABLE,
    NODE_START,
    NODE_SUBFLOW,
    NODE_SWITCH,
    PARAM_BOOL,
    PARAM_STRING,
    RECORDED_SUBFLOW_RANGES,
    TIMEOUT_RETRY_STEP,
    TIMEOUT_STOP,
    PlaybackError,
    RecordedAction,
    RecorderSession,
    RuntimeParameter,
    RuntimeParameterPreset,
    ScreenFrame,
    VisualAnchor,
    VisualScript,
    WindowInfo,
    WorkflowSubflow,
    _hover_exit_point,
    build_linear_workflow,
    click_point_from_match,
    crop_around_point,
    crop_centered_around_point,
    dry_run_script,
    load_script,
    match_orb,
    match_template,
    playback_script,
    point_in_regions,
    save_script,
    validate_visual_script,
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
                window_title="Warcraft III",
                window_class="War3Class",
                window_process="war3.exe",
            )
        ],
        actions=[
            RecordedAction(
                type=CLICK_ANCHOR,
                anchor_id="a1",
                delay_ms=120,
                timeout_policy=TIMEOUT_RETRY_STEP,
                timeout_target_index=0,
                post_checks=[
                    {
                        "id": "success",
                        "name": "Success",
                        "anchor_id": "a1",
                        "edge": "success",
                    }
                ],
                move_offset_ratio=(0.4, 0.6),
                fallback_screen_point=(320, 240),
                fallback_window_ratio=(0.25, 0.75),
                fallback_window_title="Warcraft III",
                fallback_window_class="War3Class",
                fallback_window_process="war3.exe",
            )
        ],
        parameters=[
            RuntimeParameter(
                id="enable_boss",
                name="Enable Boss",
                type=PARAM_BOOL,
                default=True,
            )
        ],
        parameter_presets=[
            RuntimeParameterPreset(
                id="boss_on",
                name="Boss On",
                values={"enable_boss": True},
            )
        ],
        variables={"selected_item": "potion"},
        subflows=[
            WorkflowSubflow(
                id="boss_flow",
                name="Boss Flow",
                workflow={
                    "entry": "sub_start",
                    "nodes": [{"id": "sub_start", "node_kind": NODE_START}],
                    "edges": [],
                },
            )
        ],
        workflow={"nodes": [{"id": "action_1", "action_index": 0}], "edges": []},
    )

    path = save_script(script, workspace_tmp_path / "demo.war3vrec.json")
    loaded = load_script(path)

    assert loaded.anchors[0].name == "Start"
    assert loaded.anchors[0].crop_size == (96, 80)
    assert loaded.anchors[0].click_offset_ratio == (0.25, 0.75)
    assert loaded.anchors[0].window_title == "Warcraft III"
    assert loaded.anchors[0].window_class == "War3Class"
    assert loaded.anchors[0].window_process == "war3.exe"
    assert loaded.actions[0].type == CLICK_ANCHOR
    assert loaded.actions[0].timeout_policy == TIMEOUT_RETRY_STEP
    assert loaded.actions[0].timeout_target_index == 0
    assert loaded.actions[0].post_checks[0]["anchor_id"] == "a1"
    assert loaded.actions[0].move_offset_ratio == (0.4, 0.6)
    assert loaded.actions[0].fallback_screen_point == (320, 240)
    assert loaded.actions[0].fallback_window_ratio == (0.25, 0.75)
    assert loaded.actions[0].fallback_window_title == "Warcraft III"
    assert loaded.parameters[0].id == "enable_boss"
    assert loaded.parameter_presets[0].id == "boss_on"
    assert loaded.variables["selected_item"] == "potion"
    assert loaded.subflows[0].id == "boss_flow"
    assert loaded.workflow["nodes"][0]["id"] == "action_1"


def test_load_script_promotes_workflow_parameters(workspace_tmp_path: Path) -> None:
    script = VisualScript(
        workflow={
            "nodes": [
                {
                    "id": "condition_1",
                    "node_kind": NODE_CONDITION,
                    "source_type": "parameter",
                    "source_name": "enable_boss",
                    "operator": "truthy",
                },
                {
                    "id": "switch_1",
                    "node_kind": NODE_SWITCH,
                    "source_type": "parameter",
                    "source_name": "preferred_item",
                },
            ],
            "edges": [],
        }
    )

    path = save_script(script, workspace_tmp_path / "workflow_params.war3vrec.json")
    loaded = load_script(path)
    parameters = {parameter.id: parameter for parameter in loaded.parameters}

    assert parameters["enable_boss"].type == PARAM_BOOL
    assert parameters["enable_boss"].default is False
    assert parameters["preferred_item"].type == PARAM_STRING
    assert parameters["preferred_item"].default == ""


def test_loaded_workflow_parameter_can_use_chinese_name(workspace_tmp_path: Path) -> None:
    script = VisualScript(
        actions=[
            RecordedAction(type="press_key", key="b"),
            RecordedAction(type="press_key", key="n"),
        ],
        workflow={
            "entry": "start_main",
            "nodes": [
                {"id": "start_main", "node_kind": NODE_START},
                {
                    "id": "boss_condition",
                    "node_kind": NODE_CONDITION,
                    "source_type": "parameter",
                    "source_name": "是否打Boss",
                    "operator": "truthy",
                },
                {"id": "boss_yes", "node_kind": NODE_ACTION, "action_index": 0},
                {"id": "boss_no", "node_kind": NODE_ACTION, "action_index": 1},
                {"id": "end_main", "node_kind": NODE_END},
            ],
            "edges": [
                {"source": "start_main", "target": "boss_condition", "kind": "next"},
                {"source": "boss_condition", "target": "boss_yes", "kind": "true"},
                {"source": "boss_condition", "target": "boss_no", "kind": "false"},
                {"source": "boss_yes", "target": "end_main", "kind": "success"},
                {"source": "boss_no", "target": "end_main", "kind": "success"},
            ],
        },
    )

    path = save_script(script, workspace_tmp_path / "chinese_param.war3vrec.json")
    loaded = load_script(path)
    controller = _FakeInputController()

    assert loaded.parameters[0].id == "是否打Boss"
    assert loaded.parameters[0].name == "是否打Boss"

    playback_script(
        loaded,
        project_dir=workspace_tmp_path,
        input_controller=controller,
        runtime_parameters={"是否打Boss": True},
    )

    assert controller.pressed == ["b"]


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


def test_build_linear_workflow_groups_keyboard_after_previous_anchor() -> None:
    script = VisualScript(
        anchors=[
            VisualAnchor(
                id="a1",
                name="Confirm",
                image_path="anchors/ok.png",
                crop_size=(10, 10),
                click_offset_ratio=(0.5, 0.5),
            ),
            VisualAnchor(
                id="a2",
                name="Next",
                image_path="anchors/next.png",
                crop_size=(10, 10),
                click_offset_ratio=(0.5, 0.5),
            ),
        ],
        actions=[
            RecordedAction(type=CLICK_ANCHOR, anchor_id="a1"),
            RecordedAction(type=KEY_DOWN, key="alt_l"),
            RecordedAction(type=KEY_DOWN, key="q"),
            RecordedAction(type=KEY_UP, key="q"),
            RecordedAction(type=KEY_UP, key="alt_l"),
            RecordedAction(type=CLICK_ANCHOR, anchor_id="a2"),
        ],
    )

    workflow = build_linear_workflow(script)
    action_nodes = [node for node in workflow["nodes"] if node.get("node_kind") == NODE_ACTION]

    assert [node["action_indices"] for node in action_nodes] == [[0, 1, 2, 3, 4], [5]]
    assert action_nodes[0]["name"] == "1. click_anchor: Confirm (+4 actions)"


def test_build_linear_workflow_groups_leading_keyboard_as_node() -> None:
    script = VisualScript(
        actions=[
            RecordedAction(type=KEY_DOWN, key="q"),
            RecordedAction(type=KEY_UP, key="q"),
            RecordedAction(type=KEY_DOWN, key="w"),
            RecordedAction(type=KEY_UP, key="w"),
        ],
    )

    workflow = build_linear_workflow(script)
    action_nodes = [node for node in workflow["nodes"] if node.get("node_kind") == NODE_ACTION]

    assert len(action_nodes) == 1
    assert action_nodes[0]["action_indices"] == [0, 1, 2, 3]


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


def test_crop_centered_around_point_pads_edges_to_keep_cursor_centered() -> None:
    np = pytest.importorskip("numpy")
    pytest.importorskip("cv2")
    image = np.full((20, 20, 3), 255, dtype=np.uint8)

    crop, ratio = crop_centered_around_point(image, (2, 3), (10, 10))

    assert crop.shape[:2] == (10, 10)
    assert ratio == (0.5, 0.5)
    assert crop[0, 0].tolist() == [0, 0, 0]
    assert crop[5, 5].tolist() == [255, 255, 255]


def test_hover_exit_point_picks_far_window_corner() -> None:
    np = pytest.importorskip("numpy")
    frame = ScreenFrame(np.zeros((100, 100, 3), dtype=np.uint8), origin=(10, 20))
    window = WindowInfo(
        title="Warcraft III",
        class_name="War3Class",
        process_name="war3.exe",
        process_id=123,
        rect=(10, 20, 110, 120),
    )

    assert _hover_exit_point((20, 30), frame, window) == (98, 108)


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
    assert result.click_point == (10, 10)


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


def test_dry_run_resolves_child_anchor_inside_parent_anchor(workspace_tmp_path: Path) -> None:
    np = pytest.importorskip("numpy")
    cv2 = pytest.importorskip("cv2")
    anchors_dir = workspace_tmp_path / "anchors"
    anchors_dir.mkdir()
    parent = np.zeros((64, 64, 3), dtype=np.uint8)
    parent[:] = (20, 80, 140)
    cv2.rectangle(parent, (4, 4), (59, 59), (220, 220, 30), 2)
    cv2.putText(parent, "P", (22, 42), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (255, 255, 255), 2)
    child = parent[24:44, 28:48].copy()
    cv2.imwrite(str(anchors_dir / "parent.png"), parent)
    cv2.imwrite(str(anchors_dir / "child.png"), child)
    screen = np.zeros((160, 180, 3), dtype=np.uint8)
    screen[70:134, 90:154] = parent
    script = VisualScript(
        anchors=[
            VisualAnchor(
                id="parent",
                name="Parent",
                image_path="anchors/parent.png",
                crop_size=(64, 64),
                click_offset_ratio=(0.5, 0.5),
                match_method=MATCH_TEMPLATE,
                threshold=0.9,
            ),
            VisualAnchor(
                id="child",
                name="Child",
                image_path="anchors/child.png",
                crop_size=(20, 20),
                click_offset_ratio=(0.5, 0.5),
                match_method=MATCH_TEMPLATE,
                threshold=0.9,
                parent_anchor_id="parent",
            ),
        ],
        actions=[RecordedAction(type=CLICK_ANCHOR, anchor_id="child")],
    )

    results = dry_run_script(script, ScreenFrame(screen), project_dir=workspace_tmp_path)

    assert results[0]["ok"]
    assert results[0]["method"] == "parent_template"
    assert results[0]["click_point"] == (128, 104)


def test_playback_move_anchor_moves_to_recorded_offset(workspace_tmp_path: Path) -> None:
    np = pytest.importorskip("numpy")
    cv2 = pytest.importorskip("cv2")
    anchors_dir = workspace_tmp_path / "anchors"
    anchors_dir.mkdir()
    template = np.zeros((40, 40, 3), dtype=np.uint8)
    template[:] = (30, 80, 120)
    cv2.rectangle(template, (4, 4), (35, 35), (220, 220, 40), 2)
    cv2.circle(template, (20, 20), 5, (255, 255, 255), -1)
    cv2.imwrite(str(anchors_dir / "move.png"), template)
    screen = np.zeros((100, 100, 3), dtype=np.uint8)
    screen[30:70, 20:60] = template
    controller = _FakeInputController()
    script = VisualScript(
        anchors=[
            VisualAnchor(
                id="move",
                name="Move",
                image_path="anchors/move.png",
                crop_size=(40, 40),
                click_offset_ratio=(0.5, 0.5),
                match_method=MATCH_TEMPLATE,
                threshold=0.9,
            )
        ],
        actions=[
            RecordedAction(
                type=MOVE_ANCHOR,
                anchor_id="move",
                move_offset_ratio=(0.75, 0.25),
            )
        ],
    )

    playback_script(
        script,
        project_dir=workspace_tmp_path,
        screen_provider=lambda: ScreenFrame(screen, origin=(100, 200)),
        input_controller=controller,
    )

    assert controller.pressed == ["move@(150, 240)"]


class _FakeInputController:
    def __init__(self) -> None:
        self.pressed: list[str] = []

    def press_key(self, key: str) -> None:
        self.pressed.append(key)

    def key_down(self, key: str) -> None:
        self.pressed.append(f"down:{key}")

    def key_up(self, key: str) -> None:
        self.pressed.append(f"up:{key}")

    def hotkey(self, keys: list[str]) -> None:
        self.pressed.append("+".join(keys))

    def click(self, point: tuple[int, int], button: str = "left") -> None:
        self.pressed.append(f"{button}@{point}")

    def move_to(self, point: tuple[int, int]) -> None:
        self.pressed.append(f"move@{point}")

    def scroll(self, amount: int) -> None:
        self.pressed.append(f"scroll:{amount}")


class _TimedClickController:
    def __init__(self) -> None:
        self.events: list[tuple[str, float]] = []

    def move_to(self, point: tuple[int, int]) -> None:
        self.events.append((f"move:{point}", time.monotonic()))

    def click_current(self, button: str = "left") -> None:
        self.events.append((f"click:{button}", time.monotonic()))


class _NamedKey:
    def __init__(self, name: str) -> None:
        self.name = name


class _CharKey:
    def __init__(self, char: str) -> None:
        self.char = char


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


def test_playback_sends_keydown_keyup_and_keeps_keypress_alias(
    workspace_tmp_path: Path,
) -> None:
    controller = _FakeInputController()
    script = VisualScript(
        actions=[
            RecordedAction(type=KEY_DOWN, key="alt_l"),
            RecordedAction(type=KEY_DOWN, key="q"),
            RecordedAction(type=KEY_UP, key="q"),
            RecordedAction(type=KEY_UP, key="alt_l"),
            RecordedAction(type=HOTKEY, keys=["ctrl_l", "s"]),
            RecordedAction(type=KEYPRESS, key="e"),
        ],
    )

    playback_script(script, project_dir=workspace_tmp_path, input_controller=controller)

    assert controller.pressed == ["down:alt_l", "down:q", "up:q", "up:alt_l", "ctrl_l+s", "e"]


def test_playback_action_node_can_execute_grouped_actions(workspace_tmp_path: Path) -> None:
    controller = _FakeInputController()
    script = VisualScript(
        actions=[
            RecordedAction(type=KEY_DOWN, key="alt_l"),
            RecordedAction(type=KEY_DOWN, key="q"),
            RecordedAction(type=KEY_UP, key="q"),
            RecordedAction(type=KEY_UP, key="alt_l"),
        ],
        workflow={
            "entry": "start_main",
            "nodes": [
                {"id": "start_main", "node_kind": NODE_START},
                {
                    "id": "action_group",
                    "node_kind": NODE_ACTION,
                    "action_index": 0,
                    "action_indices": [0, 1, 2, 3],
                },
                {"id": "end_main", "node_kind": NODE_END},
            ],
            "edges": [
                {"source": "start_main", "target": "action_group", "kind": "next"},
                {"source": "action_group", "target": "end_main", "kind": "success"},
            ],
        },
        settings={"workflow_edited": True},
    )

    playback_script(script, project_dir=workspace_tmp_path, input_controller=controller)

    assert controller.pressed == ["down:alt_l", "down:q", "up:q", "up:alt_l"]


def test_recorder_collapses_modifier_combo_to_hotkey(
    workspace_tmp_path: Path,
) -> None:
    session = RecorderSession(workspace_tmp_path)
    session._started_at = time.monotonic()
    session._last_action_at = session._started_at

    session._on_key_press(_NamedKey("alt_l"))
    session._on_key_press(_CharKey("q"))
    session._on_key_release(_CharKey("q"))
    session._on_key_release(_NamedKey("alt_l"))

    assert [(action.type, action.keys) for action in session.script.actions] == [
        (HOTKEY, ["alt_l", "q"]),
    ]


def test_recorder_collapses_hotkey_when_modifier_releases_first(
    workspace_tmp_path: Path,
) -> None:
    session = RecorderSession(workspace_tmp_path)
    session._started_at = time.monotonic()
    session._last_action_at = session._started_at
    captured_parent_markers = []
    discarded_parent_markers = []

    def capture_parent_marker() -> None:
        captured_parent_markers.append(True)
        session._pending_parent_anchor = VisualAnchor(
            id="parent",
            name="parent",
            image_path="anchors/parent.png",
            crop_size=(10, 10),
            click_offset_ratio=(0.5, 0.5),
        )

    def discard_parent_marker() -> None:
        discarded_parent_markers.append(True)
        session._pending_parent_anchor = None

    session.capture_parent_anchor_at_cursor = capture_parent_marker
    session._discard_pending_parent_anchor = discard_parent_marker

    session._on_key_press(_NamedKey("ctrl_l"))
    session._on_key_press(_CharKey("s"))
    session._on_key_release(_NamedKey("ctrl_l"))
    session._on_key_release(_CharKey("s"))

    assert [(action.type, action.keys) for action in session.script.actions] == [
        (HOTKEY, ["ctrl_l", "s"]),
    ]
    assert captured_parent_markers == [True]
    assert discarded_parent_markers == [True]


def test_recorder_keeps_parent_marker_after_ctrl_tap(
    workspace_tmp_path: Path,
) -> None:
    session = RecorderSession(workspace_tmp_path)
    session._started_at = time.monotonic()
    session._last_action_at = session._started_at
    parent_anchor = VisualAnchor(
        id="parent",
        name="parent",
        image_path="anchors/parent.png",
        crop_size=(10, 10),
        click_offset_ratio=(0.5, 0.5),
    )

    def capture_parent_marker() -> None:
        session._pending_parent_anchor = parent_anchor

    session.capture_parent_anchor_at_cursor = capture_parent_marker

    session._on_key_press(_NamedKey("ctrl_l"))
    session._on_key_release(_NamedKey("ctrl_l"))

    assert session.script.actions == []
    assert session._pending_parent_anchor is parent_anchor


def test_recorder_shift_tap_captures_post_check_without_key_actions(
    workspace_tmp_path: Path,
) -> None:
    session = RecorderSession(workspace_tmp_path)
    session._started_at = time.monotonic()
    session._last_action_at = session._started_at
    captured_post_checks = []

    def capture_post_check() -> None:
        captured_post_checks.append(True)

    session.capture_post_check_at_cursor = capture_post_check

    session._on_key_press(_NamedKey("shift_l"))
    session._on_key_release(_NamedKey("shift_l"))

    assert session.script.actions == []
    assert captured_post_checks == [True]


def test_recorder_shift_combo_stays_hotkey(
    workspace_tmp_path: Path,
) -> None:
    session = RecorderSession(workspace_tmp_path)
    session._started_at = time.monotonic()
    session._last_action_at = session._started_at
    captured_post_checks = []

    def capture_post_check() -> None:
        captured_post_checks.append(True)

    session.capture_post_check_at_cursor = capture_post_check

    session._on_key_press(_NamedKey("shift_l"))
    session._on_key_press(_CharKey("a"))
    session._on_key_release(_CharKey("a"))
    session._on_key_release(_NamedKey("shift_l"))

    assert [(action.type, action.keys) for action in session.script.actions] == [
        (HOTKEY, ["shift_l", "a"]),
    ]
    assert captured_post_checks == []


def test_recorder_insert_tap_captures_move_anchor_without_key_actions(
    workspace_tmp_path: Path,
) -> None:
    session = RecorderSession(workspace_tmp_path)
    session._started_at = time.monotonic()
    session._last_action_at = session._started_at
    captured_moves = []

    def capture_move_anchor() -> None:
        captured_moves.append(True)

    session.capture_move_anchor_at_cursor = capture_move_anchor

    session._on_key_press(_NamedKey("insert"))
    session._on_key_release(_NamedKey("insert"))

    assert session.script.actions == []
    assert captured_moves == [True]


def test_recorder_insert_pair_records_move_anchor_with_offset(
    workspace_tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    np = pytest.importorskip("numpy")
    cv2 = pytest.importorskip("cv2")
    session = RecorderSession(workspace_tmp_path, crop_size=20)
    session._started_at = time.monotonic()
    session._last_action_at = session._started_at
    y_grid, x_grid = np.indices((160, 160))
    screen_image = np.stack(
        [
            (x_grid * 3 + y_grid) % 255,
            (x_grid + y_grid * 2) % 255,
            (x_grid * 5 + y_grid * 7) % 255,
        ],
        axis=2,
    ).astype("uint8")
    cv2.circle(screen_image, (50, 50), 7, (255, 255, 255), -1)

    class FakeMouseController:
        def __init__(self) -> None:
            self.positions = [(50, 50), (70, 62)]

        @property
        def position(self) -> tuple[int, int]:
            return self.positions.pop(0)

    controller = FakeMouseController()
    fake_mouse = types.SimpleNamespace(Controller=lambda: controller)
    fake_pynput = types.SimpleNamespace(mouse=fake_mouse)
    monkeypatch.setitem(sys.modules, "pynput", fake_pynput)
    monkeypatch.setattr(recorder_service, "foreground_window_info", lambda: None)
    monkeypatch.setattr(
        recorder_service,
        "capture_screen",
        lambda: ScreenFrame(screen_image.copy()),
    )

    session.capture_move_anchor_at_cursor()
    session.capture_move_anchor_at_cursor()

    assert session._pending_move_anchor is None
    assert len(session.script.anchors) == 1
    assert len(session.script.actions) == 1
    action = session.script.actions[0]
    assert action.type == MOVE_ANCHOR
    assert action.anchor_id == session.script.anchors[0].id
    assert action.move_offset_ratio == pytest.approx((0.75, 0.65))
    assert action.fallback_screen_point == (70, 62)


def test_mouse_click_uses_pre_click_snapshot_for_anchor_capture(
    workspace_tmp_path: Path,
) -> None:
    np = pytest.importorskip("numpy")
    cv2 = pytest.importorskip("cv2")
    session = RecorderSession(workspace_tmp_path)
    session._started_at = time.monotonic()
    session._last_action_at = session._started_at
    before = np.zeros((20, 20, 3), dtype=np.uint8)
    before[:] = (10, 20, 30)

    def pre_click_frame(_x: int, _y: int) -> tuple[ScreenFrame, None]:
        return ScreenFrame(before), None

    session._capture_frame_at_point = pre_click_frame

    session._capture_mouse_click(10, 10, "left", source="test")
    item = session._capture_queue.get_nowait()
    assert item is not None
    x, y, button, source, screen, window_info = item
    session.capture_click_at(
        x,
        y,
        button,
        source=source,
        screen=screen,
        window_info=window_info,
    )

    anchor = session.script.anchors[0]
    image = cv2.imread(str(workspace_tmp_path / anchor.image_path))

    assert image is not None
    assert image[0, 0].tolist() == [10, 20, 30]


def test_recorder_keeps_single_key_as_keydown_keyup(
    workspace_tmp_path: Path,
) -> None:
    session = RecorderSession(workspace_tmp_path)
    session._started_at = time.monotonic()
    session._last_action_at = session._started_at

    session._on_key_press(_CharKey("q"))
    session._on_key_release(_CharKey("q"))

    assert [(action.type, action.key) for action in session.script.actions] == [
        (KEY_DOWN, "q"),
        (KEY_UP, "q"),
    ]


def test_recorder_double_alt_toggles_subflow_without_recording_marker_tap(
    workspace_tmp_path: Path,
) -> None:
    session = RecorderSession(workspace_tmp_path)
    session._started_at = time.monotonic()
    session._last_action_at = session._started_at

    session._on_key_press(_NamedKey("alt_l"))
    session._on_key_release(_NamedKey("alt_l"))
    session._on_key_press(_NamedKey("alt_l"))

    assert session.script.actions == []
    assert session._active_subflow_start_index == 0


def test_recorder_double_alt_subflow_range_becomes_main_subflow_node(
    workspace_tmp_path: Path,
) -> None:
    session = RecorderSession(workspace_tmp_path)
    session.script.actions.append(RecordedAction(type=CLICK_ANCHOR, anchor_id="before"))
    session._toggle_recorded_subflow()
    session.script.actions.extend(
        [
            RecordedAction(type=CLICK_ANCHOR, anchor_id="inside"),
            RecordedAction(type=KEY_DOWN, key="q"),
            RecordedAction(type=KEY_UP, key="q"),
        ]
    )
    session._toggle_recorded_subflow()

    workflow = build_linear_workflow(session.script)
    subflow_nodes = [
        node for node in workflow["nodes"] if node.get("node_kind") == NODE_SUBFLOW
    ]

    assert len(session.script.subflows) == 1
    assert session.script.settings[RECORDED_SUBFLOW_RANGES] == [
        {"subflow_id": "recorded_subflow_1", "start_index": 1, "end_index": 4}
    ]
    assert subflow_nodes[0]["subflow_id"] == "recorded_subflow_1"


def test_linear_playback_uses_coordinate_fallback_after_image_timeout(
    workspace_tmp_path: Path,
) -> None:
    np = pytest.importorskip("numpy")
    cv2 = pytest.importorskip("cv2")
    anchors_dir = workspace_tmp_path / "anchors"
    anchors_dir.mkdir(exist_ok=True)
    template = np.full((20, 20, 3), 255, dtype=np.uint8)
    cv2.imwrite(str(anchors_dir / "missing.png"), template)
    controller = _FakeInputController()
    screen = ScreenFrame(np.zeros((80, 80, 3), dtype=np.uint8))
    events: list[dict] = []
    script = VisualScript(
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
                fallback_screen_point=(33, 44),
            )
        ],
    )

    playback_script(
        script,
        project_dir=workspace_tmp_path,
        screen_provider=lambda: screen,
        input_controller=controller,
        on_event=events.append,
    )

    assert controller.pressed == ["left@(33, 44)"]
    fallback_events = [event for event in events if event.get("fallback")]
    assert fallback_events


def test_edited_workflow_does_not_use_coordinate_fallback(
    workspace_tmp_path: Path,
) -> None:
    np = pytest.importorskip("numpy")
    cv2 = pytest.importorskip("cv2")
    anchors_dir = workspace_tmp_path / "anchors"
    anchors_dir.mkdir(exist_ok=True)
    template = np.full((20, 20, 3), 255, dtype=np.uint8)
    cv2.imwrite(str(anchors_dir / "missing.png"), template)
    controller = _FakeInputController()
    screen = ScreenFrame(np.zeros((80, 80, 3), dtype=np.uint8))
    script = VisualScript(
        settings={"workflow_edited": True, "allow_coordinate_fallback": True},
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
                fallback_screen_point=(33, 44),
            ),
            RecordedAction(type="press_key", key="x"),
        ],
        workflow={
            "entry": "main_start",
            "nodes": [
                {"id": "main_start", "node_kind": NODE_START},
                {"id": "try_click", "node_kind": NODE_ACTION, "action_index": 0},
                {"id": "after_timeout", "node_kind": NODE_ACTION, "action_index": 1},
                {"id": "main_end", "node_kind": NODE_END},
            ],
            "edges": [
                {"source": "main_start", "target": "try_click", "kind": "next"},
                {"source": "try_click", "target": "after_timeout", "kind": "success"},
                {"source": "after_timeout", "target": "main_end", "kind": "success"},
            ],
        },
    )

    playback_script(
        script,
        project_dir=workspace_tmp_path,
        screen_provider=lambda: screen,
        input_controller=controller,
    )

    assert controller.pressed == ["x"]


def test_click_post_check_retries_once_before_success(workspace_tmp_path: Path) -> None:
    np = pytest.importorskip("numpy")
    cv2 = pytest.importorskip("cv2")
    anchors_dir = workspace_tmp_path / "anchors"
    anchors_dir.mkdir(exist_ok=True)
    click_template = np.full((8, 8, 3), (20, 40, 220), dtype=np.uint8)
    after_template = np.full((8, 8, 3), (20, 220, 40), dtype=np.uint8)
    cv2.imwrite(str(anchors_dir / "click.png"), click_template)
    cv2.imwrite(str(anchors_dir / "after.png"), after_template)
    controller = _FakeInputController()

    def screen_provider() -> ScreenFrame:
        screen = np.zeros((64, 64, 3), dtype=np.uint8)
        screen[10:18, 10:18] = click_template
        if len([item for item in controller.pressed if item.startswith("left@")]) >= 2:
            screen[40:48, 40:48] = after_template
        return ScreenFrame(screen)

    script = VisualScript(
        anchors=[
            VisualAnchor(
                id="click",
                name="Click",
                image_path="anchors/click.png",
                crop_size=(8, 8),
                click_offset_ratio=(0.5, 0.5),
                threshold=0.99,
                match_method=MATCH_TEMPLATE,
            ),
            VisualAnchor(
                id="after",
                name="After",
                image_path="anchors/after.png",
                crop_size=(8, 8),
                click_offset_ratio=(0.5, 0.5),
                threshold=0.99,
                match_method=MATCH_TEMPLATE,
            ),
        ],
        actions=[
            RecordedAction(
                type=CLICK_ANCHOR,
                anchor_id="click",
                button="left",
                timeout_ms=10,
                retry_ms=1,
                post_checks=[
                    {
                        "id": "success",
                        "anchor_id": "after",
                        "edge": "success",
                        "timeout_ms": 10,
                        "retry_ms": 1,
                    }
                ],
            )
        ],
    )

    playback_script(
        script,
        project_dir=workspace_tmp_path,
        screen_provider=screen_provider,
        input_controller=controller,
    )

    assert [item for item in controller.pressed if item.startswith("left@")] == [
        "left@(14, 14)",
        "left@(14, 14)",
    ]


def test_click_post_check_custom_edge_without_graph_edge_falls_back_to_success(
    workspace_tmp_path: Path,
) -> None:
    np = pytest.importorskip("numpy")
    cv2 = pytest.importorskip("cv2")
    anchors_dir = workspace_tmp_path / "anchors"
    anchors_dir.mkdir(exist_ok=True)
    click_template = np.full((8, 8, 3), (20, 40, 220), dtype=np.uint8)
    after_template = np.full((8, 8, 3), (20, 220, 40), dtype=np.uint8)
    cv2.imwrite(str(anchors_dir / "click.png"), click_template)
    cv2.imwrite(str(anchors_dir / "after.png"), after_template)
    controller = _FakeInputController()

    def screen_provider() -> ScreenFrame:
        screen = np.zeros((64, 64, 3), dtype=np.uint8)
        screen[10:18, 10:18] = click_template
        screen[40:48, 40:48] = after_template
        return ScreenFrame(screen)

    script = VisualScript(
        anchors=[
            VisualAnchor(
                id="click",
                name="Click",
                image_path="anchors/click.png",
                crop_size=(8, 8),
                click_offset_ratio=(0.5, 0.5),
                threshold=0.99,
                match_method=MATCH_TEMPLATE,
            ),
            VisualAnchor(
                id="after",
                name="After",
                image_path="anchors/after.png",
                crop_size=(8, 8),
                click_offset_ratio=(0.5, 0.5),
                threshold=0.99,
                match_method=MATCH_TEMPLATE,
            ),
        ],
        actions=[
            RecordedAction(
                type=CLICK_ANCHOR,
                anchor_id="click",
                button="left",
                timeout_ms=10,
                retry_ms=1,
                post_checks=[
                    {
                        "id": "post_1",
                        "anchor_id": "after",
                        "edge": "post_1",
                        "timeout_ms": 10,
                        "retry_ms": 1,
                    }
                ],
            ),
            RecordedAction(type="press_key", key="s"),
        ],
        workflow={
            "entry": "start_main",
            "nodes": [
                {"id": "start_main", "node_kind": NODE_START},
                {"id": "try_click", "node_kind": NODE_ACTION, "action_index": 0},
                {"id": "success_action", "node_kind": NODE_ACTION, "action_index": 1},
                {"id": "end_main", "node_kind": NODE_END},
            ],
            "edges": [
                {"source": "start_main", "target": "try_click", "kind": "next"},
                {"source": "try_click", "target": "success_action", "kind": "success"},
                {"source": "success_action", "target": "end_main", "kind": "success"},
            ],
        },
        settings={"workflow_edited": True},
    )

    playback_script(
        script,
        project_dir=workspace_tmp_path,
        screen_provider=screen_provider,
        input_controller=controller,
    )

    assert controller.pressed == ["left@(14, 14)", "s"]


def test_click_post_check_unmatched_branch_after_single_retry(
    workspace_tmp_path: Path,
) -> None:
    np = pytest.importorskip("numpy")
    cv2 = pytest.importorskip("cv2")
    anchors_dir = workspace_tmp_path / "anchors"
    anchors_dir.mkdir(exist_ok=True)
    click_template = np.full((8, 8, 3), (20, 40, 220), dtype=np.uint8)
    after_template = np.full((8, 8, 3), (20, 220, 40), dtype=np.uint8)
    cv2.imwrite(str(anchors_dir / "click.png"), click_template)
    cv2.imwrite(str(anchors_dir / "after.png"), after_template)
    controller = _FakeInputController()

    def screen_provider() -> ScreenFrame:
        screen = np.zeros((64, 64, 3), dtype=np.uint8)
        screen[10:18, 10:18] = click_template
        return ScreenFrame(screen)

    script = VisualScript(
        anchors=[
            VisualAnchor(
                id="click",
                name="Click",
                image_path="anchors/click.png",
                crop_size=(8, 8),
                click_offset_ratio=(0.5, 0.5),
                threshold=0.99,
                match_method=MATCH_TEMPLATE,
            ),
            VisualAnchor(
                id="after",
                name="After",
                image_path="anchors/after.png",
                crop_size=(8, 8),
                click_offset_ratio=(0.5, 0.5),
                threshold=0.99,
                match_method=MATCH_TEMPLATE,
            ),
        ],
        actions=[
            RecordedAction(
                type=CLICK_ANCHOR,
                anchor_id="click",
                button="left",
                timeout_ms=10,
                retry_ms=1,
                post_checks=[
                    {
                        "id": "success",
                        "anchor_id": "after",
                        "edge": "success",
                        "timeout_ms": 10,
                        "retry_ms": 1,
                    }
                ],
            ),
            RecordedAction(type="press_key", key="x"),
        ],
        workflow={
            "entry": "start_main",
            "nodes": [
                {"id": "start_main", "node_kind": NODE_START},
                {"id": "try_click", "node_kind": NODE_ACTION, "action_index": 0},
                {"id": "after_failed", "node_kind": NODE_ACTION, "action_index": 1},
                {"id": "end_main", "node_kind": NODE_END},
            ],
            "edges": [
                {"source": "start_main", "target": "try_click", "kind": "next"},
                {"source": "try_click", "target": "end_main", "kind": "success"},
                {"source": "try_click", "target": "after_failed", "kind": "post_unmatched"},
                {"source": "after_failed", "target": "end_main", "kind": "success"},
            ],
        },
        settings={"workflow_edited": True},
    )

    playback_script(
        script,
        project_dir=workspace_tmp_path,
        screen_provider=screen_provider,
        input_controller=controller,
    )

    assert [item for item in controller.pressed if item.startswith("left@")] == [
        "left@(14, 14)",
        "left@(14, 14)",
    ]
    assert controller.pressed[-1] == "x"


def test_click_without_post_check_does_not_retry_or_branch_post_unmatched(
    workspace_tmp_path: Path,
) -> None:
    np = pytest.importorskip("numpy")
    cv2 = pytest.importorskip("cv2")
    anchors_dir = workspace_tmp_path / "anchors"
    anchors_dir.mkdir(exist_ok=True)
    click_template = np.full((8, 8, 3), (20, 40, 220), dtype=np.uint8)
    cv2.imwrite(str(anchors_dir / "click.png"), click_template)
    controller = _FakeInputController()

    def screen_provider() -> ScreenFrame:
        screen = np.zeros((64, 64, 3), dtype=np.uint8)
        screen[10:18, 10:18] = click_template
        return ScreenFrame(screen)

    script = VisualScript(
        anchors=[
            VisualAnchor(
                id="click",
                name="Click",
                image_path="anchors/click.png",
                crop_size=(8, 8),
                click_offset_ratio=(0.5, 0.5),
                threshold=0.99,
                match_method=MATCH_TEMPLATE,
            ),
        ],
        actions=[
            RecordedAction(
                type=CLICK_ANCHOR,
                anchor_id="click",
                button="left",
                timeout_ms=10,
                retry_ms=1,
            ),
            RecordedAction(type="press_key", key="x"),
        ],
        workflow={
            "entry": "start_main",
            "nodes": [
                {"id": "start_main", "node_kind": NODE_START},
                {"id": "try_click", "node_kind": NODE_ACTION, "action_index": 0},
                {"id": "after_failed", "node_kind": NODE_ACTION, "action_index": 1},
                {"id": "end_main", "node_kind": NODE_END},
            ],
            "edges": [
                {"source": "start_main", "target": "try_click", "kind": "next"},
                {"source": "try_click", "target": "end_main", "kind": "success"},
                {"source": "try_click", "target": "after_failed", "kind": "post_unmatched"},
                {"source": "after_failed", "target": "end_main", "kind": "success"},
            ],
        },
        settings={"workflow_edited": True},
    )

    playback_script(
        script,
        project_dir=workspace_tmp_path,
        screen_provider=screen_provider,
        input_controller=controller,
    )

    assert [item for item in controller.pressed if item.startswith("left@")] == [
        "left@(14, 14)",
    ]
    assert "x" not in controller.pressed


def test_click_delay_subtracts_recognition_time(workspace_tmp_path: Path) -> None:
    np = pytest.importorskip("numpy")
    cv2 = pytest.importorskip("cv2")
    anchors_dir = workspace_tmp_path / "anchors"
    anchors_dir.mkdir(exist_ok=True)
    template = np.zeros((20, 20, 3), dtype=np.uint8)
    template[:] = (120, 30, 220)
    cv2.line(template, (0, 0), (19, 19), (255, 255, 255), 2)
    cv2.imwrite(str(anchors_dir / "target.png"), template)
    screen = np.zeros((60, 60, 3), dtype=np.uint8)
    screen[20:40, 25:45] = template
    controller = _TimedClickController()
    first_screen = True

    def screen_provider() -> ScreenFrame:
        nonlocal first_screen
        if first_screen:
            first_screen = False
            time.sleep(0.2)
        return ScreenFrame(screen)

    script = VisualScript(
        anchors=[
            VisualAnchor(
                id="target",
                name="Target",
                image_path="anchors/target.png",
                crop_size=(20, 20),
                click_offset_ratio=(0.5, 0.5),
                match_method=MATCH_TEMPLATE,
                threshold=0.9,
            )
        ],
        actions=[
            RecordedAction(
                type=CLICK_ANCHOR,
                anchor_id="target",
                delay_ms=500,
            )
        ],
    )

    playback_script(
        script,
        project_dir=workspace_tmp_path,
        screen_provider=screen_provider,
        input_controller=controller,
    )

    move_time = controller.events[0][1]
    click_time = controller.events[1][1]
    assert 0.2 <= click_time - move_time <= 0.45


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


def test_playback_can_branch_on_runtime_parameter(workspace_tmp_path: Path) -> None:
    controller = _FakeInputController()
    script = VisualScript(
        parameters=[
            RuntimeParameter(
                id="enable_boss",
                name="Enable Boss",
                type=PARAM_BOOL,
                default=False,
            )
        ],
        actions=[
            RecordedAction(type="press_key", key="b"),
            RecordedAction(type="press_key", key="n"),
        ],
        workflow={
            "entry": "start_main",
            "nodes": [
                {"id": "start_main", "node_kind": NODE_START},
                {
                    "id": "boss_condition",
                    "node_kind": NODE_CONDITION,
                    "source_type": "parameter",
                    "source_name": "enable_boss",
                    "operator": "truthy",
                },
                {"id": "boss_yes", "node_kind": NODE_ACTION, "action_index": 0},
                {"id": "boss_no", "node_kind": NODE_ACTION, "action_index": 1},
                {"id": "end_main", "node_kind": NODE_END},
            ],
            "edges": [
                {"source": "start_main", "target": "boss_condition", "kind": "next"},
                {"source": "boss_condition", "target": "boss_yes", "kind": "true"},
                {"source": "boss_condition", "target": "boss_no", "kind": "false"},
                {"source": "boss_yes", "target": "end_main", "kind": "success"},
                {"source": "boss_no", "target": "end_main", "kind": "success"},
            ],
        },
    )

    playback_script(
        script,
        project_dir=workspace_tmp_path,
        input_controller=controller,
        runtime_parameters={"enable_boss": True},
    )

    assert controller.pressed == ["b"]

    controller = _FakeInputController()
    playback_script(
        script,
        project_dir=workspace_tmp_path,
        input_controller=controller,
        runtime_parameters={"enable_boss": False},
    )

    assert controller.pressed == ["n"]


def test_playback_can_execute_subflow(workspace_tmp_path: Path) -> None:
    controller = _FakeInputController()
    script = VisualScript(
        actions=[
            RecordedAction(type="press_key", key="s"),
            RecordedAction(type="press_key", key="m"),
        ],
        subflows=[
            WorkflowSubflow(
                id="sub_supply",
                name="Supply Flow",
                workflow={
                    "entry": "sub_start",
                    "nodes": [
                        {"id": "sub_start", "node_kind": NODE_START},
                        {"id": "sub_action", "node_kind": NODE_ACTION, "action_index": 0},
                        {"id": "sub_end", "node_kind": NODE_END},
                    ],
                    "edges": [
                        {"source": "sub_start", "target": "sub_action", "kind": "next"},
                        {"source": "sub_action", "target": "sub_end", "kind": "success"},
                    ],
                },
            )
        ],
        workflow={
            "entry": "main_start",
            "nodes": [
                {"id": "main_start", "node_kind": NODE_START},
                {"id": "call_supply", "node_kind": NODE_SUBFLOW, "subflow_id": "sub_supply"},
                {"id": "main_action", "node_kind": NODE_ACTION, "action_index": 1},
                {"id": "main_end", "node_kind": NODE_END},
            ],
            "edges": [
                {"source": "main_start", "target": "call_supply", "kind": "next"},
                {"source": "call_supply", "target": "main_action", "kind": "success"},
                {"source": "main_action", "target": "main_end", "kind": "success"},
            ],
        },
    )

    playback_script(script, project_dir=workspace_tmp_path, input_controller=controller)

    assert controller.pressed == ["s", "m"]


def test_playback_can_set_variable_then_branch(workspace_tmp_path: Path) -> None:
    controller = _FakeInputController()
    script = VisualScript(
        parameters=[
            RuntimeParameter(
                id="preferred_item",
                name="Preferred Item",
                default="potion",
                type="string",
            )
        ],
        actions=[
            RecordedAction(type="press_key", key="p"),
            RecordedAction(type="press_key", key="e"),
        ],
        workflow={
            "entry": "main_start",
            "nodes": [
                {"id": "main_start", "node_kind": NODE_START},
                {
                    "id": "save_item",
                    "node_kind": NODE_SET_VARIABLE,
                    "variable_name": "selected_item",
                    "source_type": "parameter",
                    "source_name": "preferred_item",
                },
                {
                    "id": "item_check",
                    "node_kind": NODE_CONDITION,
                    "source_type": "variable",
                    "source_name": "selected_item",
                    "operator": "equals",
                    "value": "potion",
                },
                {"id": "use_potion", "node_kind": NODE_ACTION, "action_index": 0},
                {"id": "use_elixir", "node_kind": NODE_ACTION, "action_index": 1},
                {"id": "main_end", "node_kind": NODE_END},
            ],
            "edges": [
                {"source": "main_start", "target": "save_item", "kind": "next"},
                {"source": "save_item", "target": "item_check", "kind": "next"},
                {"source": "item_check", "target": "use_potion", "kind": "true"},
                {"source": "item_check", "target": "use_elixir", "kind": "false"},
                {"source": "use_potion", "target": "main_end", "kind": "success"},
                {"source": "use_elixir", "target": "main_end", "kind": "success"},
            ],
        },
    )

    playback_script(
        script,
        project_dir=workspace_tmp_path,
        input_controller=controller,
        runtime_parameters={"preferred_item": "elixir"},
    )

    assert controller.pressed == ["e"]


def test_playback_can_map_subflow_inputs_and_outputs(workspace_tmp_path: Path) -> None:
    controller = _FakeInputController()
    script = VisualScript(
        parameters=[
            RuntimeParameter(
                id="preferred_item",
                name="Preferred Item",
                default="potion",
                type="string",
            )
        ],
        actions=[
            RecordedAction(type="press_key", key="p"),
            RecordedAction(type="press_key", key="e"),
        ],
        subflows=[
            WorkflowSubflow(
                id="choose_item",
                name="Choose Item",
                workflow={
                    "entry": "sub_start",
                    "nodes": [
                        {"id": "sub_start", "node_kind": NODE_START},
                        {
                            "id": "save_item",
                            "node_kind": NODE_SET_VARIABLE,
                            "variable_name": "picked",
                            "source_type": "variable",
                            "source_name": "local_item",
                        },
                        {"id": "sub_end", "node_kind": NODE_END},
                    ],
                    "edges": [
                        {"source": "sub_start", "target": "save_item", "kind": "next"},
                        {"source": "save_item", "target": "sub_end", "kind": "next"},
                    ],
                },
                inputs=["local_item"],
                outputs=["picked"],
            )
        ],
        workflow={
            "entry": "main_start",
            "nodes": [
                {"id": "main_start", "node_kind": NODE_START},
                {
                    "id": "call_choose",
                    "node_kind": NODE_SUBFLOW,
                    "subflow_id": "choose_item",
                    "input_mapping": "local_item=preferred_item",
                    "output_mapping": "selected_item=picked",
                },
                {
                    "id": "is_potion",
                    "node_kind": NODE_CONDITION,
                    "source_type": "variable",
                    "source_name": "selected_item",
                    "operator": "equals",
                    "value": "potion",
                },
                {"id": "use_potion", "node_kind": NODE_ACTION, "action_index": 0},
                {"id": "use_elixir", "node_kind": NODE_ACTION, "action_index": 1},
                {"id": "main_end", "node_kind": NODE_END},
            ],
            "edges": [
                {"source": "main_start", "target": "call_choose", "kind": "next"},
                {"source": "call_choose", "target": "is_potion", "kind": "success"},
                {"source": "is_potion", "target": "use_potion", "kind": "true"},
                {"source": "is_potion", "target": "use_elixir", "kind": "false"},
                {"source": "use_potion", "target": "main_end", "kind": "success"},
                {"source": "use_elixir", "target": "main_end", "kind": "success"},
            ],
        },
    )

    playback_script(
        script,
        project_dir=workspace_tmp_path,
        input_controller=controller,
        runtime_parameters={"preferred_item": "elixir"},
    )

    assert controller.pressed == ["e"]


def test_playback_switch_node_chooses_matching_case(workspace_tmp_path: Path) -> None:
    controller = _FakeInputController()
    script = VisualScript(
        parameters=[
            RuntimeParameter(
                id="preferred_item",
                name="Preferred Item",
                default="potion",
                type="string",
            )
        ],
        actions=[
            RecordedAction(type="press_key", key="p"),
            RecordedAction(type="press_key", key="e"),
            RecordedAction(type="press_key", key="d"),
        ],
        workflow={
            "entry": "main_start",
            "nodes": [
                {"id": "main_start", "node_kind": NODE_START},
                {
                    "id": "item_switch",
                    "node_kind": NODE_SWITCH,
                    "source_type": "parameter",
                    "source_name": "preferred_item",
                    "case_1_value": "potion",
                    "case_2_value": "elixir",
                },
                {"id": "use_potion", "node_kind": NODE_ACTION, "action_index": 0},
                {"id": "use_elixir", "node_kind": NODE_ACTION, "action_index": 1},
                {"id": "default_item", "node_kind": NODE_ACTION, "action_index": 2},
                {"id": "main_end", "node_kind": NODE_END},
            ],
            "edges": [
                {"source": "main_start", "target": "item_switch", "kind": "next"},
                {"source": "item_switch", "target": "use_potion", "kind": "case_1"},
                {"source": "item_switch", "target": "use_elixir", "kind": "case_2"},
                {"source": "item_switch", "target": "default_item", "kind": "default"},
                {"source": "use_potion", "target": "main_end", "kind": "success"},
                {"source": "use_elixir", "target": "main_end", "kind": "success"},
                {"source": "default_item", "target": "main_end", "kind": "success"},
            ],
        },
    )

    playback_script(
        script,
        project_dir=workspace_tmp_path,
        input_controller=controller,
        runtime_parameters={"preferred_item": "elixir"},
    )

    assert controller.pressed == ["e"]


def test_playback_condition_supports_numeric_comparison(workspace_tmp_path: Path) -> None:
    controller = _FakeInputController()
    script = VisualScript(
        parameters=[
            RuntimeParameter(id="gold", name="Gold", default=0, type="number"),
        ],
        actions=[
            RecordedAction(type="press_key", key="b"),
            RecordedAction(type="press_key", key="s"),
        ],
        workflow={
            "entry": "main_start",
            "nodes": [
                {"id": "main_start", "node_kind": NODE_START},
                {
                    "id": "gold_check",
                    "node_kind": NODE_CONDITION,
                    "source_type": "parameter",
                    "source_name": "gold",
                    "operator": "greater_or_equal",
                    "value": "500",
                },
                {"id": "buy_item", "node_kind": NODE_ACTION, "action_index": 0},
                {"id": "skip_item", "node_kind": NODE_ACTION, "action_index": 1},
                {"id": "main_end", "node_kind": NODE_END},
            ],
            "edges": [
                {"source": "main_start", "target": "gold_check", "kind": "next"},
                {"source": "gold_check", "target": "buy_item", "kind": "true"},
                {"source": "gold_check", "target": "skip_item", "kind": "false"},
                {"source": "buy_item", "target": "main_end", "kind": "success"},
                {"source": "skip_item", "target": "main_end", "kind": "success"},
            ],
        },
    )

    playback_script(
        script,
        project_dir=workspace_tmp_path,
        input_controller=controller,
        runtime_parameters={"gold": 650},
    )

    assert controller.pressed == ["b"]


def test_validate_visual_script_detects_missing_image_anchor() -> None:
    script = VisualScript(
        workflow={
            "entry": "start_main",
            "nodes": [
                {"id": "start_main", "node_kind": NODE_START},
                {"id": "image_check", "node_kind": "image_condition", "anchor_id": "missing"},
                {"id": "end_main", "node_kind": NODE_END},
            ],
            "edges": [
                {"source": "start_main", "target": "image_check", "kind": "next"},
                {"source": "image_check", "target": "end_main", "kind": "found"},
            ],
        }
    )

    issues = validate_visual_script(script)

    assert any("missing anchor" in issue.lower() for issue in issues)


def test_validate_visual_script_detects_missing_post_check_anchor() -> None:
    script = VisualScript(
        actions=[
            RecordedAction(
                type=CLICK_ANCHOR,
                anchor_id="click",
                post_checks=[
                    {
                        "id": "success",
                        "name": "Success",
                        "anchor_id": "after_success",
                        "edge": "success",
                    }
                ],
            )
        ],
    )

    issues = validate_visual_script(script)

    assert any("post-check references missing anchor" in issue for issue in issues)


def test_dry_run_emits_anchor_events(workspace_tmp_path: Path) -> None:
    np = pytest.importorskip("numpy")
    cv2 = pytest.importorskip("cv2")
    anchors_dir = workspace_tmp_path / "anchors"
    anchors_dir.mkdir()
    template = np.zeros((16, 16, 3), dtype=np.uint8)
    template[:] = (10, 240, 90)
    cv2.rectangle(template, (4, 4), (11, 11), (255, 255, 255), -1)
    cv2.imwrite(str(anchors_dir / "sample.png"), template)
    screen = np.zeros((48, 48, 3), dtype=np.uint8)
    screen[20:36, 8:24] = template
    script = VisualScript(
        anchors=[
            VisualAnchor(
                id="sample",
                name="Sample",
                image_path="anchors/sample.png",
                crop_size=(16, 16),
                click_offset_ratio=(0.5, 0.5),
                match_method=MATCH_TEMPLATE,
                threshold=0.9,
            )
        ],
        actions=[RecordedAction(type=CLICK_ANCHOR, anchor_id="sample")],
    )
    events: list[dict[str, object]] = []

    results = dry_run_script(
        script,
        ScreenFrame(screen, origin=(10, 12)),
        project_dir=workspace_tmp_path,
        on_event=events.append,
    )

    assert results[0]["ok"] is True
    assert events
    anchor_events = [event for event in events if event["kind"] == "anchor_match"]
    assert anchor_events
    assert anchor_events[0]["ok"] is True


def test_dry_run_emits_workflow_node_events(workspace_tmp_path: Path) -> None:
    controller_events: list[dict[str, object]] = []
    script = VisualScript(
        actions=[RecordedAction(type="press_key", key="x")],
        workflow={
            "entry": "start_main",
            "nodes": [
                {"id": "start_main", "node_kind": NODE_START, "name": "Start"},
                {"id": "action_1", "node_kind": NODE_ACTION, "action_index": 0, "name": "Press X"},
                {"id": "end_main", "node_kind": NODE_END, "name": "End"},
            ],
            "edges": [
                {"source": "start_main", "target": "action_1", "kind": "next"},
                {"source": "action_1", "target": "end_main", "kind": "success"},
            ],
        },
    )

    dry_run_script(
        script,
        ScreenFrame(None, origin=(0, 0)),
        project_dir=workspace_tmp_path,
        on_event=controller_events.append,
    )

    workflow_events = [event for event in controller_events if event["kind"] == "workflow_node"]
    assert workflow_events
    assert workflow_events[0]["event"] == "enter"
    assert workflow_events[0]["node_id"] == "start_main"
