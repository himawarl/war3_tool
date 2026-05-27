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
    MATCH_OPENCV_TEMPLATE,
    MATCH_TEMPLATE,
    MOVE_ANCHOR,
    NODE_ACTION,
    NODE_ACTIVATE_WINDOW,
    NODE_CONDITION,
    NODE_END,
    NODE_LOOP,
    NODE_SET_VARIABLE,
    NODE_START,
    NODE_SUBFLOW,
    NODE_SWITCH,
    PARAM_BOOL,
    PARAM_IMAGE,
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
    action_label,
    build_linear_workflow,
    click_point_from_match,
    crop_around_point,
    crop_centered_around_point,
    dry_run_script,
    load_script,
    match_anchor_with_parent,
    match_opencv_template,
    match_orb,
    match_template,
    playback_script,
    point_in_regions,
    save_script,
    search_region_ratio_from_rect,
    search_region_ratio_to_rect,
    validate_visual_script,
    workflow_for_template_import,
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
                parent_search_padding=(10, 20, 30, 40),
                search_region_ratio=(0.1, 0.2, 0.3, 0.4),
                window_title="Warcraft III",
                window_class="War3Class",
                window_process="war3.exe",
            )
        ],
        actions=[
            RecordedAction(
                type=CLICK_ANCHOR,
                name="Create Room",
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
            ),
            RuntimeParameter(
                id="target_image",
                name="Target Image",
                type=PARAM_IMAGE,
                default="anchors/target.png",
            ),
        ],
        parameter_presets=[
            RuntimeParameterPreset(
                id="boss_on",
                name="Boss On",
                values={"enable_boss": True, "target_image": "anchors/target_alt.png"},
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
                    "window_title": "Boss Window",
                },
                window_handle=456,
                window_title="Subflow Window",
                window_class="SubflowClass",
                window_process="subflow.exe",
            )
        ],
        workflow={
            "nodes": [{"id": "action_1", "action_index": 0}],
            "edges": [],
            "window_handle": 123,
            "window_title": "Main Window",
            "window_class": "MainClass",
            "window_process": "main.exe",
            "parameters": [{"id": "flow_param", "name": "Flow Param", "type": PARAM_STRING}],
        },
    )

    path = save_script(script, workspace_tmp_path / "demo.war3vrec.json")
    loaded = load_script(path)

    assert loaded.anchors[0].name == "Start"
    assert loaded.anchors[0].crop_size == (96, 80)
    assert loaded.anchors[0].click_offset_ratio == (0.25, 0.75)
    assert loaded.anchors[0].parent_search_padding == (10, 20, 30, 40)
    assert loaded.anchors[0].search_region_ratio == (0.1, 0.2, 0.3, 0.4)
    assert loaded.anchors[0].window_title == "Warcraft III"
    assert loaded.anchors[0].window_class == "War3Class"
    assert loaded.anchors[0].window_process == "war3.exe"
    assert loaded.actions[0].type == CLICK_ANCHOR
    assert loaded.actions[0].name == "Create Room"
    assert action_label(loaded.actions[0], loaded.anchors, 0) == "1. Create Room (+1 post)"
    assert loaded.actions[0].timeout_policy == TIMEOUT_RETRY_STEP
    assert loaded.actions[0].timeout_target_index == 0
    assert loaded.actions[0].post_checks[0]["anchor_id"] == "a1"
    assert loaded.actions[0].move_offset_ratio == (0.4, 0.6)
    assert loaded.actions[0].fallback_screen_point == (320, 240)
    assert loaded.actions[0].fallback_window_ratio == (0.25, 0.75)
    assert loaded.actions[0].fallback_window_title == "Warcraft III"
    assert loaded.parameters[0].id == "enable_boss"
    assert loaded.parameters[1].type == PARAM_IMAGE
    assert loaded.parameters[1].default == "anchors/target.png"
    assert loaded.parameter_presets[0].values["target_image"] == "anchors/target_alt.png"
    assert loaded.parameter_presets[0].id == "boss_on"
    assert loaded.variables["selected_item"] == "potion"
    assert loaded.subflows[0].id == "boss_flow"
    assert loaded.subflows[0].window_handle == 456
    assert loaded.subflows[0].window_title == "Subflow Window"
    assert loaded.subflows[0].workflow["window_title"] == "Boss Window"
    assert loaded.workflow["nodes"][0]["id"] == "action_1"
    assert loaded.workflow["window_handle"] == 123
    assert loaded.workflow["window_title"] == "Main Window"
    assert any(parameter.id == "flow_param" for parameter in loaded.parameters)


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


def test_build_linear_workflow_groups_keyboard_actions_after_anchor() -> None:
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
    assert [node["name"] for node in action_nodes] == [
        "1. click_anchor: Confirm",
        "6. click_anchor: Next",
    ]


