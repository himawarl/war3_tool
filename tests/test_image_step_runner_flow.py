import sys
import time
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from scripts.image_step_runner import _FlowRuntime, _run_flow_actions  # noqa: E402
from war3_tool.automation import ImageAutomation, SourceFrame  # noqa: E402


class _FakeAutomation:
    hwnd = None

    def __init__(self) -> None:
        self.events: list[str] = []

    def press_key(self, key: str) -> None:
        self.events.append(f"key:{key}")


class _FakeRunner:
    debug_dir = Path("debug")
    on_log = staticmethod(lambda message: None)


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

    assert controller.events == ["left@(74, 14):None"]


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

    assert controller.events == ["left@(74, 14):None"]
