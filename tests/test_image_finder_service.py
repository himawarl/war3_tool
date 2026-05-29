from __future__ import annotations

from datetime import date

import cv2
import numpy as np

from war3_tool.tools.image_finder.service import (
    COLOR_CHECK_GOLD,
    ImageFindStepConfig,
    bgr_to_hex_color,
    draw_match_preview,
    ensure_template_image_dir,
    find_template,
    image_find_step_to_toml,
    increment_template_name,
    load_image_find_step,
    next_template_image_name,
    offset_match,
    read_image,
    resolve_template_image_dir,
    sanitize_template_name,
    save_image_find_step,
    unique_template_image_path,
    write_image,
)


def _pattern_template() -> np.ndarray:
    image = np.zeros((24, 36, 3), dtype=np.uint8)
    cv2.rectangle(image, (2, 2), (33, 21), (40, 180, 220), -1)
    cv2.circle(image, (12, 12), 6, (255, 255, 255), -1)
    cv2.line(image, (24, 4), (32, 20), (0, 0, 255), 2)
    return image


def test_find_template_locates_exact_match() -> None:
    source = np.zeros((100, 140, 3), dtype=np.uint8)
    template = _pattern_template()
    source[41:65, 73:109] = template

    match = find_template(source, template, threshold=0.95)

    assert match.found
    assert match.confidence > 0.99
    assert match.bbox == (73, 41, 36, 24)
    assert match.center == (91, 53)


def test_find_template_color_mode_rejects_same_shape_different_color() -> None:
    template = np.zeros((24, 36, 3), dtype=np.uint8)
    template[:] = (20, 180, 240)
    cv2.rectangle(template, (3, 3), (32, 20), (255, 255, 255), 2)
    source = np.zeros((80, 100, 3), dtype=np.uint8)
    wrong_color = template.copy()
    wrong_color[:, :] = (240, 60, 20)
    cv2.rectangle(wrong_color, (3, 3), (32, 20), (255, 255, 255), 2)
    source[30:54, 40:76] = wrong_color

    gray_match = find_template(source, template, threshold=0.9)
    color_match = find_template(source, template, threshold=0.9, match_mode="color")

    assert gray_match.confidence > color_match.confidence
    assert not color_match.found


def test_find_template_can_require_gold_color_ratio() -> None:
    template = np.zeros((20, 20, 3), dtype=np.uint8)
    template[:] = (40, 150, 230)
    source = np.zeros((60, 80, 3), dtype=np.uint8)
    source[20:40, 30:50] = template
    cv2.rectangle(source, (0, 0), (79, 59), (255, 0, 0), -1)
    source[20:40, 30:50] = template

    match = find_template(
        source,
        template,
        threshold=0.8,
        color_check=COLOR_CHECK_GOLD,
        color_scope="search",
        min_color_ratio=0.2,
        color_dominance=1.2,
    )

    assert match.confidence > 0.8
    assert match.color_ratio < 0.2
    assert not match.color_pass
    assert not match.found


def test_find_template_can_require_sampled_hex_color_ratio() -> None:
    template = np.zeros((20, 20, 3), dtype=np.uint8)
    template[:] = (40, 150, 230)
    source = np.zeros((60, 80, 3), dtype=np.uint8)
    source[:] = (20, 20, 20)
    source[20:40, 30:50] = template
    sampled_color = bgr_to_hex_color((40, 150, 230))

    match = find_template(
        source,
        template,
        threshold=0.8,
        color_check=sampled_color,
        color_scope="search",
        min_color_ratio=0.05,
        color_dominance=1.2,
    )

    assert match.found
    assert match.color_ratio > 0.05


def test_read_and_write_image_support_chinese_paths(tmp_path) -> None:
    path = tmp_path / "金色塔罗牌.png"
    source = _pattern_template()

    write_image(path, source)
    loaded = read_image(path)

    assert loaded.shape == source.shape


def test_offset_match_moves_bbox_and_center() -> None:
    source = np.zeros((100, 140, 3), dtype=np.uint8)
    template = _pattern_template()
    source[10:34, 20:56] = template
    match = find_template(source, template, threshold=0.95)

    shifted = offset_match(match, (100, 200))

    assert shifted.bbox == (120, 210, 36, 24)
    assert shifted.center == (138, 222)


def test_draw_match_preview_marks_found_area() -> None:
    source = np.zeros((100, 140, 3), dtype=np.uint8)
    template = _pattern_template()
    source[41:65, 73:109] = template
    match = find_template(source, template, threshold=0.95)

    preview = draw_match_preview(source, match)

    assert preview.shape == source.shape
    assert np.any(preview[:, :, 2] > source[:, :, 2])


