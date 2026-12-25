"""Onmyoji JieJieKa plugin: decoupled from the generic C++ core engine.

Registers domain-specific workflow actions:
  - jiejieka.collect_cards
  - jiejieka.select_best_card

All recognition, scrolling, and state storage flow through the generic
ExecutionContext provided by AutoScriptEngine.
"""

from __future__ import annotations

import random
import time
from typing import Any


def _resolve_coord(val: float | int, length: int) -> int:
    if isinstance(val, (int, float)) and 0.0 <= float(val) <= 1.0 and length > 1:
        return int(round(float(val) * length))
    return int(round(float(val)))


def _perform_scroll(ctx: Any, scroll_cfg: dict[str, Any], reverse: bool = False) -> bool:
    width, height = ctx.screen_size()
    if width <= 0 or height <= 0:
        ctx.log("jiejieka: cannot scroll because screen size is 0", "error")
        return False

    start = scroll_cfg.get("from", [0.5, 0.75])
    end = scroll_cfg.get("to", [0.5, 0.25])
    if reverse:
        start, end = end, start

    x1 = _resolve_coord(start[0], width)
    y1 = _resolve_coord(start[1], height)
    x2 = _resolve_coord(end[0], width)
    y2 = _resolve_coord(end[1], height)
    duration = int(scroll_cfg.get("durationMs", 600))

    jitter = scroll_cfg.get("jitter") or {}
    jx = int(jitter.get("x", 0))
    jy = int(jitter.get("y", 0))
    jd = int(jitter.get("durationMs", 0))

    if jx > 0:
        x1 += random.randint(-jx, jx)
        x2 += random.randint(-jx, jx)
    if jy > 0:
        y1 += random.randint(-jy, jy)
        y2 += random.randint(-jy, jy)
    if jd > 0:
        duration = max(120, duration + random.randint(-jd, jd))

    x1 = max(0, min(width - 1, x1))
    x2 = max(0, min(width - 1, x2))
    y1 = max(0, min(height - 1, y1))
    y2 = max(0, min(height - 1, y2))

    ctx.swipe(x1, y1, x2, y2, duration)
    return True


def _reset_scroll(ctx: Any, params: dict[str, Any]) -> bool:
    scroll_cfg = params.get("scroll") or {}
    reset_count = int(params.get("resetScrolls", int(params.get("maxScrolls", 0)) + 2))
    interval_ms = max(50, int(params.get("intervalMs", 500)))
    for _ in range(max(0, reset_count)):
        if ctx.should_stop():
            return False
        if not _perform_scroll(ctx, scroll_cfg, reverse=True):
            return False
        if not ctx.sleep_ms(interval_ms):
            return False
    return True


def collect_cards(ctx: Any, step: dict[str, Any]) -> dict[str, Any]:
    """Scan a scrollable card list and record matched cards by priority."""
    params = step.get("params") or {}
    group = str(params.get("group", "jiejieka"))
    region = str(params.get("region", "local"))
    candidates = params.get("candidates") or []
    roi = params.get("roi")
    scroll_cfg = params.get("scroll") or {}

    max_scrolls = int(params.get("maxScrolls", 8))
    interval_ms = max(50, int(params.get("intervalMs", 700)))
    timeout_ms = int(params.get("timeoutMs", 36000))
    default_threshold = float(params.get("threshold", 0.95))
    default_method = params.get("method", "ccoeff_normed")
    stop_on_stable = bool(params.get("stopOnStable", True))
    stable_diff = float(params.get("stableDiffThreshold", 1.0))
    stop_lower_priority = bool(params.get("stopLowerPriorityOnMatch", True))

    state_key = f"plugin.jiejieka.{group}"
    store = ctx.get_state(state_key, {}) or {}
    if params.get("clearExisting", False):
        store = {"records": [], "visibleRegion": "", "visibleScroll": 0}
    records: list[dict[str, Any]] = list(store.get("records", []))

    best_priority_limit = len(candidates)
    for rec in records:
        best_priority_limit = min(best_priority_limit, int(rec["priority"]))

    deadline = time.monotonic() + (timeout_ms / 1000.0) if timeout_ms > 0 else None

    for scroll_idx in range(max_scrolls + 1):
        if ctx.should_stop():
            return {"ok": False}
        store["visibleRegion"] = region
        store["visibleScroll"] = scroll_idx

        if deadline is not None and time.monotonic() >= deadline:
            ctx.log(f"jiejieka: collect_cards timed out in region={region}", "warn")
            break
        if best_priority_limit <= 0:
            ctx.log("jiejieka: highest priority already found, stopping scan")
            break

        for prio, cand in enumerate(candidates[:best_priority_limit]):
            tpl = cand.get("template")
            if not tpl:
                continue
            matches = ctx.match_template_multi(
                template_path=tpl,
                threshold=float(cand.get("threshold", default_threshold)),
                method=cand.get("method", default_method),
                min_distance=int(cand.get("minDistance", 24)),
                roi=roi,
            )
            if not matches:
                continue

            best_priority_limit = min(best_priority_limit, prio)
            for m in matches:
                rec = {
                    "region": region,
                    "name": cand.get("name", tpl),
                    "template": tpl,
                    "priority": prio,
                    "scrollIndex": scroll_idx,
                    "x": m["x"],
                    "y": m["y"],
                    "score": m["score"],
                }
                records.append(rec)
                ctx.log(
                    f"jiejieka: recorded {rec['name']} (region={region}, prio={prio}, "
                    f"scroll={scroll_idx}, pos=({rec['x']},{rec['y']}))"
                )

            if stop_lower_priority:
                break

        if best_priority_limit <= 0:
            break

        if scroll_idx < max_scrolls:
            if stop_on_stable:
                ctx.snapshot_frame("jiejieka_scroll")
            if not _perform_scroll(ctx, scroll_cfg, reverse=False):
                break
            if not ctx.sleep_ms(interval_ms):
                return {"ok": False}
            if stop_on_stable:
                diff = ctx.diff_from_snapshot("jiejieka_scroll")
                if diff <= stable_diff:
                    ctx.log(f"jiejieka: reached list bottom (diff={diff:.2f})")
                    break

    store["records"] = records
    ctx.set_state(state_key, store)

    if params.get("resetAfterScan", False):
        _reset_scroll(ctx, params)
        store["visibleScroll"] = 0
        ctx.set_state(state_key, store)

    if best_priority_limit <= 0 and step.get("nextOnHighestPriority"):
        return {"ok": True, "next": step["nextOnHighestPriority"]}

    if not records and params.get("requireMatch", False):
        return {"ok": False}

    return {"ok": True}