def test_build_linear_workflow_connects_action_nodes_with_success_edges() -> None:
    script = VisualScript(
        actions=[
            RecordedAction(type=KEY_DOWN, key="q"),
            RecordedAction(type=CLICK_ANCHOR, anchor_id="target"),
        ],
        anchors=[
            VisualAnchor(
                id="target",
                name="Target",
                image_path="anchors/target.png",
                crop_size=(10, 10),
                click_offset_ratio=(0.5, 0.5),
            )
        ],
    )

    workflow = build_linear_workflow(script)

    assert workflow["edges"] == [
        {"source": "start_main", "target": "action_1", "kind": "next"},
        {"source": "action_1", "target": "action_2", "kind": "success"},
        {"source": "action_2", "target": "end_main", "kind": "success"},
    ]


def test_build_linear_workflow_keeps_leading_keyboard_actions_visible() -> None:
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

    assert [node["action_indices"] for node in action_nodes] == [[0], [1], [2], [3]]
    assert [node["name"] for node in action_nodes] == [
        "1. keydown: q",
        "2. keyup: q",
        "3. keydown: w",
        "4. keyup: w",
    ]


def test_workflow_for_template_import_builds_nodes_for_blank_saved_workflow() -> None:
    script = VisualScript(
        anchors=[
            VisualAnchor(
                id="target",
                name="Target",
                image_path="anchors/target.png",
                crop_size=(10, 10),
                click_offset_ratio=(0.5, 0.5),
            )
        ],
        actions=[RecordedAction(type=CLICK_ANCHOR, anchor_id="target")],
        workflow={
            "entry": "start_main",
            "nodes": [
                {"id": "start_main", "node_kind": NODE_START, "name": "Start"},
                {"id": "end_main", "node_kind": NODE_END, "name": "End"},
            ],
            "edges": [{"source": "start_main", "target": "end_main", "kind": "next"}],
        },
    )

    workflow = workflow_for_template_import(script)

    action_nodes = [node for node in workflow["nodes"] if node.get("node_kind") == NODE_ACTION]
    assert [node["action_index"] for node in action_nodes] == [0]
    assert workflow["edges"][0] == {
        "source": "start_main",
        "target": "action_1",
        "kind": "next",
    }


def test_workflow_for_template_import_keeps_edited_action_workflow() -> None:
    edited_workflow = {
        "entry": "start_main",
        "nodes": [
            {"id": "start_main", "node_kind": NODE_START, "name": "Start"},
            {"id": "custom_action", "node_kind": NODE_ACTION, "action_index": 0},
            {"id": "end_main", "node_kind": NODE_END, "name": "End"},
        ],
        "edges": [
            {"source": "start_main", "target": "custom_action", "kind": "next"},
            {"source": "custom_action", "target": "end_main", "kind": "success"},
        ],
    }
    script = VisualScript(
        actions=[RecordedAction(type=KEYPRESS, key="q")],
        workflow=edited_workflow,
    )

    assert workflow_for_template_import(script) is edited_workflow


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


def test_opencv_template_matching_finds_scaled_target() -> None:
    np = pytest.importorskip("numpy")
    cv2 = pytest.importorskip("cv2")
    source = np.zeros((220, 260, 3), dtype=np.uint8)
    template = np.zeros((40, 52, 3), dtype=np.uint8)
    template[:] = (24, 92, 166)
    cv2.rectangle(template, (4, 4), (47, 35), (210, 180, 60), 2)
    cv2.circle(template, (17, 20), 7, (255, 255, 255), -1)
    cv2.line(template, (32, 8), (44, 32), (0, 0, 255), 2)
    scaled = cv2.resize(template, (65, 50), interpolation=cv2.INTER_AREA)
    source[80:130, 120:185] = scaled

    result = match_opencv_template(
        source,
        template,
        threshold=0.86,
        min_scale=1.25,
        max_scale=1.25,
    )

    assert result.found
    assert result.method == MATCH_OPENCV_TEMPLATE
    assert result.bbox == (120, 80, 65, 50)
    assert result.click_point == (152, 105)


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


