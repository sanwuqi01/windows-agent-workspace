"""Route A: Inject Pure Kinetic Typography directly into Jianying native text tracks.

Advantages:
- Zero video rendering latency (<0.1s).
- 100% native alpha transparency (zero black-background risk).
- Fully editable text, font, position, and timing inside Jianying Pro.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path
import uuid
from typing import Any

from schema import validate_plan

DEFAULT_WIN_FONT_PATH = "C:/Users/Administrator/AppData/Local/Microsoft/Windows/Fonts/思源宋体 Bold.otf"
BASE_RENDER_INDEX = 16000  # Above base subtitles (15000) and keyword highlight track (15001)

# Matches r5 verified shadow parameters on Li Danzhu draft
VERIFIED_SHADOW = {
    "alpha": 0.55,
    "angle": 135.0,
    "content": {"render_type": "solid", "solid": {"color": [0.0, 0.0, 0.0]}},
    "diffuse": 0.05,
    "distance": 8.0,
    "feather": 0.0,
    "thickness_projection_enable": False,
}


def _hex_to_rgb01(color_hex: str) -> list[float]:
    h = color_hex.lstrip("#")
    return [int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4)]


def _build_text_material(layer: dict[str, Any], font_path: str) -> dict[str, Any]:
    material_id = str(uuid.uuid4()).upper()
    text = layer["text"]
    rgb = _hex_to_rgb01(layer["color"])
    content_obj = {
        "styles": [
            {
                "bold": layer["font_weight"] >= 700,
                "fill": {
                    "alpha": layer["opacity"],
                    "content": {
                        "render_type": "solid",
                        "solid": {"alpha": layer["opacity"], "color": rgb},
                    },
                },
                "font": {"id": "", "path": font_path},
                "range": [0, len(text)],
                "shadows": [copy.deepcopy(VERIFIED_SHADOW)],
                "size": layer["jianying_size"],
            }
        ],
        "text": text,
    }
    return {
        "id": material_id,
        "type": "text",
        "content": json.dumps(content_obj, ensure_ascii=False),
        "font_path": font_path,
        "font_size": layer["jianying_size"],
        "text_color": layer["color"],
        "text_alpha": layer["opacity"],
        "alignment": 1,
        "bold_width": 0.008 if layer["font_weight"] >= 700 else 0.0,
        "letter_spacing": 0.02,
        "line_spacing": 0.02,
        "check_flag": 7,
    }


def _build_text_segment(
    layer: dict[str, Any],
    material_id: str,
    render_index: int,
) -> dict[str, Any]:
    start_us = int(round(layer["start_s"] * 1_000_000))
    duration_us = int(round(layer["duration_s"] * 1_000_000))
    return {
        "id": str(uuid.uuid4()).upper(),
        "material_id": material_id,
        "target_timerange": {"start": start_us, "duration": duration_us},
        "clip": {
            "alpha": layer["opacity"],
            "flip": {"horizontal": False, "vertical": False},
            "rotation": 0.0,
            "scale": {"x": 1.0, "y": 1.0},
            "transform": {"x": layer["transform_x"], "y": layer["transform_y"]},
        },
        "visible": True,
        "render_index": render_index,
        "extra_material_refs": [],
        "kinetic_meta": {
            "enter_anim": layer["enter_anim"],
            "role": layer["role"],
        },
    }


def compile_jianying_tracks(
    plan: dict[str, Any],
    *,
    font_path: str = DEFAULT_WIN_FONT_PATH,
) -> dict[str, Any]:
    """Compile a validated kinetic plan into Jianying native text materials & tracks."""
    compiled_shots = validate_plan(plan)
    materials_texts: list[dict[str, Any]] = []
    slot_segments: dict[str, list[dict[str, Any]]] = {}
    slot_order = ["kinetic_primary", "kinetic_secondary", "kinetic_tertiary"]

    for shot in compiled_shots:
        for layer in shot["layers"]:
            slot = layer["track_slot"]
            slot_idx = slot_order.index(slot) if slot in slot_order else len(slot_order)
            mat = _build_text_material(layer, font_path)
            seg = _build_text_segment(layer, mat["id"], BASE_RENDER_INDEX + slot_idx)
            materials_texts.append(mat)
            slot_segments.setdefault(slot, []).append(seg)

    tracks: list[dict[str, Any]] = []
    for slot in slot_order:
        segs = slot_segments.get(slot)
        if not segs:
            continue
        segs.sort(key=lambda s: s["target_timerange"]["start"])
        tracks.append({
            "id": str(uuid.uuid4()).upper(),
            "type": "text",
            "name": f"纯文字排版_{slot.replace('kinetic_', '')}",
            "attribute": 0,
            "flag": 0,
            "segments": segs,
            "kinetic_typography_managed": True,
        })

    return {
        "schema_version": 1,
        "route": "jianying_native_text_tracks",
        "font_path": font_path,
        "shots": compiled_shots,
        "materials": {"texts": materials_texts},
        "tracks": tracks,
    }


def inject_into_draft(
    draft_content_path: Path,
    plan: dict[str, Any],
    *,
    output_path: Path | None = None,
    font_path: str = DEFAULT_WIN_FONT_PATH,
) -> dict[str, Any]:
    """Inject compiled native text tracks into an unencrypted Jianying draft_content.json."""
    raw = draft_content_path.read_bytes().decode("utf-8-sig")
    if not raw.lstrip().startswith("{"):
        raise ValueError(f"草稿已加密或非 JSON，禁止写入：{draft_content_path}")
    draft = json.loads(raw)

    bundle = compile_jianying_tracks(plan, font_path=font_path)

    # Idempotent replace: remove previously managed kinetic tracks & their materials
    old_tracks = [t for t in draft.get("tracks", []) if t.get("kinetic_typography_managed")]
    old_mat_ids = {
        seg.get("material_id")
        for t in old_tracks
        for seg in t.get("segments", [])
        if isinstance(seg, dict)
    }
    draft["tracks"] = [t for t in draft.get("tracks", []) if not t.get("kinetic_typography_managed")]
    materials = draft.setdefault("materials", {})
    existing_texts = materials.setdefault("texts", [])
    materials["texts"] = [m for m in existing_texts if m.get("id") not in old_mat_ids]

    materials["texts"].extend(bundle["materials"]["texts"])
    draft["tracks"].extend(bundle["tracks"])

    target = output_path or draft_content_path
    target.write_text(json.dumps(draft, ensure_ascii=False, indent=2), encoding="utf-8")
    return bundle
