#!/usr/bin/env python3
"""Zero-dependency validator for AutoScriptEngine v2 task workflow JSON files.

Can be executed via CLI:
    python3 tools/validate_tasks.py [file_or_dir ...]

Or imported directly by UI/tooling:
    from tools.validate_tasks import validate_task_file, validate_task_data
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

BUILTIN_ACTIONS: frozenset[str] = frozenset(
    {
        "noop",
        "goto",
        "click",
        "doubleClick",
        "longClick",
        "waitFor",
        "waitVanish",
        "swipe",
        "drag",
        "ocr",
        "callTask",
        "setVar",
        "branch",
        "keyPress",
        "inputText",
        "loop",
        "screenshot",
        "log",
        "stop",
    }
)

BUILTIN_RECOGNIZERS: frozenset[str] = frozenset(
    {
        "template",
        "multi_template",
        "ocr",
        "direct",
        "color",
        "pixel",
        "composite",
    }
)

VALID_MATCH_METHODS: frozenset[str] = frozenset(
    {
        "sqdiff",
        "sqdiff_normed",
        "ccorr",
        "ccorr_normed",
        "ccoeff",
        "ccoeff_normed",
    }
)

STEP_TRANSITION_FIELDS: tuple[str, ...] = (
    "next",
    "exceptions",
    "onFailure",
    "onTimeout",
    "onTrue",
    "onFalse",
    "body",
    "nextOnHighestPriority",
)

PLUGIN_NAME_RE = re.compile(r"^[a-zA-Z0-9_]+\.[a-zA-Z0-9_.-]+$")
VAR_PREFIX = "$vars."


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_valid_action(action: str) -> bool:
    return action in BUILTIN_ACTIONS or bool(PLUGIN_NAME_RE.match(action))


def _is_valid_recognizer_type(rec_type: str) -> bool:
    return rec_type in BUILTIN_RECOGNIZERS or bool(PLUGIN_NAME_RE.match(rec_type))


def _resolve_vars(
    node: Any,
    vars_map: dict[str, Any],
    errors: list[str],
    location: str,
    stack: tuple[str, ...] = (),
) -> Any:
    """Recursively resolve `$vars.<key>` references and collect missing/cyclic errors."""
    if isinstance(node, str) and node.startswith(VAR_PREFIX):
        key = node[len(VAR_PREFIX) :]
        if not key:
            errors.append(f"{location}: empty $vars reference '{node}'")
            return node
        if key not in vars_map:
            errors.append(f"{location}: undefined variable reference '{node}'")
            return node
        if key in stack:
            cycle = " -> ".join([*stack, key])
            errors.append(f"{location}: cyclic $vars reference detected ({cycle})")
            return node
        return _resolve_vars(vars_map[key], vars_map, errors, f"{location} ({node})", (*stack, key))

    if isinstance(node, list):
        return [
            _resolve_vars(item, vars_map, errors, f"{location}[{idx}]", stack)
            for idx, item in enumerate(node)
        ]

    if isinstance(node, dict):
        return {
            k: _resolve_vars(v, vars_map, errors, f"{location}.{k}", stack)
            for k, v in node.items()
        }

    return node


def _check_template_exists(
    tpl_path: str,
    base_dir: Path | None,
    warnings: list[str],
    seen_warnings: set[tuple[str, str]],
    location: str,
) -> None:
    if not tpl_path or tpl_path.startswith(VAR_PREFIX):
        return
    p = Path(tpl_path)
    resolved = p if p.is_absolute() else ((base_dir / p) if base_dir is not None else p)
    if not resolved.exists():
        key = (location, tpl_path)
        if key not in seen_warnings:
            seen_warnings.add(key)
            warnings.append(f"{location}: template file not found: '{tpl_path}'")


def _validate_step_refs(
    value: Any,
    steps: dict[str, Any],
    errors: list[str],
    location: str,
    *,
    allow_empty: bool = True,
) -> None:
    if isinstance(value, str):
        refs = [value]
    elif isinstance(value, list):
        refs = []
        for idx, item in enumerate(value):
            if not isinstance(item, str) or not item:
                errors.append(f"{location}[{idx}]: step reference must be a non-empty string")
            else:
                refs.append(item)
    else:
        errors.append(f"{location}: must be a step ID string or list of step IDs")
        return

    if not allow_empty and not refs:
        errors.append(f"{location}: must specify at least one step ID")

    for ref in refs:
        if ref not in steps:
            errors.append(f"{location}: dangling step reference '{ref}' (not found in steps)")


def _validate_offset(value: Any, errors: list[str], location: str) -> None:
    if not isinstance(value, list) or len(value) != 2 or not all(_is_number(v) for v in value):
        errors.append(f"{location}: 'offset' must be a 2-number array [dx, dy]")


def _validate_roi(value: Any, errors: list[str], location: str) -> None:
    if isinstance(value, dict):
        for field in ("x", "y", "w", "h"):
            if field not in value or not _is_number(value[field]):
                errors.append(f"{location}.roi: missing or non-numeric '{field}'")
        if "w" in value and _is_number(value["w"]) and value["w"] <= 0:
            errors.append(f"{location}.roi.w: must be > 0")
        if "h" in value and _is_number(value["h"]) and value["h"] <= 0:
            errors.append(f"{location}.roi.h: must be > 0")
    elif isinstance(value, list):
        if len(value) != 4 or not all(_is_number(v) for v in value):
            errors.append(f"{location}.roi: array ROI must contain 4 numbers [x, y, w, h]")
    else:
        errors.append(f"{location}.roi: must be an object {{x, y, w, h}} or 4-number array")


def _validate_recognizer(
    rec: Any,
    base_dir: Path | None,
    errors: list[str],
    warnings: list[str],
    seen_warnings: set[tuple[str, str]],
    location: str,
) -> None:
    if not isinstance(rec, dict):
        errors.append(f"{location}: recognizer must be an object (got {type(rec).__name__})")
        return

    rec_type = rec.get("type")
    if not isinstance(rec_type, str) or not rec_type:
        errors.append(f"{location}: recognizer missing non-empty string 'type'")
        return

    if not _is_valid_recognizer_type(rec_type):
        errors.append(
            f"{location}: unknown recognizer type '{rec_type}' "
            "(expected built-in type or namespaced plugin recognizer 'ns.name')"
        )
        return

    if "invert" in rec and not isinstance(rec["invert"], bool):
        errors.append(f"{location}.invert: must be a boolean")

    if "roi" in rec and rec["roi"] is not None:
        _validate_roi(rec["roi"], errors, location)

    if rec_type == "template":
        tpl = rec.get("template")
        if not isinstance(tpl, str) or not tpl:
            errors.append(f"{location}: template recognizer requires non-empty string 'template'")
        else:
            _check_template_exists(tpl, base_dir, warnings, seen_warnings, location)

        if "threshold" in rec:
            th = rec["threshold"]
            if not _is_number(th) or not (0.0 <= float(th) <= 1.0):
                errors.append(f"{location}.threshold: must be a number in [0, 1]")
        if "method" in rec:
            method = rec["method"]
            if isinstance(method, str):
                if method not in VALID_MATCH_METHODS:
                    errors.append(f"{location}.method: invalid match method '{method}'")
            elif _is_int(method):
                if not (0 <= method <= 5):
                    errors.append(f"{location}.method: integer match method must be in 0..5")
            else:
                errors.append(f"{location}.method: must be a match method name or integer 0..5")
        for flag in ("useMask", "grayscale"):
            if flag in rec and not isinstance(rec[flag], bool):
                errors.append(f"{location}.{flag}: must be a boolean")
        if "baseWidth" in rec and (not _is_int(rec["baseWidth"]) or rec["baseWidth"] < 0):
            errors.append(f"{location}.baseWidth: must be a non-negative integer")

    elif rec_type == "multi_template":
        items = rec.get("templates", rec.get("candidates"))
        if not isinstance(items, list) or not items:
            errors.append(
                f"{location}: multi_template recognizer requires non-empty 'templates' or 'candidates' list"
            )
        else:
            for idx, item in enumerate(items):
                item_loc = f"{location}.candidates[{idx}]"
                if isinstance(item, str):
                    if not item:
                        errors.append(f"{item_loc}: template path must be non-empty")
                    else:
                        _check_template_exists(item, base_dir, warnings, seen_warnings, item_loc)
                elif isinstance(item, dict):
                    tpl = item.get("template")
                    if not isinstance(tpl, str) or not tpl:
                        errors.append(f"{item_loc}: candidate requires non-empty string 'template'")
                    else:
                        _check_template_exists(tpl, base_dir, warnings, seen_warnings, item_loc)
                else:
                    errors.append(f"{item_loc}: candidate must be a template path string or object")

    elif rec_type == "ocr":
        if "text" in rec and not isinstance(rec["text"], str):
            errors.append(f"{location}.text: must be a string")
        if "target" in rec and not isinstance(rec["target"], str):
            errors.append(f"{location}.target: must be a string")
        if "minScore" in rec:
            ms = rec["minScore"]
            if not _is_number(ms) or not (0.0 <= float(ms) <= 1.0):
                errors.append(f"{location}.minScore: must be a number in [0, 1]")
        if "regex" in rec:
            if not isinstance(rec["regex"], bool):
                errors.append(f"{location}.regex: must be a boolean")
            elif rec["regex"]:
                pattern = rec.get("text", rec.get("target", ""))
                if isinstance(pattern, str) and pattern:
                    try:
                        re.compile(pattern)
                    except re.error as exc:
                        errors.append(f"{location}.text: invalid regex '{pattern}': {exc}")

    elif rec_type == "direct":
        has_xy = "x" in rec and "y" in rec
        has_box = "box" in rec
        if not has_xy and not has_box:
            errors.append(f"{location}: direct recognizer requires either 'x'/'y' or 'box'")
        if has_xy:
            if not _is_number(rec["x"]) or not _is_number(rec["y"]):
                errors.append(f"{location}: 'x' and 'y' must be numbers")
        if has_box:
            box = rec["box"]
            if not isinstance(box, list) or len(box) != 4 or not all(_is_number(v) for v in box):
                errors.append(f"{location}.box: must be a 4-number array [x1, y1, x2, y2]")
        if "random" in rec and not isinstance(rec["random"], bool):
            errors.append(f"{location}.random: must be a boolean")

    elif rec_type == "color":
        for bound in ("lower", "upper"):
            val = rec.get(bound)
            if (
                not isinstance(val, list)
                or len(val) != 3
                or not all(_is_number(c) and 0 <= float(c) <= 255 for c in val)
            ):
                errors.append(f"{location}.{bound}: must be a 3-number array with values in 0..255")
        if "minRatio" in rec:
            mr = rec["minRatio"]
            if not _is_number(mr) or not (0.0 <= float(mr) <= 1.0):
                errors.append(f"{location}.minRatio: must be a number in [0, 1]")
        if "maxRatio" in rec:
            mx = rec["maxRatio"]
            if not _is_number(mx) or not (0.0 <= float(mx) <= 1.0):
                errors.append(f"{location}.maxRatio: must be a number in [0, 1]")

    elif rec_type == "pixel":
        points = rec.get("points")
        if not isinstance(points, list) or not points:
            errors.append(f"{location}.points: pixel recognizer requires a non-empty 'points' list")
        else:
            for idx, pt in enumerate(points):
                pt_loc = f"{location}.points[{idx}]"
                if not isinstance(pt, dict):
                    errors.append(f"{pt_loc}: point must be an object {{x, y, rgb, tolerance?}}")
                    continue
                if "x" not in pt or not _is_number(pt["x"]) or "y" not in pt or not _is_number(pt["y"]):
                    errors.append(f"{pt_loc}: requires numeric 'x' and 'y'")
                rgb = pt.get("rgb")
                if (
                    not isinstance(rgb, list)
                    or len(rgb) != 3
                    or not all(_is_int(c) and 0 <= c <= 255 for c in rgb)
                ):
                    errors.append(f"{pt_loc}.rgb: must be an [R, G, B] array of 3 integers in 0..255")
                if "tolerance" in pt and (not _is_int(pt["tolerance"]) or not (0 <= pt["tolerance"] <= 255)):
                    errors.append(f"{pt_loc}.tolerance: must be an integer in 0..255")
        if "matchAll" in rec and not isinstance(rec["matchAll"], bool):
            errors.append(f"{location}.matchAll: must be a boolean")
        if "minMatches" in rec and (not _is_int(rec["minMatches"]) or rec["minMatches"] < 1):
            errors.append(f"{location}.minMatches: must be an integer >= 1")
        if "tolerance" in rec and (not _is_int(rec["tolerance"]) or not (0 <= rec["tolerance"] <= 255)):
            errors.append(f"{location}.tolerance: must be an integer in 0..255")

    elif rec_type == "composite":
        has_clause = False
        for key in ("allOf", "anyOf"):
            if key in rec:
                has_clause = True
                sub = rec[key]
                if not isinstance(sub, list) or not sub:
                    errors.append(f"{location}.{key}: must be a non-empty list of recognizers")
                else:
                    for idx, child in enumerate(sub):
                        _validate_recognizer(
                            child, base_dir, errors, warnings, seen_warnings, f"{location}.{key}[{idx}]"
                        )
        if "not" in rec:
            has_clause = True
            _validate_recognizer(
                rec["not"], base_dir, errors, warnings, seen_warnings, f"{location}.not"
            )
        if not has_clause:
            errors.append(f"{location}: composite recognizer requires at least one of 'allOf', 'anyOf', 'not'")


def _scan_nested_templates_and_recognizers(
    params: Any,
    base_dir: Path | None,
    errors: list[str],
    warnings: list[str],
    seen_warnings: set[tuple[str, str]],
    location: str,
) -> None:
    """Inspect plugin `params` for `candidates[*].template` and nested `recognizer` specs."""
    if not isinstance(params, dict):
        return

    candidates = params.get("candidates")
    if isinstance(candidates, list):
        for idx, cand in enumerate(candidates):
            if isinstance(cand, dict) and isinstance(cand.get("template"), str):
                _check_template_exists(
                    cand["template"], base_dir, warnings, seen_warnings, f"{location}.candidates[{idx}]"
                )
            elif isinstance(cand, str):
                _check_template_exists(
                    cand, base_dir, warnings, seen_warnings, f"{location}.candidates[{idx}]"
                )

    if isinstance(params.get("template"), str):
        _check_template_exists(params["template"], base_dir, warnings, seen_warnings, location)

    if "recognizer" in params and isinstance(params["recognizer"], dict):
        _validate_recognizer(
            params["recognizer"], base_dir, errors, warnings, seen_warnings, f"{location}.recognizer"
        )

    selectors = params.get("selectors")
    if isinstance(selectors, dict):
        for sel_name, sel_cfg in selectors.items():
            if isinstance(sel_cfg, dict) and "recognizer" in sel_cfg:
                _validate_recognizer(
                    sel_cfg["recognizer"],
                    base_dir,
                    errors,
                    warnings,
                    seen_warnings,
                    f"{location}.selectors.{sel_name}.recognizer",
                )


def _validate_retries(obj, errors, loc):
    for field, limit in (("retries", 1000), ("retryDelayMs", 2147483647), ("maxRetryDelayMs", 2147483647)):
        if field in obj and (not _is_int(obj[field]) or not 0 <= obj[field] <= limit):
            errors.append(f"{loc}.{field}: expected integer in [0, {limit}]")
    value = obj.get("retryBackoff", 1)
    if not _is_number(value) or not 1 <= value < float("inf"):
        errors.append(f"{loc}.retryBackoff: expected a finite number >= 1")


def merge_project(data: dict[str, Any], task_path: Path | str) -> dict[str, Any]:
    """Resolve shared fields without changing the editable task or its project."""
    if "project" not in data:
        return data
    name = data["project"]
    if not isinstance(name, str) or not name or Path(name).anchor:
        raise ValueError("expected a relative project file path")
    project = json.loads((Path(task_path).parent / name).read_text(encoding="utf-8"))
    if not isinstance(project, dict):
        raise ValueError("expected a project object")
    result = dict(data)
    del result["project"]
    for key, shared in project.items():
        if key == "$schema":
            continue
        local = data.get(key, {})
        if key not in ("vars", "pages", "defaults") or not isinstance(shared, dict) or not isinstance(local, dict):
            raise ValueError(f"invalid project field: {key}")
        result[key] = {**shared, **local}
    return result


def validate_task_data(
    data: Any,
    *,
    base_dir: Path | str | None = None,
    source_name: str = "<memory>",
) -> dict[str, Any]:
    """Validate a parsed AutoScriptEngine v2 task JSON object.

    Returns:
        {"ok": bool, "errors": list[str], "warnings": list[str]}
    """
    errors: list[str] = []
    warnings: list[str] = []
    seen_warnings: set[tuple[str, str]] = set()
    root_dir = Path(base_dir) if base_dir is not None else None

    if not isinstance(data, dict):
        return {
            "ok": False,
            "errors": [f"{source_name}: root JSON value must be an object"],
            "warnings": [],
        }

    if "project" in data:
        try:
            data = merge_project(data, source_name)
        except (OSError, ValueError) as exc:
            return {"ok": False, "errors": [f"project: {exc}"], "warnings": []}

    # 1. schemaVersion
    schema_version = data.get("schemaVersion")
    if not _is_int(schema_version) or schema_version != 2:
        errors.append(f"schemaVersion: expected integer 2, got {schema_version!r}")

    # 2. vars
    raw_vars = data.get("vars", {})
    if raw_vars is None:
        raw_vars = {}
    if not isinstance(raw_vars, dict):
        errors.append("vars: must be an object")
        vars_map: dict[str, Any] = {}
    else:
        vars_map = raw_vars
        for var_name, var_val in vars_map.items():
            _resolve_vars(var_val, vars_map, errors, f"vars.{var_name}", (var_name,))

    # 3. defaults
    if "defaults" in data:
        defaults = data["defaults"]
        if not isinstance(defaults, dict):
            errors.append("defaults: must be an object")
        else:
            resolved_defaults = _resolve_vars(defaults, vars_map, errors, "defaults")
            _validate_retries(resolved_defaults, errors, "defaults")
            for int_field, min_val in (
                ("timeoutMs", 0),
                ("intervalMs", 1),
                ("baseWidth", 0),
                ("watchdogIntervalSteps", 0),
            ):
                if int_field in resolved_defaults:
                    v = resolved_defaults[int_field]
                    if not _is_int(v) or v < min_val:
                        errors.append(f"defaults.{int_field}: must be an integer >= {min_val}")

    if "maxIterations" in data:
        mi = data["maxIterations"]
        if not _is_int(mi) or mi < 1:
            errors.append("maxIterations: must be an integer >= 1")

    # 4. steps
    raw_steps = data.get("steps")
    if not isinstance(raw_steps, dict) or not raw_steps:
        errors.append("steps: must be a non-empty object mapping step IDs to step definitions")
        steps: dict[str, Any] = {}
    else:
        steps = raw_steps

    points = data.get("breakpoints", [])
    if not isinstance(points, list) or any(not isinstance(s, str) or s not in steps for s in points):
        errors.append("breakpoints: expected an array of existing step IDs")
    elif len(set(points)) != len(points):
        errors.append("breakpoints: duplicate step ID")
    interval = data.get("watchdogIntervalSteps", 0)
    if not _is_int(interval) or interval < 0:
        errors.append("watchdogIntervalSteps: expected a non-negative integer")

    # 5. entry
    if "entry" not in data:
        errors.append("entry: missing required 'entry' field")
    elif steps:
        _validate_step_refs(data["entry"], steps, errors, "entry", allow_empty=False)

    pages = _resolve_vars(data.get("pages", {}), vars_map, errors, "pages")
    if not isinstance(pages, dict):
        errors.append("pages: expected a page map")
        pages = {}
    for page_id, page in pages.items():
        loc = f"pages.{page_id}"
        if not page_id or not isinstance(page, dict):
            errors.append(f"{loc}: invalid page")
            continue
        identity = page.get("when")
        _validate_recognizer(identity, root_dir, errors, warnings, seen_warnings, f"{loc}.when")
        if isinstance(identity, dict) and identity.get("type") == "direct":
            errors.append(f"{loc}.when: direct cannot identify a page")
        links = page.get("links", [])
        if not isinstance(links, list):
            errors.append(f"{loc}.links: expected an array")
            continue
        for index, link in enumerate(links):
            path = f"{loc}.links[{index}]"
            if not isinstance(link, dict):
                errors.append(f"{path}: expected a page link")
                continue
            to = link.get("to")
            if not isinstance(to, str) or to not in pages or to == page_id:
                errors.append(f"{path}.to: invalid destination {to!r}")
            target = link.get("target")
            _validate_recognizer(target, root_dir, errors, warnings, seen_warnings, f"{path}.target")
            if isinstance(target, dict) and target.get("invert"):
                errors.append(f"{path}.target: an inverted match cannot be clicked")

    def validate_group(loc, targets, exceptions=None):
        def ids(value):
            if isinstance(value, str):
                return [value]
            return [s for s in value if isinstance(s, str)] if isinstance(value, list) else []

        group = ids(exceptions) + ids(targets)
        candidates = [steps.get(s) for s in group]
        if not exceptions and not any(isinstance(s, dict) and "when" in s for s in candidates):
            return
        if len(set(group)) != len(group):
            errors.append(f"{loc}: duplicate guarded target")
        for sid, candidate in zip(group, candidates):
            if isinstance(candidate, dict) and "when" not in candidate:
                errors.append(f"{loc}: guarded target '{sid}' requires 'when'")
        if candidates and all(isinstance(s, dict) and s.get("enabled") is False for s in candidates):
            errors.append(f"{loc}: all guarded targets are disabled")

    validate_group("entry", data.get("entry"))

    exception_targets = set()
    for step in steps.values():
        if isinstance(step, dict) and "exceptions" in step:
            targets = _resolve_vars(step["exceptions"], vars_map, [], "exceptions")
            if isinstance(targets, str):
                exception_targets.add(targets)
            elif isinstance(targets, list):
                exception_targets.update(t for t in targets if isinstance(t, str))

    # 6. Validate each step
    for step_id, raw_step in steps.items():
        loc = f"steps.{step_id}"
        if not isinstance(raw_step, dict):
            errors.append(f"{loc}: step definition must be an object")
            continue

        step = _resolve_vars(raw_step, vars_map, errors, loc)

        action = step.get("action", "noop")
        if not isinstance(action, str) or not _is_valid_action(action):
            errors.append(
                f"{loc}.action: invalid action '{action}' "
                "(expected built-in action or namespaced plugin action 'ns.name')"
            )

        if "recovery" in step:
            policy = step["recovery"]
            if step_id not in exception_targets or "when" not in step:
                errors.append(f"{loc}.recovery: expected a guarded target of exceptions")
            if not isinstance(policy, dict):
                errors.append(f"{loc}.recovery: expected an object")
            else:
                mode = policy.get("mode")
                if mode not in ("resume", "retry", "skip", "renavigate", "stop"):
                    errors.append(f"{loc}.recovery.mode: invalid recovery mode")
                page = policy.get("page")
                if mode == "renavigate" and (not isinstance(page, str) or page not in pages):
                    errors.append(f"{loc}.recovery.page: unknown page {page!r}")
                for key, lo, hi in (("maxAttempts", 1, 1000), ("delayMs", 0, 600000)):
                    value = policy.get(key, lo)
                    if not _is_int(value) or not lo <= value <= hi:
                        errors.append(f"{loc}.recovery.{key}: expected integer in [{lo}, {hi}]")

        if action == "goto":
            params = step.get("params")
            destination = params.get("page") if isinstance(params, dict) else None
            if not isinstance(destination, str) or destination not in pages:
                errors.append(f"{loc}.params.page: unknown page {destination!r}")
            if isinstance(params, dict):
                limit = params.get("maxHops", 12)
                if not _is_int(limit) or not 1 <= limit <= 1000:
                    errors.append(f"{loc}.params.maxHops: expected integer in [1, 1000]")

        if "when" in step:
            condition = step["when"]
            _validate_recognizer(condition, root_dir, errors, warnings, seen_warnings, f"{loc}.when")
            clicks = action in ("click", "doubleClick", "longClick") or (action == "ocr" and step.get("click"))
            if clicks and isinstance(condition, dict) and condition.get("invert") and step.get("recognizer", condition) == condition:
                errors.append(f"{loc}.when: inverted match has no click target")
        validate_group(f"{loc}.next / exceptions", step.get("next"), step.get("exceptions"))
        for field in ("onTimeout", "onFailure", "onTrue", "onFalse", "body"):
            if field in step:
                validate_group(f"{loc}.{field}", step[field])

        if "recognizer" in step and step["recognizer"] is not None:
            _validate_recognizer(
                step["recognizer"], root_dir, errors, warnings, seen_warnings, f"{loc}.recognizer"
            )

        if "params" in step and step["params"] is not None:
            if not isinstance(step["params"], dict):
                errors.append(f"{loc}.params: must be an object")
            else:
                _scan_nested_templates_and_recognizers(
                    step["params"], root_dir, errors, warnings, seen_warnings, f"{loc}.params"
                )

        for ref_field in STEP_TRANSITION_FIELDS:
            if ref_field in step:
                _validate_step_refs(step[ref_field], steps, errors, f"{loc}.{ref_field}")

        if "offset" in step and step["offset"] is not None:
            _validate_offset(step["offset"], errors, f"{loc}.offset")

        if "repeat" in step:
            if not _is_int(step["repeat"]) or step["repeat"] < 1:
                errors.append(f"{loc}.repeat: must be an integer >= 1")

        if "preciseClick" in step and not isinstance(step["preciseClick"], bool):
            errors.append(f"{loc}.preciseClick: must be a boolean")

        if "repeatIntervalMs" in step:
            if not _is_int(step["repeatIntervalMs"]) or step["repeatIntervalMs"] < 0:
                errors.append(f"{loc}.repeatIntervalMs: must be an integer >= 0")

        if "enabled" in step and not isinstance(step["enabled"], bool):
            errors.append(f"{loc}.enabled: must be a boolean")

        if "tags" in step:
            tags = step["tags"]
            if not isinstance(tags, list) or not all(isinstance(t, str) and t for t in tags):
                errors.append(f"{loc}.tags: must be a list of non-empty strings")

        _validate_retries(step, errors, loc)
        for delay_field in ("timeoutMs", "intervalMs", "beforeDelayMs", "afterDelayMs", "delayMs", "durationMs"):
            if delay_field in step and (not _is_int(step[delay_field]) or step[delay_field] < 0):
                errors.append(f"{loc}.{delay_field}: must be a non-negative integer")

    # 7. watchdogs
    if "watchdogs" in data and data["watchdogs"] is not None:
        raw_watchdogs = data["watchdogs"]
        if not isinstance(raw_watchdogs, list):
            errors.append("watchdogs: must be a list")
        else:
            for idx, raw_wd in enumerate(raw_watchdogs):
                wd_loc = f"watchdogs[{idx}]"
                if not isinstance(raw_wd, dict):
                    errors.append(f"{wd_loc}: watchdog entry must be an object")
                    continue
                wd = _resolve_vars(raw_wd, vars_map, errors, wd_loc)

                if "preciseClick" in wd and not isinstance(wd["preciseClick"], bool):
                    errors.append(f"{wd_loc}.preciseClick: must be a boolean")
                if "recognizer" not in wd or wd["recognizer"] is None:
                    errors.append(f"{wd_loc}: missing required 'recognizer'")
                else:
                    _validate_recognizer(
                        wd["recognizer"], root_dir, errors, warnings, seen_warnings, f"{wd_loc}.recognizer"
                    )

                if "action" in wd:
                    wd_action = wd["action"]
                    if not isinstance(wd_action, str) or not _is_valid_action(wd_action):
                        errors.append(f"{wd_loc}.action: invalid action '{wd_action}'")

                if "priority" in wd and not _is_int(wd["priority"]):
                    errors.append(f"{wd_loc}.priority: must be an integer")

                if "enabled" in wd and not isinstance(wd["enabled"], bool):
                    errors.append(f"{wd_loc}.enabled: must be a boolean")

                for int_field in ("beforeDelayMs", "afterDelayMs", "cooldownMs", "maxTriggers", "pollMs"):
                    if int_field in wd and (not _is_int(wd[int_field]) or wd[int_field] < 0):
                        errors.append(f"{wd_loc}.{int_field}: must be a non-negative integer")

                if "offset" in wd and wd["offset"] is not None:
                    _validate_offset(wd["offset"], errors, f"{wd_loc}.offset")

                if "onlySteps" in wd:
                    _validate_step_refs(wd["onlySteps"], steps, errors, f"{wd_loc}.onlySteps")
                if "next" in wd and steps:
                    validate_group(f"{wd_loc}.next", wd["next"])
                    _validate_step_refs(wd["next"], steps, errors, f"{wd_loc}.next")

                if "params" in wd and wd["params"] is not None:
                    if not isinstance(wd["params"], dict):
                        errors.append(f"{wd_loc}.params: must be an object")
                    else:
                        _scan_nested_templates_and_recognizers(
                            wd["params"], root_dir, errors, warnings, seen_warnings, f"{wd_loc}.params"
                        )

    return {
        "ok": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
    }


def _infer_base_dir(task_path: Path) -> Path:
    resolved = task_path.resolve()
    if resolved.parent.name == "tasks":
        return resolved.parent.parent
    return Path.cwd()


def validate_task_file(
    path: Path | str,
    *,
    base_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Read, parse, and validate a task workflow JSON file."""
    file_path = Path(path)
    try:
        raw_text = file_path.read_text(encoding="utf-8")
    except OSError as exc:
        return {
            "ok": False,
            "errors": [f"Failed to read '{file_path}': {exc}"],
            "warnings": [],
        }

    try:
        data = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        return {
            "ok": False,
            "errors": [f"JSON syntax error in '{file_path}' (line {exc.lineno}, col {exc.colno}): {exc.msg}"],
            "warnings": [],
        }

    effective_base = Path(base_dir) if base_dir is not None else _infer_base_dir(file_path)
    return validate_task_data(data, base_dir=effective_base, source_name=str(file_path))