def test_template_image_dir_is_prepared(tmp_path) -> None:
    target = ensure_template_image_dir(tmp_path)

    assert target == tmp_path / "asserts" / "template_images"
    assert target.is_dir()


def test_resolve_template_image_dir_prefers_workflow_local_images(tmp_path) -> None:
    workflow_dir = tmp_path / "kk_bsyzz"
    template_dir = workflow_dir / "template_images"
    template_dir.mkdir(parents=True)

    assert resolve_template_image_dir(workflow_dir=workflow_dir) == template_dir


def test_resolve_template_image_dir_uses_explicit_path_first(tmp_path) -> None:
    workflow_template_dir = tmp_path / "kk_bsyzz" / "template_images"
    workflow_template_dir.mkdir(parents=True)
    explicit_template_dir = tmp_path / "custom_images"

    assert (
        resolve_template_image_dir(explicit_template_dir, workflow_dir=workflow_template_dir.parent)
        == explicit_template_dir
    )


def test_next_template_image_name_uses_daily_sequence(tmp_path) -> None:
    template_dir = ensure_template_image_dir(tmp_path)
    (template_dir / "template_20260527_001.png").write_bytes(b"old")
    (template_dir / "template_20260527_003.png").write_bytes(b"old")

    name = next_template_image_name(template_dir, today=date(2026, 5, 27))

    assert name == "template_20260527_004"


def test_next_template_image_name_increments_previous_name() -> None:
    assert increment_template_name("难度49_009") == "难度49_010"
    assert next_template_image_name(".", previous_name="难度49") == "难度49_2"


def test_unique_template_image_path_sanitizes_and_avoids_overwrite(tmp_path) -> None:
    template_dir = ensure_template_image_dir(tmp_path)
    (template_dir / "bad_name.png").write_bytes(b"old")

    path = unique_template_image_path(template_dir, "bad:name")

    assert sanitize_template_name("bad:name") == "bad_name"
    assert path == template_dir / "bad_name_2.png"


def test_image_find_step_toml_keeps_only_reusable_non_default_values() -> None:
    text = image_find_step_to_toml(
        ImageFindStepConfig(
            template="F:/templates/难度49.png",
            region="30.00%,40.00%,50.00%,20.00%",
        )
    )

    assert text == (
        'template = "难度49.png"\n'
        'region = "30.00%,40.00%,50.00%,20.00%"\n'
    )


def test_image_find_step_toml_writes_non_default_options(tmp_path) -> None:
    path = save_image_find_step(
        tmp_path / "step.toml",
        ImageFindStepConfig(
            template="target.png",
            threshold=0.92,
            loop_count=3,
            interval_ms=250,
            min_scale=0.9,
            max_scale=1.1,
            scale_step=0.02,
            match_mode="color",
            color_check="gold",
            color_scope="search",
            color_region="10%,20%,30%,40%",
            min_color_ratio=0.18,
            color_dominance=1.25,
        ),
    )

    assert path.read_text(encoding="utf-8") == (
        'template = "target.png"\n'
        "threshold = 0.92\n"
        "loop_count = 3\n"
        "interval_ms = 250\n"
        "min_scale = 0.9\n"
        "max_scale = 1.1\n"
        "scale_step = 0.02\n"
        'match_mode = "color"\n'
        'color_check = "gold"\n'
        'color_scope = "search"\n'
        'color_region = "10%,20%,30%,40%"\n'
        "min_color_ratio = 0.18\n"
        "color_dominance = 1.25\n"
    )
    loaded = load_image_find_step(path)

    assert loaded.template == "target.png"
    assert loaded.threshold == 0.92
    assert loaded.loop_count == 3
    assert loaded.interval_ms == 250
    assert loaded.match_mode == "color"
    assert loaded.color_check == "gold"
    assert loaded.color_scope == "search"
    assert loaded.color_region == "10%,20%,30%,40%"
    assert loaded.min_color_ratio == 0.18
    assert loaded.color_dominance == 1.25


def test_image_find_step_toml_accepts_retry_aliases(tmp_path) -> None:
    path = tmp_path / "step.toml"
    path.write_text(
        "\n".join(
            [
                'template = "target.png"',
                "retry_count = 12",
                "retry_interval_ms = 300",
            ]
        ),
        encoding="utf-8",
    )

    loaded = load_image_find_step(path)

    assert loaded.loop_count == 12
    assert loaded.interval_ms == 300
