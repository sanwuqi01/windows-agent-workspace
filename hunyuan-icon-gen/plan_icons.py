"""Extract icon concepts from narration text/SRT/beats JSON and build hy-image-v3.5-preview payloads.

Usage:
  python plan_icons.py <script_or_srt_or_beats> <out_icon_plan.json> [--max 4] [--seed 20261207]
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys
from typing import Any

MODULE_DIR = Path(__file__).resolve().parent
TOKENS = json.loads((MODULE_DIR / "tokens.json").read_text(encoding="utf-8"))

# Deterministic medical & lifestyle icon concept dictionary (keyword triggers -> concrete visual object)
CONCEPT_RULES: list[tuple[str, tuple[str, ...], str, str]] = [
    ("folic_capsule", ("叶酸", "胶囊", "维生素", "药片", "活性叶酸"), "一颗精致半透明奶油暖金色与纯白双色医学营养胶囊", "营养补充"),
    ("calendar_months", ("提前", "三个月", "备孕", "孕前", "周期", "四到六周"), "极简高级感翻页日历图标配柔和暖金色时间标记", "时间周期"),
    ("neural_embryo", ("神经管", "胎儿", "宝宝", "早产", "发育"), "极简柔和暖金色与纯白发光胚胎保护光环抽象医学图标", "母婴发育"),
    ("dosage_scale", ("毫克", "微克", "标准量", "超量", "过量", "剂量", "mg", "μg"), "极简精密医学滴管与克制剂量刻度天平图标", "精准剂量"),
    ("metabolism_cell", ("代谢", "吸收", "障碍", "细胞", "血液"), "极简半透明磨砂玻璃质感双螺旋与健康细胞微光图标", "代谢机制"),
    ("shield_check", ("避雷", "注意", "保险", "风险", "安全", "防护"), "极简半透明纯白与奶油暖金医学防护盾牌图标", "安全防护"),
    ("clinic_report", ("检查", "报告", "化验", "诊断", "医院"), "极简磨砂玻璃质感体检报告单与暖金微光听诊器图标", "临床检查"),
    ("face_contour", ("颧骨", "太阳穴", "法令纹", "苹果肌", "面部", "韧带"), "极简细线条面部美学黄金比例轮廓微光图标", "美学轮廓"),
]


def _extract_plain_text(path: Path) -> str:
    raw = path.read_text(encoding="utf-8-sig")
    if path.suffix.lower() == ".json":
        data = json.loads(raw)
        if isinstance(data, dict) and isinstance(data.get("beats"), list):
            parts = []
            for beat in data["beats"]:
                parts.append(str(beat.get("subtitle_ref", "")))
                for k, v in beat.items():
                    if isinstance(v, str) and k not in ("id", "layout", "subtitle_ref"):
                        parts.append(v)
            return "\n".join(parts)
        return json.dumps(data, ensure_ascii=False)
    # Strip SRT sequence numbers and timestamps if SRT
    lines = [
        line.strip()
        for line in raw.splitlines()
        if line.strip() and not re.fullmatch(r"\d+", line.strip()) and "-->" not in line
    ]
    return "\n".join(lines)


def build_prompt(visual_subject: str, style_id: str | None = None) -> str:
    sid = style_id or TOKENS["default_style"]
    styles = TOKENS["styles"]
    if sid not in styles:
        raise ValueError(f"不支持的图标风格：{sid}（可选：{sorted(styles)}）")
    style = styles[sid]["aesthetic"]
    return f"{visual_subject}。{style}。"


def plan_icons_from_text(
    text: str,
    *,
    max_icons: int = 4,
    base_seed: int = 20261207,
    style_id: str | None = None,
    ab_test: bool = False,
) -> dict[str, Any]:
    if not isinstance(text, str) or not text.strip():
        raise ValueError("输入口播文本为空，无法规划图标")
    if not 1 <= max_icons <= 8:
        raise ValueError("max_icons 必须在 1–8 之间")

    styles_to_use = list(TOKENS["styles"].keys()) if ab_test else [style_id or TOKENS["default_style"]]
    lowered = text.lower()
    picked: list[dict[str, Any]] = []
    matched_concepts = 0
    for concept_id, keywords, visual_subject, category in CONCEPT_RULES:
        hits = [kw for kw in keywords if kw.lower() in lowered]
        if not hits:
            continue
        matched_concepts += 1
        for sid in styles_to_use:
            prompt = build_prompt(visual_subject, sid)
            seed = base_seed + len(picked)
            style_meta = TOKENS["styles"][sid]
            picked.append({
                "id": f"icon-{len(picked) + 1:02d}-{concept_id}-{sid}",
                "concept_id": concept_id,
                "style_id": sid,
                "style_label": style_meta["label"],
                "blend_mode_hint": style_meta["blend_mode_hint"],
                "category": category,
                "matched_keywords": hits,
                "visual_subject": visual_subject,
                "prompt": prompt,
                "cloud_storage_path": f"{TOKENS['storage_isolation']['cloud_storage_prefix']}{sid}/{concept_id}_{seed}.png",
                "cloudbase_request": {
                    "model": TOKENS["model"],
                    "size": TOKENS["size"],
                    "seed": seed,
                    "messages": [
                        {"role": "user", "content": [{"type": "text", "text": prompt}]}
                    ],
                },
                "postprocess": {
                    "key_color": "0x000000",
                    "output_size": TOKENS["output_png_size"],
                    "format": "rgba_png",
                },
            })
        if matched_concepts >= max_icons:
            break

    return {
        "schema_version": 2,
        "model": TOKENS["model"],
        "provider": TOKENS["provider"],
        "cloudbase_env": TOKENS["cloudbase_env"],
        "storage_isolation": TOKENS["storage_isolation"],
        "quota_notice": TOKENS["quota_rule"],
        "icons": picked,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="根据口播文稿/SRT/beats自动规划腾讯混元高级感透明图标")
    parser.add_argument("input_file", type=Path, help="口播文稿 .txt / .srt / beats .json")
    parser.add_argument("output_json", nargs="?", type=Path, help="可选：输出 icon_plan.json 路径（省略或用 '-' 则仅输出到 stdout，本机零落盘）")
    parser.add_argument("--max", type=int, default=4, dest="max_icons", help="最多规划概念数（默认 4）")
    parser.add_argument("--seed", type=int, default=20261207, help="固定随机种子以保证风格复现")
    parser.add_argument("--style", choices=("fine_line", "frosted_3d", "minimal_flat"), default=None, help="指定风格预设")
    parser.add_argument("--ab-test", action="store_true", help="对同一概念同时输出全部3套风格用于对比测试")
    args = parser.parse_args(argv)

    text = _extract_plain_text(args.input_file)
    plan = plan_icons_from_text(
        text,
        max_icons=args.max_icons,
        base_seed=args.seed,
        style_id=args.style,
        ab_test=args.ab_test,
    )
    rendered = json.dumps(plan, ensure_ascii=False, indent=2) + "\n"
    if not args.output_json or str(args.output_json) == "-":
        print(rendered, end="")
    else:
        # Guard against accidentally writing data into the git repository directory
        resolved = args.output_json.resolve()
        if MODULE_DIR in resolved.parents:
            raise ValueError("禁止将生成的图标计划数据写入代码仓库目录，请改用外部工作目录或 stdout")
        args.output_json.parent.mkdir(parents=True, exist_ok=True)
        args.output_json.write_text(rendered, encoding="utf-8")
        print(f"ICON_PLAN_OK: {len(plan['icons'])} icons -> {args.output_json}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        sys.exit(f"ICON_PLAN_ERROR: {exc}")