def _collect_targets(paths: list[str], repo_root: Path) -> list[Path]:
    if not paths:
        tasks_dir = repo_root / "tasks"
        return sorted(tasks_dir.glob("*.json")) if tasks_dir.is_dir() else []

    targets: list[Path] = []
    for raw in paths:
        p = Path(raw)
        if p.is_dir():
            targets.extend(sorted(p.glob("*.json")))
        else:
            targets.append(p)
    return targets


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Validate AutoScriptEngine v2 task workflow JSON files."
    )
    parser.add_argument(
        "paths",
        nargs="*",
        help="Task JSON files or directories to validate (defaults to tasks/*.json).",
    )
    parser.add_argument(
        "--root",
        default=None,
        help="Repository/project root directory for resolving relative template paths.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit validation results as structured JSON.",
    )
    args = parser.parse_args(argv)

    repo_root = Path(args.root).resolve() if args.root else Path(__file__).resolve().parent.parent
    targets = _collect_targets(args.paths, repo_root)

    if not targets:
        msg = "No task JSON files found to validate."
        if args.json:
            print(json.dumps({"ok": True, "files": {}, "message": msg}, ensure_ascii=False, indent=2))
        else:
            print(msg)
        return 0

    all_ok = True
    results: dict[str, dict[str, Any]] = {}

    for target in targets:
        res = validate_task_file(target, base_dir=repo_root)
        results[str(target)] = res
        if not res["ok"]:
            all_ok = False

    if args.json:
        print(json.dumps({"ok": all_ok, "files": results}, ensure_ascii=False, indent=2))
    else:
        for file_key, res in results.items():
            status = "PASS" if res["ok"] else "FAIL"
            err_count = len(res["errors"])
            warn_count = len(res["warnings"])
            print(f"[{status}] {file_key} (errors={err_count}, warnings={warn_count})")
            for err in res["errors"]:
                print(f"  ERROR: {err}")
            for warn in res["warnings"]:
                print(f"  WARN:  {warn}")

    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
