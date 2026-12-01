"""Generate one editable OpenMotion insert from one approved narration excerpt."""
import argparse
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile


MODULE = Path(__file__).resolve().parent


def generate_html(source, seconds, visual_brief=None, layout_feedback=None, *, model=None, theme="obsidian", subtitle_scrim=False):
    worker = Path(os.environ.get("DSH_WORKER_PS1", MODULE.parent / "tools" / "dsh-worker.ps1"))
    example = (MODULE / "examples" / "shot-design-system.html").read_text(encoding="utf-8")
    prompt = f"""根据以下医疗科普口播，编写一个竖屏无声插入镜头。只输出完整 HTML，不要解释。

【必须遵守的渲染契约】
- 1080×1920，30fps，时长 {seconds} 秒，整数秒。
- 根节点一个：data-composition-id / data-start="0" / data-duration="{seconds}" / data-width="1080" / data-height="1920" / data-fps="30"。
- window.__timelines = {{ <与 data-composition-id 同名>: paused 的 gsap.timeline }}。
- 只引用 assets/gsap.min.js；CSS 字体统一 "思源宋体", serif，不要自己写 @font-face。
- 所有样式、图形、时间线内联；不访问网络、不生成配音或媒体。
- 只允许 tween：transform(x/y/scale/rotate)、opacity、backgroundColor、borderColor、boxShadow、strokeDashoffset。
  绝对禁止 tween：letterSpacing、fontSize、width、height、top、left、margin、padding、borderRadius（HyperFrames --strict 会中止渲染）。
- 时间线最后一拍：.to({{}}, {{ duration: 0.01 }}, {seconds - 0.01})。

【必须遵守的视觉规范】
- 左右安全边 96px，内容宽 888px；内容顶起 196px；内容底边不超过 1450px（1450 以下留给字幕，禁止放内容）。
- 字号只用这几档：104 / 92 / 76 / 62 / 56 / 46（px）。不得出现 23/30/36 等中间值，正文不得小于 46px。
- 一行不超过 9 个全角字；需要换行时在语义边界用 <br>，不要让浏览器自动折行。
- 按以下 v2 视觉规范采用默认 obsidian 主题与黄金样例，执行其中全部空间、动效和黑名单规则。
{(MODULE / "docs" / "visual-system.md").read_text(encoding="utf-8")}

本镜头主题为 {theme}。按 v2 对应主题设置画布与卡片。白瓷使用 #F7F6F2 至 #EFECE6、#FFFFFF 卡片、#0F766E 和 #E11D48。
{(MODULE / "styles" / "视频包装效果-竖屏-纸感" / "theme.css").read_text(encoding="utf-8").split("/* ---------- 4.")[0] if theme in ("paper", "kraft") else ""}
{"从 y=1450 起添加柔和渐变字幕压暗带，标 data-background。" if subtitle_scrim or theme == "porcelain" else ""}

【内容约束】
- 屏幕文字只能取自下面的原文；不得新增数字、比例、金额、范围、结论或样例文案；标题也须逐字取自原文。最多 12 个词块，不用 emoji 或图标字体。
- 必须原样保留对应句子的限定词（例如“才可能”“部分”“都”“不一定”“建议”“需要”）。
- 一条镜头只讲一件事（一组并列、一条条件链、或一个否定结论）。
{f'本镜头信息结构（如含旧版构图说明，以以上视觉规范为准）：{visual_brief}' if visual_brief else ''}
- 每个独立条目行或胶囊标记 data-item；全屏装饰背景可标记 data-background。条目进场从安全区内开始，正文不要贴满可用宽度。
- 使用样例的条目行、SVG 勾、标题与脚注写法。样例自带的 @font-face 无须复制。
{f"上次版式检查失败，请修正以下问题后重新输出完整 HTML：{layout_feedback}" if layout_feedback else ""}
可参考的样例文件（结构与写法照它，内容和时间线必须按本次原文重做）：
{example}

待表现的口播原文：
{source}
"""
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
         "-File", str(worker), "--stdin", *(["--model", model] if model else [])], input=prompt.encode("utf-8"),
        stdout=subprocess.PIPE, check=True, timeout=600,
    )
    reply = result.stdout.decode("utf-8-sig").strip()
    # The desktop worker may wrap the finished document in Markdown and append a review.
    documents = list(re.finditer(r"<!doctype\s+html\s*>\s*<html\b[^>]*>.*?</html\s*>",
                                 reply, re.IGNORECASE | re.DOTALL))
    if len(documents) != 1:
        raise ValueError("DSH 应返回一个完整 HTML 文档，未开始渲染。")
    # DSH sometimes emits either localized family name in a CSS fallback list.
    # HyperFrames verifies each name individually, even on Windows with YaHei installed.
    font_faces = """<style>
@font-face { font-family: "思源宋体"; src: url("assets/fonts/SourceHanSerifSC-Regular.otf"); font-weight: 400 }
@font-face { font-family: "Source Han Serif SC"; src: url("assets/fonts/SourceHanSerifSC-Regular.otf"); font-weight: 400 }
@font-face { font-family: "思源宋体"; src: url("assets/fonts/SourceHanSerifSC-Bold.otf"); font-weight: 700 }
@font-face { font-family: "Source Han Serif SC"; src: url("assets/fonts/SourceHanSerifSC-Bold.otf"); font-weight: 700 }
</style>"""
    body, count = re.subn(r"</head\s*>", font_faces + "</head>", documents[0][0], count=1, flags=re.IGNORECASE)
    if not count:
        raise ValueError("DSH 生成的 HTML 缺少 head 结束标签")
    return body


