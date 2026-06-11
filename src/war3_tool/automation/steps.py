from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from war3_tool.automation.vision import ImageAutomation, LocatedImage, SearchRegion, TemplateTarget
from war3_tool.tools.image_finder.service import load_image_find_step

StepAction = str
STEP_FIND = "find"
STEP_CLICK = "click"
STEP_MOVE = "move"
STEP_ACTIONS = {STEP_FIND, STEP_CLICK, STEP_MOVE}
BLUE = "\033[94m"
RESET = "\033[0m"


@dataclass(frozen=True, slots=True)
class AutomationStep:
    id: str
    target: TemplateTarget
    action: StepAction = STEP_FIND
    button: str = "left"
    click_settle_ms: int | None = None


@dataclass(frozen=True, slots=True)
class StepRunResult:
    step: AutomationStep
    located: LocatedImage
    preview_path: Path | None = None
    elapsed_ms: float = 0.0

    @property
    def ok(self) -> bool:
        return self.located.found

    @property
    def summary(self) -> str:
        center = self.located.screen_center
        return (
            f"{self.step.id}: {'ok' if self.ok else 'not_found'}, "
            f"confidence={self.located.match.confidence:.3f}, center={center}"
        )


class StepRunner:
    def __init__(
        self,
        automation: ImageAutomation,
        steps: list[AutomationStep],
        *,
        debug_dir: str | Path = "asserts/debug_previews",
        on_log: Callable[[str], None] | None = None,
        retry_mouse_region: SearchRegion | None = None,
    ) -> None:
        self.automation = automation
        self.steps = list(steps)
        self.debug_dir = Path(debug_dir)
        self.on_log = on_log or print
        self.retry_mouse_region = retry_mouse_region

    def run_step(self, step_id: str | int, *, save_preview: bool = True) -> StepRunResult:
        step = self.step(step_id)
        self.on_log(f"[step] start {step.id} ({step.action})")
        started_at = time.perf_counter()
        preview_path = None
        try:
            located = self._execute_step(step)
        except Exception:
            moved_to = self._move_mouse_for_retry()
            if moved_to is not None:
                self.on_log(
                    f"{step.id}: mouse moved to retry region {moved_to}, retrying once."
                )
            else:
                self.on_log(f"{step.id}: retrying once after recognition failure.")
            try:
                located = self._execute_step(step)
            except Exception as retry_exc:
                return self._raise_step_failure(
                    step,
                    retry_exc,
                    started_at,
                    save_preview,
                )
            if save_preview:
                preview_path = self.automation.save_preview(
                    located,
                    self.debug_dir / f"{step.id}.png",
                )
            elapsed_ms = (time.perf_counter() - started_at) * 1000
            result = StepRunResult(
                step=step,
                located=located,
                preview_path=preview_path,
                elapsed_ms=elapsed_ms,
            )
            self.on_log(f"{step.id}: ok after mouse retry-region retry")
            self.on_log(result.summary)
            self.on_log(_blue(f"{step.id}: elapsed={elapsed_ms:.1f} ms"))
            if preview_path is not None:
                self.on_log(f"{step.id}: preview={preview_path}")
            return result
        if save_preview:
            preview_path = self.automation.save_preview(
                located,
                self.debug_dir / f"{step.id}.png",
            )
        elapsed_ms = (time.perf_counter() - started_at) * 1000
        result = StepRunResult(
            step=step,
            located=located,
            preview_path=preview_path,
            elapsed_ms=elapsed_ms,
        )
        self.on_log(result.summary)
        self.on_log(_blue(f"{step.id}: elapsed={elapsed_ms:.1f} ms"))
        if preview_path is not None:
            self.on_log(f"{step.id}: preview={preview_path}")
        return result

    def _raise_step_failure(
        self,
        step: AutomationStep,
        exc: Exception,
        started_at: float,
        save_preview: bool,
    ) -> StepRunResult:
        preview_path = None
        located = self._try_locate_for_failure_preview(step)
        elapsed_ms = (time.perf_counter() - started_at) * 1000
        if save_preview and located is not None:
            preview_path = self.automation.save_preview(
                located,
                self.debug_dir / f"{step.id}_failure.png",
            )
            self.on_log(f"{step.id}: failure_preview={preview_path}")
        self.on_log(_blue(f"{step.id}: elapsed={elapsed_ms:.1f} ms"))
        raise RuntimeError(f"{exc} Preview: {preview_path}") from exc

    def _move_mouse_for_retry(self) -> tuple[int, int] | None:
        if self.retry_mouse_region is None:
            return None
        move_to_region = getattr(self.automation, "move_to_region", None)
        if callable(move_to_region):
            try:
                return move_to_region(self.retry_mouse_region)
            except Exception:
                return None
        return None

    def run_all(self, *, stop_on_failure: bool = True) -> list[StepRunResult]:
        results: list[StepRunResult] = []
        for step in self.steps:
            result = self.run_step(step.id)
            results.append(result)
            if stop_on_failure and not result.ok:
                self.on_log(f"[step] stopped at {step.id}")
                break
        return results

    def step(self, step_id: str | int) -> AutomationStep:
        if isinstance(step_id, int):
            return self.steps[step_id]
        for step in self.steps:
            if step.id == step_id:
                return step
        raise KeyError(f"Unknown step: {step_id}")

    def _execute_step(self, step: AutomationStep) -> LocatedImage:
        action = step.action.lower()
        if action not in STEP_ACTIONS:
            raise ValueError(f"Unsupported step action: {step.action}")
        if action == STEP_CLICK:
            return self.automation.click(
                step.target,
                button=step.button,
                settle_ms=step.click_settle_ms,
            )
        if action == STEP_MOVE:
            return self.automation.move_to(step.target)
        return self.automation.wait(step.target)

    def _try_locate_for_failure_preview(self, step: AutomationStep) -> LocatedImage | None:
        try:
            return self.automation.find(step.target)
        except Exception:
            return None


def step_from_toml(
    path: str | Path,
    *,
    template_dir: str | Path,
    action: StepAction = STEP_FIND,
    step_id: str | None = None,
    button: str = "left",
    click_settle_ms: int | None = None,
) -> AutomationStep:
    from war3_tool.automation.vision import template_target_from_step

    path = Path(path)
    target = template_target_from_step(
        load_image_find_step(path),
        template_dir=template_dir,
        name=step_id or path.stem,
    )
    return AutomationStep(
        id=step_id or path.stem,
        target=target,
        action=action,
        button=button,
        click_settle_ms=click_settle_ms,
    )


def _blue(message: str) -> str:
    return f"{BLUE}{message}{RESET}"
