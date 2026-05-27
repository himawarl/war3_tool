from __future__ import annotations

import ast
import json
import queue
import random
import shutil
import sys
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SCRIPT_VERSION = "2.0"
DEFAULT_CROP_SIZE = 96
DEFAULT_THRESHOLD = 0.82
DEFAULT_TIMEOUT_MS = 2000
DEFAULT_RETRY_MS = 100
HOVER_VERIFY_DELAY_MS = 120
INSERT_MOVE_CROP_MULTIPLIER = 4
MOVE_ANCHOR_LOW_CONFIDENCE_THRESHOLD = 0.5
DEFAULT_SETTINGS = {
    "stop_hotkey": "esc",
    "default_timeout_ms": DEFAULT_TIMEOUT_MS,
    "default_retry_ms": DEFAULT_RETRY_MS,
    "allow_coordinate_fallback": True,
    "workflow_edited": False,
    "recorded_subflow_ranges": [],
}
WORKFLOW_WINDOW_KEYS = (
    "window_handle",
    "window_title",
    "window_class",
    "window_process",
)

CLICK_ANCHOR = "click_anchor"
PRESS_KEY = "press_key"
KEYPRESS = "keypress"
KEY_DOWN = "keydown"
KEY_UP = "keyup"
HOTKEY = "hotkey"
MOVE_ANCHOR = "move_anchor"
WAIT = "wait"
WAIT_IMAGE = "wait_image"
SCROLL = "scroll"
RECORDED_SUBFLOW_RANGES = "recorded_subflow_ranges"

TIMEOUT_NEXT = "next"
TIMEOUT_STOP = "stop"
TIMEOUT_RETRY_STEP = "retry_step"
TIMEOUT_POLICIES = {TIMEOUT_NEXT, TIMEOUT_STOP, TIMEOUT_RETRY_STEP}

EDGE_SUCCESS = "success"
EDGE_TIMEOUT = "timeout"
EDGE_NEXT = "next"
EDGE_TRUE = "true"
EDGE_FALSE = "false"
EDGE_FOUND = "found"
EDGE_NOT_FOUND = "not_found"
EDGE_DONE = "done"
EDGE_POST_UNMATCHED = "post_unmatched"

MATCH_TEMPLATE = "template"
MATCH_ORB = "orb"
MATCH_TEMPLATE_ORB = "template_orb"
MATCH_OPENCV_TEMPLATE = "opencv_template"
MATCH_METHODS = (MATCH_OPENCV_TEMPLATE, MATCH_TEMPLATE, MATCH_TEMPLATE_ORB, MATCH_ORB)
DEFAULT_MATCH_METHOD = MATCH_OPENCV_TEMPLATE

NODE_START = "start"
NODE_END = "end"
NODE_ACTION = "action"
NODE_CONDITION = "condition"
NODE_IMAGE_CONDITION = "image_condition"
NODE_ACTIVATE_WINDOW = "activate_window"
NODE_WAIT = "wait"
NODE_SUBFLOW = "subflow"
NODE_SET_VARIABLE = "set_variable"
NODE_LOOP = "loop"
NODE_MERGE = "merge"
NODE_SWITCH = "switch"

PARAM_BOOL = "bool"
PARAM_STRING = "string"
PARAM_NUMBER = "number"
PARAM_IMAGE = "image"
MODIFIER_KEYS = {"ctrl", "alt", "shift", "cmd", "win", "super"}


class OptionalDependencyError(RuntimeError):
    """Raised when an optional runtime dependency is required but missing."""


class PlaybackStoppedError(RuntimeError):
    """Raised when playback is stopped by the user."""


class PlaybackError(RuntimeError):
    """Raised when a playback action cannot be completed safely."""


class PlaybackTimeoutError(PlaybackError):
    """Raised when a workflow step times out while waiting for a condition."""

    def __init__(
        self,
        message: str,
        *,
        frame: ScreenFrame | None = None,
        match: MatchResult | None = None,
        anchor_id: str | None = None,
        anchor_name: str | None = None,
    ) -> None:
        super().__init__(message)
        self.frame = frame
        self.match = match
        self.anchor_id = anchor_id
        self.anchor_name = anchor_name


@dataclass(frozen=True, slots=True)
class ScreenFrame:
    image: Any
    origin: tuple[int, int] = (0, 0)


@dataclass(frozen=True, slots=True)
class MatchResult:
    found: bool
    confidence: float
    bbox: tuple[int, int, int, int] | None = None
    click_point: tuple[int, int] | None = None
    method: str = MATCH_TEMPLATE
    message: str = ""

    @property
    def absolute_click_point(self) -> tuple[int, int] | None:
        return self.click_point


@dataclass(frozen=True, slots=True)
class WindowInfo:
    title: str
    class_name: str
    process_name: str
    process_id: int
    rect: tuple[int, int, int, int]
    handle: int = 0


@dataclass(slots=True)
class VisualAnchor:
    id: str
    name: str
    image_path: str
    crop_size: tuple[int, int]
    click_offset_ratio: tuple[float, float]
    match_method: str = DEFAULT_MATCH_METHOD
    threshold: float = DEFAULT_THRESHOLD
    parent_anchor_id: str | None = None
    parent_search_padding: tuple[int, int, int, int] | None = None
    search_region_ratio: tuple[float, float, float, float] | None = None
    window_title: str = ""
    window_class: str = ""
    window_process: str = ""

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["crop_size"] = list(self.crop_size)
        data["click_offset_ratio"] = list(self.click_offset_ratio)
        if self.parent_anchor_id is None:
            data.pop("parent_anchor_id", None)
        if self.parent_search_padding is None:
            data.pop("parent_search_padding", None)
        if self.search_region_ratio is None:
            data.pop("search_region_ratio", None)
        else:
            data["search_region_ratio"] = list(self.search_region_ratio)
        for key in ("window_title", "window_class", "window_process"):
            if not data.get(key):
                data.pop(key, None)
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> VisualAnchor:
        return cls(
            id=str(data["id"]),
            name=str(data.get("name") or data["id"]),
            image_path=str(data["image_path"]),
            crop_size=_pair(data.get("crop_size"), (DEFAULT_CROP_SIZE, DEFAULT_CROP_SIZE)),
            click_offset_ratio=_float_pair(data.get("click_offset_ratio"), (0.5, 0.5)),
            match_method=str(data.get("match_method") or DEFAULT_MATCH_METHOD),
            threshold=float(data.get("threshold", DEFAULT_THRESHOLD)),
            parent_anchor_id=data.get("parent_anchor_id"),
            parent_search_padding=_optional_int_quad(data.get("parent_search_padding")),
            search_region_ratio=_optional_float_quad(data.get("search_region_ratio")),
            window_title=str(data.get("window_title") or ""),
            window_class=str(data.get("window_class") or ""),
            window_process=str(data.get("window_process") or ""),
        )


@dataclass(slots=True)
class RecordedAction:
    type: str
    name: str = ""
    delay_ms: int = 0
    timeout_ms: int = DEFAULT_TIMEOUT_MS
    retry_ms: int = DEFAULT_RETRY_MS
    timeout_policy: str = TIMEOUT_NEXT
    timeout_target_index: int | None = None
    anchor_id: str | None = None
    button: str | None = None
    key: str | None = None
    keys: list[str] = field(default_factory=list)
    post_checks: list[dict[str, Any]] = field(default_factory=list)
    amount: int | None = None
    move_offset_ratio: tuple[float, float] | None = None
    fallback_screen_point: tuple[int, int] | None = None
    fallback_window_ratio: tuple[float, float] | None = None
    fallback_window_title: str = ""
    fallback_window_class: str = ""
    fallback_window_process: str = ""

    def to_dict(self) -> dict[str, Any]:
        data = {}
        for key, value in asdict(self).items():
            if value is None or value == []:
                continue
            if key == "delay_ms" and value == 0:
                continue
            if (
                key in {"move_offset_ratio", "fallback_screen_point", "fallback_window_ratio"}
                and value is not None
            ):
                data[key] = list(value)
                continue
            if key.startswith("fallback_window_") and value == "":
                continue
            data[key] = value
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RecordedAction:
        return cls(
            type=str(data["type"]),
            name=str(data.get("name") or ""),
            delay_ms=int(data.get("delay_ms", 0)),
            timeout_ms=int(data.get("timeout_ms", DEFAULT_TIMEOUT_MS)),
            retry_ms=int(data.get("retry_ms", DEFAULT_RETRY_MS)),
            timeout_policy=_normalize_timeout_policy(data.get("timeout_policy")),
            timeout_target_index=_optional_int(data.get("timeout_target_index")),
            anchor_id=data.get("anchor_id"),
            button=data.get("button"),
            key=data.get("key"),
            keys=list(data.get("keys", [])),
            post_checks=[
                dict(item) for item in data.get("post_checks", []) if isinstance(item, dict)
            ],
            amount=data.get("amount"),
            move_offset_ratio=_optional_float_pair(data.get("move_offset_ratio")),
            fallback_screen_point=_optional_int_pair(data.get("fallback_screen_point")),
            fallback_window_ratio=_optional_float_pair(data.get("fallback_window_ratio")),
            fallback_window_title=str(data.get("fallback_window_title") or ""),
            fallback_window_class=str(data.get("fallback_window_class") or ""),
            fallback_window_process=str(data.get("fallback_window_process") or ""),
        )


@dataclass(slots=True)
class RuntimeParameter:
    id: str
    name: str
    type: str = PARAM_BOOL
    default: Any = False
    description: str = ""
    options: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "type": self.type,
            "default": self.default,
            "description": self.description,
            "options": self.options,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RuntimeParameter:
        return cls(
            id=str(data["id"]),
            name=str(data.get("name") or data["id"]),
            type=_normalize_parameter_type(data.get("type")),
            default=data.get("default"),
            description=str(data.get("description") or ""),
            options=[str(item) for item in data.get("options", [])],
        )


@dataclass(slots=True)
class WorkflowSubflow:
    id: str
    name: str
    workflow: dict[str, Any]
    inputs: list[str] = field(default_factory=list)
    outputs: list[str] = field(default_factory=list)
    window_handle: int = 0
    window_title: str = ""
    window_class: str = ""
    window_process: str = ""

    def to_dict(self) -> dict[str, Any]:
        data = {
            "id": self.id,
            "name": self.name,
            "workflow": self.workflow,
            "inputs": self.inputs,
            "outputs": self.outputs,
        }
        if self.window_handle > 0:
            data["window_handle"] = self.window_handle
        for key in ("window_title", "window_class", "window_process"):
            value = getattr(self, key)
            if value:
                data[key] = value
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> WorkflowSubflow:
        return cls(
            id=str(data["id"]),
            name=str(data.get("name") or data["id"]),
            workflow=_normalize_workflow(data.get("workflow")),
            inputs=[str(item) for item in data.get("inputs", [])],
            outputs=[str(item) for item in data.get("outputs", [])],
            window_handle=max(0, int(data.get("window_handle") or data.get("hwnd") or 0)),
            window_title=str(data.get("window_title") or ""),
            window_class=str(data.get("window_class") or ""),
            window_process=str(data.get("window_process") or ""),
        )


@dataclass(slots=True)
class RuntimeParameterPreset:
    id: str
    name: str
    values: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "name": self.name, "values": self.values}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RuntimeParameterPreset:
        return cls(
            id=str(data["id"]),
            name=str(data.get("name") or data["id"]),
            values=dict(data.get("values", {})),
        )


@dataclass(slots=True)
class VisualScript:
    version: str = SCRIPT_VERSION
    created_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())
    anchors: list[VisualAnchor] = field(default_factory=list)
    actions: list[RecordedAction] = field(default_factory=list)
    parameters: list[RuntimeParameter] = field(default_factory=list)
    parameter_presets: list[RuntimeParameterPreset] = field(default_factory=list)
    variables: dict[str, Any] = field(default_factory=dict)
    subflows: list[WorkflowSubflow] = field(default_factory=list)
    workflow: dict[str, Any] = field(
        default_factory=lambda: {"entry": "", "nodes": [], "edges": []}
    )
    settings: dict[str, Any] = field(default_factory=lambda: dict(DEFAULT_SETTINGS))

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "created_at": self.created_at,
            "anchors": [anchor.to_dict() for anchor in self.anchors],
            "actions": [action.to_dict() for action in self.actions],
            "parameters": [parameter.to_dict() for parameter in self.parameters],
            "parameter_presets": [preset.to_dict() for preset in self.parameter_presets],
            "variables": self.variables,
            "subflows": [subflow.to_dict() for subflow in self.subflows],
            "workflow": self.workflow,
            "settings": self.settings,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> VisualScript:
        settings = dict(DEFAULT_SETTINGS)
        settings.update(data.get("settings", {}))
        return cls(
            version=str(data.get("version") or SCRIPT_VERSION),
            created_at=str(data.get("created_at") or datetime.now(UTC).isoformat()),
            anchors=[VisualAnchor.from_dict(item) for item in data.get("anchors", [])],
            actions=[RecordedAction.from_dict(item) for item in data.get("actions", [])],
            parameters=[RuntimeParameter.from_dict(item) for item in data.get("parameters", [])],
            parameter_presets=[
                RuntimeParameterPreset.from_dict(item) for item in data.get("parameter_presets", [])
            ],
            variables=dict(data.get("variables", {})),
            subflows=[WorkflowSubflow.from_dict(item) for item in data.get("subflows", [])],
            workflow=_normalize_workflow(data.get("workflow")),
            settings=settings,
        )


def save_script(script: VisualScript, path: str | Path) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(script.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    return target


def load_script(path: str | Path) -> VisualScript:
    script = VisualScript.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))
    sync_workflow_parameters(script)
    return script


def sync_workflow_parameters(script: VisualScript) -> None:
    existing_ids = {parameter.id for parameter in script.parameters}
    for parameter in _iter_workflow_parameters(script):
        if parameter.id in existing_ids:
            continue
        script.parameters.append(parameter)
        existing_ids.add(parameter.id)


def _iter_workflow_parameters(script: VisualScript) -> list[RuntimeParameter]:
    parameters: list[RuntimeParameter] = []
    workflows = [script.workflow, *(subflow.workflow for subflow in script.subflows)]
    for workflow in workflows:
        parameters.extend(_top_level_workflow_parameters(workflow))
        for node in workflow.get("nodes", []):
            parameter = _parameter_from_workflow_node(node)
            if parameter is not None:
                parameters.append(parameter)
    return parameters


def _top_level_workflow_parameters(workflow: dict[str, Any]) -> list[RuntimeParameter]:
    parameters: list[RuntimeParameter] = []
    for item in workflow.get("parameters", []):
        if isinstance(item, dict) and item.get("id"):
            parameters.append(RuntimeParameter.from_dict(item))
        elif isinstance(item, str) and item:
            parameters.append(_default_workflow_parameter(item))
    return parameters


def _parameter_from_workflow_node(node: dict[str, Any]) -> RuntimeParameter | None:
    source_type = str(node.get("source_type") or "")
    if source_type != "parameter":
        return None
    parameter_id = str(node.get("source_name") or node.get("parameter_id") or "").strip()
    if not parameter_id:
        return None
    node_kind = _workflow_node_kind(node)
    if node_kind == NODE_CONDITION:
        operator = str(node.get("operator") or "truthy")
        if operator in {"truthy", "falsy"}:
            return RuntimeParameter(
                id=parameter_id,
                name=parameter_id,
                type=PARAM_BOOL,
                default=False,
            )
        if operator in {"greater_than", "less_than", "greater_or_equal", "less_or_equal"}:
            return RuntimeParameter(
                id=parameter_id,
                name=parameter_id,
                type=PARAM_NUMBER,
                default=0,
            )
    return _default_workflow_parameter(parameter_id)


def _default_workflow_parameter(parameter_id: str) -> RuntimeParameter:
    return RuntimeParameter(
        id=parameter_id,
        name=parameter_id,
        type=PARAM_STRING,
        default="",
    )


def has_admin_privileges() -> bool:
    if sys.platform != "win32":
        return True
    try:
        import ctypes

        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