class LayoutError(ValueError):
    """The HTML loaded successfully but violated the visual layout rules."""


def render_html(html_path, output, seconds, *, layout_qa=False):
    node = Path.home() / ".dsh/dsh-runtimes/dsh-next-primary-runtime/dependencies/node/bin/node.exe"
    command = [str(node) if node.is_file() else "node", "--experimental-strip-types",
               str(MODULE / "render.mjs"), str(html_path), str(output), str(seconds)]
    if layout_qa:
        command.append("--layout-qa")
    result = subprocess.run(command, stderr=subprocess.PIPE)
    details = result.stderr.decode("utf-8", errors="replace").strip()
    if result.returncode == 3 and layout_qa:
        raise LayoutError(details)
    if details:
        print(details, file=sys.stderr)
    result.check_returncode()


def generate_and_render(source, seconds, brief, html_path, target, *, model=None, theme="obsidian", subtitle_scrim=False):
    options = {"model": model} if model else {}
    if theme != "obsidian" or subtitle_scrim:
        options.update(theme=theme, subtitle_scrim=subtitle_scrim)
    html_path.write_text(generate_html(source, seconds, brief, **options), encoding="utf-8")
    try:
        render_html(html_path, target, seconds, layout_qa=True)
    except LayoutError as error:
        print(f"版式检查未通过，将按反馈重新生成一次：{error}", file=sys.stderr)
        html_path.write_text(generate_html(source, seconds, brief, str(error), **options), encoding="utf-8")
        render_html(html_path, target, seconds, layout_qa=True)


def main():
    parser = argparse.ArgumentParser(description="用 DSH 把一段口播原文做成一个无声动效镜头")
    parser.add_argument("excerpt", type=Path, help="单个镜头的口播原文（UTF-8）")
    parser.add_argument("output", type=Path, help="新的输出目录")
    parser.add_argument("--seconds", type=int, choices=range(2, 31), default=6)
    parser.add_argument("--model")
    args = parser.parse_args()
    source = args.excerpt.read_text(encoding="utf-8-sig").strip()
    if not source:
        parser.error("口播原文为空")
    output = args.output.resolve()
    if output.exists():
        parser.error("输出目录已存在")
    with tempfile.TemporaryDirectory() as work:
        shot = Path(work) / "index.html"
        generate_and_render(source, args.seconds, None, shot, output, model=args.model)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(str(error))