def select_best_card(ctx: Any, step: dict[str, Any]) -> dict[str, Any]:
    """Select the highest-priority recorded card, navigate back to it, and click it."""
    params = step.get("params") or {}
    group = str(params.get("group", "jiejieka"))
    state_key = f"plugin.jiejieka.{group}"
    store = ctx.get_state(state_key, {}) or {}
    records: list[dict[str, Any]] = store.get("records") or []

    if not records:
        ctx.log(f"jiejieka: no cards recorded for group '{group}'", "warn")
        return {"ok": False}

    best = min(records, key=lambda r: int(r["priority"]))
    ctx.log(
        f"jiejieka: selecting best card {best['name']} "
        f"(region={best['region']}, scroll={best['scrollIndex']}, pos=({best['x']},{best['y']}))"
    )

    visible_region = store.get("visibleRegion", params.get("currentRegion", ""))
    visible_scroll = int(store.get("visibleScroll", 0))
    already_visible = (best["region"] == visible_region and int(best["scrollIndex"]) == visible_scroll)

    if not already_visible:
        if best["region"] != visible_region:
            selectors = params.get("selectors") or {}
            selector = selectors.get(best["region"])
            if not selector:
                ctx.log(f"jiejieka: missing region selector for '{best['region']}'", "error")
                return {"ok": False}

            match = ctx.wait_resolve_recognizer(
                selector.get("recognizer", selector),
                int(selector.get("timeoutMs", 10000)),
                int(selector.get("intervalMs", 500)),
            )
            if not match:
                return {"ok": False}
            ctx.click(match["x"], match["y"])
            if not ctx.sleep_ms(int(selector.get("afterDelayMs", 1000))):
                return {"ok": False}
            visible_region = best["region"]

        if not _reset_scroll(ctx, params):
            return {"ok": False}

        scroll_cfg = params.get("scroll") or {}
        interval_ms = max(50, int(params.get("intervalMs", 700)))
        for _ in range(int(best["scrollIndex"])):
            if ctx.should_stop():
                return {"ok": False}
            if not _perform_scroll(ctx, scroll_cfg, reverse=False):
                return {"ok": False}
            if not ctx.sleep_ms(interval_ms):
                return {"ok": False}

    ctx.click(int(best["x"]), int(best["y"]))
    after_delay = int(step.get("afterDelayMs", 1000))
    if after_delay > 0 and not ctx.sleep_ms(after_delay):
        return {"ok": False}

    store["visibleRegion"] = best["region"]
    store["visibleScroll"] = int(best["scrollIndex"])
    ctx.set_state(state_key, store)
    return {"ok": True}


def register(engine: Any) -> None:
    """Register JieJieKa plugin actions with the AutoScriptEngine runtime."""
    engine.register_action("jiejieka.collect_cards", collect_cards)
    engine.register_action("jiejieka.select_best_card", select_best_card)
