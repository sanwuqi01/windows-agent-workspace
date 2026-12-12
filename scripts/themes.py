"""Resolve versioned visual themes and adapt visual tokens to each renderer."""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile


ROOT = Path(__file__).resolve().parents[1]
BUILTIN_DIR = ROOT / "themes"
REFERENCE = re.compile(r"(?P<id>[a-z][a-z0-9_-]*)(?:@(?P<version>\d+\.\d+\.\d+))?\Z")
HEX = re.compile(r"#[0-9a-fA-F]{6}\Z")
PALETTE = {"background", "surface", "brand", "accent", "heading", "text", "muted", "border", "shadow"}
STYLE_FIELDS = {
    "chapter": {"background", "cell", "progress", "text", "stroke", "cell_border", "font_size"},
    "namebar": {"card_fill", "card_border", "name_color", "details_color", "accent_color", "split_fill", "split_rule"},
    "kinetic": {"accent_color"},
    "subtitle": {"color", "shadow_color"},
    "timeline": {"subtitle_top", "subtitle_bottom", "side_margin", "minimum_cut_gap_s", "maximum_quiet_gap_s"},
}
KINETIC_ACCENTS = {"#FFF589", "#FFD700", "#FFFFFF"}
STYLE_COLOR_FIELDS = set(STYLE_FIELDS) - {"timeline"}
NAMEBAR_FIELDS = {
    "card_fill": ("card", "fill"), "card_border": ("card", "border"),
    "name_color": ("name", "color"), "details_color": ("details", "color"),
    "accent_color": ("accent", "color"), "split_fill": ("split", "fill"), "split_rule": ("split", "rule_color"),
}


def _sha(value: object) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _read(path: Path) -> dict:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError(f"{path} 必须是 JSON 对象")
    return value


def _fields(value: object, allowed: set, label: str) -> dict:
    if not isinstance(value, dict) or set(value) - allowed:
        raise ValueError(f"{label} 包含未知字段或不是对象")
    return value


def selection(value: object, *, pinned: bool = False) -> tuple[str, str | None]:
    match = REFERENCE.fullmatch(value) if isinstance(value, str) else None
    if not match or pinned and match["version"] is None:
        raise ValueError("theme 应为 ID 或 ID@major.minor.patch，继承引用必须指定版本")
    return match["id"], match["version"]


def validate_patch(patch: object) -> dict:
    """Validate and normalize a partial palette or a per-module visual override."""
    patch = _fields(patch, {"tokens", "styles"}, "theme_overrides")
    result = deepcopy(patch)
    for key, value in _fields(result.get("tokens", {}), PALETTE, "主题 tokens").items():
        if not isinstance(value, str) or not HEX.fullmatch(value):
            raise ValueError(f"主题 token {key} 需要 #RRGGBB 色号")
        result["tokens"][key] = value.upper()
    for module, values in _fields(result.get("styles", {}), set(STYLE_FIELDS), "主题 styles").items():
        for key, value in _fields(values, STYLE_FIELDS[module], f"主题 styles.{module}").items():
            if module in STYLE_COLOR_FIELDS and key != "font_size":
                if isinstance(value, str) and HEX.fullmatch(value):
                    values[key] = value.upper()
                elif not isinstance(value, str) or not value.startswith("$") or value[1:] not in PALETTE:
                    raise ValueError(f"主题 {module}.{key} 需要 #RRGGBB 色号或 $token 引用")
            elif key == "font_size":
                if type(value) is not int or not 12 <= value <= 72:
                    raise ValueError("主题 chapter.font_size 需为 12–72 的整数")
            elif key.endswith("_s"):
                if type(value) not in (int, float) or not 0 < value <= 120:
                    raise ValueError(f"主题 timeline.{key} 需在 (0, 120] 秒内")
            elif type(value) not in (int, float) or not 0 <= value <= 1:
                raise ValueError(f"主题 timeline.{key} 需为 0–1 的比例")
    return result


def merge_patch(*patches: dict) -> dict:
    merged = {"tokens": {}, "styles": {}}
    for patch in patches:
        merged["tokens"].update(patch.get("tokens", {}))
        for name, row in patch.get("styles", {}).items():
            merged["styles"].setdefault(name, {}).update(row)
    return merged


def _source(reference: str, folder: Path, stack: tuple[str, ...] = ()) -> tuple[dict, list[dict], dict]:
    name, version = selection(reference)
    if version is not None:
        exact = folder / f"{name}@{version}.json"
        candidates = [exact] if exact.exists() else []
    else:
        candidates = sorted(folder.glob(f"{name}@*.json"))
    if not candidates and folder != BUILTIN_DIR:
        return _source(reference, BUILTIN_DIR, stack)
    if len(candidates) != 1 or not candidates[0].is_file():
        raise ValueError(f"主题不存在或有多个版本，请指定有效 ID@版本：{reference}")
    path = candidates[0]
    reference = path.stem
    if reference in stack:
        raise ValueError("主题继承出现循环：" + " → ".join((*stack, reference)))
    raw = _read(path)
    _fields(raw, {"schema_version", "id", "version", "label", "extends", "tokens", "styles"}, reference)
    if (type(raw.get("schema_version")) is not int or raw["schema_version"] != 1
            or f"{raw.get('id')}@{raw.get('version')}" != reference
            or not isinstance(raw.get("label"), str) or not raw["label"].strip()):
        raise ValueError(f"主题 {reference} 的版本、文件名或名称无效")
    selection(reference, pinned=True)
    parent, lineage = {}, []
    if "extends" in raw:
        selection(raw["extends"], pinned=True)
        _, lineage, parent = _source(raw["extends"], folder, (*stack, reference))
    leaf = validate_patch({key: raw[key] for key in ("tokens", "styles") if key in raw})
    return raw, [*lineage, {"ref": reference, "sha256": _sha(raw)}], merge_patch(parent, leaf)