def test_dry_run_resolves_child_anchor_near_parent_anchor(workspace_tmp_path: Path) -> None:
    np = pytest.importorskip("numpy")
    cv2 = pytest.importorskip("cv2")
    anchors_dir = workspace_tmp_path / "anchors"
    anchors_dir.mkdir()
    parent = np.zeros((48, 96, 3), dtype=np.uint8)
    parent[:] = (28, 34, 44)
    cv2.putText(parent, "Prompt", (8, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (240, 240, 240), 2)
    child = np.zeros((18, 52, 3), dtype=np.uint8)
    child[:] = (0, 120, 240)
    cv2.putText(child, "OK", (14, 14), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (255, 255, 255), 1)
    cv2.imwrite(str(anchors_dir / "parent.png"), parent)
    cv2.imwrite(str(anchors_dir / "child.png"), child)
    screen = np.zeros((220, 260, 3), dtype=np.uint8)
    screen[40:88, 70:166] = parent
    screen[130:148, 84:136] = child
    script = VisualScript(
        anchors=[
            VisualAnchor(
                id="parent",
                name="Parent",
                image_path="anchors/parent.png",
                crop_size=(96, 48),
                click_offset_ratio=(0.5, 0.5),
                match_method=MATCH_TEMPLATE,
                threshold=0.9,
            ),
            VisualAnchor(
                id="child",
                name="Child",
                image_path="anchors/child.png",
                crop_size=(52, 18),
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
    assert results[0]["click_point"] == (110, 139)


def test_search_region_ratio_scales_to_frame_size() -> None:
    ratio = search_region_ratio_from_rect((100, 50, 300, 200), (1000, 500))

    assert ratio == pytest.approx((0.1, 0.1, 0.3, 0.4))
    assert search_region_ratio_to_rect(ratio, (2000, 1000)) == (200, 100, 600, 400)


def test_anchor_search_region_limits_matching_area(workspace_tmp_path: Path) -> None:
    np = pytest.importorskip("numpy")
    cv2 = pytest.importorskip("cv2")
    anchors_dir = workspace_tmp_path / "anchors"
    anchors_dir.mkdir()
    template = np.zeros((20, 20, 3), dtype=np.uint8)
    template[:] = (20, 80, 140)
    cv2.rectangle(template, (4, 4), (15, 15), (220, 220, 30), 2)
    cv2.imwrite(str(anchors_dir / "target.png"), template)
    screen = np.zeros((100, 200, 3), dtype=np.uint8)
    screen[20:40, 20:40] = template
    screen[50:70, 150:170] = template
    anchor = VisualAnchor(
        id="target",
        name="target",
        image_path="anchors/target.png",
        crop_size=(20, 20),
        click_offset_ratio=(0.5, 0.5),
        search_region_ratio=search_region_ratio_from_rect((120, 40, 70, 50), (200, 100)),
    )

    match = match_anchor_with_parent(
        screen,
        anchor,
        {"target": anchor},
        project_dir=workspace_tmp_path,
    )

    assert match.found
    assert match.bbox == (150, 50, 20, 20)
    assert match.click_point == (160, 60)
    assert match.method == "region_opencv_template"


def test_workflow_window_context_limits_anchor_matching(
    workspace_tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    np = pytest.importorskip("numpy")
    cv2 = pytest.importorskip("cv2")
    anchors_dir = workspace_tmp_path / "anchors"
    anchors_dir.mkdir()
    template = np.zeros((18, 18, 3), dtype=np.uint8)
    template[:] = (20, 90, 150)
    cv2.circle(template, (9, 9), 5, (240, 240, 50), -1)
    cv2.imwrite(str(anchors_dir / "target.png"), template)
    full_screen = np.zeros((120, 120, 3), dtype=np.uint8)
    window_screen = np.zeros((80, 80, 3), dtype=np.uint8)
    window_screen[40:58, 30:48] = template
    window = WindowInfo(
        title="Warcraft III",
        class_name="War3Class",
        process_name="war3.exe",
        process_id=123,
        rect=(200, 100, 280, 180),
        handle=99,
    )
    monkeypatch.setattr(
        recorder_service,
        "find_window_for_workflow",
        lambda workflow: window if workflow.get("window_handle") == 99 else None,
    )
    monkeypatch.setattr(
        recorder_service,
        "capture_window",
        lambda _window: ScreenFrame(window_screen, origin=(200, 100)),
    )
    anchor = VisualAnchor(
        id="target",
        name="target",
        image_path="anchors/target.png",
        crop_size=(18, 18),
        click_offset_ratio=(0.5, 0.5),
        threshold=0.9,
        search_region_ratio=search_region_ratio_from_rect((20, 30, 40, 40), (80, 80)),
    )
    controller = _FakeInputController()
    script = VisualScript(
        anchors=[anchor],
        actions=[RecordedAction(type=MOVE_ANCHOR, anchor_id="target")],
        workflow={
            "entry": "start",
            "window_handle": 99,
            "nodes": [
                {"id": "start", "node_kind": NODE_START},
                {"id": "action", "node_kind": NODE_ACTION, "action_index": 0},
                {"id": "end", "node_kind": NODE_END},
            ],
            "edges": [
                {"source": "start", "target": "action", "kind": "next"},
                {"source": "action", "target": "end", "kind": "success"},
            ],
        },
        settings={"workflow_edited": True},
    )

    playback_script(
        script,
        project_dir=workspace_tmp_path,
        screen_provider=lambda: ScreenFrame(full_screen),
        input_controller=controller,
    )

    assert "move@(239, 149)" in controller.pressed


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


def test_playback_activate_window_node_uses_anchor_window(
    workspace_tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    activated = []
    anchor = VisualAnchor(
        id="war3_window",
        name="War3 Window",
        image_path="anchors/window.png",
        crop_size=(20, 20),
        click_offset_ratio=(0.5, 0.5),
        window_title="Warcraft III",
        window_class="War3Class",
        window_process="war3.exe",
    )
    script = VisualScript(
        anchors=[anchor],
        workflow={
            "entry": "start_main",
            "nodes": [
                {"id": "start_main", "node_kind": NODE_START},
                {
                    "id": "activate_window_1",
                    "node_kind": NODE_ACTIVATE_WINDOW,
                    "anchor_id": anchor.id,
                    "timeout_ms": 50,
                    "retry_ms": 1,
                },
                {"id": "end_main", "node_kind": NODE_END},
            ],
            "edges": [
                {"source": "start_main", "target": "activate_window_1", "kind": "next"},
                {"source": "activate_window_1", "target": "end_main", "kind": "next"},
            ],
        },
        settings={"workflow_edited": True},
    )

    def activate_window(window_anchor: VisualAnchor) -> WindowInfo:
        activated.append(window_anchor.id)
        return WindowInfo(
            title="Warcraft III",
            class_name="War3Class",
            process_name="war3.exe",
            process_id=123,
            rect=(10, 20, 300, 240),
        )

    monkeypatch.setattr(recorder_service, "activate_window_for_anchor", activate_window)

    playback_script(script, project_dir=workspace_tmp_path, input_controller=_FakeInputController())

    assert activated == [anchor.id]


def test_click_anchor_activates_anchor_window_before_click(
    workspace_tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    np = pytest.importorskip("numpy")
    cv2 = pytest.importorskip("cv2")
    anchors_dir = workspace_tmp_path / "anchors"
    anchors_dir.mkdir()
    template = np.zeros((24, 24, 3), dtype=np.uint8)
    template[:] = (30, 90, 180)
    cv2.circle(template, (12, 12), 6, (255, 255, 255), -1)
    cv2.imwrite(str(anchors_dir / "window_target.png"), template)
    screen = np.zeros((80, 80, 3), dtype=np.uint8)
    screen[20:44, 30:54] = template
    events: list[str] = []
    controller = _FakeInputController()
    original_click = controller.click

    def activate_window(window_anchor: VisualAnchor) -> WindowInfo:
        events.append(f"activate:{window_anchor.id}")
        return WindowInfo(
            title="Warcraft III",
            class_name="War3Class",
            process_name="war3.exe",
            process_id=123,
            rect=(10, 20, 300, 240),
        )

    def click(point: tuple[int, int], button: str = "left") -> None:
        events.append(f"click:{button}@{point}")
        original_click(point, button)

    monkeypatch.setattr(recorder_service, "activate_window_for_anchor", activate_window)
    monkeypatch.setattr(
        recorder_service,
        "capture_for_anchor",
        lambda _anchor, screen_provider: screen_provider(),
    )
    controller.click = click
    script = VisualScript(
        anchors=[
            VisualAnchor(
                id="window_target",
                name="Window Target",
                image_path="anchors/window_target.png",
                crop_size=(24, 24),
                click_offset_ratio=(0.5, 0.5),
                match_method=MATCH_TEMPLATE,
                threshold=0.9,
                window_title="Warcraft III",
                window_class="War3Class",
                window_process="war3.exe",
            )
        ],
        actions=[RecordedAction(type=CLICK_ANCHOR, anchor_id="window_target")],
    )

    playback_script(
        script,
        project_dir=workspace_tmp_path,
        screen_provider=lambda: ScreenFrame(screen, origin=(100, 200)),
        input_controller=controller,
    )

    assert events == ["activate:window_target", "click:left@(142, 232)"]
    assert controller.pressed == ["left@(142, 232)"]


def test_click_anchor_without_window_metadata_activates_window_at_click_point(
    workspace_tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    np = pytest.importorskip("numpy")
    cv2 = pytest.importorskip("cv2")
    anchors_dir = workspace_tmp_path / "anchors"
    anchors_dir.mkdir()
    template = np.zeros((24, 24, 3), dtype=np.uint8)
    template[:] = (90, 30, 180)
    cv2.circle(template, (12, 12), 6, (255, 255, 255), -1)
    cv2.imwrite(str(anchors_dir / "plain_target.png"), template)
    screen = np.zeros((80, 80, 3), dtype=np.uint8)
    screen[20:44, 30:54] = template
    events: list[str] = []
    logs: list[str] = []
    controller = _FakeInputController()
    original_click = controller.click

    def activate_point(point: tuple[int, int]) -> WindowInfo:
        events.append(f"activate_point:{point}")
        return WindowInfo(
            title="Warcraft III",
            class_name="War3Class",
            process_name="war3.exe",
            process_id=123,
            rect=(10, 20, 300, 240),
        )

    def click(point: tuple[int, int], button: str = "left") -> None:
        events.append(f"click:{button}@{point}")
        original_click(point, button)

    monkeypatch.setattr(recorder_service, "activate_window_at_point", activate_point)
    controller.click = click
    script = VisualScript(
        anchors=[
            VisualAnchor(
                id="plain_target",
                name="Plain Target",
                image_path="anchors/plain_target.png",
                crop_size=(24, 24),
                click_offset_ratio=(0.5, 0.5),
                match_method=MATCH_TEMPLATE,
                threshold=0.9,
            )
        ],
        actions=[RecordedAction(type=CLICK_ANCHOR, anchor_id="plain_target")],
    )

    playback_script(
        script,
        project_dir=workspace_tmp_path,
        screen_provider=lambda: ScreenFrame(screen, origin=(100, 200)),
        input_controller=controller,
        on_log=logs.append,
    )

    assert events == ["activate_point:(142, 232)", "click:left@(142, 232)"]
    assert controller.pressed == ["left@(142, 232)"]
    assert any(
        "found anchor 'Plain Target' (plain_target) at (142, 232)" in line for line in logs
    )
    assert any("click sent for anchor 'Plain Target' (plain_target)" in line for line in logs)


def test_validate_visual_script_detects_missing_activate_window_anchor() -> None:
    script = VisualScript(
        workflow={
            "entry": "start_main",
            "nodes": [
                {"id": "start_main", "node_kind": NODE_START},
                {
                    "id": "activate_window_1",
                    "node_kind": NODE_ACTIVATE_WINDOW,
                    "anchor_id": "missing",
                },
                {"id": "end_main", "node_kind": NODE_END},
            ],
            "edges": [
                {"source": "start_main", "target": "activate_window_1", "kind": "next"},
                {"source": "activate_window_1", "target": "end_main", "kind": "next"},
            ],
        },
    )

    issues = validate_visual_script(script)

    assert any("activate-window node" in issue for issue in issues)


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


def test_playback_action_node_repairs_group_missing_primary_click(
    workspace_tmp_path: Path,
) -> None:
    np = pytest.importorskip("numpy")
    cv2 = pytest.importorskip("cv2")
    anchors_dir = workspace_tmp_path / "anchors"
    anchors_dir.mkdir(exist_ok=True)
    template = np.zeros((24, 24, 3), dtype=np.uint8)
    template[:] = (20, 70, 180)
    cv2.rectangle(template, (4, 4), (19, 19), (255, 255, 255), 2)
    cv2.imwrite(str(anchors_dir / "input.png"), template)
    screen = np.zeros((80, 80, 3), dtype=np.uint8)
    screen[30:54, 30:54] = template
    controller = _FakeInputController()
    script = VisualScript(
        anchors=[
            VisualAnchor(
                id="input",
                name="Input",
                image_path="anchors/input.png",
                crop_size=(24, 24),
                click_offset_ratio=(0.5, 0.5),
                match_method=MATCH_TEMPLATE,
                threshold=0.9,
            )
        ],
        actions=[
            RecordedAction(type=CLICK_ANCHOR, anchor_id="input"),
            RecordedAction(type=KEY_DOWN, key="1"),
            RecordedAction(type=KEY_UP, key="1"),
        ],
        workflow={
            "entry": "start_main",
            "nodes": [
                {"id": "start_main", "node_kind": NODE_START},
                {
                    "id": "action_group",
                    "node_kind": NODE_ACTION,
                    "action_index": 0,
                    "action_indices": [1, 2],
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

    playback_script(
        script,
        project_dir=workspace_tmp_path,
        screen_provider=lambda: ScreenFrame(screen),
        input_controller=controller,
    )

    assert controller.pressed == ["left@(42, 42)", "down:1", "up:1"]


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

    logs: list[str] = []
    playback_script(
        script,
        project_dir=workspace_tmp_path,
        screen_provider=screen_provider,
        input_controller=controller,
        on_log=logs.append,
    )

    assert controller.pressed == ["left@(14, 14)", "s"]
    assert any("post-check matched 'After' (after)" in line for line in logs)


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

    logs: list[str] = []
    playback_script(
        script,
        project_dir=workspace_tmp_path,
        screen_provider=screen_provider,
        input_controller=controller,
        on_log=logs.append,
    )

    assert [item for item in controller.pressed if item.startswith("left@")] == [
        "left@(14, 14)",
        "left@(14, 14)",
    ]
    assert controller.pressed[-1] == "x"
    assert any("post-check missed 'After' (after)" in line for line in logs)
    assert any("no post-check matched: 'After' (after)" in line for line in logs)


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


def test_playback_image_condition_uses_not_found_branch(
    workspace_tmp_path: Path,
) -> None:
    np = pytest.importorskip("numpy")
    cv2 = pytest.importorskip("cv2")
    anchors_dir = workspace_tmp_path / "anchors"
    anchors_dir.mkdir()
    template = np.full((8, 8, 3), 255, dtype=np.uint8)
    cv2.imwrite(str(anchors_dir / "prompt.png"), template)
    screen = np.zeros((32, 32, 3), dtype=np.uint8)
    controller = _FakeInputController()
    script = VisualScript(
        anchors=[
            VisualAnchor(
                id="prompt",
                name="Prompt",
                image_path="anchors/prompt.png",
                crop_size=(8, 8),
                click_offset_ratio=(0.5, 0.5),
                match_method=MATCH_TEMPLATE,
                threshold=0.99,
            )
        ],
        actions=[
            RecordedAction(type="press_key", key="y"),
            RecordedAction(type="press_key", key="n"),
        ],
        workflow={
            "entry": "start_main",
            "nodes": [
                {"id": "start_main", "node_kind": NODE_START},
                {
                    "id": "check_prompt",
                    "node_kind": "image_condition",
                    "anchor_id": "prompt",
                    "timeout_ms": 1,
                    "retry_ms": 1,
                },
                {"id": "found_action", "node_kind": NODE_ACTION, "action_index": 0},
                {"id": "not_found_action", "node_kind": NODE_ACTION, "action_index": 1},
                {"id": "end_main", "node_kind": NODE_END},
            ],
            "edges": [
                {"source": "start_main", "target": "check_prompt", "kind": "next"},
                {"source": "check_prompt", "target": "found_action", "kind": "found"},
                {"source": "check_prompt", "target": "not_found_action", "kind": "not_found"},
                {"source": "found_action", "target": "end_main", "kind": "success"},
                {"source": "not_found_action", "target": "end_main", "kind": "success"},
            ],
        },
    )

    playback_script(
        script,
        project_dir=workspace_tmp_path,
        screen_provider=lambda: ScreenFrame(screen),
        input_controller=controller,
    )

    assert controller.pressed == ["n"]


def test_playback_image_condition_requires_parent_before_child(
    workspace_tmp_path: Path,
) -> None:
    np = pytest.importorskip("numpy")
    cv2 = pytest.importorskip("cv2")
    anchors_dir = workspace_tmp_path / "anchors"
    anchors_dir.mkdir()
    parent_template = np.full((10, 10, 3), (0, 0, 255), dtype=np.uint8)
    child_template = np.full((8, 8, 3), (255, 0, 0), dtype=np.uint8)
    cv2.imwrite(str(anchors_dir / "parent.png"), parent_template)
    cv2.imwrite(str(anchors_dir / "child.png"), child_template)
    screen = np.zeros((32, 32, 3), dtype=np.uint8)
    screen[12:20, 14:22] = child_template
    controller = _FakeInputController()
    logs: list[str] = []
    script = VisualScript(
        anchors=[
            VisualAnchor(
                id="parent",
                name="Parent",
                image_path="anchors/parent.png",
                crop_size=(10, 10),
                click_offset_ratio=(0.5, 0.5),
                match_method=MATCH_TEMPLATE,
                threshold=0.99,
            ),
            VisualAnchor(
                id="child",
                name="Child",
                image_path="anchors/child.png",
                crop_size=(8, 8),
                click_offset_ratio=(0.5, 0.5),
                match_method=MATCH_TEMPLATE,
                threshold=0.99,
                parent_anchor_id="parent",
            ),
        ],
        actions=[
            RecordedAction(type="press_key", key="y"),
            RecordedAction(type="press_key", key="n"),
        ],
        workflow={
            "entry": "start_main",
            "nodes": [
                {"id": "start_main", "node_kind": NODE_START},
                {
                    "id": "check_prompt",
                    "node_kind": "image_condition",
                    "name": "Check Prompt",
                    "anchor_id": "child",
                    "timeout_ms": 1,
                    "retry_ms": 1,
                },
                {"id": "found_action", "node_kind": NODE_ACTION, "action_index": 0},
                {"id": "not_found_action", "node_kind": NODE_ACTION, "action_index": 1},
                {"id": "end_main", "node_kind": NODE_END},
            ],
            "edges": [
                {"source": "start_main", "target": "check_prompt", "kind": "next"},
                {"source": "check_prompt", "target": "found_action", "kind": "found"},
                {"source": "check_prompt", "target": "not_found_action", "kind": "not_found"},
                {"source": "found_action", "target": "end_main", "kind": "success"},
                {"source": "not_found_action", "target": "end_main", "kind": "success"},
            ],
        },
    )

    playback_script(
        script,
        project_dir=workspace_tmp_path,
        screen_provider=lambda: ScreenFrame(screen),
        input_controller=controller,
        on_log=logs.append,
    )

    assert controller.pressed == ["n"]
    assert any("Parent anchor not found" in line for line in logs)


def test_parent_search_padding_can_extend_child_search_rect(
    workspace_tmp_path: Path,
) -> None:
    np = pytest.importorskip("numpy")
    cv2 = pytest.importorskip("cv2")
    anchors_dir = workspace_tmp_path / "anchors"
    anchors_dir.mkdir()
    parent_template = np.zeros((12, 12, 3), dtype=np.uint8)
    cv2.line(parent_template, (0, 0), (11, 11), (255, 255, 255), 2)
    cv2.line(parent_template, (0, 11), (11, 0), (0, 255, 0), 2)
    child_template = np.zeros((8, 8, 3), dtype=np.uint8)
    cv2.rectangle(child_template, (1, 1), (6, 6), (0, 0, 255), 2)
    cv2.circle(child_template, (4, 4), 2, (255, 255, 0), -1)
    cv2.imwrite(str(anchors_dir / "parent.png"), parent_template)
    cv2.imwrite(str(anchors_dir / "child.png"), child_template)
    screen = np.zeros((420, 80, 3), dtype=np.uint8)
    screen[10:22, 10:22] = parent_template
    screen[320:328, 10:18] = child_template
    parent = VisualAnchor(
        id="parent",
        name="Parent",
        image_path="anchors/parent.png",
        crop_size=(12, 12),
        click_offset_ratio=(0.5, 0.5),
        match_method=MATCH_TEMPLATE,
        threshold=0.99,
    )
    child = VisualAnchor(
        id="child",
        name="Child",
        image_path="anchors/child.png",
        crop_size=(8, 8),
        click_offset_ratio=(0.5, 0.5),
        match_method=MATCH_TEMPLATE,
        threshold=0.99,
        parent_anchor_id="parent",
    )
    anchors = {"parent": parent, "child": child}

    default_match = match_anchor_with_parent(
        screen,
        child,
        anchors,
        project_dir=workspace_tmp_path,
    )
    child.parent_search_padding = (0, 0, 0, 360)
    padded_match = match_anchor_with_parent(
        screen,
        child,
        anchors,
        project_dir=workspace_tmp_path,
    )

    assert not default_match.found
    assert padded_match.found
    assert padded_match.click_point == (14, 324)


def test_playback_can_branch_on_condition_expression(workspace_tmp_path: Path) -> None:
    controller = _FakeInputController()
    script = VisualScript(
        parameters=[
            RuntimeParameter(
                id="是否开启万界楼",
                name="是否开启万界楼",
                type=PARAM_BOOL,
                default=False,
            ),
            RuntimeParameter(id="level", name="level", type="number", default=0),
        ],
        actions=[
            RecordedAction(type="press_key", key="y"),
            RecordedAction(type="press_key", key="n"),
        ],
        workflow={
            "entry": "start_main",
            "nodes": [
                {"id": "start_main", "node_kind": NODE_START},
                {
                    "id": "wjl_condition",
                    "node_kind": NODE_CONDITION,
                    "condition_expression": "是否开启万界楼 and level >= 3",
                },
                {"id": "yes", "node_kind": NODE_ACTION, "action_index": 0},
                {"id": "no", "node_kind": NODE_ACTION, "action_index": 1},
                {"id": "end_main", "node_kind": NODE_END},
            ],
            "edges": [
                {"source": "start_main", "target": "wjl_condition", "kind": "next"},
                {"source": "wjl_condition", "target": "yes", "kind": "true"},
                {"source": "wjl_condition", "target": "no", "kind": "false"},
                {"source": "yes", "target": "end_main", "kind": "success"},
                {"source": "no", "target": "end_main", "kind": "success"},
            ],
        },
    )

    playback_script(
        script,
        project_dir=workspace_tmp_path,
        input_controller=controller,
        runtime_parameters={"是否开启万界楼": True, "level": 4},
    )

    assert controller.pressed == ["y"]


def test_playback_can_branch_on_multiple_conditions(workspace_tmp_path: Path) -> None:
    controller = _FakeInputController()
    script = VisualScript(
        parameters=[
            RuntimeParameter(id="enable_wjl", name="enable_wjl", type=PARAM_BOOL, default=False),
            RuntimeParameter(id="vip", name="vip", type=PARAM_BOOL, default=False),
        ],
        actions=[
            RecordedAction(type="press_key", key="y"),
            RecordedAction(type="press_key", key="n"),
        ],
        workflow={
            "entry": "start_main",
            "nodes": [
                {"id": "start_main", "node_kind": NODE_START},
                {
                    "id": "wjl_condition",
                    "node_kind": NODE_CONDITION,
                    "conditions": [
                        {
                            "source_type": "parameter",
                            "source_name": "enable_wjl",
                            "operator": "truthy",
                        },
                        {
                            "join": "or",
                            "source_type": "parameter",
                            "source_name": "vip",
                            "operator": "truthy",
                        },
                    ],
                },
                {"id": "yes", "node_kind": NODE_ACTION, "action_index": 0},
                {"id": "no", "node_kind": NODE_ACTION, "action_index": 1},
                {"id": "end_main", "node_kind": NODE_END},
            ],
            "edges": [
                {"source": "start_main", "target": "wjl_condition", "kind": "next"},
                {"source": "wjl_condition", "target": "yes", "kind": "true"},
                {"source": "wjl_condition", "target": "no", "kind": "false"},
                {"source": "yes", "target": "end_main", "kind": "success"},
                {"source": "no", "target": "end_main", "kind": "success"},
            ],
        },
    )

    playback_script(
        script,
        project_dir=workspace_tmp_path,
        input_controller=controller,
        runtime_parameters={"enable_wjl": False, "vip": True},
    )

    assert controller.pressed == ["y"]


def test_playback_loop_runs_fixed_count(workspace_tmp_path: Path) -> None:
    controller = _FakeInputController()
    script = VisualScript(
        actions=[RecordedAction(type="press_key", key="x")],
        workflow={
            "entry": "start_main",
            "nodes": [
                {"id": "start_main", "node_kind": NODE_START},
                {"id": "loop_three", "node_kind": NODE_LOOP, "loop_count": 3},
                {"id": "press_x", "node_kind": NODE_ACTION, "action_index": 0},
                {"id": "end_main", "node_kind": NODE_END},
            ],
            "edges": [
                {"source": "start_main", "target": "loop_three", "kind": "next"},
                {"source": "loop_three", "target": "press_x", "kind": "true"},
                {"source": "press_x", "target": "loop_three", "kind": "success"},
                {"source": "loop_three", "target": "end_main", "kind": "done"},
            ],
        },
    )

    playback_script(
        script,
        project_dir=workspace_tmp_path,
        input_controller=controller,
    )

    assert controller.pressed == ["x", "x", "x"]


def test_playback_loop_runs_nested_body_fixed_count(workspace_tmp_path: Path) -> None:
    controller = _FakeInputController()
    script = VisualScript(
        actions=[RecordedAction(type="press_key", key="x")],
        subflows=[
            WorkflowSubflow(
                id="loop_body",
                name="Loop Body",
                workflow={
                    "entry": "body_start",
                    "nodes": [
                        {"id": "body_start", "node_kind": NODE_START},
                        {"id": "press_x", "node_kind": NODE_ACTION, "action_index": 0},
                        {"id": "body_end", "node_kind": NODE_END},
                    ],
                    "edges": [
                        {"source": "body_start", "target": "press_x", "kind": "next"},
                        {"source": "press_x", "target": "body_end", "kind": "success"},
                    ],
                },
            )
        ],
        workflow={
            "entry": "start_main",
            "nodes": [
                {"id": "start_main", "node_kind": NODE_START},
                {
                    "id": "loop_three",
                    "node_kind": NODE_LOOP,
                    "loop_count": 3,
                    "loop_body_id": "loop_body",
                },
                {"id": "end_main", "node_kind": NODE_END},
            ],
            "edges": [
                {"source": "start_main", "target": "loop_three", "kind": "next"},
                {"source": "loop_three", "target": "end_main", "kind": "done"},
            ],
        },
    )

    playback_script(
        script,
        project_dir=workspace_tmp_path,
        input_controller=controller,
    )

    assert controller.pressed == ["x", "x", "x"]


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


def test_playback_can_use_node_parameter_source_alias(workspace_tmp_path: Path) -> None:
    controller = _FakeInputController()
    script = VisualScript(
        variables={"preferred_item": "potion"},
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
                    "source_type": "node_parameter",
                    "source_name": "preferred_item",
                },
                {
                    "id": "item_check",
                    "node_kind": NODE_CONDITION,
                    "source_type": "node_parameter",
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

    playback_script(script, project_dir=workspace_tmp_path, input_controller=controller)

    assert controller.pressed == ["p"]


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
