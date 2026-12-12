"""Versioned packaging presets and episode plans for the cutting workbench.

Preset definitions contain reusable appearance and module switches only. Episode
assets, doctor identities, credentials, and output paths belong to task inputs.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
import hashlib
import json
from pathlib import Path, PureWindowsPath
import re
import shutil
import sys

if __package__:
    from . import themes
else:
    import themes


ROOT = Path(__file__).resolve().parents[1]
BUILTIN_DIR = ROOT / "presets"
MODULES = ("chapter", "namebar", "icons", "kinetic", "sfx", "shots", "compose")
PARAMS = {
    "chapter": {"style"},
    "namebar": {"preset", "style_file", "order"},
    "icons": {"min_gap", "tail_guard"},
    "kinetic": {"workers", "prores_mov"},
    "sfx": {"sfx_root"},
    "shots": {"mode"},
    "compose": {"subtitle_style", "subtitle_font", "pack"},
}
PATH_PARAMS = {("chapter", "style"), ("namebar", "style_file")}
ID = re.compile(r"^[a-z][a-z0-9_-]*$")
VERSION = re.compile(r"^\d+\.\d+\.\d+$")
HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


def _obj(value: object, label: str) -> dict:
    if not isinstance(value, dict):
        raise ValueError(f"{label} 必须是对象")
    return value


def _keys(value: dict, allowed: set[str], label: str) -> None:
    extra = set(value) - allowed
    if extra:
        raise ValueError(f"{label} 含未知字段：{', '.join(sorted(extra))}")


def _read(path: Path) -> dict:
    return _obj(json.loads(path.read_text(encoding="utf-8-sig")), str(path))


def _canonical(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                      allow_nan=False).encode("utf-8")


def _digest(value: object) -> str:
    return hashlib.sha256(_canonical(value)).hexdigest()


def _absolute(raw: str, base: Path) -> Path:
    path = Path(raw).expanduser()
    return (path if path.is_absolute() else base / path).resolve()


def _runtime_path(raw: str, base: Path) -> str:
    # Runtime-only paths can target Win 11 while the plan is authored on macOS.
    if PureWindowsPath(raw).is_absolute():
        return str(PureWindowsPath(raw))
    return str(_absolute(raw, base))


def _validate_modules(modules: object, *, full: bool, base: Path) -> dict:
    value = _obj(modules, "modules")
    _keys(value, set(MODULES), "modules")
    if full and set(value) != set(MODULES):
        raise ValueError("模板必须定义全部七个模块")
    result: dict = {}
    for name, entry in value.items():
        entry = _obj(entry, name)
        _keys(entry, {"enabled", "params"}, name)
        if full and set(entry) != {"enabled", "params"}:
            raise ValueError(f"{name} 缺 enabled 或 params")
        row: dict = {}
        if "enabled" in entry:
            if type(entry["enabled"]) is not bool:
                raise ValueError(f"{name}.enabled 必须是布尔值")
            row["enabled"] = entry["enabled"]
        if "params" in entry:
            params = _obj(entry["params"], f"{name}.params")
            _keys(params, PARAMS[name], f"{name}.params")
            row["params"] = {}
            for key, item in params.items():
                if (name, key) in PATH_PARAMS:
                    if not isinstance(item, str) or not item.strip():
                        raise ValueError(f"{name}.{key} 必须是文件路径")
                    path = _absolute(item, base)
                    if not path.is_file():
                        raise ValueError(f"{name}.{key} 文件不存在：{path}")
                    row["params"][key] = str(path)
                elif name == "compose" and key in {"subtitle_style", "pack"}:
                    if type(item) is not bool:
                        raise ValueError(f"compose.{key} 必须是布尔值")
                    row["params"][key] = item
                elif name == "kinetic" and key == "prores_mov":
                    if type(item) is not bool:
                        raise ValueError("kinetic.prores_mov 必须是布尔值")
                    row["params"][key] = item
                elif name == "kinetic" and key == "workers":
                    if type(item) is not int or not 1 <= item <= 32:
                        raise ValueError("kinetic.workers 必须是 1–32 的整数")
                    row["params"][key] = item
                elif name == "icons" and key in {"min_gap", "tail_guard"}:
                    if type(item) not in {int, float} or not 0 <= item <= 60:
                        raise ValueError(f"icons.{key} 必须是 0–60 的秒数")
                    row["params"][key] = item
                elif name == "sfx" and key == "sfx_root":
                    if not isinstance(item, str) or not item.strip():
                        raise ValueError("sfx.sfx_root 必须是目录路径")
                    row["params"][key] = _runtime_path(item, base)
                elif name == "compose" and key == "subtitle_font":
                    if item is not None and not isinstance(item, str):
                        raise ValueError("compose.subtitle_font 必须是字体路径字符串或 null")
                    # The production Windows font may not exist on the authoring Mac.
                    row["params"][key] = _runtime_path(item, base) if item else None
                elif not isinstance(item, str) or not item.strip():
                    raise ValueError(f"{name}.{key} 必须是非空字符串")
                elif name == "namebar" and key == "order" and item not in {"org_first", "title_first"}:
                    raise ValueError("namebar.order 仅支持 org_first 或 title_first")
                elif name == "shots" and key == "mode" and item != "kuaizi_only":
                    raise ValueError("shots.mode 仅支持 kuaizi_only")
                else:
                    row["params"][key] = item
        result[name] = row
    return result


def _merge(modules: dict, patch: dict) -> None:
    for name, row in patch.items():
        if "enabled" in row:
            modules[name]["enabled"] = row["enabled"]
        if "params" in row:
            if name == "namebar" and "preset" in row["params"] and "style_file" not in row["params"]:
                style = ROOT / "namebar" / "styles" / (row["params"]["preset"] + ".json")
                if not style.is_file():
                    raise ValueError("自定义人名条 preset 必须同时提供 style_file")
                modules[name]["params"]["style_file"] = str(style.resolve())
            modules[name]["params"].update(row["params"])


def _validate_styles(modules: dict) -> None:
    chapter = modules["chapter"]["params"].get("style")
    if chapter:
        raw = _read(Path(chapter))
        required = {"width", "height", "fps", "background", "cell", "progress",
                    "text", "stroke", "font", "font_size", "padding", "gap"}
        if not required <= set(raw) or any(not isinstance(raw.get(key), str) or not HEX.fullmatch(raw[key])
                                            for key in ("background", "cell", "progress", "text", "stroke")):
            raise ValueError(f"章节条样式字段或色号无效：{chapter}")
        if any(type(raw[key]) is not int or raw[key] <= 0 for key in ("width", "height", "fps", "font_size")):
            raise ValueError(f"章节条样式尺寸无效：{chapter}")
    namebar = modules["namebar"]["params"]
    if "style_file" in namebar:
        raw = _read(Path(namebar["style_file"]))
        if raw.get("schema_version") != 1 or raw.get("id") != namebar.get("preset"):
            raise ValueError("人名条 style_file 的版本或 id 与 preset 不一致")


def _preset_dir(spec: dict, base: Path) -> Path:
    raw = spec.get("preset_dir")
    if raw is None:
        return BUILTIN_DIR
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("preset_dir 必须是目录路径")
    folder = _absolute(raw, base)
    if not folder.is_dir():
        raise ValueError(f"preset_dir 不存在：{folder}")
    return folder


def list_presets(directory: Path | None = None) -> list[dict]:
    folder = (directory or BUILTIN_DIR).resolve()
    if not folder.is_dir():
        raise ValueError(f"模板目录不存在：{folder}")
    found: list[dict] = []
    for path in sorted(folder.glob("*.json")):
        raw = _read(path)
        _validate_preset(raw, path)
        found.append({"id": raw["id"], "version": raw["version"],
                      "label": raw["label"], "path": str(path.resolve()),
                      "sha256": _digest(raw)})
    return found


def _validate_preset(raw: dict, path: Path) -> dict:
    _keys(raw, {"schema_version", "id", "version", "label", "modules", "theme"}, str(path))
    if type(raw.get("schema_version")) is not int or raw["schema_version"] != 1:
        raise ValueError("模板 schema_version 必须为 1")
    if not isinstance(raw.get("id"), str) or not ID.fullmatch(raw["id"]):
        raise ValueError("模板 id 无效")
    if not isinstance(raw.get("version"), str) or not VERSION.fullmatch(raw["version"]):
        raise ValueError("模板 version 必须是 major.minor.patch")
    if not isinstance(raw.get("label"), str) or not raw["label"].strip():
        raise ValueError("模板 label 不得为空")
    if path.name != f"{raw['id']}@{raw['version']}.json":
        raise ValueError(f"模板文件名应为 {raw['id']}@{raw['version']}.json")
    if "theme" in raw:
        themes.selection(raw["theme"], pinned=True)
    return _validate_modules(raw["modules"], full=True, base=path.parent)


def _selection(value: object) -> tuple[str, str | None]:
    if not isinstance(value, str) or not value:
        raise ValueError("preset 必须是模板 ID 或 ID@版本")
    parts = value.split("@")
    if len(parts) > 2 or not ID.fullmatch(parts[0]) or (len(parts) == 2 and not VERSION.fullmatch(parts[1])):
        raise ValueError("preset 格式应为 ID 或 ID@major.minor.patch")
    return parts[0], parts[1] if len(parts) == 2 else None


def _select(value: object, folder: Path) -> tuple[Path, dict]:
    name, version = _selection(value)
    # A broken or unfinished sibling template must not block a pinned production run.
    if version is not None:
        path = folder / f"{name}@{version}.json"
        if not path.is_file():
            raise ValueError(f"模板不存在：{value}")
    else:
        candidates = list(folder.glob(f"{name}@*.json"))
        if not candidates:
            raise ValueError(f"模板不存在：{value}")
        if len(candidates) != 1:
            raise ValueError(f"{name} 有多个版本，请指定 ID@版本")
        path = candidates[0]
    return path, _read(path)


def _load_layer(raw: object, base: Path, label: str) -> dict:
    value = _obj(raw, label)
    _keys(value, {"schema_version", "preset", "preset_sha256", "overrides", "theme", "theme_dir",
                  "theme_sha256", "theme_overrides"}, label)
    if value.get("schema_version") != 1:
        raise ValueError(f"{label}.schema_version 必须为 1")
    if "preset" in value:
        _selection(value["preset"])
    if "preset_sha256" in value and (not isinstance(value["preset_sha256"], str)
                                     or not re.fullmatch(r"[0-9a-f]{64}", value["preset_sha256"])):
        raise ValueError(f"{label}.preset_sha256 无效")
    return {"preset": value.get("preset"), "preset_sha256": value.get("preset_sha256"), "overrides":
            _validate_modules(value.get("overrides", {}), full=False, base=base), **_theme_layer(value, base)}


def _theme_layer(value: dict, base: Path) -> dict:
    if "theme" in value:
        themes.selection(value["theme"])
    directory = None
    if "theme_dir" in value:
        raw = value["theme_dir"]
        if not isinstance(raw, str) or not raw.strip() or not (directory := _absolute(raw, base)).is_dir():
            raise ValueError("theme_dir 必须是现有目录")
    sha = value.get("theme_sha256")
    if "theme_sha256" in value and (not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{64}", sha)):
        raise ValueError("theme_sha256 无效")
    return {"theme": value.get("theme"), "theme_dir": directory, "theme_sha256": sha,
            "theme_overrides": themes.validate_patch(value.get("theme_overrides", {}))}


def _resolve_theme(default: str | None, layers: list[dict], result: dict) -> None:
    selected = next((layer["theme"] for layer in reversed(layers) if layer["theme"]), default)
    patch = themes.merge_patch(*(layer["theme_overrides"] for layer in layers))
    directory = next((layer["theme_dir"] for layer in reversed(layers) if layer["theme_dir"]), None)
    if selected is None:
        if patch["tokens"] or patch["styles"] or directory or any(layer["theme_sha256"] for layer in layers):
            raise ValueError("请先选择 theme，再设置主题目录或覆盖")
        return
    theme = themes.resolve(selected, directory, patch)
    for layer in layers:
        if layer["theme_sha256"] and layer["theme_sha256"] != theme["source_sha256"]:
            raise ValueError("已保存方案引用的主题内容已变化，请使用冻结方案或显式升级")
    result["theme"] = theme
    if directory is not None:
        result["theme_dir"] = str(directory)


def resolve(spec: dict, base: Path) -> dict:
    """Resolve project defaults, a saved plan, and episode overrides.

    All configuration asset paths in the result are absolute. A frozen plan is
    self-contained and accepted through ``{"frozen": "path/to/plan.json"}``.
    """
    spec = _obj(spec, "spec")
    _keys(spec, {"preset", "preset_dir", "project_default", "plan", "overrides", "frozen", "theme",
                 "theme_dir", "theme_overrides"}, "spec")
    base = Path(base).expanduser().resolve()
    if "frozen" in spec:
        if len(spec) != 1:
            raise ValueError("frozen 方案不能与其他选项混用")
        path = _absolute(spec["frozen"], base)
        return _load_frozen(path)
    folder = _preset_dir(spec, base)
    layers: list[dict] = []
    for key in ("project_default", "plan"):
        if key in spec:
            if not isinstance(spec[key], str):
                raise ValueError(f"{key} 必须是 JSON 文件路径")
            path = _absolute(spec[key], base)
            layers.append(_load_layer(_read(path), path.parent, key))
    selected = spec.get("preset")
    if selected is None:
        selected = next((layer["preset"] for layer in reversed(layers) if layer["preset"]), None)
    if selected is None:
        raise ValueError("必须指定 preset 或在项目默认/保存方案中指定")
    path, raw = _select(selected, folder)
    modules = _validate_preset(raw, path)
    # A saved plan is tied to its selected template, so a different explicit
    # episode selection must not silently reinterpret its overrides.
    for index, layer in enumerate(layers):
        if layer["preset"]:
            layer_id, layer_version = _selection(layer["preset"])
            if (layer_id != raw["id"] or layer_version not in (None, raw["version"])) and index == len(layers) - 1 and "plan" in spec:
                raise ValueError("已保存方案的 preset 与当前选择不一致")
        if layer["preset_sha256"] and layer["preset_sha256"] != _digest(raw):
            raise ValueError("已保存方案引用的模板内容已变化，请使用冻结方案或显式升级")
        _merge(modules, layer["overrides"])
    if "overrides" in spec:
        _merge(modules, _validate_modules(spec["overrides"], full=False, base=base))
    _validate_styles(modules)
    result = {"preset": {"id": raw["id"], "version": raw["version"],
                         "sha256": _digest(raw), "path": str(path)}, "modules": modules}
    _resolve_theme(raw.get("theme"), [*layers, _theme_layer(spec, base)], result)
    return result


def save_plan(path: Path, spec: dict, base: Path) -> Path:
    """Save a reusable episode override plan, pinned to an exact preset version."""
    path = Path(path).expanduser().resolve()
    if path.exists():
        raise ValueError(f"方案已存在：{path}")
    result = resolve(spec, base)
    payload = {"schema_version": 1,
               "preset": f"{result['preset']['id']}@{result['preset']['version']}",
               "preset_sha256": result["preset"]["sha256"],
               "overrides": result["modules"]}
    if "theme" in result:
        theme = result["theme"]
        payload.update(theme=f"{theme['id']}@{theme['version']}", theme_sha256=theme["source_sha256"],
                       theme_overrides=theme["overrides"])
        if "theme_dir" in result:
            payload["theme_dir"] = result["theme_dir"]
    _write_new(path, payload)
    return path


def freeze(path: Path, spec: dict, base: Path) -> Path:
    """Freeze resolved settings and referenced config files into an external folder."""
    path = Path(path).expanduser().resolve()
    if path.exists() or path.parent.exists() and (path.parent / (path.stem + ".assets")).exists():
        raise ValueError(f"冻结方案或资源目录已存在：{path}")
    result = deepcopy(resolve(spec, base))
    result.pop("theme_dir", None)
    assets = path.parent / (path.stem + ".assets")
    copied: dict[str, str] = {}
    created_assets = False
    try:
        assets.mkdir(parents=True)
        created_assets = True
        for module, key in sorted(PATH_PARAMS):
            params = result["modules"][module]["params"]
            if key not in params:
                continue
            source = Path(params[key])
            target = assets / f"{module}.{key}{source.suffix}"
            shutil.copyfile(source, target)
            params[key] = str(target.resolve())
            copied[str(target.resolve())] = hashlib.sha256(target.read_bytes()).hexdigest()
        payload = {"schema_version": 1, "kind": "frozen-preset", "resolved": result,
                   "asset_sha256": copied}
        payload["sha256"] = _digest(payload)
        _write_new(path, payload)
    except BaseException:
        if created_assets:
            shutil.rmtree(assets, ignore_errors=True)
        raise
    return path


def _load_frozen(path: Path) -> dict:
    raw = _read(path)
    _keys(raw, {"schema_version", "kind", "resolved", "asset_sha256", "sha256"}, "frozen")
    if raw.get("schema_version") != 1 or raw.get("kind") != "frozen-preset":
        raise ValueError("冻结方案版本或类型无效")
    digest = raw.get("sha256")
    if not isinstance(digest, str) or _digest({k: v for k, v in raw.items() if k != "sha256"}) != digest:
        raise ValueError("冻结方案哈希不匹配")
    resolved = _obj(raw.get("resolved"), "resolved")
    _keys(resolved, {"preset", "modules", "theme"}, "resolved")
    modules = _validate_modules(resolved.get("modules"), full=True, base=path.parent)
    if modules != resolved["modules"]:
        raise ValueError("冻结方案路径必须是绝对路径")
    checks = _obj(raw.get("asset_sha256"), "asset_sha256")
    expected = {row["params"][key] for module, row in modules.items()
                for key in row["params"] if (module, key) in PATH_PARAMS}
    if set(checks) != expected:
        raise ValueError("冻结方案资源清单不完整")
    for filename, sha in checks.items():
        if hashlib.sha256(Path(filename).read_bytes()).hexdigest() != sha:
            raise ValueError(f"冻结资源哈希不匹配：{filename}")
    _validate_styles(modules)
    if "theme" in resolved:
        themes.validate_resolved(resolved["theme"])
    return resolved


def _write_new(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as out:
        json.dump(payload, out, ensure_ascii=False, indent=2, sort_keys=True)
        out.write("\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    listing = commands.add_parser("list")
    listing.add_argument("--preset-dir", type=Path)
    visual = commands.add_parser("list-themes")
    visual.add_argument("--theme-dir", type=Path)
    for command in ("check", "resolve", "save", "freeze"):
        sub = commands.add_parser(command)
        sub.add_argument("--spec", required=True, type=Path, help="解析请求 JSON")
        sub.add_argument("--base", type=Path, help="相对路径基准，默认 spec 所在目录")
        if command in ("save", "freeze"):
            sub.add_argument("--out", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == "list":
            result = list_presets(args.preset_dir)
        elif args.command == "list-themes":
            result = themes.list_themes(args.theme_dir)
        else:
            request = _read(args.spec)
            base = args.base or args.spec.resolve().parent
            if args.command in {"check", "resolve"}:
                result = resolve(request, base)
                if args.command == "check":
                    result = {"ok": True, "preset": result["preset"]}
            elif args.command == "save":
                result = {"path": str(save_plan(args.out, request, base))}
            else:
                result = {"path": str(freeze(args.out, request, base))}
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
        print(f"PRESETS_ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