class _ExecutionArtifacts:
    def __init__(self, project_dir: str | Path | None, run_kind: str) -> None:
        self.run_dir: Path | None = None
        self.log_path: Path | None = None
        self.events_path: Path | None = None
        self._log_lines: list[str] = []
        self._events: list[dict[str, Any]] = []
        if project_dir is None:
            return
        base_dir = Path(project_dir) / ".playback_runs"
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        self.run_dir = base_dir / f"{run_kind}_{stamp}_{uuid.uuid4().hex[:6]}"
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.log_path = self.run_dir / "execution.log"
        self.events_path = self.run_dir / "events.json"

    def add_log(self, message: str) -> None:
        timestamp = datetime.now().strftime("%H:%M:%S")
        self._log_lines.append(f"[{timestamp}] {message}")

    def add_event(self, event: dict[str, Any]) -> None:
        self._events.append(dict(event))

    def save_failure_image(self, name: str, frame: ScreenFrame | None) -> Path | None:
        if self.run_dir is None or frame is None:
            return None
        cv2 = _require_cv2()
        image_path = self.run_dir / f"{_safe_file_stem(name)}.png"
        if cv2.imwrite(str(image_path), frame.image):
            return image_path
        return None

    def finalize(self) -> None:
        if self.log_path is not None:
            self.log_path.write_text("\n".join(self._log_lines), encoding="utf-8")
        if self.events_path is not None:
            self.events_path.write_text(
                json.dumps(self._events, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )


def build_linear_workflow(
    script: VisualScript,
    *,
    include_recorded_subflows: bool = True,
) -> dict[str, Any]:
    return _build_action_workflow(
        script,
        list(range(len(script.actions))),
        start_node_id="start_main",
        end_node_id="end_main",
        include_recorded_subflows=include_recorded_subflows,
    )


def workflow_for_template_import(script: VisualScript) -> dict[str, Any]:
    workflow = script.workflow
    if _workflow_has_valid_action_node(workflow, len(script.actions)):
        return workflow
    if script.actions:
        return build_linear_workflow(script, include_recorded_subflows=False)
    if workflow.get("nodes"):
        return workflow
    return build_linear_workflow(script, include_recorded_subflows=False)


def _workflow_has_valid_action_node(workflow: dict[str, Any], action_count: int) -> bool:
    for node in workflow.get("nodes", []):
        for action_index in _action_indices_for_node(node):
            if 0 <= action_index < action_count:
                return True
    return False


def _build_action_workflow(
    script: VisualScript,
    action_indexes: list[int],
    *,
    start_node_id: str,
    end_node_id: str,
    include_recorded_subflows: bool = False,
) -> dict[str, Any]:
    nodes = []
    edges = []
    previous_id = start_node_id
    index_set = {index for index in action_indexes if 0 <= index < len(script.actions)}
    ordered_indexes = [index for index in action_indexes if index in index_set]
    subflow_ranges = (
        _recorded_subflow_ranges(script, index_set) if include_recorded_subflows else {}
    )
    action_to_node: dict[int, str] = {}
    cursor = 0
    visual_index = 0
    while cursor < len(ordered_indexes):
        index = ordered_indexes[cursor]
        subflow_range = subflow_ranges.get(index)
        if subflow_range is not None:
            subflow_id, _start, end = subflow_range
            subflow = next((item for item in script.subflows if item.id == subflow_id), None)
            if subflow is not None:
                node_id = f"subflow_{subflow_id}"
                nodes.append(
                    {
                        "id": node_id,
                        "node_kind": NODE_SUBFLOW,
                        "subflow_id": subflow_id,
                        "name": f"Subflow: {subflow.name}",
                        "x": 240 + visual_index * 240,
                        "y": 90,
                    }
                )
                edges.append(
                    {
                        "source": previous_id,
                        "target": node_id,
                        "kind": _linear_edge_kind(previous_id, start_node_id),
                    }
                )
                for action_index in range(index, end):
                    action_to_node[action_index] = node_id
                previous_id = node_id
                visual_index += 1
                while cursor < len(ordered_indexes) and ordered_indexes[cursor] < end:
                    cursor += 1
                continue
        action = script.actions[index]
        group = [index]
        cursor += 1
        if action.anchor_id:
            while cursor < len(ordered_indexes):
                keyboard_index = ordered_indexes[cursor]
                if keyboard_index != group[-1] + 1:
                    break
                keyboard_action = script.actions[keyboard_index]
                if not _is_keyboard_action(keyboard_action):
                    break
                group.append(keyboard_index)
                cursor += 1
        node_id = action_node_id(index)
        node_name = action_label(action, script.anchors, index)
        nodes.append(
            {
                "id": node_id,
                "node_kind": NODE_ACTION,
                "action_index": index,
                "action_indices": group,
                "name": node_name,
                "x": 240 + visual_index * 240,
                "y": 0,
            }
        )
        edges.append(
            {
                "source": previous_id,
                "target": node_id,
                "kind": _linear_edge_kind(previous_id, start_node_id),
            }
        )
        for action_index in group:
            action_to_node[action_index] = node_id
        previous_id = node_id
        visual_index += 1
    for action_index, source_node_id in action_to_node.items():
        action = script.actions[action_index]
        target_index = action.timeout_target_index
        if action.timeout_policy != TIMEOUT_RETRY_STEP or target_index is None:
            continue
        target_node_id = action_to_node.get(target_index)
        if target_node_id is not None and target_node_id != source_node_id:
            edges.append(
                {"source": source_node_id, "target": target_node_id, "kind": EDGE_TIMEOUT}
            )
    nodes.extend(
        [
            {"id": start_node_id, "node_kind": NODE_START, "name": "Start", "x": 0, "y": 0},
            {
                "id": end_node_id,
                "node_kind": NODE_END,
                "name": "End",
                "x": 240 + visual_index * 240,
                "y": 0,
            },
        ]
    )
    edges.append(
        {
            "source": previous_id,
            "target": end_node_id,
            "kind": _linear_edge_kind(previous_id, start_node_id),
        }
    )
    return {"entry": start_node_id, "nodes": nodes, "edges": edges}


def _linear_edge_kind(source_node_id: str, start_node_id: str) -> str:
    return EDGE_NEXT if source_node_id == start_node_id else EDGE_SUCCESS


def _is_keyboard_action(action: RecordedAction) -> bool:
    return action.type in {PRESS_KEY, KEYPRESS, KEY_DOWN, KEY_UP, HOTKEY}


def _recorded_subflow_ranges(
    script: VisualScript,
    allowed_indexes: set[int],
) -> dict[int, tuple[str, int, int]]:
    ranges: dict[int, tuple[str, int, int]] = {}
    known_subflows = {subflow.id for subflow in script.subflows}
    for item in script.settings.get(RECORDED_SUBFLOW_RANGES, []):
        if not isinstance(item, dict):
            continue
        subflow_id = str(item.get("subflow_id") or "")
        if subflow_id not in known_subflows:
            continue
        start = _optional_int(item.get("start_index"))
        end = _optional_int(item.get("end_index"))
        if start is None or end is None or start >= end:
            continue
        if start not in allowed_indexes:
            continue
        ranges[start] = (subflow_id, start, end)
    return ranges


def validate_visual_script(script: VisualScript) -> list[str]:
    issues: list[str] = []
    parameter_ids = [parameter.id for parameter in script.parameters]
    if len(set(parameter_ids)) != len(parameter_ids):
        issues.append("Runtime parameters contain duplicate ids.")
    preset_ids = [preset.id for preset in script.parameter_presets]
    if len(set(preset_ids)) != len(preset_ids):
        issues.append("Parameter presets contain duplicate ids.")
    for preset in script.parameter_presets:
        unknown_keys = sorted(set(preset.values) - set(parameter_ids))
        if unknown_keys:
            issues.append(
                f"Parameter preset '{preset.name}' references unknown parameters: "
                f"{', '.join(unknown_keys)}."
            )

    anchor_ids = [anchor.id for anchor in script.anchors]
    if len(set(anchor_ids)) != len(anchor_ids):
        issues.append("Anchors contain duplicate ids.")
    anchor_id_set = set(anchor_ids)
    for anchor in script.anchors:
        if anchor.parent_anchor_id and anchor.parent_anchor_id not in anchor_id_set:
            issues.append(
                f"Anchor '{anchor.name}' references missing parent anchor "
                f"'{anchor.parent_anchor_id}'."
            )
    for index, action in enumerate(script.actions):
        for post_check in action.post_checks:
            post_anchor_id = str(post_check.get("anchor_id") or "")
            if post_anchor_id and post_anchor_id not in anchor_id_set:
                issues.append(
                    f"Action {index + 1} post-check references missing anchor "
                    f"'{post_anchor_id}'."
                )

    subflow_ids = [subflow.id for subflow in script.subflows]
    if len(set(subflow_ids)) != len(subflow_ids):
        issues.append("Subflows contain duplicate ids.")

    workflows = [
        (
            "main",
            script.workflow if script.workflow.get("nodes") else build_linear_workflow(script),
        )
    ]
    workflows.extend((subflow.name, subflow.workflow) for subflow in script.subflows)
    known_subflows = set(subflow_ids)
    derived_variable_ids = set(script.variables)
    for _workflow_name, workflow in workflows:
        for node in workflow.get("nodes", []):
            if _workflow_node_kind(node) == NODE_SET_VARIABLE and node.get("variable_name"):
                derived_variable_ids.add(str(node.get("variable_name")))
    for workflow_name, workflow in workflows:
        issues.extend(
            _validate_workflow_structure(
                workflow,
                workflow_name=workflow_name,
                actions=script.actions,
                anchors=script.anchors,
                parameter_ids=set(parameter_ids),
                variable_ids=derived_variable_ids,
                known_subflows=known_subflows,
            )
        )
    return issues


def action_node_id(index: int) -> str:
    return f"action_{index + 1}"


def action_label(
    action: RecordedAction,
    anchors: list[VisualAnchor],
    index: int,
) -> str:
    if action.name:
        suffix = f" (+{len(action.post_checks)} post)" if action.post_checks else ""
        return f"{index + 1}. {action.name}{suffix}"
    prefix = f"{index + 1}. {action.type}"
    if action.anchor_id:
        anchor_name = anchor_display_name(action.anchor_id, anchors)
        suffix = f" (+{len(action.post_checks)} post)" if action.post_checks else ""
        if action.type == MOVE_ANCHOR and action.move_offset_ratio is not None:
            suffix = f" -> {action.move_offset_ratio[0]:.2f}, {action.move_offset_ratio[1]:.2f}"
        return f"{prefix}: {anchor_name}{suffix}"
    if action.key:
        return f"{prefix}: {action.key}"
    if action.keys:
        return f"{prefix}: {'+'.join(action.keys)}"
    if action.amount is not None:
        return f"{prefix}: {action.amount}"
    return prefix


def anchor_display_name(anchor_id: str, anchors: list[VisualAnchor]) -> str:
    for anchor in anchors:
        if anchor.id == anchor_id:
            return anchor.name or anchor.id
    return anchor_id


def copy_project_assets(
    script: VisualScript,
    source_project_dir: Path,
    target_project_dir: Path,
) -> None:
    anchor_dir = target_project_dir / "anchors"
    anchor_dir.mkdir(parents=True, exist_ok=True)
    for anchor in script.anchors:
        source = resolve_anchor_image_path(anchor, source_project_dir)
        target = anchor_dir / Path(anchor.image_path).name
        if source.resolve() != target.resolve():
            shutil.copyfile(source, target)
        anchor.image_path = target.relative_to(target_project_dir).as_posix()


def create_anchor_from_screenshot(
    image: Any,
    click_point: tuple[int, int],
    anchor_dir: str | Path,
    *,
    crop_size: int | tuple[int, int] = DEFAULT_CROP_SIZE,
    name: str | None = None,
    threshold: float = DEFAULT_THRESHOLD,
    match_method: str = DEFAULT_MATCH_METHOD,
    parent_anchor_id: str | None = None,
    window_info: WindowInfo | None = None,
    center_on_point: bool = False,
) -> VisualAnchor:
    cv2 = _require_cv2()
    width, height = _normalize_size(crop_size)
    if center_on_point:
        crop, offset_ratio = crop_centered_around_point(image, click_point, (width, height))
    else:
        crop, offset_ratio = crop_around_point(image, click_point, (width, height))
    anchor_id = uuid.uuid4().hex[:10]
    anchor_name = name or f"anchor_{anchor_id}"
    target_dir = Path(anchor_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    image_name = f"{_safe_file_stem(anchor_name)}_{anchor_id}.png"
    image_path = target_dir / image_name
    if not cv2.imwrite(str(image_path), crop):
        raise OSError(f"Failed to write anchor image: {image_path}")
    return VisualAnchor(
        id=anchor_id,
        name=anchor_name,
        image_path=image_path.name,
        crop_size=(int(crop.shape[1]), int(crop.shape[0])),
        click_offset_ratio=offset_ratio,
        match_method=match_method,
        threshold=threshold,
        parent_anchor_id=parent_anchor_id,
        window_title=window_info.title if window_info is not None else "",
        window_class=window_info.class_name if window_info is not None else "",
        window_process=window_info.process_name if window_info is not None else "",
    )


def crop_around_point(
    image: Any,
    click_point: tuple[int, int],
    crop_size: tuple[int, int],
) -> tuple[Any, tuple[float, float]]:
    x, y = click_point
    crop_width, crop_height = crop_size
    image_height, image_width = image.shape[:2]
    left = max(0, min(int(x) - crop_width // 2, max(0, image_width - crop_width)))
    top = max(0, min(int(y) - crop_height // 2, max(0, image_height - crop_height)))
    right = min(image_width, left + crop_width)
    bottom = min(image_height, top + crop_height)
    crop = image[top:bottom, left:right].copy()
    actual_width = max(1, right - left)
    actual_height = max(1, bottom - top)
    offset_ratio = (
        _clamp((int(x) - left) / actual_width, 0.0, 1.0),
        _clamp((int(y) - top) / actual_height, 0.0, 1.0),
    )
    return crop, offset_ratio


def crop_centered_around_point(
    image: Any,
    click_point: tuple[int, int],
    crop_size: tuple[int, int],
) -> tuple[Any, tuple[float, float]]:
    cv2 = _require_cv2()
    x, y = click_point
    crop_width, crop_height = crop_size
    image_height, image_width = image.shape[:2]
    left = int(x) - crop_width // 2
    top = int(y) - crop_height // 2
    right = left + crop_width
    bottom = top + crop_height

    source_left = max(0, left)
    source_top = max(0, top)
    source_right = min(image_width, right)
    source_bottom = min(image_height, bottom)
    crop = image[source_top:source_bottom, source_left:source_right].copy()

    pad_left = source_left - left
    pad_top = source_top - top
    pad_right = right - source_right
    pad_bottom = bottom - source_bottom
    if pad_left or pad_top or pad_right or pad_bottom:
        crop = cv2.copyMakeBorder(
            crop,
            pad_top,
            pad_bottom,
            pad_left,
            pad_right,
            cv2.BORDER_CONSTANT,
            value=(0, 0, 0),
        )

    offset_ratio = (
        _clamp((int(x) - left) / max(1, crop_width), 0.0, 1.0),
        _clamp((int(y) - top) / max(1, crop_height), 0.0, 1.0),
    )
    return crop, offset_ratio


def click_point_from_match(
    bbox: tuple[int, int, int, int],
    click_offset_ratio: tuple[float, float],
) -> tuple[int, int]:
    left, top, width, height = bbox
    ratio_x, ratio_y = click_offset_ratio
    return (round(left + width * ratio_x), round(top + height * ratio_y))


def point_in_regions(
    point: tuple[int, int],
    regions: list[tuple[int, int, int, int]],
) -> bool:
    x, y = point
    for left, top, width, height in regions:
        if left <= x <= left + width and top <= y <= top + height:
            return True
    return False


def capture_screen(region: dict[str, int] | None = None) -> ScreenFrame:
    try:
        import mss
        import numpy as np
    except ImportError as exc:
        raise OptionalDependencyError("mss and numpy are required for screen capture.") from exc

    cv2 = _require_cv2()
    with mss.mss() as screen:
        monitor = region or screen.monitors[0]
        shot = screen.grab(monitor)
        image = cv2.cvtColor(np.asarray(shot), cv2.COLOR_BGRA2BGR)
        return ScreenFrame(image=image, origin=(int(monitor["left"]), int(monitor["top"])))


def capture_window(window: WindowInfo) -> ScreenFrame:
    left, top, right, bottom = window.rect
    width = max(1, right - left)
    height = max(1, bottom - top)
    return capture_screen({"left": left, "top": top, "width": width, "height": height})


def capture_for_workflow(
    workflow: dict[str, Any],
    screen_provider: Callable[[], ScreenFrame] = capture_screen,
) -> ScreenFrame:
    window = find_window_for_workflow(workflow)
    if window is not None:
        try:
            return capture_window(window)
        except Exception:
            pass
    return screen_provider()


def capture_for_anchor(
    anchor: VisualAnchor,
    screen_provider: Callable[[], ScreenFrame] = capture_screen,
) -> ScreenFrame:
    if anchor.window_title or anchor.window_class or anchor.window_process:
        window = find_window_for_anchor(anchor)
        if window is not None:
            try:
                return capture_window(window)
            except Exception:
                pass
    return screen_provider()


def foreground_window_info() -> WindowInfo | None:
    if sys.platform != "win32":
        return None
    import ctypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return None
    return _window_info_from_handle(int(hwnd))


def find_window_for_anchor(anchor: VisualAnchor) -> WindowInfo | None:
    hwnd = _find_window_handle_for_anchor(anchor)
    if hwnd is None:
        return None
    return _window_info_from_handle(hwnd)


def find_window_for_workflow(workflow: dict[str, Any]) -> WindowInfo | None:
    if sys.platform != "win32" or not _workflow_has_window_hint(workflow):
        return None
    handle = max(0, int(workflow.get("window_handle") or workflow.get("hwnd") or 0))
    if handle > 0:
        window = _window_info_from_handle(handle)
        if window is not None and _workflow_window_matches(workflow, window):
            return window
    return _find_window_by_values(
        title=str(workflow.get("window_title") or ""),
        class_name=str(workflow.get("window_class") or ""),
        process_name=str(workflow.get("window_process") or ""),
    )


def activate_window_for_anchor(anchor: VisualAnchor) -> WindowInfo | None:
    if sys.platform != "win32":
        return None
    hwnd = _find_window_handle_for_anchor(anchor)
    if hwnd is None:
        return None
    return _activate_window_handle(hwnd)


def activate_window_at_point(point: tuple[int, int]) -> WindowInfo | None:
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.WindowFromPoint.argtypes = [wintypes.POINT]
    user32.WindowFromPoint.restype = wintypes.HWND
    user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetAncestor.restype = wintypes.HWND
    hwnd = user32.WindowFromPoint(wintypes.POINT(int(point[0]), int(point[1])))
    if not hwnd:
        return None
    ga_root = 2
    root_hwnd = user32.GetAncestor(hwnd, ga_root)
    return _activate_window_handle(int(root_hwnd or hwnd))


def _activate_window_handle(hwnd: int) -> WindowInfo | None:
    if sys.platform != "win32" or not hwnd:
        return None
    import ctypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    if not user32.IsWindowVisible(hwnd):
        return None
    sw_restore = 9
    user32.ShowWindow(hwnd, sw_restore)
    user32.BringWindowToTop(hwnd)
    user32.SetForegroundWindow(hwnd)
    return _window_info_from_handle(int(hwnd))


def _find_window_handle_for_anchor(anchor: VisualAnchor) -> int | None:
    if sys.platform != "win32":
        return None
    window = _find_window_by_values(
        title=anchor.window_title,
        class_name=anchor.window_class,
        process_name=anchor.window_process,
    )
    return window.handle if window is not None and window.handle > 0 else None


def _find_window_by_values(
    *,
    title: str,
    class_name: str,
    process_name: str,
) -> WindowInfo | None:
    if sys.platform != "win32":
        return None
    if not (title or class_name or process_name):
        return None
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    enum_windows_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    best_window: WindowInfo | None = None
    best_score = 0

    def callback(hwnd: int, _lparam: int) -> bool:
        nonlocal best_window, best_score
        if not user32.IsWindowVisible(hwnd):
            return True
        window = _window_info_from_handle(int(hwnd))
        if window is None:
            return True
        score = _window_match_score_values(
            title=title,
            class_name=class_name,
            process_name=process_name,
            window=window,
        )
        if score > best_score:
            best_score = score
            best_window = window
        return True

    user32.EnumWindows(enum_windows_proc(callback), 0)
    return best_window if best_score >= 3 else None


def _window_match_score(anchor: VisualAnchor, window: WindowInfo) -> int:
    return _window_match_score_values(
        title=anchor.window_title,
        class_name=anchor.window_class,
        process_name=anchor.window_process,
        window=window,
    )


def _window_match_score_values(
    *,
    title: str,
    class_name: str,
    process_name: str,
    window: WindowInfo,
) -> int:
    score = 0
    if process_name and process_name.lower() == window.process_name.lower():
        score += 4
    if class_name and class_name == window.class_name:
        score += 3
    if title:
        anchor_title = title.lower()
        window_title = window.title.lower()
        if anchor_title == window_title:
            score += 4
        elif anchor_title in window_title or window_title in anchor_title:
            score += 2
    return score


def find_window_for_action(action: RecordedAction) -> WindowInfo | None:
    if sys.platform != "win32":
        return None
    if not (
        action.fallback_window_title
        or action.fallback_window_class
        or action.fallback_window_process
    ):
        return None
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    enum_windows_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    best_window: WindowInfo | None = None
    best_score = 0

    def callback(hwnd: int, _lparam: int) -> bool:
        nonlocal best_window, best_score
        if not user32.IsWindowVisible(hwnd):
            return True
        window = _window_info_from_handle(int(hwnd))
        if window is None:
            return True
        score = _window_match_score_values(
            title=action.fallback_window_title,
            class_name=action.fallback_window_class,
            process_name=action.fallback_window_process,
            window=window,
        )
        if score > best_score:
            best_score = score
            best_window = window
        return True

    user32.EnumWindows(enum_windows_proc(callback), 0)
    return best_window if best_score >= 3 else None


def _point_in_window(point: tuple[int, int], window: WindowInfo) -> bool:
    x, y = point
    left, top, right, bottom = window.rect
    return left <= x <= right and top <= y <= bottom


def _window_click_ratio(point: tuple[int, int], window: WindowInfo) -> tuple[float, float]:
    x, y = point
    left, top, right, bottom = window.rect
    width = max(1, right - left)
    height = max(1, bottom - top)
    return (_clamp((x - left) / width, 0.0, 1.0), _clamp((y - top) / height, 0.0, 1.0))


def _hover_exit_point(
    point: tuple[int, int],
    frame: ScreenFrame,
    window: WindowInfo | None,
) -> tuple[int, int]:
    margin = 12
    if window is not None:
        left, top, right, bottom = window.rect
    else:
        image_height, image_width = frame.image.shape[:2]
        left = frame.origin[0]
        top = frame.origin[1]
        right = left + image_width
        bottom = top + image_height
    candidates = [
        (left + margin, top + margin),
        (max(left + margin, right - margin), top + margin),
        (left + margin, max(top + margin, bottom - margin)),
        (max(left + margin, right - margin), max(top + margin, bottom - margin)),
    ]
    return max(
        candidates,
        key=lambda candidate: (candidate[0] - point[0]) ** 2
        + (candidate[1] - point[1]) ** 2,
    )


def _anchor_window_matches(anchor: VisualAnchor, window: WindowInfo | None) -> bool:
    if not (anchor.window_title or anchor.window_class or anchor.window_process):
        return True
    if window is None:
        return False
    return _window_match_score(anchor, window) >= 3


def _workflow_window_matches(workflow: dict[str, Any], window: WindowInfo) -> bool:
    if not (
        workflow.get("window_title")
        or workflow.get("window_class")
        or workflow.get("window_process")
    ):
        return True
    return (
        _window_match_score_values(
            title=str(workflow.get("window_title") or ""),
            class_name=str(workflow.get("window_class") or ""),
            process_name=str(workflow.get("window_process") or ""),
            window=window,
        )
        >= 3
    )


def _workflow_has_window_hint(workflow: dict[str, Any]) -> bool:
    return any(workflow.get(key) for key in WORKFLOW_WINDOW_KEYS) or bool(workflow.get("hwnd"))


def _window_info_from_handle(hwnd: int) -> WindowInfo | None:
    if sys.platform != "win32" or not hwnd:
        return None
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    title_length = user32.GetWindowTextLengthW(hwnd)
    title_buffer = ctypes.create_unicode_buffer(title_length + 1)
    user32.GetWindowTextW(hwnd, title_buffer, title_length + 1)
    class_buffer = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, class_buffer, 256)
    rect = wintypes.RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        return None
    if rect.right <= rect.left or rect.bottom <= rect.top:
        return None
    process_id = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(process_id))
    return WindowInfo(
        title=title_buffer.value,
        class_name=class_buffer.value,
        process_name=_process_name_from_id(int(process_id.value)),
        process_id=int(process_id.value),
        rect=(int(rect.left), int(rect.top), int(rect.right), int(rect.bottom)),
        handle=int(hwnd),
    )


def _process_name_from_id(process_id: int) -> str:
    if sys.platform != "win32" or process_id <= 0:
        return ""
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    process_query_limited_information = 0x1000
    handle = kernel32.OpenProcess(process_query_limited_information, False, process_id)
    if not handle:
        return ""
    try:
        buffer = ctypes.create_unicode_buffer(32768)
        size = wintypes.DWORD(len(buffer))
        if kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
            return Path(buffer.value).name
        return ""
    finally:
        kernel32.CloseHandle(handle)


def resolve_anchor_image_path(anchor: VisualAnchor, project_dir: str | Path | None = None) -> Path:
    raw_path = Path(anchor.image_path)
    if raw_path.is_absolute():
        return raw_path
    if project_dir is None:
        return raw_path
    project_path = Path(project_dir)
    direct = project_path / raw_path
    if direct.exists():
        return direct
    return project_path / "anchors" / raw_path.name


def load_anchor_image(anchor: VisualAnchor, project_dir: str | Path | None = None) -> Any:
    cv2 = _require_cv2()
    image_path = resolve_anchor_image_path(anchor, project_dir)
    image = cv2.imread(str(image_path), cv2.IMREAD_COLOR)
    if image is None:
        raise FileNotFoundError(f"Anchor image not found or unreadable: {image_path}")
    return image


def match_anchor(
    screen_image: Any,
    anchor: VisualAnchor,
    *,
    project_dir: str | Path | None = None,
) -> MatchResult:
    template = load_anchor_image(anchor, project_dir)
    method = anchor.match_method
    if method == MATCH_OPENCV_TEMPLATE:
        return match_opencv_template(
            screen_image,
            template,
            anchor.click_offset_ratio,
            anchor.threshold,
        )
    if method in {MATCH_TEMPLATE, MATCH_TEMPLATE_ORB}:
        result = match_template(screen_image, template, anchor.click_offset_ratio, anchor.threshold)
        if result.found or method == MATCH_TEMPLATE:
            return result
    if method in {MATCH_ORB, MATCH_TEMPLATE_ORB}:
        return match_orb(screen_image, template, anchor.click_offset_ratio, anchor.threshold)
    return MatchResult(False, 0.0, method=method, message=f"Unknown match method: {method}")


def match_anchor_with_parent(
    screen_image: Any,
    anchor: VisualAnchor,
    anchors: dict[str, VisualAnchor],
    *,
    project_dir: str | Path | None = None,
) -> MatchResult:
    if anchor.search_region_ratio is not None:
        left, top, width, height = search_region_ratio_to_rect(
            anchor.search_region_ratio,
            (screen_image.shape[1], screen_image.shape[0]),
        )
        search_image = screen_image[top : top + height, left : left + width]
        result = match_anchor(search_image, anchor, project_dir=project_dir)
        region_message = f"search region {(left, top, width, height)}."
        if result.bbox is None:
            return MatchResult(
                found=False,
                confidence=result.confidence,
                bbox=None,
                click_point=None,
                method=f"region_{result.method}",
                message=f"{region_message} {result.message}".strip(),
            )
        bbox = _offset_bbox(result.bbox, (left, top))
        click_point = _add_points(result.click_point, (left, top))
        return MatchResult(
            found=result.found,
            confidence=result.confidence,
            bbox=bbox,
            click_point=click_point,
            method=f"region_{result.method}",
            message=f"{region_message} {result.message}".strip(),
        )
    if not anchor.parent_anchor_id:
        return match_anchor(screen_image, anchor, project_dir=project_dir)
    parent = anchors.get(anchor.parent_anchor_id)
    if parent is None:
        return MatchResult(
            False,
            0.0,
            method=anchor.match_method,
            message=f"Parent anchor not found in script: {anchor.parent_anchor_id}",
        )
    parent_match = match_anchor(screen_image, parent, project_dir=project_dir)
    if not parent_match.found or parent_match.bbox is None:
        return MatchResult(
            False,
            parent_match.confidence,
            method=parent_match.method,
            message=f"Parent anchor not found: {parent.name}. {parent_match.message}",
        )
    left, top, width, height = _expanded_parent_search_rect(
        screen_image,
        parent_match.bbox,
        anchor.crop_size,
        anchor.parent_search_padding,
    )
    search_image = screen_image[top : top + height, left : left + width]
    child_match = match_anchor(search_image, anchor, project_dir=project_dir)
    parent_label = _anchor_log_label(parent)
    parent_message = (
        f"Parent {parent_label} confidence {parent_match.confidence:.3f}, "
        f"method {parent_match.method}, search rect {(left, top, width, height)}."
    )
    if child_match.bbox is None:
        return MatchResult(
            found=False,
            confidence=child_match.confidence,
            bbox=None,
            click_point=None,
            method=f"parent_{child_match.method}",
            message=f"{parent_message} {child_match.message}",
        )
    child_left, child_top, child_width, child_height = child_match.bbox
    bbox = (left + child_left, top + child_top, child_width, child_height)
    click_point = None
    if child_match.click_point is not None:
        click_point = (left + child_match.click_point[0], top + child_match.click_point[1])
    return MatchResult(
        found=child_match.found,
        confidence=child_match.confidence,
        bbox=bbox,
        click_point=click_point,
        method=f"parent_{child_match.method}",
        message=f"{parent_message} {child_match.message}".strip(),
    )


def _expanded_parent_search_rect(
    screen_image: Any,
    parent_bbox: tuple[int, int, int, int],
    child_size: tuple[int, int],
    parent_search_padding: tuple[int, int, int, int] | None = None,
) -> tuple[int, int, int, int]:
    screen_height, screen_width = screen_image.shape[:2]
    left, top, width, height = parent_bbox
    child_width, child_height = child_size
    pad_left = max(width, child_width * 2, 96)
    pad_right = max(width * 2, child_width * 3, 192)
    pad_top = max(height, child_height * 2, 96)
    pad_bottom = max(height * 3, child_height * 5, 256)
    if parent_search_padding is not None:
        custom_left, custom_top, custom_right, custom_bottom = parent_search_padding
        pad_left = custom_left if custom_left > 0 else pad_left
        pad_top = custom_top if custom_top > 0 else pad_top
        pad_right = custom_right if custom_right > 0 else pad_right
        pad_bottom = custom_bottom if custom_bottom > 0 else pad_bottom
    search_left = max(0, left - pad_left)
    search_top = max(0, top - pad_top)
    search_right = min(screen_width, left + width + pad_right)
    search_bottom = min(screen_height, top + height + pad_bottom)
    return (
        search_left,
        search_top,
        max(1, search_right - search_left),
        max(1, search_bottom - search_top),
    )


def search_region_ratio_from_rect(
    rect: tuple[int, int, int, int],
    frame_size: tuple[int, int],
) -> tuple[float, float, float, float]:
    x, y, width, height = rect
    frame_width, frame_height = frame_size
    frame_width = max(1, int(frame_width))
    frame_height = max(1, int(frame_height))
    left = _clamp(x / frame_width, 0.0, 1.0)
    top = _clamp(y / frame_height, 0.0, 1.0)
    right = _clamp((x + width) / frame_width, 0.0, 1.0)
    bottom = _clamp((y + height) / frame_height, 0.0, 1.0)
    if right <= left:
        right = min(1.0, left + 1 / frame_width)
    if bottom <= top:
        bottom = min(1.0, top + 1 / frame_height)
    return (left, top, right - left, bottom - top)


def search_region_ratio_to_rect(
    ratio: tuple[float, float, float, float],
    frame_size: tuple[int, int],
) -> tuple[int, int, int, int]:
    frame_width, frame_height = frame_size
    frame_width = max(1, int(frame_width))
    frame_height = max(1, int(frame_height))
    left_ratio = _clamp(float(ratio[0]), 0.0, 1.0)
    top_ratio = _clamp(float(ratio[1]), 0.0, 1.0)
    width_ratio = _clamp(float(ratio[2]), 0.0, 1.0)
    height_ratio = _clamp(float(ratio[3]), 0.0, 1.0)
    left = round(left_ratio * frame_width)
    top = round(top_ratio * frame_height)
    right = round((left_ratio + width_ratio) * frame_width)
    bottom = round((top_ratio + height_ratio) * frame_height)
    left = max(0, min(frame_width - 1, left))
    top = max(0, min(frame_height - 1, top))
    right = max(left + 1, min(frame_width, right))
    bottom = max(top + 1, min(frame_height, bottom))
    return (left, top, right - left, bottom - top)


def match_template(
    screen_image: Any,
    template_image: Any,
    click_offset_ratio: tuple[float, float] = (0.5, 0.5),
    threshold: float = DEFAULT_THRESHOLD,
) -> MatchResult:
    cv2 = _require_cv2()
    template_is_too_large = (
        screen_image.shape[0] < template_image.shape[0]
        or screen_image.shape[1] < template_image.shape[1]
    )
    if template_is_too_large:
        return MatchResult(
            False,
            0.0,
            method=MATCH_TEMPLATE,
            message="Template is larger than screen.",
        )

    screen_gray = cv2.cvtColor(screen_image, cv2.COLOR_BGR2GRAY)
    template_gray = cv2.cvtColor(template_image, cv2.COLOR_BGR2GRAY)
    use_sqdiff = float(template_gray.std()) < 1.0
    cv_method = cv2.TM_SQDIFF_NORMED if use_sqdiff else cv2.TM_CCOEFF_NORMED
    values = cv2.matchTemplate(screen_gray, template_gray, cv_method)
    min_value, max_value, min_location, max_location = cv2.minMaxLoc(values)
    confidence = 1.0 - float(min_value) if use_sqdiff else float(max_value)
    top_left = min_location if use_sqdiff else max_location
    width = int(template_image.shape[1])
    height = int(template_image.shape[0])
    bbox = (int(top_left[0]), int(top_left[1]), width, height)
    found = confidence >= threshold
    return MatchResult(
        found=found,
        confidence=confidence,
        bbox=bbox,
        click_point=click_point_from_match(bbox, click_offset_ratio),
        method=MATCH_TEMPLATE,
        message="" if found else f"Template confidence {confidence:.3f} below {threshold:.3f}.",
    )


def match_opencv_template(
    screen_image: Any,
    template_image: Any,
    click_offset_ratio: tuple[float, float] = (0.5, 0.5),
    threshold: float = DEFAULT_THRESHOLD,
    *,
    min_scale: float = 0.75,
    max_scale: float = 1.35,
    scale_step: float = 0.03,
) -> MatchResult:
    cv2 = _require_cv2()
    if min_scale > max_scale:
        min_scale, max_scale = max_scale, min_scale
    screen_gray = cv2.cvtColor(screen_image, cv2.COLOR_BGR2GRAY)
    best: MatchResult | None = None
    scale = max(0.05, min_scale)
    while scale <= max_scale + 1e-9:
        scaled_template = _resize_template_for_match(template_image, scale)
        if (
            scaled_template.shape[0] > screen_gray.shape[0]
            or scaled_template.shape[1] > screen_gray.shape[1]
        ):
            scale += scale_step
            continue
        template_gray = cv2.cvtColor(scaled_template, cv2.COLOR_BGR2GRAY)
        use_sqdiff = float(template_gray.std()) < 1.0
        cv_method = cv2.TM_SQDIFF_NORMED if use_sqdiff else cv2.TM_CCOEFF_NORMED
        values = cv2.matchTemplate(screen_gray, template_gray, cv_method)
        min_value, max_value, min_location, max_location = cv2.minMaxLoc(values)
        confidence = 1.0 - float(min_value) if use_sqdiff else float(max_value)
        top_left = min_location if use_sqdiff else max_location
        width = int(scaled_template.shape[1])
        height = int(scaled_template.shape[0])
        bbox = (int(top_left[0]), int(top_left[1]), width, height)
        candidate = MatchResult(
            found=confidence >= threshold,
            confidence=confidence,
            bbox=bbox,
            click_point=click_point_from_match(bbox, click_offset_ratio),
            method=MATCH_OPENCV_TEMPLATE,
            message=""
            if confidence >= threshold
            else (
                f"OpenCV template confidence {confidence:.3f} below {threshold:.3f} "
                f"at scale {scale:.2f}."
            ),
        )
        if best is None or candidate.confidence > best.confidence:
            best = candidate
        scale += scale_step
    if best is None:
        return MatchResult(
            False,
            0.0,
            method=MATCH_OPENCV_TEMPLATE,
            message="Template is larger than screen for all OpenCV scales.",
        )
    return best


def match_orb(
    screen_image: Any,
    template_image: Any,
    click_offset_ratio: tuple[float, float] = (0.5, 0.5),
    threshold: float = 0.35,
    *,
    min_matches: int = 8,
) -> MatchResult:
    cv2 = _require_cv2()
    import numpy as np

    screen_gray = cv2.cvtColor(screen_image, cv2.COLOR_BGR2GRAY)
    template_gray = cv2.cvtColor(template_image, cv2.COLOR_BGR2GRAY)
    detector = cv2.ORB_create(nfeatures=1200)
    template_points, template_desc = detector.detectAndCompute(template_gray, None)
    screen_points, screen_desc = detector.detectAndCompute(screen_gray, None)
    if template_desc is None or screen_desc is None:
        return MatchResult(False, 0.0, method=MATCH_ORB, message="Not enough image features.")

    matcher = cv2.BFMatcher(cv2.NORM_HAMMING, crossCheck=True)
    matches = sorted(matcher.match(template_desc, screen_desc), key=lambda item: item.distance)
    good_matches = [item for item in matches if item.distance <= 72][:60]
    if len(good_matches) < min_matches:
        return MatchResult(
            False,
            len(good_matches) / min_matches,
            method=MATCH_ORB,
            message="Not enough ORB matches.",
        )

    source_points = np.float32(
        [template_points[item.queryIdx].pt for item in good_matches]
    ).reshape(-1, 1, 2)
    target_points = np.float32([screen_points[item.trainIdx].pt for item in good_matches]).reshape(
        -1, 1, 2
    )
    homography, mask = cv2.findHomography(source_points, target_points, cv2.RANSAC, 5.0)
    if homography is None or mask is None:
        return MatchResult(False, 0.0, method=MATCH_ORB, message="ORB homography failed.")

    inliers = int(mask.sum())
    confidence = min(1.0, inliers / max(min_matches, len(good_matches) * 0.65))
    height, width = template_gray.shape
    corners = np.float32([[0, 0], [width, 0], [width, height], [0, height]]).reshape(-1, 1, 2)
    projected = cv2.perspectiveTransform(corners, homography).reshape(-1, 2)
    left, top = projected.min(axis=0)
    right, bottom = projected.max(axis=0)
    bbox = (
        max(0, round(float(left))),
        max(0, round(float(top))),
        max(1, round(float(right - left))),
        max(1, round(float(bottom - top))),
    )
    found = confidence >= threshold
    return MatchResult(
        found=found,
        confidence=confidence,
        bbox=bbox,
        click_point=click_point_from_match(bbox, click_offset_ratio),
        method=MATCH_ORB,
        message="" if found else f"ORB confidence {confidence:.3f} below {threshold:.3f}.",
    )


def _resize_template_for_match(template_image: Any, scale: float) -> Any:
    if abs(scale - 1.0) < 1e-9:
        return template_image
    cv2 = _require_cv2()
    width = max(4, round(template_image.shape[1] * scale))
    height = max(4, round(template_image.shape[0] * scale))
    return cv2.resize(template_image, (width, height), interpolation=cv2.INTER_AREA)


def dry_run_script(
    script: VisualScript,
    screen_frame: ScreenFrame,
    *,
    project_dir: str | Path | None = None,
    runtime_parameters: dict[str, Any] | None = None,
    on_event: Callable[[dict[str, Any]], None] | None = None,
) -> list[dict[str, Any]]:
    results, _variables = _execute_script(
        script,
        project_dir=project_dir,
        screen_provider=lambda: screen_frame,
        input_controller=_DryRunInputController(),
        stop_event=threading.Event(),
        dry_run=True,
        runtime_parameters=runtime_parameters,
        on_event=on_event,
        run_kind="dry_run",
    )
    return results


def playback_script(
    script: VisualScript,
    *,
    project_dir: str | Path | None = None,
    screen_provider: Callable[[], ScreenFrame] = capture_screen,
    input_controller: Any | None = None,
    stop_event: threading.Event | None = None,
    on_log: Callable[[str], None] | None = None,
    on_event: Callable[[dict[str, Any]], None] | None = None,
    dry_run: bool = False,
    runtime_parameters: dict[str, Any] | None = None,
    click_jitter_px: int = 0,
) -> None:
    controller = input_controller or InputController()
    local_stop = stop_event or threading.Event()
    stop_listener = _start_stop_listener(local_stop, script.settings.get("stop_hotkey", "esc"))
    try:
        _execute_script(
            script,
            project_dir=project_dir,
            screen_provider=screen_provider,
            input_controller=controller,
            stop_event=local_stop,
            on_log=on_log,
            dry_run=dry_run,
            runtime_parameters=runtime_parameters,
            on_event=on_event,
            run_kind="dry_run" if dry_run else "playback",
            click_jitter_px=click_jitter_px,
        )
    finally:
        if stop_listener is not None:
            stop_listener.stop()


def _execute_script(
    script: VisualScript,
    *,
    project_dir: str | Path | None,
    screen_provider: Callable[[], ScreenFrame],
    input_controller: Any,
    stop_event: threading.Event,
    on_log: Callable[[str], None] | None = None,
    dry_run: bool = False,
    runtime_parameters: dict[str, Any] | None = None,
    on_event: Callable[[dict[str, Any]], None] | None = None,
    run_kind: str = "playback",
    click_jitter_px: int = 0,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    linear_workflow = build_linear_workflow(script)
    workflow_edited = bool(script.settings.get("workflow_edited", False)) or (
        bool(script.workflow.get("nodes")) and script.workflow != linear_workflow
    )
    workflow = (
        script.workflow if workflow_edited and script.workflow.get("nodes") else linear_workflow
    )
    artifacts = _ExecutionArtifacts(project_dir, run_kind)

    def log_sink(message: str) -> None:
        artifacts.add_log(message)
        _log(on_log, message)

    context = {
        "parameters": _resolve_runtime_parameters(script.parameters, runtime_parameters),
        "variables": dict(script.variables),
        "loop_counts": {},
        "results": [],
        "subflows": {subflow.id: subflow for subflow in script.subflows},
        "artifacts": artifacts,
        "on_log": log_sink,
        "on_event": on_event,
        "coordinate_fallback_enabled": bool(script.settings.get("allow_coordinate_fallback", True))
        and not workflow_edited,
        "click_jitter_px": max(0, int(click_jitter_px)),
    }
    anchors = {anchor.id: anchor for anchor in script.anchors}
    try:
        _execute_workflow(
            workflow,
            script=script,
            anchors=anchors,
            project_dir=project_dir,
            screen_provider=screen_provider,
            input_controller=input_controller,
            stop_event=stop_event,
            on_log=log_sink,
            dry_run=dry_run,
            context=context,
            workflow_name="main",
        )
    except Exception as exc:
        if isinstance(exc, PlaybackTimeoutError):
            image_path = artifacts.save_failure_image("timeout_failure", exc.frame)
            if image_path is not None:
                log_sink(f"Failure screenshot saved: {image_path}")
        artifacts.finalize()
        if artifacts.run_dir is not None:
            _log(on_log, f"Run artifacts saved: {artifacts.run_dir}")
        raise
    artifacts.finalize()
    if artifacts.run_dir is not None:
        _log(on_log, f"Run artifacts saved: {artifacts.run_dir}")
    return context["results"], context["variables"]


def _execute_workflow(
    workflow: dict[str, Any],
    *,
    script: VisualScript,
    anchors: dict[str, VisualAnchor],
    project_dir: str | Path | None,
    screen_provider: Callable[[], ScreenFrame],
    input_controller: Any,
    stop_event: threading.Event,
    on_log: Callable[[str], None] | None,
    dry_run: bool,
    context: dict[str, Any],
    workflow_name: str,
) -> None:
    screen_provider = _screen_provider_for_workflow(workflow, screen_provider)
    node_map = {str(node["id"]): node for node in workflow.get("nodes", []) if "id" in node}
    if not node_map:
        return
    edge_index = _workflow_edge_index(workflow.get("edges", []))
    current_node_id = _workflow_entry_id(workflow, node_map, workflow.get("edges", []))
    executed_steps = 0
    configured_loop_steps = sum(
        max(0, int(node.get("loop_count") or 0))
        for node in node_map.values()
        if _workflow_node_kind(node) == NODE_LOOP
    )
    max_steps = max(1000, len(node_map) * 100 + configured_loop_steps * max(2, len(node_map)))
    while current_node_id:
        executed_steps += 1
        if executed_steps > max_steps:
            raise PlaybackError(
                f"Playback stopped because workflow '{workflow_name}' appears to be looping."
            )
        _raise_if_stopped(stop_event)
        node = node_map.get(current_node_id)
        if node is None:
            raise PlaybackError(f"Workflow node not found: {current_node_id}")
        node_kind = _workflow_node_kind(node)
        _emit_workflow_event(
            context,
            event_type="enter",
            workflow_id=workflow.get("id") or workflow_name,
            workflow_name=workflow_name,
            node_id=current_node_id,
            node_kind=node_kind,
            node_name=str(node.get("name") or current_node_id),
        )
        if node_kind == NODE_START:
            _emit_workflow_event(
                context,
                event_type="exit",
                workflow_id=workflow.get("id") or workflow_name,
                workflow_name=workflow_name,
                node_id=current_node_id,
                node_kind=node_kind,
                node_name=str(node.get("name") or current_node_id),
                status="ok",
            )
            current_node_id = _workflow_next_target(
                edge_index,
                current_node_id,
                EDGE_NEXT,
                EDGE_SUCCESS,
            )
            continue
        if node_kind == NODE_END:
            _emit_workflow_event(
                context,
                event_type="exit",
                workflow_id=workflow.get("id") or workflow_name,
                workflow_name=workflow_name,
                node_id=current_node_id,
                node_kind=node_kind,
                node_name=str(node.get("name") or current_node_id),
                status="ok",
            )
            return
        if node_kind == NODE_ACTION:
            try:
                current_node_id = _execute_action_node(
                    node,
                    script=script,
                    anchors=anchors,
                    edge_index=edge_index,
                    project_dir=project_dir,
                    screen_provider=screen_provider,
                    input_controller=input_controller,
                    stop_event=stop_event,
                    on_log=on_log,
                    dry_run=dry_run,
                    context=context,
                )
            except Exception:
                _emit_workflow_event(
                    context,
                    event_type="exit",
                    workflow_id=workflow.get("id") or workflow_name,
                    workflow_name=workflow_name,
                    node_id=current_node_id,
                    node_kind=node_kind,
                    node_name=str(node.get("name") or current_node_id),
                    status="error",
                )
                raise
            _emit_workflow_event(
                context,
                event_type="exit",
                workflow_id=workflow.get("id") or workflow_name,
                workflow_name=workflow_name,
                node_id=node["id"],
                node_kind=node_kind,
                node_name=str(node.get("name") or current_node_id),
                status="ok",
            )
            continue
        if node_kind == NODE_WAIT:
            wait_ms = int(node.get("wait_ms", node.get("timeout_ms", DEFAULT_TIMEOUT_MS)))
            _log(on_log, f"{node.get('name') or current_node_id}: wait {wait_ms} ms")
            if not dry_run:
                _sleep_ms(wait_ms, stop_event)
            _emit_workflow_event(
                context,
                event_type="exit",
                workflow_id=workflow.get("id") or workflow_name,
                workflow_name=workflow_name,
                node_id=current_node_id,
                node_kind=node_kind,
                node_name=str(node.get("name") or current_node_id),
                status="ok",
            )
            current_node_id = _workflow_next_target(
                edge_index,
                current_node_id,
                EDGE_NEXT,
                EDGE_SUCCESS,
            )
            continue
        if node_kind == NODE_MERGE:
            _emit_workflow_event(
                context,
                event_type="exit",
                workflow_id=workflow.get("id") or workflow_name,
                workflow_name=workflow_name,
                node_id=current_node_id,
                node_kind=node_kind,
                node_name=str(node.get("name") or current_node_id),
                status="ok",
            )
            current_node_id = _workflow_next_target(
                edge_index,
                current_node_id,
                EDGE_NEXT,
                EDGE_SUCCESS,
            )
            continue
        if node_kind == NODE_CONDITION:
            branch_kind = EDGE_TRUE if _evaluate_condition_node(node, context) else EDGE_FALSE
            _emit_workflow_event(
                context,
                event_type="exit",
                workflow_id=workflow.get("id") or workflow_name,
                workflow_name=workflow_name,
                node_id=current_node_id,
                node_kind=node_kind,
                node_name=str(node.get("name") or current_node_id),
                status=branch_kind,
            )
            current_node_id = _workflow_next_target(
                edge_index,
                current_node_id,
                branch_kind,
            )
            continue
        if node_kind == NODE_LOOP:
            loop_body_id = str(node.get("loop_body_id") or "")
            if loop_body_id:
                subflow = context["subflows"].get(loop_body_id)
                if subflow is None:
                    raise PlaybackError(f"Unknown loop body: {loop_body_id}")
                loop_count = max(0, int(node.get("loop_count") or 0))
                for iteration in range(loop_count):
                    _raise_if_stopped(stop_event)
                    _log(
                        on_log,
                        f"{node.get('name') or current_node_id}: loop {iteration + 1}/{loop_count}",
                    )
                    _execute_workflow(
                        _workflow_for_subflow_execution(subflow),
                        script=script,
                        anchors=anchors,
                        project_dir=project_dir,
                        screen_provider=screen_provider,
                        input_controller=input_controller,
                        stop_event=stop_event,
                        on_log=on_log,
                        dry_run=dry_run,
                        context=context,
                        workflow_name=subflow.name,
                    )
                branch_kind = EDGE_DONE
            else:
                branch_kind = _evaluate_loop_node(node, context, workflow_name)
            _emit_workflow_event(
                context,
                event_type="exit",
                workflow_id=workflow.get("id") or workflow_name,
                workflow_name=workflow_name,
                node_id=current_node_id,
                node_kind=node_kind,
                node_name=str(node.get("name") or current_node_id),
                status=branch_kind,
            )
            current_node_id = _workflow_next_target(
                edge_index,
                current_node_id,
                branch_kind,
                EDGE_NEXT,
                EDGE_FALSE,
            )
            continue
        if node_kind == NODE_SWITCH:
            branch_kind = _evaluate_switch_node(node, context)
            _emit_workflow_event(
                context,
                event_type="exit",
                workflow_id=workflow.get("id") or workflow_name,
                workflow_name=workflow_name,
                node_id=current_node_id,
                node_kind=node_kind,
                node_name=str(node.get("name") or current_node_id),
                status=branch_kind,
            )
            current_node_id = _workflow_next_target(
                edge_index,
                current_node_id,
                branch_kind,
                "default",
                EDGE_FALSE,
            )
            continue
        if node_kind == NODE_ACTIVATE_WINDOW:
            _execute_activate_window_node(
                node,
                anchors=anchors,
                stop_event=stop_event,
                on_log=on_log,
                dry_run=dry_run,
            )
            _emit_workflow_event(
                context,
                event_type="exit",
                workflow_id=workflow.get("id") or workflow_name,
                workflow_name=workflow_name,
                node_id=current_node_id,
                node_kind=node_kind,
                node_name=str(node.get("name") or current_node_id),
                status="ok",
            )
            current_node_id = _workflow_next_target(
                edge_index,
                current_node_id,
                EDGE_NEXT,
                EDGE_SUCCESS,
            )
            continue
        if node_kind == NODE_IMAGE_CONDITION:
            branch_kind = _evaluate_image_condition_node(
                node,
                anchors=anchors,
                project_dir=project_dir,
                screen_provider=screen_provider,
                stop_event=stop_event,
                dry_run=dry_run,
                context=context,
            )
            _emit_workflow_event(
                context,
                event_type="exit",
                workflow_id=workflow.get("id") or workflow_name,
                workflow_name=workflow_name,
                node_id=current_node_id,
                node_kind=node_kind,
                node_name=str(node.get("name") or current_node_id),
                status=branch_kind,
            )
            current_node_id = _workflow_next_target(
                edge_index,
                current_node_id,
                branch_kind,
                EDGE_FALSE,
            )
            continue
        if node_kind == NODE_SET_VARIABLE:
            _apply_set_variable_node(node, context)
            _emit_workflow_event(
                context,
                event_type="exit",
                workflow_id=workflow.get("id") or workflow_name,
                workflow_name=workflow_name,
                node_id=current_node_id,
                node_kind=node_kind,
                node_name=str(node.get("name") or current_node_id),
                status="ok",
            )
            current_node_id = _workflow_next_target(
                edge_index,
                current_node_id,
                EDGE_NEXT,
                EDGE_SUCCESS,
            )
            continue
        if node_kind == NODE_SUBFLOW:
            subflow_id = str(node.get("subflow_id") or "")
            if not subflow_id:
                raise PlaybackError(f"Subflow node '{current_node_id}' is missing subflow_id.")
            subflow = context["subflows"].get(subflow_id)
            if subflow is None:
                raise PlaybackError(f"Unknown subflow: {subflow_id}")
            input_mapping = _parse_name_mapping(str(node.get("input_mapping") or ""))
            output_mapping = _parse_name_mapping(str(node.get("output_mapping") or ""))
            _apply_subflow_inputs(context, input_mapping)
            _execute_workflow(
                _workflow_for_subflow_execution(subflow),
                script=script,
                anchors=anchors,
                project_dir=project_dir,
                screen_provider=screen_provider,
                input_controller=input_controller,
                stop_event=stop_event,
                on_log=on_log,
                dry_run=dry_run,
                context=context,
                workflow_name=subflow.name,
            )
            _apply_subflow_outputs(context, output_mapping)
            _emit_workflow_event(
                context,
                event_type="exit",
                workflow_id=workflow.get("id") or workflow_name,
                workflow_name=workflow_name,
                node_id=current_node_id,
                node_kind=node_kind,
                node_name=str(node.get("name") or current_node_id),
                status="ok",
            )
            current_node_id = _workflow_next_target(
                edge_index,
                current_node_id,
                EDGE_SUCCESS,
                EDGE_NEXT,
            )
            continue
        raise PlaybackError(f"Unsupported workflow node type: {node_kind}")


def _execute_action_node(
    node: dict[str, Any],
    *,
    script: VisualScript,
    anchors: dict[str, VisualAnchor],
    edge_index: dict[str, dict[str, list[str]]],
    project_dir: str | Path | None,
    screen_provider: Callable[[], ScreenFrame],
    input_controller: Any,
    stop_event: threading.Event,
    on_log: Callable[[str], None] | None,
    dry_run: bool,
    context: dict[str, Any],
) -> str | None:
    action_indices = _action_indices_for_node(node)
    if not action_indices:
        raise PlaybackError("Workflow action node references no actions.")
    for action_index in action_indices:
        if action_index < 0 or action_index >= len(script.actions):
            raise PlaybackError(f"Workflow action node references invalid index: {action_index}")
    _log(
        on_log,
        f"{node.get('name') or node.get('id') or 'action'}: execute actions "
        f"{', '.join(str(index + 1) for index in action_indices)}",
    )
    retry_counts: dict[int, int] = {}
    action_position = 0
    while action_position < len(action_indices):
        action_index = action_indices[action_position]
        action = script.actions[action_index]
        try:
            branch = _perform_recorded_action(
                action,
                action_index=action_index,
                anchors=anchors,
                project_dir=project_dir,
                screen_provider=screen_provider,
                input_controller=input_controller,
                stop_event=stop_event,
                on_log=on_log,
                dry_run=dry_run,
                context=context,
            )
            if branch is None or branch == EDGE_SUCCESS:
                action_position += 1
                continue
            if branch == EDGE_POST_UNMATCHED:
                retries = retry_counts.get(action_index, 0)
                if retries < 1:
                    retry_counts[action_index] = retries + 1
                    _log(
                        on_log,
                        f"{action_index + 1}: post-check unmatched, retrying once.",
                    )
                    continue
            target = _workflow_first_target(edge_index, node["id"], branch)
            if target is not None:
                return target
            if branch == EDGE_POST_UNMATCHED:
                target = _workflow_first_target(edge_index, node["id"], EDGE_TIMEOUT)
                if target is not None:
                    return target
                raise PlaybackTimeoutError(
                    f"Action {action_index + 1} post-checks did not match after retry."
                )
            return _workflow_next_target(edge_index, node["id"], EDGE_SUCCESS, EDGE_NEXT)
        except PlaybackTimeoutError as exc:
            policy = _normalize_timeout_policy(action.timeout_policy)
            has_timeout_edge = bool(edge_index.get(node["id"], {}).get(EDGE_TIMEOUT))
            if not has_timeout_edge and policy == TIMEOUT_NEXT:
                if action.type == MOVE_ANCHOR:
                    _log(
                        on_log,
                        f"{action_index + 1}: move anchor timeout, mouse was not moved: {exc}",
                    )
                    raise exc
                _log(on_log, f"{action_index + 1}: timeout, continuing: {exc}")
                action_position += 1
                continue
            target_index = action.timeout_target_index
            if (
                not has_timeout_edge
                and policy == TIMEOUT_RETRY_STEP
                and target_index in action_indices
            ):
                action_position = action_indices.index(target_index)
                continue
            timeout_target = _workflow_timeout_target(node["id"], action, script, edge_index)
            if timeout_target is None:
                raise exc
            _log(on_log, f"{action_index + 1}: timeout, jumping to {timeout_target}.")
            return timeout_target
    return _workflow_next_target(edge_index, node["id"], EDGE_SUCCESS, EDGE_NEXT)


def _screen_provider_for_workflow(
    workflow: dict[str, Any],
    screen_provider: Callable[[], ScreenFrame],
) -> Callable[[], ScreenFrame]:
    if not _workflow_has_window_hint(workflow):
        return screen_provider

    def provider() -> ScreenFrame:
        return capture_for_workflow(workflow, screen_provider)

    return provider


def _workflow_for_subflow_execution(subflow: WorkflowSubflow) -> dict[str, Any]:
    workflow = dict(subflow.workflow)
    workflow["id"] = subflow.id
    for key in WORKFLOW_WINDOW_KEYS:
        if workflow.get(key):
            continue
        value = getattr(subflow, key, None)
        if value:
            workflow[key] = value
    return workflow


def _execute_activate_window_node(
    node: dict[str, Any],
    *,
    anchors: dict[str, VisualAnchor],
    stop_event: threading.Event,
    on_log: Callable[[str], None] | None,
    dry_run: bool,
) -> None:
    anchor_id = str(node.get("anchor_id") or "")
    anchor = anchors.get(anchor_id)
    if anchor is None:
        raise PlaybackError(f"Activate-window node references a missing anchor: {anchor_id}.")
    timeout_ms = int(node.get("timeout_ms", DEFAULT_TIMEOUT_MS))
    retry_ms = int(node.get("retry_ms", DEFAULT_RETRY_MS))
    _log(on_log, f"{node.get('name') or 'activate_window'}: activate {anchor.name}")
    if dry_run:
        return
    deadline = time.monotonic() + timeout_ms / 1000
    while time.monotonic() <= deadline:
        _raise_if_stopped(stop_event)
        window = activate_window_for_anchor(anchor)
        if window is not None:
            _log(on_log, f"Activated window: {window.process_name} {window.title}".strip())
            return
        _sleep_ms(retry_ms, stop_event)
    raise PlaybackTimeoutError(f"Window not found before timeout: {anchor.name}.")


def _activate_anchor_window_for_click(
    anchor: VisualAnchor,
    *,
    stop_event: threading.Event,
    on_log: Callable[[str], None] | None,
) -> bool:
    if not (anchor.window_title or anchor.window_class or anchor.window_process):
        return False
    _raise_if_stopped(stop_event)
    window = activate_window_for_anchor(anchor)
    if window is not None:
        _log(on_log, f"Click target window active: {window.process_name} {window.title}".strip())
        _sleep_ms(120, stop_event)
        return True
    return False


def _activate_point_window_for_click(
    point: tuple[int, int] | None,
    *,
    stop_event: threading.Event,
    on_log: Callable[[str], None] | None,
) -> bool:
    if point is None:
        return False
    _raise_if_stopped(stop_event)
    window = activate_window_at_point(point)
    if window is not None:
        _log(on_log, f"Click point window active: {window.process_name} {window.title}".strip())
        _sleep_ms(120, stop_event)
        return True
    return False


def _anchor_log_label(anchor: VisualAnchor) -> str:
    name = str(anchor.name or "").strip()
    anchor_id = str(anchor.id or "").strip()
    if name and anchor_id and name != anchor_id:
        return f"'{name}' ({anchor_id})"
    return f"'{name or anchor_id}'"


def _anchor_for_action_match(anchor: VisualAnchor, action: RecordedAction) -> VisualAnchor:
    if action.type != MOVE_ANCHOR or anchor.match_method != MATCH_TEMPLATE_ORB:
        return anchor
    return replace(
        anchor,
        match_method=MATCH_TEMPLATE,
        threshold=min(anchor.threshold, 0.75),
    )


def _match_log_suffix(match: MatchResult | None) -> str:
    if match is None:
        return ""
    parts: list[str] = []
    if isinstance(match.confidence, (int, float)):
        parts.append(f"confidence {match.confidence:.3f}")
    if match.method:
        parts.append(f"method {match.method}")
    if match.message:
        parts.append(match.message)
    return f", {', '.join(parts)}" if parts else ""


def _action_indices_for_node(node: dict[str, Any]) -> list[int]:
    action_index = int(node.get("action_index", -1))
    raw_indices = node.get("action_indices")
    if isinstance(raw_indices, list):
        indices = [int(item) for item in raw_indices]
        return _ensure_primary_action_index(indices, action_index)
    if isinstance(raw_indices, str) and raw_indices.strip():
        indices = [int(item.strip()) for item in raw_indices.split(",") if item.strip()]
        return _ensure_primary_action_index(indices, action_index)
    return [action_index] if action_index >= 0 else []


def _ensure_primary_action_index(indices: list[int], action_index: int) -> list[int]:
    if action_index < 0:
        return indices
    ordered = [action_index, *indices] if action_index not in indices else indices
    deduped: list[int] = []
    for index in ordered:
        if index not in deduped:
            deduped.append(index)
    return deduped


def _perform_recorded_action(
    action: RecordedAction,
    *,
    action_index: int,
    anchors: dict[str, VisualAnchor],
    project_dir: str | Path | None,
    screen_provider: Callable[[], ScreenFrame],
    input_controller: Any,
    stop_event: threading.Event,
    on_log: Callable[[str], None] | None,
    dry_run: bool,
    context: dict[str, Any],
) -> str | None:
    step_number = action_index + 1
    action_started_at = time.monotonic()
    if action.delay_ms > 0 and not dry_run and action.type != CLICK_ANCHOR:
        _sleep_ms(action.delay_ms, stop_event)
    if action.type == WAIT:
        if not dry_run:
            _sleep_ms(action.timeout_ms, stop_event)
        return None
    if action.type in {PRESS_KEY, KEYPRESS} and action.key:
        _log(on_log, f"{step_number}: press {action.key}")
        if not dry_run:
            input_controller.press_key(action.key)
        return None
    if action.type == KEY_DOWN and action.key:
        _log(on_log, f"{step_number}: keydown {action.key}")
        if not dry_run:
            input_controller.key_down(action.key)
        return None
    if action.type == KEY_UP and action.key:
        _log(on_log, f"{step_number}: keyup {action.key}")
        if not dry_run:
            input_controller.key_up(action.key)
        return None
    if action.type == HOTKEY and action.keys:
        _log(on_log, f"{step_number}: hotkey {'+'.join(action.keys)}")
        if not dry_run:
            input_controller.hotkey(action.keys)
        return None
    if action.type == SCROLL:
        amount = int(action.amount or 0)
        _log(on_log, f"{step_number}: scroll {amount}")
        if not dry_run:
            input_controller.scroll(amount)
        return None
    if action.type not in {CLICK_ANCHOR, MOVE_ANCHOR, WAIT_IMAGE}:
        raise PlaybackError(f"Unsupported action type: {action.type}")
    if action.anchor_id is None or action.anchor_id not in anchors:
        raise PlaybackError(f"Action {step_number} references a missing anchor.")
    anchor = _anchor_for_action_match(anchors[action.anchor_id], action)
    if dry_run:
        frame = screen_provider()
        match = match_anchor_with_parent(
            frame.image,
            anchor,
            anchors,
            project_dir=project_dir,
        )
        _emit_anchor_event(
            context,
            anchor=anchor,
            action_index=action_index,
            action_type=action.type,
            ok=match.found,
            match=match,
            frame_origin=frame.origin,
        )
        target_point = (
            _move_point_from_match(match, action)
            if action.type == MOVE_ANCHOR
            else match.click_point
        )
        result = {
            "index": action_index,
            "type": action.type,
            "ok": match.found,
            "confidence": match.confidence,
            "method": match.method,
            "click_point": _add_points(target_point, frame.origin)
            if target_point is not None
            else None,
            "message": match.message,
        }
        context["results"].append(result)
        if not match.found:
            raise PlaybackTimeoutError(f"Anchor not found during dry run: {anchor.name}")
        return _evaluate_post_checks(
            action,
            action_index=action_index,
            anchors=anchors,
            project_dir=project_dir,
            screen_provider=screen_provider,
            stop_event=stop_event,
            on_log=on_log,
            context=context,
            dry_run=True,
        )
    try:
        match, frame = _wait_for_anchor(
            anchor,
            anchors,
            action.timeout_ms,
            action.retry_ms,
            screen_provider,
            project_dir,
            stop_event,
        )
    except PlaybackTimeoutError as exc:
        if action.type == CLICK_ANCHOR and context.get("coordinate_fallback_enabled"):
            fallback_point = _fallback_point_for_action(action)
            if fallback_point is not None:
                _log(
                    on_log,
                    f"{step_number}: image timeout for anchor {_anchor_log_label(anchor)}, "
                    f"coordinate fallback at {fallback_point}",
                )
                click_point = _jitter_click_point(
                    fallback_point,
                    int(context.get("click_jitter_px", 0)),
                )
                settle_ms = _click_settle_ms(action.delay_ms, action_started_at)
                if not _activate_anchor_window_for_click(
                    anchor,
                    stop_event=stop_event,
                    on_log=on_log,
                ):
                    _activate_point_window_for_click(
                        click_point,
                        stop_event=stop_event,
                        on_log=on_log,
                    )
                _click_input_controller(
                    input_controller,
                    click_point,
                    action.button or "left",
                    settle_ms=settle_ms,
                    stop_event=stop_event,
                )
                _log(
                    on_log,
                    f"{step_number}: fallback click sent for anchor {_anchor_log_label(anchor)}",
                )
                _emit_coordinate_fallback_event(
                    context,
                    anchor=anchor,
                    action_index=action_index,
                    action_type=action.type,
                    click_point=fallback_point,
                    message=str(exc),
                )
                return _evaluate_post_checks(
                    action,
                    action_index=action_index,
                    anchors=anchors,
                    project_dir=project_dir,
                    screen_provider=screen_provider,
                    stop_event=stop_event,
                    on_log=on_log,
                    context=context,
                    dry_run=False,
                )
        if (
            action.type == MOVE_ANCHOR
            and exc.match is not None
            and exc.frame is not None
            and exc.match.click_point is not None
            and exc.match.confidence >= MOVE_ANCHOR_LOW_CONFIDENCE_THRESHOLD
        ):
            move_point = _add_points(_move_point_from_match(exc.match, action), exc.frame.origin)
            if move_point is None:
                raise PlaybackError(f"Action {step_number} move target point is missing.") from exc
            _log(
                on_log,
                f"{step_number}: low-confidence move anchor {_anchor_log_label(anchor)} "
                f"accepted at {move_point}, confidence {exc.match.confidence:.3f}",
            )
            move_to = getattr(input_controller, "move_to", None)
            if not callable(move_to):
                raise PlaybackError("Input controller does not support mouse movement.") from exc
            move_to(move_point)
            _emit_anchor_event(
                context,
                anchor=anchor,
                action_index=action_index,
                action_type=action.type,
                ok=True,
                match=exc.match,
                frame_origin=exc.frame.origin,
                message=f"Accepted low-confidence move candidate after timeout: {exc}",
            )
            return None
        _emit_anchor_event(
            context,
            anchor=anchor,
            action_index=action_index,
            action_type=action.type,
            ok=False,
            match=exc.match,
            frame_origin=exc.frame.origin if exc.frame is not None else (0, 0),
            message=str(exc),
        )
        raise
    point = _add_points(match.click_point, frame.origin)
    if action.type != CLICK_ANCHOR:
        _emit_anchor_event(
            context,
            anchor=anchor,
            action_index=action_index,
            action_type=action.type,
            ok=True,
            match=match,
            frame_origin=frame.origin,
        )
    _log(
        on_log,
        f"{step_number}: found anchor {_anchor_log_label(anchor)} at {point}"
        f"{_match_log_suffix(match)}",
    )
    if action.type == MOVE_ANCHOR:
        move_point = _add_points(_move_point_from_match(match, action), frame.origin)
        if move_point is None:
            raise PlaybackError(f"Action {step_number} move target point is missing.")
        _log(
            on_log,
            f"{step_number}: move mouse to {move_point} for anchor {_anchor_log_label(anchor)}",
        )
        move_to = getattr(input_controller, "move_to", None)
        if not callable(move_to):
            raise PlaybackError("Input controller does not support mouse movement.")
        move_to(move_point)
        return None
    if action.type == CLICK_ANCHOR:
        click_point = _jitter_click_point(
            point,
            int(context.get("click_jitter_px", 0)),
            bbox=_offset_bbox(match.bbox, frame.origin),
        )
        settle_ms = _click_settle_ms(action.delay_ms, action_started_at)
        if not _activate_anchor_window_for_click(anchor, stop_event=stop_event, on_log=on_log):
            _activate_point_window_for_click(click_point, stop_event=stop_event, on_log=on_log)
        _log(
            on_log,
            f"{step_number}: click {action.button or 'left'} anchor "
            f"{_anchor_log_label(anchor)} at {point}, "
            f"target {click_point}, offset {anchor.click_offset_ratio}, "
            f"settle {action.delay_ms} ms",
        )
        _click_input_controller(
            input_controller,
            click_point,
            action.button or "left",
            settle_ms=settle_ms,
            stop_event=stop_event,
        )
        _log(on_log, f"{step_number}: click sent for anchor {_anchor_log_label(anchor)}")
        _emit_anchor_event(
            context,
            anchor=anchor,
            action_index=action_index,
            action_type=action.type,
            ok=True,
            match=match,
            frame_origin=frame.origin,
        )
        return _evaluate_post_checks(
            action,
            action_index=action_index,
            anchors=anchors,
            project_dir=project_dir,
            screen_provider=screen_provider,
            stop_event=stop_event,
            on_log=on_log,
            context=context,
            dry_run=False,
        )
    return None


def _evaluate_post_checks(
    action: RecordedAction,
    *,
    action_index: int,
    anchors: dict[str, VisualAnchor],
    project_dir: str | Path | None,
    screen_provider: Callable[[], ScreenFrame],
    stop_event: threading.Event,
    on_log: Callable[[str], None] | None,
    context: dict[str, Any],
    dry_run: bool,
) -> str | None:
    if action.type != CLICK_ANCHOR or not action.post_checks:
        return None
    for post_check in action.post_checks:
        anchor_id = str(post_check.get("anchor_id") or "")
        anchor = anchors.get(anchor_id)
        if anchor is None:
            raise PlaybackError(f"Post-check references a missing anchor: {anchor_id}")
        timeout_ms = int(post_check.get("timeout_ms", action.timeout_ms))
        retry_ms = int(post_check.get("retry_ms", action.retry_ms))
        try:
            if dry_run:
                frame = screen_provider()
                match = match_anchor_with_parent(
                    frame.image,
                    anchor,
                    anchors,
                    project_dir=project_dir,
                )
                if not match.found:
                    raise PlaybackTimeoutError(
                        f"Post-check not matched: {anchor.name}. {match.message}",
                        frame=frame,
                        match=match,
                        anchor_id=anchor.id,
                        anchor_name=anchor.name,
                    )
            else:
                match, frame = _wait_for_anchor(
                    anchor,
                    anchors,
                    timeout_ms,
                    retry_ms,
                    screen_provider,
                    project_dir,
                    stop_event,
                )
        except PlaybackTimeoutError as exc:
            _log(
                on_log,
                f"{action_index + 1}: post-check missed {_anchor_log_label(anchor)}: {exc}",
            )
            _emit_anchor_event(
                context,
                anchor=anchor,
                action_index=action_index,
                action_type="post_check",
                ok=False,
                match=exc.match,
                frame_origin=exc.frame.origin if exc.frame is not None else (0, 0),
                message=str(exc),
            )
            continue
        _emit_anchor_event(
            context,
            anchor=anchor,
            action_index=action_index,
            action_type="post_check",
            ok=True,
            match=match,
            frame_origin=frame.origin,
        )
        edge = str(post_check.get("edge") or post_check.get("id") or EDGE_SUCCESS)
        _log(
            on_log,
            f"{action_index + 1}: post-check matched {_anchor_log_label(anchor)}"
            f"{_match_log_suffix(match)}, edge {edge}",
        )
        return edge
    labels = [
        _anchor_log_label(anchors[str(item.get("anchor_id") or "")])
        for item in action.post_checks
        if str(item.get("anchor_id") or "") in anchors
    ]
    suffix = f": {', '.join(labels)}" if labels else ""
    _log(on_log, f"{action_index + 1}: no post-check matched{suffix}")
    return EDGE_POST_UNMATCHED


def _evaluate_condition_node(node: dict[str, Any], context: dict[str, Any]) -> bool:
    expression = str(node.get("condition_expression") or "").strip()
    if expression:
        return _evaluate_condition_expression(expression, context)
    conditions = _condition_list_from_node(node)
    if conditions:
        return _evaluate_condition_list(conditions, context)
    source_type = str(node.get("source_type") or "parameter")
    source_name = str(node.get("source_name") or node.get("parameter_id") or "")
    operator = str(node.get("operator") or "truthy")
    expected_value = node.get("value")
    current_value = _condition_source_value(source_type, source_name, context)
    return _evaluate_single_condition_value(current_value, operator, expected_value)


def _evaluate_loop_node(
    node: dict[str, Any],
    context: dict[str, Any],
    workflow_name: str,
) -> str:
    node_id = str(node.get("id") or "")
    loop_count = max(0, int(node.get("loop_count") or 0))
    key = f"{workflow_name}:{node_id}"
    loop_counts = context.setdefault("loop_counts", {})
    current_count = int(loop_counts.get(key, 0))
    if current_count < loop_count:
        loop_counts[key] = current_count + 1
        return EDGE_TRUE
    loop_counts[key] = 0
    return EDGE_DONE


def _condition_list_from_node(node: dict[str, Any]) -> list[dict[str, Any]]:
    raw_value = node.get("conditions")
    if isinstance(raw_value, list):
        return [dict(item) for item in raw_value if isinstance(item, dict)]
    if isinstance(raw_value, str) and raw_value.strip():
        try:
            parsed = json.loads(raw_value)
        except json.JSONDecodeError:
            return []
        if isinstance(parsed, list):
            return [dict(item) for item in parsed if isinstance(item, dict)]
    return []


def _evaluate_condition_list(
    conditions: list[dict[str, Any]],
    context: dict[str, Any],
) -> bool:
    result: bool | None = None
    for condition in conditions:
        source_type = str(condition.get("source_type") or "parameter")
        source_name = str(condition.get("source_name") or "")
        operator = str(condition.get("operator") or "truthy")
        expected_value = condition.get("value")
        current_value = _condition_source_value(source_type, source_name, context)
        condition_result = _evaluate_single_condition_value(
            current_value,
            operator,
            expected_value,
        )
        if result is None:
            result = condition_result
            continue
        joiner = str(condition.get("join") or "and").lower()
        result = (result or condition_result) if joiner == "or" else (result and condition_result)
    return bool(result)


def _evaluate_single_condition_value(
    current_value: Any,
    operator: str,
    expected_value: Any,
) -> bool:
    if operator == "equals":
        return str(current_value) == str(expected_value)
    if operator == "not_equals":
        return str(current_value) != str(expected_value)
    if operator == "contains":
        return str(expected_value) in str(current_value) if current_value is not None else False
    if operator == "not_contains":
        return str(expected_value) not in str(current_value) if current_value is not None else True
    if operator == "greater_than":
        return _compare_numbers(current_value, expected_value, ">")
    if operator == "less_than":
        return _compare_numbers(current_value, expected_value, "<")
    if operator == "greater_or_equal":
        return _compare_numbers(current_value, expected_value, ">=")
    if operator == "less_or_equal":
        return _compare_numbers(current_value, expected_value, "<=")
    if operator == "falsy":
        return not bool(current_value)
    return bool(current_value)


def _evaluate_condition_expression(expression: str, context: dict[str, Any]) -> bool:
    try:
        tree = ast.parse(expression, mode="eval")
        return bool(_eval_condition_ast(tree.body, context))
    except Exception as exc:  # noqa: BLE001 - surface bad user expressions clearly.
        raise PlaybackError(f"Invalid condition expression '{expression}': {exc}") from exc


def _eval_condition_ast(node: ast.AST, context: dict[str, Any]) -> Any:
    if isinstance(node, ast.BoolOp):
        values = [_eval_condition_ast(value, context) for value in node.values]
        if isinstance(node.op, ast.And):
            return all(bool(value) for value in values)
        if isinstance(node.op, ast.Or):
            return any(bool(value) for value in values)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        return not bool(_eval_condition_ast(node.operand, context))
    if isinstance(node, ast.Compare):
        left = _eval_condition_ast(node.left, context)
        for operator, comparator in zip(node.ops, node.comparators, strict=True):
            right = _eval_condition_ast(comparator, context)
            if not _eval_ast_compare(left, operator, right):
                return False
            left = right
        return True
    if isinstance(node, ast.Name):
        return _lookup_context_name(context, node.id)
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "value":
        if len(node.args) != 1:
            raise ValueError("value() expects exactly one name")
        return _lookup_context_name(context, str(_eval_condition_ast(node.args[0], context)))
    raise ValueError(f"unsupported expression element: {type(node).__name__}")


def _eval_ast_compare(left: Any, operator: ast.cmpop, right: Any) -> bool:
    if isinstance(operator, ast.Eq):
        return str(left) == str(right)
    if isinstance(operator, ast.NotEq):
        return str(left) != str(right)
    if isinstance(operator, ast.Gt):
        return _compare_numbers(left, right, ">")
    if isinstance(operator, ast.Lt):
        return _compare_numbers(left, right, "<")
    if isinstance(operator, ast.GtE):
        return _compare_numbers(left, right, ">=")
    if isinstance(operator, ast.LtE):
        return _compare_numbers(left, right, "<=")
    if isinstance(operator, ast.In):
        return str(left) in str(right)
    if isinstance(operator, ast.NotIn):
        return str(left) not in str(right)
    raise ValueError(f"unsupported comparison operator: {type(operator).__name__}")


def _evaluate_switch_node(node: dict[str, Any], context: dict[str, Any]) -> str:
    source_type = str(node.get("source_type") or "parameter")
    source_name = str(node.get("source_name") or "")
    current_value = str(_condition_source_value(source_type, source_name, context))
    for index in range(1, 4):
        case_value = str(node.get(f"case_{index}_value") or "")
        if case_value and current_value == case_value:
            return f"case_{index}"
    return "default"


def _evaluate_image_condition_node(
    node: dict[str, Any],
    *,
    anchors: dict[str, VisualAnchor],
    project_dir: str | Path | None,
    screen_provider: Callable[[], ScreenFrame],
    stop_event: threading.Event,
    dry_run: bool,
    context: dict[str, Any],
) -> str:
    anchor_id = str(node.get("anchor_id") or "")
    if not anchor_id or anchor_id not in anchors:
        raise PlaybackError(f"Image condition references a missing anchor: {anchor_id}")
    anchor = anchors[anchor_id]
    node_name = str(node.get("name") or node.get("id") or "image_condition")
    on_log = context.get("on_log")
    timeout_ms = int(node.get("timeout_ms", DEFAULT_TIMEOUT_MS))
    retry_ms = int(node.get("retry_ms", DEFAULT_RETRY_MS))
    _log(
        on_log,
        f"{node_name}: image check {_anchor_log_label(anchor)}, wait {timeout_ms} ms",
    )
    if dry_run:
        frame = screen_provider()
        match = match_anchor_with_parent(
            frame.image,
            anchor,
            anchors,
            project_dir=project_dir,
        )
        _emit_anchor_event(
            context,
            anchor=anchor,
            action_index=None,
            action_type=WAIT_IMAGE,
            ok=match.found,
            match=match,
            frame_origin=frame.origin,
        )
        branch = EDGE_FOUND if match.found else EDGE_NOT_FOUND
        _log(
            on_log,
            f"{node_name}: image check {branch} {_anchor_log_label(anchor)}"
            f"{_match_log_suffix(match)}",
        )
        return branch
    try:
        match, frame = _wait_for_anchor(
            anchor,
            anchors,
            timeout_ms,
            retry_ms,
            screen_provider,
            project_dir,
            stop_event,
        )
    except PlaybackTimeoutError as exc:
        _emit_anchor_event(
            context,
            anchor=anchor,
            action_index=None,
            action_type=WAIT_IMAGE,
            ok=False,
            match=exc.match,
            frame_origin=exc.frame.origin if exc.frame is not None else (0, 0),
            message=str(exc),
        )
        _log(
            on_log,
            f"{node_name}: image check not_found {_anchor_log_label(anchor)}: {exc}",
        )
        return EDGE_NOT_FOUND
    _emit_anchor_event(
        context,
        anchor=anchor,
        action_index=None,
        action_type=WAIT_IMAGE,
        ok=True,
        match=match,
        frame_origin=frame.origin,
    )
    _log(
        on_log,
        f"{node_name}: image check found {_anchor_log_label(anchor)}"
        f"{_match_log_suffix(match)}{f': {match.message}' if match.message else ''}",
    )
    return EDGE_FOUND


def _apply_set_variable_node(node: dict[str, Any], context: dict[str, Any]) -> None:
    variable_name = str(node.get("variable_name") or "")
    if not variable_name:
        raise PlaybackError("Set-variable node is missing variable_name.")
    source_type = str(node.get("source_type") or "literal")
    if source_type == "parameter":
        value = context["parameters"].get(str(node.get("source_name") or ""))
    elif source_type in {"variable", "node_parameter"}:
        value = context["variables"].get(str(node.get("source_name") or ""))
    else:
        value = node.get("value")
    context["variables"][variable_name] = value


def _condition_source_value(
    source_type: str,
    source_name: str,
    context: dict[str, Any],
) -> Any:
    if source_type in {"variable", "node_parameter"}:
        return context["variables"].get(source_name)
    if source_type == "literal":
        return source_name
    return context["parameters"].get(source_name)


def _compare_numbers(left: Any, right: Any, operator: str) -> bool:
    left_number = _float_or_none(left)
    right_number = _float_or_none(right)
    if left_number is None or right_number is None:
        return False
    if operator == ">":
        return left_number > right_number
    if operator == "<":
        return left_number < right_number
    if operator == ">=":
        return left_number >= right_number
    if operator == "<=":
        return left_number <= right_number
    return False


def _float_or_none(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _parse_name_mapping(raw_value: str) -> dict[str, str]:
    mapping: dict[str, str] = {}
    for item in raw_value.replace("\n", ",").split(","):
        if "=" not in item:
            continue
        left, right = item.split("=", 1)
        left = left.strip()
        right = right.strip()
        if left and right:
            mapping[left] = right
    return mapping


def _lookup_context_name(context: dict[str, Any], name: str) -> Any:
    if name in context["variables"]:
        return context["variables"][name]
    if name in context["parameters"]:
        return context["parameters"][name]
    return name


def _apply_subflow_inputs(context: dict[str, Any], mapping: dict[str, str]) -> None:
    for local_name, source_name in mapping.items():
        context["variables"][local_name] = _lookup_context_name(context, source_name)


def _apply_subflow_outputs(context: dict[str, Any], mapping: dict[str, str]) -> None:
    for target_name, local_name in mapping.items():
        if local_name in context["variables"]:
            context["variables"][target_name] = context["variables"][local_name]


def _workflow_timeout_target(
    current_node_id: str,
    action: RecordedAction,
    script: VisualScript,
    edge_index: dict[str, dict[str, list[str]]],
) -> str | None:
    timeout_targets = edge_index.get(current_node_id, {}).get(EDGE_TIMEOUT, [])
    if timeout_targets:
        return timeout_targets[0]
    policy = _normalize_timeout_policy(action.timeout_policy)
    if policy == TIMEOUT_STOP:
        return None
    if policy == TIMEOUT_RETRY_STEP:
        target_index = action.timeout_target_index
        if target_index is None or target_index < 0 or target_index >= len(script.actions):
            raise PlaybackError("Invalid timeout target step configured for action.")
        return action_node_id(target_index)
    return _workflow_next_target(edge_index, current_node_id, EDGE_SUCCESS, EDGE_NEXT)


def _workflow_edge_index(edges: list[dict[str, Any]]) -> dict[str, dict[str, list[str]]]:
    index: dict[str, dict[str, list[str]]] = {}
    for edge in edges:
        source = str(edge.get("source") or "")
        target = str(edge.get("target") or "")
        kind = str(edge.get("kind") or EDGE_NEXT)
        if not source or not target:
            continue
        index.setdefault(source, {}).setdefault(kind, []).append(target)
    return index


def _workflow_entry_id(
    workflow: dict[str, Any],
    node_map: dict[str, dict[str, Any]],
    edges: list[dict[str, Any]],
) -> str | None:
    entry = str(workflow.get("entry") or "")
    if entry and entry in node_map:
        return entry
    for node_id, node in node_map.items():
        if _workflow_node_kind(node) == NODE_START:
            return node_id
    incoming = {str(edge.get("target")) for edge in edges if edge.get("target")}
    for node_id in node_map:
        if node_id not in incoming:
            return node_id
    return next(iter(node_map), None)


def _workflow_node_kind(node: dict[str, Any]) -> str:
    if "action_index" in node or "action_indices" in node:
        return NODE_ACTION
    return str(node.get("node_kind") or NODE_CONDITION)


def _workflow_next_target(
    edge_index: dict[str, dict[str, list[str]]],
    source_id: str,
    *preferred_kinds: str,
) -> str | None:
    kinds = edge_index.get(source_id, {})
    for kind in preferred_kinds:
        targets = kinds.get(kind)
        if targets:
            return targets[0]
    for targets in kinds.values():
        if targets:
            return targets[0]
    return None


def _workflow_first_target(
    edge_index: dict[str, dict[str, list[str]]],
    source_id: str,
    *preferred_kinds: str,
) -> str | None:
    kinds = edge_index.get(source_id, {})
    for kind in preferred_kinds:
        targets = kinds.get(kind)
        if targets:
            return targets[0]
    return None


def _resolve_runtime_parameters(
    parameters: list[RuntimeParameter],
    runtime_values: dict[str, Any] | None,
) -> dict[str, Any]:
    values = dict(runtime_values or {})
    resolved = {}
    for parameter in parameters:
        raw_value = values.get(parameter.id, parameter.default)
        resolved[parameter.id] = _coerce_runtime_value(parameter.type, raw_value, parameter.default)
    for key, value in values.items():
        if key not in resolved:
            resolved[key] = value
    return resolved


def _emit_anchor_event(
    context: dict[str, Any],
    *,
    anchor: VisualAnchor,
    action_index: int | None,
    action_type: str,
    ok: bool,
    match: MatchResult | None,
    frame_origin: tuple[int, int],
    message: str = "",
) -> None:
    bbox = None
    click_point = None
    if match is not None:
        bbox = _offset_bbox(match.bbox, frame_origin)
        click_point = _add_points(match.click_point, frame_origin)
    event = {
        "kind": "anchor_match",
        "ok": ok,
        "action_index": action_index,
        "action_type": action_type,
        "anchor_id": anchor.id,
        "anchor_name": anchor.name,
        "bbox": bbox,
        "click_point": click_point,
        "confidence": match.confidence if match is not None else 0.0,
        "method": match.method if match is not None else anchor.match_method,
        "message": message or (match.message if match is not None else ""),
    }
    artifacts: _ExecutionArtifacts | None = context.get("artifacts")
    if artifacts is not None:
        artifacts.add_event(event)
    callback = context.get("on_event")
    if callback is not None:
        callback(event)


def _emit_workflow_event(
    context: dict[str, Any],
    *,
    event_type: str,
    workflow_id: str,
    workflow_name: str,
    node_id: str,
    node_kind: str,
    node_name: str,
    status: str = "",
) -> None:
    event = {
        "kind": "workflow_node",
        "event": event_type,
        "workflow_id": workflow_id,
        "workflow_name": workflow_name,
        "node_id": node_id,
        "node_kind": node_kind,
        "node_name": node_name,
        "status": status,
    }
    artifacts: _ExecutionArtifacts | None = context.get("artifacts")
    if artifacts is not None:
        artifacts.add_event(event)
    log_callback = context.get("on_log")
    if log_callback is not None:
        if event_type == "enter":
            _log(
                log_callback,
                f"[workflow:{workflow_name}] enter {node_name} ({node_kind})",
            )
        elif event_type == "exit":
            status_label = status or "ok"
            _log(
                log_callback,
                f"[workflow:{workflow_name}] exit {node_name} ({node_kind}) -> {status_label}",
            )
    callback = context.get("on_event")
    if callback is not None:
        callback(event)


def _validate_workflow_structure(
    workflow: dict[str, Any],
    *,
    workflow_name: str,
    actions: list[RecordedAction],
    anchors: list[VisualAnchor],
    parameter_ids: set[str],
    variable_ids: set[str],
    known_subflows: set[str],
) -> list[str]:
    issues: list[str] = []
    node_map = {str(node.get("id")): node for node in workflow.get("nodes", []) if node.get("id")}
    if not node_map:
        return issues
    entry = _workflow_entry_id(workflow, node_map, workflow.get("edges", []))
    if not entry or entry not in node_map:
        issues.append(f"Workflow '{workflow_name}' is missing a valid entry node.")
    start_nodes = [
        node_id for node_id, node in node_map.items() if _workflow_node_kind(node) == NODE_START
    ]
    if len(start_nodes) != 1:
        issues.append(f"Workflow '{workflow_name}' must contain exactly one start node.")

    anchor_ids = {anchor.id for anchor in anchors}
    incoming: dict[str, int] = {node_id: 0 for node_id in node_map}
    outgoing: dict[str, int] = {node_id: 0 for node_id in node_map}
    edge_index = _workflow_edge_index(workflow.get("edges", []))
    for edge in workflow.get("edges", []):
        source = str(edge.get("source") or "")
        target = str(edge.get("target") or "")
        if source not in node_map:
            issues.append(f"Workflow '{workflow_name}' has an edge from unknown node '{source}'.")
            continue
        if target not in node_map:
            issues.append(f"Workflow '{workflow_name}' has an edge to unknown node '{target}'.")
            continue
        outgoing[source] += 1
        incoming[target] += 1

    for node_id, node in node_map.items():
        node_kind = _workflow_node_kind(node)
        if node_kind == NODE_ACTION:
            action_indices = _action_indices_for_node(node)
            if not action_indices:
                issues.append(
                    f"Workflow '{workflow_name}' action node '{node_id}' references no actions."
                )
                continue
            for action_index in action_indices:
                if action_index < 0 or action_index >= len(actions):
                    issues.append(
                        "Workflow "
                        f"'{workflow_name}' action node '{node_id}' references invalid action "
                        f"{action_index}."
                    )
                    continue
                action = actions[action_index]
                if action.anchor_id and action.anchor_id not in anchor_ids:
                    issues.append(
                        "Workflow "
                        f"'{workflow_name}' action node '{node_id}' references missing anchor "
                        f"'{action.anchor_id}'."
                    )
        elif node_kind == NODE_IMAGE_CONDITION:
            anchor_id = str(node.get("anchor_id") or "")
            if not anchor_id or anchor_id not in anchor_ids:
                issues.append(
                    "Workflow "
                    f"'{workflow_name}' image-condition node '{node_id}' references missing "
                    "anchor."
                )
        elif node_kind == NODE_ACTIVATE_WINDOW:
            anchor_id = str(node.get("anchor_id") or "")
            if not anchor_id or anchor_id not in anchor_ids:
                issues.append(
                    "Workflow "
                    f"'{workflow_name}' activate-window node '{node_id}' references missing "
                    "anchor."
                )
        elif node_kind in {NODE_CONDITION, NODE_SWITCH}:
            source_name = str(node.get("source_name") or "")
            source_type = str(node.get("source_type") or "parameter")
            if source_type == "parameter" and source_name and source_name not in parameter_ids:
                issues.append(
                    "Workflow "
                    f"'{workflow_name}' condition node '{node_id}' references unknown parameter "
                    f"'{source_name}'."
                )
            if source_type == "variable" and source_name and source_name not in variable_ids:
                issues.append(
                    "Workflow "
                    f"'{workflow_name}' condition node '{node_id}' references unknown variable "
                    f"'{source_name}'."
                )
        elif node_kind == NODE_SUBFLOW:
            subflow_id = str(node.get("subflow_id") or "")
            if not subflow_id or subflow_id not in known_subflows:
                issues.append(
                    "Workflow "
                    f"'{workflow_name}' subflow node '{node_id}' references unknown subflow."
                )
        elif node_kind == NODE_LOOP:
            loop_body_id = str(node.get("loop_body_id") or "")
            if loop_body_id and loop_body_id not in known_subflows:
                issues.append(
                    "Workflow "
                    f"'{workflow_name}' loop node '{node_id}' references unknown loop body."
                )
        elif node_kind == NODE_SET_VARIABLE:
            variable_name = str(node.get("variable_name") or "")
            if not variable_name:
                issues.append(
                    "Workflow "
                    f"'{workflow_name}' set-variable node '{node_id}' is missing variable_name."
                )
        elif node_kind not in {
            NODE_START,
            NODE_END,
            NODE_ACTIVATE_WINDOW,
            NODE_WAIT,
            NODE_LOOP,
            NODE_MERGE,
            NODE_SWITCH,
        }:
            issues.append(
                f"Workflow '{workflow_name}' contains unsupported node type '{node_kind}'."
            )

        if node_kind != NODE_END and outgoing.get(node_id, 0) == 0:
            issues.append(f"Workflow '{workflow_name}' node '{node_id}' has no outgoing edge.")
        if node_kind != NODE_START and incoming.get(node_id, 0) == 0:
            issues.append(f"Workflow '{workflow_name}' node '{node_id}' is unreachable.")

        if node_kind == NODE_CONDITION:
            if not edge_index.get(node_id, {}).get(EDGE_TRUE):
                issues.append(
                    "Workflow "
                    f"'{workflow_name}' condition node '{node_id}' is missing a true branch."
                )
            if not edge_index.get(node_id, {}).get(EDGE_FALSE):
                issues.append(
                    "Workflow "
                    f"'{workflow_name}' condition node '{node_id}' is missing a false branch."
                )
        if node_kind == NODE_LOOP:
            loop_body_id = str(node.get("loop_body_id") or "")
            if not loop_body_id and not edge_index.get(node_id, {}).get(EDGE_TRUE):
                issues.append(
                    f"Workflow '{workflow_name}' loop node '{node_id}' is missing a body branch."
                )
            if not edge_index.get(node_id, {}).get(EDGE_DONE):
                issues.append(
                    f"Workflow '{workflow_name}' loop node '{node_id}' is missing a done branch."
                )
        if node_kind == NODE_SWITCH:
            has_case = any(
                edge_index.get(node_id, {}).get(f"case_{index}") for index in range(1, 4)
            )
            if not has_case:
                issues.append(
                    f"Workflow '{workflow_name}' switch node '{node_id}' is missing case branches."
                )
            if not edge_index.get(node_id, {}).get("default"):
                issues.append(
                    f"Workflow '{workflow_name}' switch node '{node_id}' is missing default branch."
                )
    return issues


class _DryRunInputController:
    def press_key(self, key: str) -> None:
        return None

    def key_down(self, key: str) -> None:
        return None

    def key_up(self, key: str) -> None:
        return None

    def hotkey(self, keys: list[str]) -> None:
        return None

    def click(self, point: tuple[int, int], button: str = "left") -> None:
        return None

    def move_to(self, point: tuple[int, int]) -> None:
        return None

    def scroll(self, amount: int) -> None:
        return None


class InputController:
    def __init__(self) -> None:
        try:
            from pynput import keyboard, mouse
        except ImportError as exc:
            raise OptionalDependencyError("pynput is required for local playback.") from exc
        self._keyboard_module = keyboard
        self._mouse_module = mouse
        self._keyboard = keyboard.Controller()
        self._mouse = mouse.Controller()

    def press_key(self, key: str) -> None:
        self.key_down(key)
        self.key_up(key)

    def key_down(self, key: str) -> None:
        resolved = self._resolve_key(key)
        self._keyboard.press(resolved)

    def key_up(self, key: str) -> None:
        resolved = self._resolve_key(key)
        self._keyboard.release(resolved)

    def hotkey(self, keys: list[str]) -> None:
        resolved = [self._resolve_key(key) for key in keys]
        for key in resolved:
            self._keyboard.press(key)
        for key in reversed(resolved):
            self._keyboard.release(key)

    def click(self, point: tuple[int, int], button: str = "left") -> None:
        self.move_to(point)
        self.click_current(button)

    def move_to(self, point: tuple[int, int]) -> None:
        if sys.platform == "win32" and _windows_set_cursor_pos(point):
            return
        self._mouse.position = point

    def click_current(self, button: str = "left") -> None:
        if sys.platform == "win32" and _windows_mouse_click(button):
            return
        resolved = self._resolve_button(button)
        self._mouse.press(resolved)
        time.sleep(0.08)
        self._mouse.release(resolved)
        time.sleep(0.03)

    def scroll(self, amount: int) -> None:
        self._mouse.scroll(0, amount)

    def _resolve_key(self, raw_value: str) -> Any:
        value = raw_value.lower()
        if len(raw_value) == 1:
            return raw_value
        return getattr(self._keyboard_module.Key, value, raw_value)

    def _resolve_button(self, raw_value: str) -> Any:
        return getattr(self._mouse_module.Button, raw_value.lower(), self._mouse_module.Button.left)


def _click_input_controller(
    input_controller: Any,
    point: tuple[int, int] | None,
    button: str,
    *,
    settle_ms: int,
    stop_event: threading.Event,
) -> None:
    if point is None:
        raise PlaybackError("Click target point is missing.")
    move_to = getattr(input_controller, "move_to", None)
    click_current = getattr(input_controller, "click_current", None)
    if callable(move_to) and callable(click_current):
        move_to(point)
        if settle_ms > 0:
            _sleep_ms(settle_ms, stop_event)
        else:
            _sleep_ms(120, stop_event)
        click_current(button)
        return
    input_controller.click(point, button)


def _windows_set_cursor_pos(point: tuple[int, int]) -> bool:
    try:
        import ctypes
    except Exception:
        return False
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    return bool(user32.SetCursorPos(int(point[0]), int(point[1])))


def _windows_mouse_click(button: str) -> bool:
    try:
        import ctypes
    except Exception:
        return False
    flags_by_button = {
        "left": (0x0002, 0x0004),
        "right": (0x0008, 0x0010),
        "middle": (0x0020, 0x0040),
    }
    down_flag, up_flag = flags_by_button.get(button.lower(), flags_by_button["left"])
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.mouse_event(down_flag, 0, 0, 0, 0)
    time.sleep(0.08)
    user32.mouse_event(up_flag, 0, 0, 0, 0)
    time.sleep(0.03)
    return True


def _click_settle_ms(delay_ms: int, action_started_at: float) -> int:
    elapsed_ms = round((time.monotonic() - action_started_at) * 1000)
    remaining_ms = max(0, int(delay_ms) - elapsed_ms)
    if remaining_ms > 0:
        return remaining_ms
    return 100


def _jitter_click_point(
    point: tuple[int, int] | None,
    radius_px: int,
    *,
    bbox: tuple[int, int, int, int] | None = None,
) -> tuple[int, int] | None:
    if point is None or radius_px <= 0:
        return point
    radius = int(radius_px)
    if bbox is not None:
        radius = min(radius, max(0, bbox[2] // 10), max(0, bbox[3] // 10))
    if radius <= 0:
        return point
    x = point[0] + random.randint(-radius, radius)
    y = point[1] + random.randint(-radius, radius)
    if bbox is not None:
        left, top, width, height = bbox
        x = max(left, min(left + max(0, width - 1), x))
        y = max(top, min(top + max(0, height - 1), y))
    return (x, y)


def _move_point_from_match(match: MatchResult, action: RecordedAction) -> tuple[int, int] | None:
    ratio = action.move_offset_ratio
    if ratio is None or match.bbox is None:
        return match.click_point
    left, top, width, height = match.bbox
    ratio_x, ratio_y = ratio
    return (
        round(left + max(1, width) * ratio_x),
        round(top + max(1, height) * ratio_y),
    )


def _fallback_point_for_action(action: RecordedAction) -> tuple[int, int] | None:
    if action.fallback_window_ratio is not None:
        window = find_window_for_action(action)
        if window is not None:
            left, top, right, bottom = window.rect
            ratio_x, ratio_y = action.fallback_window_ratio
            return (
                round(left + max(1, right - left) * ratio_x),
                round(top + max(1, bottom - top) * ratio_y),
            )
    return action.fallback_screen_point


def _emit_coordinate_fallback_event(
    context: dict[str, Any],
    *,
    anchor: VisualAnchor,
    action_index: int | None,
    action_type: str,
    click_point: tuple[int, int],
    message: str,
) -> None:
    event = {
        "kind": "anchor_match",
        "ok": True,
        "fallback": True,
        "action_index": action_index,
        "action_type": action_type,
        "anchor_id": anchor.id,
        "anchor_name": anchor.name,
        "confidence": 0.0,
        "bbox": None,
        "click_point": click_point,
        "method": "coordinate_fallback",
        "message": message,
    }
    context["artifacts"].add_event(event)
    on_event = context.get("on_event")
    if on_event is not None:
        on_event(event)


class RecorderSession:
    def __init__(
        self,
        project_dir: str | Path,
        *,
        crop_size: int = DEFAULT_CROP_SIZE,
        on_change: Callable[[VisualScript], None] | None = None,
        on_log: Callable[[str], None] | None = None,
        emergency_stop_key: str | None = None,
        emergency_stop_combo: set[str] | None = None,
        on_stop_requested: Callable[[], None] | None = None,
        ignored_regions: Callable[[], list[tuple[int, int, int, int]]] | None = None,
    ) -> None:
        self.project_dir = Path(project_dir)
        self.anchor_dir = self.project_dir / "anchors"
        self.crop_size = crop_size
        self.on_change = on_change
        self.on_log = on_log
        self.emergency_stop_key = emergency_stop_key.lower() if emergency_stop_key else None
        self.emergency_stop_combo = emergency_stop_combo or set()
        self.on_stop_requested = on_stop_requested
        self.ignored_regions = ignored_regions
        self.script = VisualScript()
        self._mouse_listener: Any | None = None
        self._keyboard_listener: Any | None = None
        self._polling_stop = threading.Event()
        self._polling_thread: threading.Thread | None = None
        self._low_level_hook_thread: threading.Thread | None = None
        self._low_level_hook_thread_id: int | None = None
        self._low_level_hook_handle: int | None = None
        self._low_level_hook_proc: Any | None = None
        self._raw_input_thread: threading.Thread | None = None
        self._raw_input_thread_id: int | None = None
        self._raw_input_window: int | None = None
        self._raw_input_wnd_proc: Any | None = None
        self._capture_queue: queue.Queue[
            tuple[int, int, str, str, ScreenFrame | None, WindowInfo | None] | None
        ] = queue.Queue()
        self._capture_worker: threading.Thread | None = None
        self._started_at = 0.0
        self._last_action_at = 0.0
        self._last_click_at = 0.0
        self._last_click_point: tuple[int, int] | None = None
        self._pressed_keys: set[str] = set()
        self._recorded_key_downs: dict[str, str] = {}
        self._last_alt_tap_at = 0.0
        self._active_subflow_start_index: int | None = None
        self._active_subflow_id: str | None = None
        self._pending_parent_anchor: VisualAnchor | None = None
        self._pending_move_anchor: tuple[
            VisualAnchor, ScreenFrame, WindowInfo | None, tuple[int, int]
        ] | None = None
        self._lock = threading.Lock()

    def start(self) -> None:
        try:
            from pynput import keyboard, mouse
        except ImportError as exc:
            raise OptionalDependencyError("pynput is required for recording input.") from exc
        self.project_dir.mkdir(parents=True, exist_ok=True)
        self.anchor_dir.mkdir(parents=True, exist_ok=True)
        self._started_at = time.monotonic()
        self._last_action_at = self._started_at
        self._polling_stop.clear()
        self._capture_queue = queue.Queue()
        self._pending_parent_anchor = None
        self._pressed_keys.clear()
        self._recorded_key_downs.clear()
        self._last_alt_tap_at = 0.0
        self._active_subflow_start_index = None
        self._active_subflow_id = None
        self._capture_worker = threading.Thread(
            target=self._process_capture_queue,
            name="visual-recorder-capture-worker",
            daemon=True,
        )
        self._capture_worker.start()
        self._mouse_listener = mouse.Listener(on_click=self._on_click, on_scroll=self._on_scroll)
        self._keyboard_listener = keyboard.Listener(
            on_press=self._on_key_press,
            on_release=self._on_key_release,
        )
        self._mouse_listener.start()
        self._keyboard_listener.start()
        self._log_windows_privilege_state()
        self._start_raw_input_backend()
        self._start_low_level_mouse_hook_backend()
        self._start_polling_mouse_backend()
        _log(self.on_log, "Recording started.")

    def stop(self) -> VisualScript:
        self._polling_stop.set()
        self._stop_raw_input_backend()
        self._stop_low_level_mouse_hook_backend()
        for listener in (self._mouse_listener, self._keyboard_listener):
            if listener is not None:
                listener.stop()
        if self._polling_thread is not None:
            self._polling_thread.join(timeout=1.0)
        self._capture_queue.put(None)
        if self._capture_worker is not None:
            self._capture_worker.join(timeout=5.0)
        self._mouse_listener = None
        self._keyboard_listener = None
        self._polling_thread = None
        self._low_level_hook_thread = None
        self._low_level_hook_handle = None
        self._low_level_hook_proc = None
        self._raw_input_thread = None
        self._raw_input_window = None
        self._raw_input_wnd_proc = None
        self._capture_worker = None
        self._finish_active_subflow_if_needed()
        self._discard_pending_parent_anchor()
        _log(self.on_log, "Recording stopped.")
        return self.script

    def _on_click(self, x: int, y: int, button: Any, pressed: bool) -> None:
        if not pressed:
            return
        button_name = getattr(button, "name", button)
        self._capture_mouse_click(int(x), int(y), str(button_name), source="hook")

    def _capture_mouse_click(self, x: int, y: int, button: str, *, source: str) -> None:
        _log(self.on_log, f"Raw click ({source}): ({x}, {y}), button={button}")
        if self._is_ignored_point(int(x), int(y)):
            _log(
                self.on_log,
                f"Ignored click inside recorder control window: ({x}, {y}).",
            )
            return
        if self._is_duplicate_click(x, y):
            return
        screen: ScreenFrame | None = None
        window_info: WindowInfo | None = None
        try:
            screen, window_info = self._capture_frame_at_point(x, y)
        except Exception as exc:  # noqa: BLE001 - fall back to worker-time capture.
            _log(self.on_log, f"Pre-click capture failed, falling back to queued capture: {exc}")
        self._capture_queue.put((x, y, button, source, screen, window_info))

    def _is_duplicate_click(self, x: int, y: int) -> bool:
        now = time.monotonic()
        last_point = self._last_click_point
        if (
            last_point is not None
            and now - self._last_click_at < 0.18
            and abs(last_point[0] - x) <= 3
            and abs(last_point[1] - y) <= 3
        ):
            return True
        self._last_click_at = now
        self._last_click_point = (x, y)
        return False

    def _start_polling_mouse_backend(self) -> None:
        if sys.platform != "win32":
            _log(self.on_log, "Polling mouse backend skipped: non-Windows platform.")
            return
        self._polling_thread = threading.Thread(
            target=self._poll_mouse_buttons,
            name="visual-recorder-mouse-poll",
            daemon=True,
        )
        self._polling_thread.start()
        _log(self.on_log, "Windows polling mouse backend started.")

    def _log_windows_privilege_state(self) -> None:
        if sys.platform != "win32":
            return
        import ctypes

        try:
            is_admin = bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:  # noqa: BLE001 - best-effort diagnostic only.
            is_admin = False
        _log(self.on_log, f"Windows admin privilege: {is_admin}.")

    def _start_raw_input_backend(self) -> None:
        if sys.platform != "win32":
            return
        self._raw_input_thread = threading.Thread(
            target=self._run_raw_input_backend_safely,
            name="visual-recorder-raw-input",
            daemon=True,
        )
        self._raw_input_thread.start()

    def _stop_raw_input_backend(self) -> None:
        if sys.platform != "win32" or self._raw_input_thread_id is None:
            return
        import ctypes

        ctypes.windll.user32.PostThreadMessageW(self._raw_input_thread_id, 0x0012, 0, 0)

    def _run_raw_input_backend_safely(self) -> None:
        try:
            self._run_raw_input_backend()
        except Exception as exc:  # noqa: BLE001 - backend diagnostics must reach the UI log.
            _log(self.on_log, f"Windows Raw Input backend crashed: {exc}")

    def _run_raw_input_backend(self) -> None:
        import ctypes
        from ctypes import wintypes

        wm_input = 0x00FF
        rid_input = 0x10000003
        ridev_inputsink = 0x00000100
        rim_type_mouse = 0
        ri_mouse_left_button_down = 0x0001
        ri_mouse_right_button_down = 0x0004
        ri_mouse_middle_button_down = 0x0010
        hwnd_message = wintypes.HWND(-3)
        lresult = ctypes.c_ssize_t
        handle = wintypes.HANDLE

        class RawInputDevice(ctypes.Structure):
            _fields_ = [
                ("usUsagePage", wintypes.USHORT),
                ("usUsage", wintypes.USHORT),
                ("dwFlags", wintypes.DWORD),
                ("hwndTarget", wintypes.HWND),
            ]

        class RawInputHeader(ctypes.Structure):
            _fields_ = [
                ("dwType", wintypes.DWORD),
                ("dwSize", wintypes.DWORD),
                ("hDevice", wintypes.HANDLE),
                ("wParam", wintypes.WPARAM),
            ]

        class RawMouseButtons(ctypes.Structure):
            _fields_ = [
                ("usButtonFlags", wintypes.USHORT),
                ("usButtonData", wintypes.USHORT),
            ]

        class RawMouseButtonUnion(ctypes.Union):
            _fields_ = [
                ("ulButtons", wintypes.ULONG),
                ("buttons", RawMouseButtons),
            ]

        class RawMouse(ctypes.Structure):
            _anonymous_ = ("button_union",)
            _fields_ = [
                ("usFlags", wintypes.USHORT),
                ("button_union", RawMouseButtonUnion),
                ("ulRawButtons", wintypes.ULONG),
                ("lLastX", wintypes.LONG),
                ("lLastY", wintypes.LONG),
                ("ulExtraInformation", wintypes.ULONG),
            ]

        class RawInputData(ctypes.Union):
            _fields_ = [("mouse", RawMouse)]

        class RawInput(ctypes.Structure):
            _fields_ = [("header", RawInputHeader), ("data", RawInputData)]

        class Point(ctypes.Structure):
            _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]

        wnd_proc_type = ctypes.WINFUNCTYPE(
            lresult,
            wintypes.HWND,
            wintypes.UINT,
            wintypes.WPARAM,
            wintypes.LPARAM,
        )

        class WindowClass(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.UINT),
                ("style", wintypes.UINT),
                ("lpfnWndProc", wnd_proc_type),
                ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int),
                ("hInstance", wintypes.HINSTANCE),
                ("hIcon", handle),
                ("hCursor", handle),
                ("hbrBackground", handle),
                ("lpszMenuName", wintypes.LPCWSTR),
                ("lpszClassName", wintypes.LPCWSTR),
                ("hIconSm", handle),
            ]

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        user32.DefWindowProcW.restype = lresult
        user32.CreateWindowExW.argtypes = [
            wintypes.DWORD,
            wintypes.LPCWSTR,
            wintypes.LPCWSTR,
            wintypes.DWORD,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.HWND,
            handle,
            wintypes.HINSTANCE,
            wintypes.LPVOID,
        ]
        user32.CreateWindowExW.restype = wintypes.HWND
        user32.GetRawInputData.argtypes = [
            handle,
            wintypes.UINT,
            wintypes.LPVOID,
            ctypes.POINTER(wintypes.UINT),
            wintypes.UINT,
        ]
        kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        kernel32.GetModuleHandleW.restype = wintypes.HMODULE
        hinstance = kernel32.GetModuleHandleW(None)
        self._raw_input_thread_id = kernel32.GetCurrentThreadId()

        def get_cursor_position() -> tuple[int, int]:
            point = Point()
            user32.GetCursorPos(ctypes.byref(point))
            return (int(point.x), int(point.y))

        def handle_raw_input(lparam: int) -> None:
            size = wintypes.UINT(0)
            header_size = ctypes.sizeof(RawInputHeader)
            user32.GetRawInputData(lparam, rid_input, None, ctypes.byref(size), header_size)
            if size.value == 0:
                return
            buffer = ctypes.create_string_buffer(size.value)
            read = user32.GetRawInputData(
                lparam,
                rid_input,
                buffer,
                ctypes.byref(size),
                header_size,
            )
            if read != size.value:
                return
            raw_input = ctypes.cast(buffer, ctypes.POINTER(RawInput)).contents
            if raw_input.header.dwType != rim_type_mouse:
                return
            button_flags = int(raw_input.data.mouse.buttons.usButtonFlags)
            event_to_button = {
                ri_mouse_left_button_down: "left",
                ri_mouse_right_button_down: "right",
                ri_mouse_middle_button_down: "middle",
            }
            for flag, button in event_to_button.items():
                if button_flags & flag:
                    x, y = get_cursor_position()
                    self._capture_mouse_click(x, y, button, source="rawinput")

        def wnd_proc(hwnd: int, message: int, wparam: int, lparam: int) -> int:
            if message == wm_input:
                handle_raw_input(lparam)
            return user32.DefWindowProcW(hwnd, message, wparam, lparam)

        class_name = f"War3ToolRawInput{uuid.uuid4().hex}"
        self._raw_input_wnd_proc = wnd_proc_type(wnd_proc)
        window_class = WindowClass(
            ctypes.sizeof(WindowClass),
            0,
            self._raw_input_wnd_proc,
            0,
            0,
            hinstance,
            None,
            None,
            None,
            None,
            class_name,
            None,
        )
        if not user32.RegisterClassExW(ctypes.byref(window_class)):
            _log(
                self.on_log,
                f"Windows Raw Input backend failed to register window class: "
                f"{ctypes.get_last_error()}",
            )
            return
        hwnd = user32.CreateWindowExW(
            0,
            class_name,
            class_name,
            0,
            0,
            0,
            0,
            0,
            hwnd_message,
            None,
            hinstance,
            None,
        )
        if not hwnd:
            _log(
                self.on_log,
                f"Windows Raw Input backend failed to create window: {ctypes.get_last_error()}",
            )
            return
        self._raw_input_window = int(hwnd)
        device = RawInputDevice(0x01, 0x02, ridev_inputsink, hwnd)
        if not user32.RegisterRawInputDevices(
            ctypes.byref(device),
            1,
            ctypes.sizeof(RawInputDevice),
        ):
            _log(
                self.on_log,
                f"Windows Raw Input backend failed to register mouse device: "
                f"{ctypes.get_last_error()}",
            )
            user32.DestroyWindow(hwnd)
            return
        _log(self.on_log, "Windows Raw Input mouse backend started.")

        message = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(message))
            user32.DispatchMessageW(ctypes.byref(message))
        user32.DestroyWindow(hwnd)

    def _start_low_level_mouse_hook_backend(self) -> None:
        if sys.platform != "win32":
            return
        self._low_level_hook_thread = threading.Thread(
            target=self._run_low_level_mouse_hook_safely,
            name="visual-recorder-ll-mouse-hook",
            daemon=True,
        )
        self._low_level_hook_thread.start()

    def _stop_low_level_mouse_hook_backend(self) -> None:
        if sys.platform != "win32":
            return
        if self._low_level_hook_thread_id is None:
            return
        import ctypes

        ctypes.windll.user32.PostThreadMessageW(self._low_level_hook_thread_id, 0x0012, 0, 0)

    def _run_low_level_mouse_hook_safely(self) -> None:
        try:
            self._run_low_level_mouse_hook()
        except Exception as exc:  # noqa: BLE001 - backend diagnostics must reach the UI log.
            _log(self.on_log, f"Windows low-level mouse hook crashed: {exc}")

    def _run_low_level_mouse_hook(self) -> None:
        import ctypes
        from ctypes import wintypes

        wh_mouse_ll = 14
        wm_lbuttondown = 0x0201
        wm_rbuttondown = 0x0204
        wm_mbuttondown = 0x0207
        lresult = ctypes.c_ssize_t

        class Point(ctypes.Structure):
            _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]

        class MouseHookStruct(ctypes.Structure):
            _fields_ = [
                ("pt", Point),
                ("mouseData", wintypes.DWORD),
                ("flags", wintypes.DWORD),
                ("time", wintypes.DWORD),
                ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
            ]

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        kernel32.GetModuleHandleW.restype = wintypes.HMODULE
        self._low_level_hook_thread_id = kernel32.GetCurrentThreadId()
        hook_proc_type = ctypes.WINFUNCTYPE(
            lresult,
            ctypes.c_int,
            wintypes.WPARAM,
            wintypes.LPARAM,
        )
        user32.SetWindowsHookExW.argtypes = [
            ctypes.c_int,
            hook_proc_type,
            wintypes.HINSTANCE,
            wintypes.DWORD,
        ]
        user32.SetWindowsHookExW.restype = wintypes.HANDLE
        user32.CallNextHookEx.argtypes = [
            wintypes.HANDLE,
            ctypes.c_int,
            wintypes.WPARAM,
            wintypes.LPARAM,
        ]
        user32.CallNextHookEx.restype = lresult

        def hook_proc(code: int, wparam: int, lparam: int) -> int:
            if code >= 0:
                event_to_button = {
                    wm_lbuttondown: "left",
                    wm_rbuttondown: "right",
                    wm_mbuttondown: "middle",
                }
                button = event_to_button.get(int(wparam))
                if button is not None:
                    info = ctypes.cast(lparam, ctypes.POINTER(MouseHookStruct)).contents
                    self._capture_mouse_click(
                        int(info.pt.x),
                        int(info.pt.y),
                        button,
                        source="llhook",
                    )
            return user32.CallNextHookEx(self._low_level_hook_handle, code, wparam, lparam)

        self._low_level_hook_proc = hook_proc_type(hook_proc)
        self._low_level_hook_handle = user32.SetWindowsHookExW(
            wh_mouse_ll,
            self._low_level_hook_proc,
            kernel32.GetModuleHandleW(None),
            0,
        )
        if not self._low_level_hook_handle:
            _log(
                self.on_log,
                f"Windows low-level mouse hook failed to start: {ctypes.get_last_error()}",
            )
            return
        _log(self.on_log, "Windows low-level mouse hook started.")

        message = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(message))
            user32.DispatchMessageW(ctypes.byref(message))
        user32.UnhookWindowsHookEx(self._low_level_hook_handle)

    def _poll_mouse_buttons(self) -> None:
        import ctypes
        from ctypes import wintypes

        class Point(ctypes.Structure):
            _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]

        user32 = ctypes.windll.user32
        buttons = {
            "left": 0x01,
            "right": 0x02,
            "middle": 0x04,
        }
        previous = {name: False for name in buttons}
        while not self._polling_stop.is_set():
            point = Point()
            user32.GetCursorPos(ctypes.byref(point))
            for name, virtual_key in buttons.items():
                is_down = bool(user32.GetAsyncKeyState(virtual_key) & 0x8000)
                if is_down and not previous[name]:
                    self._capture_mouse_click(point.x, point.y, name, source="poll")
                previous[name] = is_down
            time.sleep(0.01)

    def capture_current_cursor(self, button: str = "left") -> None:
        try:
            from pynput import mouse
        except ImportError as exc:
            raise OptionalDependencyError("pynput is required for cursor capture.") from exc
        x, y = mouse.Controller().position
        _log(self.on_log, f"Hotkey capture at cursor: ({int(x)}, {int(y)}).")
        self._capture_queue.put((int(x), int(y), button, "hotkey", None, None))

    def capture_parent_anchor_at_cursor(self) -> None:
        try:
            from pynput import mouse
        except ImportError as exc:
            raise OptionalDependencyError("pynput is required for parent anchor capture.") from exc
        x, y = mouse.Controller().position
        if self._is_ignored_point(int(x), int(y)):
            _log(
                self.on_log,
                f"Ignored parent anchor capture inside recorder control window: ({x}, {y}).",
            )
            return
        try:
            window_info = foreground_window_info()
            if window_info is not None and _point_in_window((int(x), int(y)), window_info):
                screen = capture_window(window_info)
            else:
                window_info = None
                screen = capture_screen()
            relative_point = (int(x) - screen.origin[0], int(y) - screen.origin[1])
            anchor = create_anchor_from_screenshot(
                screen.image,
                relative_point,
                self.anchor_dir,
                crop_size=self.crop_size * 2,
                name=f"parent_{len(self.script.anchors) + 1}",
                window_info=window_info,
                center_on_point=True,
            )
            anchor.image_path = f"anchors/{anchor.image_path}"
            with self._lock:
                self._discard_pending_parent_anchor_locked()
                self._pending_parent_anchor = anchor
            _log(
                self.on_log,
                f"Captured parent anchor by Ctrl at ({int(x)}, {int(y)}); "
                "it will apply to the next click.",
            )
        except Exception as exc:  # noqa: BLE001 - recorders must not crash keyboard hooks.
            _log(self.on_log, f"Parent anchor capture failed: {exc}")

    def capture_post_check_at_cursor(self) -> None:
        action_index = self._last_click_action_index()
        if action_index is None:
            _log(self.on_log, "Post-check capture ignored because there is no previous click.")
            return
        try:
            from pynput import mouse
        except ImportError as exc:
            raise OptionalDependencyError("pynput is required for post-check capture.") from exc
        x, y = mouse.Controller().position
        if self._is_ignored_point(int(x), int(y)):
            _log(
                self.on_log,
                f"Ignored post-check capture inside recorder control window: ({x}, {y}).",
            )
            return
        try:
            window_info = foreground_window_info()
            if window_info is not None and _point_in_window((int(x), int(y)), window_info):
                screen = capture_window(window_info)
            else:
                window_info = None
                screen = capture_screen()
            relative_point = (int(x) - screen.origin[0], int(y) - screen.origin[1])
            anchor = create_anchor_from_screenshot(
                screen.image,
                relative_point,
                self.anchor_dir,
                crop_size=self.crop_size,
                name=f"after_{len(self.script.anchors) + 1}",
                window_info=window_info,
                center_on_point=True,
            )
            anchor.image_path = f"anchors/{anchor.image_path}"
            with self._lock:
                action = self.script.actions[action_index]
                check_index = len(action.post_checks) + 1
                check_id = f"post_{check_index}"
                action.post_checks.append(
                    {
                        "id": check_id,
                        "name": anchor.name,
                        "anchor_id": anchor.id,
                        "edge": EDGE_SUCCESS,
                    }
                )
                self.script.anchors.append(anchor)
            _log(
                self.on_log,
                f"Captured post-check by Shift at ({int(x)}, {int(y)}) "
                f"for action {action_index + 1}.",
            )
            self._emit_change()
        except Exception as exc:  # noqa: BLE001 - recorders must not crash keyboard hooks.
            _log(self.on_log, f"Post-check capture failed: {exc}")

    def capture_move_anchor_at_cursor(self) -> None:
        try:
            from pynput import mouse
        except ImportError as exc:
            raise OptionalDependencyError("pynput is required for move-anchor capture.") from exc
        x, y = mouse.Controller().position
        point = (int(x), int(y))
        if self._is_ignored_point(*point):
            _log(
                self.on_log,
                f"Ignored move-anchor capture inside recorder control window: {point}.",
            )
            return
        try:
            screen, window_info = self._capture_frame_at_point(*point)
            with self._lock:
                pending = self._pending_move_anchor
            if pending is None:
                relative_point = (point[0] - screen.origin[0], point[1] - screen.origin[1])
                anchor = create_anchor_from_screenshot(
                    screen.image,
                    relative_point,
                    self.anchor_dir,
                    crop_size=self.crop_size * INSERT_MOVE_CROP_MULTIPLIER,
                    name=f"move_{len(self.script.anchors) + 1}",
                    match_method=MATCH_TEMPLATE,
                    window_info=window_info,
                    center_on_point=True,
                )
                anchor.image_path = f"anchors/{anchor.image_path}"
                with self._lock:
                    self._discard_pending_move_anchor_locked()
                    self._pending_move_anchor = (anchor, screen, window_info, point)
                _log(
                    self.on_log,
                    f"Captured move start by Insert at {point}; press Insert again after moving.",
                )
                return

            anchor, _start_screen, start_window_info, start_point = pending
            if not _anchor_window_matches(anchor, window_info):
                _log(
                    self.on_log,
                    "Move-anchor capture failed because the active window changed; "
                    "the first Insert marker is still pending.",
                )
                return
            anchors = {anchor.id: anchor}
            match = match_anchor_with_parent(
                screen.image,
                anchor,
                anchors,
                project_dir=self.project_dir,
            )
            if not match.found or match.bbox is None:
                _log(
                    self.on_log,
                    "Move-anchor capture failed because the first Insert image was not found; "
                    "the first Insert marker is still pending.",
                )
                return
            left, top, width, height = match.bbox
            relative_target = (point[0] - screen.origin[0], point[1] - screen.origin[1])
            move_offset_ratio = (
                _clamp((relative_target[0] - left) / max(1, width), 0.0, 1.0),
                _clamp((relative_target[1] - top) / max(1, height), 0.0, 1.0),
            )
            action = RecordedAction(
                type=MOVE_ANCHOR,
                anchor_id=anchor.id,
                delay_ms=self._elapsed_since_last_action(),
                move_offset_ratio=move_offset_ratio,
                fallback_screen_point=point,
                fallback_window_ratio=_window_click_ratio(point, start_window_info)
                if start_window_info is not None
                else None,
                fallback_window_title=start_window_info.title
                if start_window_info is not None
                else "",
                fallback_window_class=start_window_info.class_name
                if start_window_info is not None
                else "",
                fallback_window_process=start_window_info.process_name
                if start_window_info is not None
                else "",
            )
            with self._lock:
                self.script.anchors.append(anchor)
                self.script.actions.append(action)
                self._pending_move_anchor = None
            _log(
                self.on_log,
                f"Captured move by Insert from {start_point} to {point} "
                f"({move_offset_ratio[0]:.2f}, {move_offset_ratio[1]:.2f}).",
            )
            self._emit_change()
        except Exception as exc:  # noqa: BLE001 - recorders must not crash keyboard hooks.
            _log(self.on_log, f"Move-anchor capture failed: {exc}")

    def _last_click_action_index(self) -> int | None:
        with self._lock:
            for index in range(len(self.script.actions) - 1, -1, -1):
                if self.script.actions[index].type == CLICK_ANCHOR:
                    return index
        return None

    def _discard_pending_parent_anchor(self) -> None:
        with self._lock:
            self._discard_pending_parent_anchor_locked()

    def _discard_pending_parent_anchor_locked(self) -> None:
        anchor = self._pending_parent_anchor
        self._pending_parent_anchor = None
        if anchor is None:
            return
        try:
            resolve_anchor_image_path(anchor, self.project_dir).unlink(missing_ok=True)
        except OSError:
            return

    def _discard_pending_move_anchor_locked(self) -> None:
        pending = self._pending_move_anchor
        self._pending_move_anchor = None
        if pending is None:
            return
        anchor = pending[0]
        try:
            resolve_anchor_image_path(anchor, self.project_dir).unlink(missing_ok=True)
        except OSError:
            return

    def _process_capture_queue(self) -> None:
        while True:
            item = self._capture_queue.get()
            if item is None:
                self._capture_queue.task_done()
                return
            x, y, button, source, screen, window_info = item
            self.capture_click_at(
                x,
                y,
                button,
                source=source,
                screen=screen,
                window_info=window_info,
            )
            self._capture_queue.task_done()

    def _capture_frame_at_point(self, x: int, y: int) -> tuple[ScreenFrame, WindowInfo | None]:
        window_info = foreground_window_info()
        if window_info is not None and _point_in_window((int(x), int(y)), window_info):
            return capture_window(window_info), window_info
        return capture_screen(), None

    def capture_click_at(
        self,
        x: int,
        y: int,
        button: str = "left",
        *,
        source: str = "manual",
        screen: ScreenFrame | None = None,
        window_info: WindowInfo | None = None,
    ) -> None:
        if self._is_ignored_point(x, y):
            _log(self.on_log, f"Ignored capture inside recorder control window: ({x}, {y}).")
            return
        try:
            if screen is None:
                screen, window_info = self._capture_frame_at_point(x, y)
            relative_point = (x - screen.origin[0], y - screen.origin[1])
            parent_anchor = self._pending_parent_anchor
            parent_anchor_id = parent_anchor.id if parent_anchor is not None else None
            if parent_anchor is not None and not _anchor_window_matches(parent_anchor, window_info):
                _log(
                    self.on_log,
                    "Discarded pending parent anchor because the active window changed.",
                )
                self._discard_pending_parent_anchor()
                parent_anchor_id = None
            anchor = create_anchor_from_screenshot(
                screen.image,
                relative_point,
                self.anchor_dir,
                crop_size=self.crop_size,
                name=f"click_{len(self.script.anchors) + 1}",
                parent_anchor_id=parent_anchor_id,
                window_info=window_info,
            )
            anchor.image_path = f"anchors/{anchor.image_path}"
            action = RecordedAction(
                type=CLICK_ANCHOR,
                anchor_id=anchor.id,
                button=button,
                delay_ms=self._elapsed_since_last_action(),
                fallback_screen_point=(int(x), int(y)),
                fallback_window_ratio=_window_click_ratio((int(x), int(y)), window_info)
                if window_info is not None
                else None,
                fallback_window_title=window_info.title if window_info is not None else "",
                fallback_window_class=window_info.class_name if window_info is not None else "",
                fallback_window_process=window_info.process_name if window_info is not None else "",
            )
            with self._lock:
                if parent_anchor_id is not None and self._pending_parent_anchor is not None:
                    self.script.anchors.append(self._pending_parent_anchor)
                    self._pending_parent_anchor = None
                self.script.anchors.append(anchor)
                self.script.actions.append(action)
            parent_note = " with parent anchor" if anchor.parent_anchor_id else ""
            window_note = f" in {anchor.window_process}" if anchor.window_process else ""
            _log(
                self.on_log,
                f"Captured anchor ({source}): {anchor.name} at ({x}, {y})"
                f"{parent_note}{window_note}",
            )
            self._emit_change()
        except Exception as exc:  # noqa: BLE001 - recorders must not crash input hooks.
            _log(self.on_log, f"Click capture failed: {exc}")

    def _verify_click_anchor_after_hover_exit(
        self,
        anchor: VisualAnchor,
        anchors: dict[str, VisualAnchor],
        point: tuple[int, int],
        original_frame: ScreenFrame,
        window_info: WindowInfo | None,
    ) -> None:
        try:
            from pynput import mouse
        except ImportError:
            return
        controller = mouse.Controller()
        original_position = controller.position
        away_point = _hover_exit_point(point, original_frame, window_info)
        try:
            controller.position = away_point
            time.sleep(HOVER_VERIFY_DELAY_MS / 1000)
            frame = capture_window(window_info) if window_info is not None else capture_screen()
            match = match_anchor_with_parent(
                frame.image,
                anchor,
                anchors,
                project_dir=self.project_dir,
            )
        except Exception as exc:  # noqa: BLE001 - this is only a recording-time diagnostic.
            _log(self.on_log, f"Hover-state verification skipped: {exc}")
            return
        finally:
            try:
                controller.position = original_position
            except Exception:
                pass
        if match.found:
            return
        _log(
            self.on_log,
            "录制校验失败: 当前点击锚点在鼠标移开后无法识别，"
            "可能录到了 hover/点击后的状态；线性回放可能依赖坐标兜底，"
            "编辑流程图后建议重新截取稳定区域或设置 parent。",
        )

    def _on_key_press(self, key: Any) -> None:
        value = _key_to_string(key)
        normalized = _normalize_key_name(value)
        if normalized in self._pressed_keys:
            return
        self._pressed_keys.add(normalized)
        if self._should_stop_for_key(normalized):
            _log(self.on_log, "Emergency stop key/combo pressed.")
            if self.on_stop_requested is not None:
                self.on_stop_requested()
            return
        if normalized == "ctrl":
            self.capture_parent_anchor_at_cursor()
        elif "ctrl" in self._pressed_keys and self._pending_parent_anchor is not None:
            self._discard_pending_parent_anchor()
        if normalized == "alt":
            now = time.monotonic()
            if now - self._last_alt_tap_at <= 0.45:
                self._last_alt_tap_at = 0.0
                self._remove_trailing_key_tap("alt")
                self._toggle_recorded_subflow()
                return
            self._last_alt_tap_at = now
        if normalized in self.emergency_stop_combo:
            return
        with self._lock:
            self.script.actions.append(
                RecordedAction(
                    type=KEY_DOWN,
                    key=value,
                    delay_ms=self._elapsed_since_last_action(),
                )
            )
            self._recorded_key_downs[normalized] = value
        _log(self.on_log, f"Captured keydown: {value}")
        self._emit_change()

    def _on_key_release(self, key: Any) -> None:
        value = _key_to_string(key)
        normalized = _normalize_key_name(value)
        self._pressed_keys.discard(normalized)
        captured_parent_marker = False
        capture_move_anchor = False
        with self._lock:
            keydown_value = self._recorded_key_downs.pop(normalized, None)
            if keydown_value is None:
                return
            self.script.actions.append(
                RecordedAction(
                    type=KEY_UP,
                    key=keydown_value,
                    delay_ms=self._elapsed_since_last_action(),
                )
            )
            if normalized == "ctrl":
                captured_parent_marker = self._remove_trailing_key_tap_locked("ctrl")
            if normalized == "shift" and self._remove_trailing_key_tap_locked("shift"):
                captured_parent_marker = False
                capture_post_check = True
            elif normalized == "insert" and self._remove_trailing_key_tap_locked("insert"):
                captured_parent_marker = False
                capture_post_check = False
                capture_move_anchor = True
            else:
                capture_post_check = False
            if not captured_parent_marker:
                self._collapse_trailing_hotkey()
        if captured_parent_marker:
            _log(self.on_log, "Captured parent anchor marker: ctrl.")
            return
        if capture_post_check:
            self.capture_post_check_at_cursor()
            return
        if capture_move_anchor:
            self.capture_move_anchor_at_cursor()
            return
        _log(self.on_log, f"Captured keyup: {keydown_value}")
        self._emit_change()

    def _collapse_trailing_hotkey(self) -> None:
        actions = self.script.actions
        up_start = len(actions)
        while up_start > 0 and actions[up_start - 1].type == KEY_UP:
            up_start -= 1
        if up_start == len(actions):
            return
        down_start = up_start
        while down_start > 0 and actions[down_start - 1].type == KEY_DOWN:
            down_start -= 1

        down_actions = actions[down_start:up_start]
        up_actions = actions[up_start:]
        if len(down_actions) < 2 or len(down_actions) != len(up_actions):
            return

        down_keys = [action.key or "" for action in down_actions]
        up_keys = [action.key or "" for action in up_actions]
        if not all(down_keys) or not all(up_keys):
            return

        down_normalized = [_normalize_key_name(key) for key in down_keys]
        up_normalized = [_normalize_key_name(key) for key in up_keys]
        if sorted(down_normalized) != sorted(up_normalized):
            return
        if all(key in MODIFIER_KEYS for key in down_normalized):
            return
        if not any(key in MODIFIER_KEYS for key in down_normalized[:-1]):
            return

        actions[down_start:] = [
            RecordedAction(
                type=HOTKEY,
                keys=down_keys,
                delay_ms=down_actions[0].delay_ms,
            )
        ]
        _log(self.on_log, f"Collapsed hotkey: {'+'.join(down_keys)}")

    def _remove_trailing_key_tap(self, normalized_key: str) -> None:
        with self._lock:
            removed = self._remove_trailing_key_tap_locked(normalized_key)
        if not removed:
            return
        _log(self.on_log, f"Removed {normalized_key} marker tap from recorded actions.")
        self._emit_change()

    def _remove_trailing_key_tap_locked(self, normalized_key: str) -> bool:
        if len(self.script.actions) < 2:
            return False
        key_down = self.script.actions[-2]
        key_up = self.script.actions[-1]
        if key_down.type != KEY_DOWN or key_up.type != KEY_UP:
            return False
        if _normalize_key_name(key_down.key or "") != normalized_key:
            return False
        if _normalize_key_name(key_up.key or "") != normalized_key:
            return False
        del self.script.actions[-2:]
        return True

    def _toggle_recorded_subflow(self) -> None:
        with self._lock:
            if self._active_subflow_start_index is None:
                self._active_subflow_start_index = len(self.script.actions)
                self._active_subflow_id = f"recorded_subflow_{len(self.script.subflows) + 1}"
                _log(self.on_log, "Started subflow recording by double Alt.")
                return
        self._finish_active_subflow_if_needed()

    def _finish_active_subflow_if_needed(self) -> None:
        with self._lock:
            start_index = self._active_subflow_start_index
            subflow_id = self._active_subflow_id
            self._active_subflow_start_index = None
            self._active_subflow_id = None
            if start_index is None or not subflow_id:
                return
            end_index = len(self.script.actions)
            if end_index <= start_index:
                _log(self.on_log, "Discarded empty subflow recording.")
                return
            subflow_index = len(self.script.subflows) + 1
            subflow = WorkflowSubflow(
                id=subflow_id,
                name=f"Recorded Subflow {subflow_index}",
                workflow=_build_action_workflow(
                    self.script,
                    list(range(start_index, end_index)),
                    start_node_id=f"start_{subflow_id}",
                    end_node_id=f"end_{subflow_id}",
                ),
            )
            self.script.subflows.append(subflow)
            ranges = list(self.script.settings.get(RECORDED_SUBFLOW_RANGES, []))
            ranges.append(
                {
                    "subflow_id": subflow_id,
                    "start_index": start_index,
                    "end_index": end_index,
                }
            )
            self.script.settings[RECORDED_SUBFLOW_RANGES] = ranges
        _log(
            self.on_log,
            f"Finished subflow recording: {subflow.name} ({end_index - start_index} actions).",
        )
        self._emit_change()

    def _should_stop_for_key(self, normalized_key: str) -> bool:
        if normalized_key == self.emergency_stop_key:
            return True
        return bool(self.emergency_stop_combo and self.emergency_stop_combo <= self._pressed_keys)

    def _on_scroll(self, _x: int, _y: int, _dx: int, dy: int) -> None:
        with self._lock:
            self.script.actions.append(
                RecordedAction(
                    type=SCROLL,
                    amount=int(dy),
                    delay_ms=self._elapsed_since_last_action(),
                )
            )
        _log(self.on_log, f"Captured scroll: {dy}")
        self._emit_change()

    def _elapsed_since_last_action(self) -> int:
        now = time.monotonic()
        elapsed = max(0, round((now - self._last_action_at) * 1000))
        self._last_action_at = now
        return elapsed

    def _emit_change(self) -> None:
        if self.on_change is not None:
            self.on_change(self.script)

    def _is_ignored_point(self, x: int, y: int) -> bool:
        if self.ignored_regions is None:
            return False
        return point_in_regions((x, y), self.ignored_regions())


def _wait_for_anchor(
    anchor: VisualAnchor,
    anchors: dict[str, VisualAnchor],
    timeout_ms: int,
    retry_ms: int,
    screen_provider: Callable[[], ScreenFrame],
    project_dir: str | Path | None,
    stop_event: threading.Event,
    *,
    matcher: Callable[..., MatchResult] | None = None,
) -> tuple[MatchResult, ScreenFrame]:
    deadline = time.monotonic() + timeout_ms / 1000
    last_message = ""
    last_frame: ScreenFrame | None = None
    last_result: MatchResult | None = None
    while time.monotonic() <= deadline:
        _raise_if_stopped(stop_event)
        frame = capture_for_anchor(anchor, screen_provider)
        last_frame = frame
        if matcher is None:
            result = match_anchor_with_parent(
                frame.image,
                anchor,
                anchors,
                project_dir=project_dir,
            )
        else:
            result = matcher(frame.image, anchor, anchors, project_dir=project_dir)
        last_result = result
        if result.found and result.click_point is not None:
            return result, frame
        last_message = result.message
        _sleep_ms(retry_ms, stop_event)
    raise PlaybackTimeoutError(
        f"Anchor not found before timeout: {anchor.name}. {last_message}",
        frame=last_frame,
        match=last_result,
        anchor_id=anchor.id,
        anchor_name=anchor.name,
    )


def _start_stop_listener(stop_event: threading.Event, stop_key: str) -> Any | None:
    try:
        from pynput import keyboard
    except ImportError:
        return None
    pressed_keys: set[str] = set()

    def on_press(key: Any) -> None:
        normalized = _normalize_key_name(_key_to_string(key))
        pressed_keys.add(normalized)
        if normalized == _normalize_key_name(str(stop_key)) or {"ctrl", "end"} <= pressed_keys:
            stop_event.set()

    def on_release(key: Any) -> None:
        pressed_keys.discard(_normalize_key_name(_key_to_string(key)))

    listener = keyboard.Listener(on_press=on_press, on_release=on_release)
    listener.start()
    return listener


def _sleep_ms(delay_ms: int, stop_event: threading.Event) -> None:
    end_time = time.monotonic() + max(0, delay_ms) / 1000
    while time.monotonic() < end_time:
        _raise_if_stopped(stop_event)
        time.sleep(min(0.05, max(0, end_time - time.monotonic())))


def _raise_if_stopped(stop_event: threading.Event) -> None:
    if stop_event.is_set():
        raise PlaybackStoppedError("Playback stopped.")


def _require_cv2() -> Any:
    try:
        import cv2
    except ImportError as exc:
        raise OptionalDependencyError("opencv-python is required for image matching.") from exc
    return cv2


def _normalize_size(raw_value: int | tuple[int, int]) -> tuple[int, int]:
    if isinstance(raw_value, int):
        return (raw_value, raw_value)
    return (int(raw_value[0]), int(raw_value[1]))


def _pair(value: Any, fallback: tuple[int, int]) -> tuple[int, int]:
    if not value:
        return fallback
    return (int(value[0]), int(value[1]))


def _float_pair(value: Any, fallback: tuple[float, float]) -> tuple[float, float]:
    if not value:
        return fallback
    return (float(value[0]), float(value[1]))


def _normalize_workflow(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        return {"entry": "", "nodes": [], "edges": []}
    workflow = {
        "entry": str(value.get("entry") or ""),
        "nodes": list(value.get("nodes", [])),
        "edges": list(value.get("edges", [])),
    }
    if isinstance(value.get("parameters"), list):
        workflow["parameters"] = list(value.get("parameters", []))
    for key in WORKFLOW_WINDOW_KEYS:
        raw_value = value.get(key)
        if key == "window_handle":
            handle = max(0, int(raw_value or value.get("hwnd") or 0))
            if handle > 0:
                workflow[key] = handle
        elif raw_value:
            workflow[key] = str(raw_value)
    return workflow


def _optional_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    return int(value)


def _optional_int_pair(value: Any) -> tuple[int, int] | None:
    if not value:
        return None
    return (int(value[0]), int(value[1]))


def _optional_int_quad(value: Any) -> tuple[int, int, int, int] | None:
    if not value:
        return None
    quad = (int(value[0]), int(value[1]), int(value[2]), int(value[3]))
    return quad if any(item > 0 for item in quad) else None


def _optional_float_pair(value: Any) -> tuple[float, float] | None:
    if not value:
        return None
    return (float(value[0]), float(value[1]))


def _optional_float_quad(value: Any) -> tuple[float, float, float, float] | None:
    if not value:
        return None
    quad = (float(value[0]), float(value[1]), float(value[2]), float(value[3]))
    return quad if quad[2] > 0 and quad[3] > 0 else None


def _normalize_parameter_type(value: Any) -> str:
    parameter_type = str(value or PARAM_BOOL)
    if parameter_type in {PARAM_BOOL, PARAM_STRING, PARAM_NUMBER, PARAM_IMAGE}:
        return parameter_type
    return PARAM_STRING


def _coerce_runtime_value(parameter_type: str, value: Any, fallback: Any) -> Any:
    if value is None:
        value = fallback
    if parameter_type == PARAM_BOOL:
        if isinstance(value, str):
            return value.strip().lower() in {"1", "true", "yes", "on"}
        return bool(value)
    if parameter_type == PARAM_NUMBER:
        if value in ("", None):
            return fallback if fallback is not None else 0
        if isinstance(value, (int, float)):
            return value
        text = str(value)
        return float(text) if "." in text else int(text)
    return "" if value is None else str(value)


def _normalize_timeout_policy(value: Any) -> str:
    policy = str(value or TIMEOUT_NEXT)
    return policy if policy in TIMEOUT_POLICIES else TIMEOUT_NEXT


def _safe_file_stem(raw_value: str) -> str:
    safe = "".join(char if char.isalnum() or char in {"-", "_"} else "_" for char in raw_value)
    return safe.strip("_") or "anchor"


def _key_to_string(key: Any) -> str:
    char = getattr(key, "char", None)
    if char:
        return str(char)
    name = getattr(key, "name", None)
    if name:
        return str(name)
    raw_value = str(key)
    return raw_value.replace("Key.", "")


def _normalize_key_name(raw_value: str) -> str:
    value = raw_value.lower()
    aliases = {
        "ctrl_l": "ctrl",
        "ctrl_r": "ctrl",
        "alt_l": "alt",
        "alt_r": "alt",
        "shift_l": "shift",
        "shift_r": "shift",
        "cmd_l": "cmd",
        "cmd_r": "cmd",
        "win_l": "win",
        "win_r": "win",
    }
    return aliases.get(value, value)


def _add_points(point: tuple[int, int] | None, origin: tuple[int, int]) -> tuple[int, int] | None:
    if point is None:
        return None
    return (point[0] + origin[0], point[1] + origin[1])


def _offset_bbox(
    bbox: tuple[int, int, int, int] | None,
    origin: tuple[int, int],
) -> tuple[int, int, int, int] | None:
    if bbox is None:
        return None
    return (bbox[0] + origin[0], bbox[1] + origin[1], bbox[2], bbox[3])


def _log(on_log: Callable[[str], None] | None, message: str) -> None:
    if on_log is not None:
        on_log(message)


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))