def _render_styles(tokens: dict, styles: dict) -> dict:
    if set(tokens) != PALETTE or set(styles) != set(STYLE_FIELDS):
        raise ValueError("完整主题需提供全部共享 token 和各模块样式")
    resolved = {module: {key: tokens[value[1:]] if isinstance(value, str) and value.startswith("$") else value
                         for key, value in row.items()} for module, row in styles.items()}
    for module in STYLE_FIELDS:
        if set(resolved[module]) != STYLE_FIELDS[module]:
            raise ValueError(f"主题 {module} 缺字段：{', '.join(sorted(STYLE_FIELDS[module] - set(resolved[module])))}")
    if resolved["kinetic"]["accent_color"] not in KINETIC_ACCENTS:
        raise ValueError(f"主题 kinetic.accent_color 需为 {', '.join(sorted(KINETIC_ACCENTS))}")
    timeline = resolved["timeline"]
    if not timeline["subtitle_top"] < timeline["subtitle_bottom"] or timeline["side_margin"] >= 0.5:
        raise ValueError("主题字幕安全区必须有正高度和宽度")
    return resolved


def resolve(reference: str, directory: Path | None = None, overrides: dict | None = None) -> dict:
    folder = Path(directory or BUILTIN_DIR).expanduser().resolve()
    raw, lineage, content = _source(reference, folder)
    patch = merge_patch(validate_patch({} if overrides is None else overrides))
    final = merge_patch(content, patch)
    result = {"schema_version": 1, "id": raw["id"], "version": raw["version"], "label": raw["label"],
              "lineage": lineage, "source_sha256": _sha(lineage), "overrides": patch,
              "tokens": final["tokens"], "styles": _render_styles(**final)}
    result["sha256"] = _sha(result)
    return result


def validate_resolved(theme: dict) -> dict:
    allowed = {"schema_version", "id", "version", "label", "lineage", "source_sha256", "overrides", "tokens", "styles", "sha256"}
    _fields(theme, allowed, "resolved.theme")
    if (set(theme) != allowed or type(theme["schema_version"]) is not int or theme["schema_version"] != 1
            or _sha({key: value for key, value in theme.items() if key != "sha256"}) != theme["sha256"]):
        raise ValueError("冻结主题版本或哈希不匹配")
    selection(f"{theme['id']}@{theme['version']}", pinned=True)
    patch = validate_patch({"tokens": theme["tokens"], "styles": theme["styles"]})
    validate_patch(theme["overrides"])
    if _render_styles(**patch) != theme["styles"] or _sha(theme["lineage"]) != theme["source_sha256"]:
        raise ValueError("冻结主题样式或继承链无效")
    return theme


def list_themes(directory: Path | None = None) -> list[dict]:
    folder = Path(directory or BUILTIN_DIR)
    if not folder.is_dir():
        raise ValueError(f"主题目录不存在：{folder}")
    rows = [resolve(path.stem, folder) for path in sorted(folder.glob("*.json"))]
    return [{key: row[key] for key in ("id", "version", "label", "sha256", "lineage")} for row in rows]


def _write(directory: Path, name: str, data: dict) -> Path:
    target = directory / name
    expected = (json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n").encode("utf-8")
    if target.exists():
        if target.read_bytes() != expected:
            raise ValueError(f"主题输出已存在且内容不同：{target}")
        return target
    with NamedTemporaryFile(dir=directory, prefix=f".{name}-", delete=False) as output:
        staged = Path(output.name)
        try:
            output.write(expected)
            output.close()
            os.replace(staged, target)
        finally:
            output.close()
            staged.unlink(missing_ok=True)
    return target


def materialize(theme: dict, directory: Path, *, chapter_path: Path | None = None,
                namebar_path: Path | None = None) -> dict:
    """Adapt resolved theme to the active chapter and doctor-nameplate layouts."""
    styles = validate_resolved(theme)["styles"]
    directory = Path(directory).resolve()
    directory.mkdir(parents=True, exist_ok=True)
    result = {"theme_config": _write(directory, "theme.json", theme),
              "kinetic_accent": styles["kinetic"]["accent_color"], "subtitle": styles["subtitle"].copy()}
    if chapter_path is not None:
        chapter_path = Path(chapter_path)
        chapter = _read(chapter_path)
        chapter.update(styles["chapter"])
        result["chapter_style"] = _write(directory, "chapter.json", chapter)
    if namebar_path is not None:
        namebar = _read(Path(namebar_path))
        for key, (group, field) in NAMEBAR_FIELDS.items():
            if group in namebar and namebar[group].get(field) is not None:
                namebar[group][field] = styles["namebar"][key]
        result["namebar_style"] = _write(directory, "namebar.json", namebar)
    return result
