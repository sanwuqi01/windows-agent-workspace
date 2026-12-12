"""Back up and sync tracked workbench code to Windows OpenSSH via a tar stream."""
import argparse
import base64
from datetime import datetime, timezone
import json
from pathlib import Path, PureWindowsPath
import re
import subprocess
import sys
import tarfile
import tempfile


ROOT = Path(__file__).resolve().parents[1]
# Only known source directories receive executable code. Data-like assets need
# an explicit path: a tracked JSON file can also be a real delivery ledger.
CODE_DIRS = {
    "tools", "scripts", "scripts/tests", "medical-motion", "medical-motion/tests",
    "chapter-progress-bar",
    "chapter-progress-bar/chapterbar", "chapter-progress-bar/tools", "chapter-progress-bar/tests",
    "cut-workbench-dashboard", "talking-head-auot-cut", "kuaizi-empty-shot/edge-routing",
    "kuaizi-empty-shot/00_项目_筷子平台接入/03_skill_通用生成技能",
    "kinetic-typography", "kinetic-typography/tests",
    "kinetic-sfx", "kinetic-sfx/tests",
    "hunyuan-icon-gen", "hunyuan-icon-gen/cloudbase_function", "hunyuan-icon-gen/tests",
    "namebar", "namebar/tests",
}
ASSETS = {
    "AGENTS.md", "README.md",
    "studio/edit.js", "studio/edit.css", "docs/STUDIO_EDIT.md",
    "studio/agent.js", "studio/agent.css", "docs/STUDIO_AGENT.md",
    "studio/staging.html", "studio/staging.js", "studio/staging.css",
    "studio/readonly.html", "studio/readonly.js", "studio/readonly.css",
    "studio/index.html", "studio/studio.js", "studio/demo.js", "studio/studio.css",
    "themes/clinical-blue@1.0.0.json", "themes/editorial-dark@1.0.0.json",
    "docs/ASSETS.md", "docs/ITEM_EDITS.md", "docs/VISUAL.md", "docs/STUDIO.md",
    "presets/clinical-blue@1.0.0.json", "presets/editorial-dark@1.0.0.json",
    "chapter-progress-bar/examples/demo16s/style.json", "chapter-progress-bar/examples/demo16s/style.alt-red.json",
    "scripts/backend-requirements.txt", "docs/BACKEND.md", "docs/RENDER_CACHE.md",
    "docs/PRODUCTION.md", "docs/PRESETS.md", "docs/DELIVERY.md",
    "cut-workbench-dashboard/cordis.patch.yml",
    "cut-workbench-dashboard/icon.svg", "cut-workbench-dashboard/package.json",
    "cut-workbench-dashboard/locale/en.json", "cut-workbench-dashboard/locale/zh.json",
    "kuaizi-empty-shot/edge-routing/edits.json",
    "kinetic-typography/tokens.json",
    "kinetic-sfx/catalog.json",
    "hunyuan-icon-gen/tokens.json",
    "hunyuan-icon-gen/cloudbase_function/package.json",
    "namebar/tokens.json", "namebar/assets/logo.png",
    "namebar/styles/vertical_upright_name_left.json",
    "namebar/styles/vertical_upright_name_right.json",
    "namebar/styles/horizontal_blue.json",
    "namebar/styles/horizontal_white.json",
    "namebar/styles/horizontal_duotone.json",
    "namebar/styles/horizontal_jade.json", "namebar/styles/vertical_jade.json",
    "namebar/styles/horizontal_paper.json", "namebar/styles/vertical_paper.json",
    "namebar/styles/horizontal_cinema.json", "namebar/styles/vertical_cinema.json",
}


def managed(name):
    path = Path(name)
    return name in ASSETS or (path.parent.as_posix() in CODE_DIRS and
        (path.suffix.lower() in {".py", ".js", ".mjs", ".ps1", ".cmd"} or
         path.name in {"README.md", "AGENT.md", "AGENTS.md", "WORKSPACE.md"}))


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


def remote_command(root, release, remote_pack):
    # Reject junctions in every destination ancestor before backing up or publishing any file.
    script = r"""
$ErrorActionPreference = 'Stop'
$root = [IO.Path]::GetFullPath('__ROOT__')
function CheckPath($p) {
    while ($p) {
        $item = Get-Item -LiteralPath $p -Force -ErrorAction SilentlyContinue
        if ($item -and ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) { throw "Reparse point: $p" }
        $p = [IO.Path]::GetDirectoryName($p)
    }
}
$backup = Join-Path $root '_backup\__RELEASE__'
CheckPath $backup
if (!(Test-Path -LiteralPath $root -PathType Container)) { throw "Missing workspace: $root" }
New-Item $backup -ItemType Directory -Force | Out-Null
$pack = [IO.Path]::GetFullPath('__PACK__')
CheckPath $pack
$stage = Join-Path $backup '.staging'
$code = Join-Path $stage 'code'
[IO.Directory]::CreateDirectory($code) | Out-Null
try {
    & tar.exe -xf $pack -C $code
    if ($LASTEXITCODE -ne 0) { throw 'Could not unpack archive' }
    $files = @(Get-ChildItem -LiteralPath $code -File -Recurse)
    foreach ($f in $files) {
        $rel = $f.FullName.Substring($code.Length + 1)
        $dest = Join-Path $root $rel
        CheckPath $dest
        if ([IO.Directory]::Exists($dest)) { throw "Directory blocks target: $dest" }
        if ([IO.File]::Exists($dest)) {
            $save = Join-Path $backup $rel
            [IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($save)) | Out-Null
            [IO.File]::Copy($dest, $save)
        }
    }
    foreach ($f in $files) {
        $dest = Join-Path $root ($f.FullName.Substring($code.Length + 1))
        [IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($dest)) | Out-Null
        if ([IO.File]::Exists($dest)) { [IO.File]::Replace($f.FullName, $dest, $f.FullName + '.old') }
        else { [IO.File]::Move($f.FullName, $dest) }
    }
    Write-Output $backup
} finally {
    if (Test-Path -LiteralPath $stage) { Remove-Item -LiteralPath $stage -Recurse -Force }
    if (Test-Path -LiteralPath $pack) { Remove-Item -LiteralPath $pack -Force }
}
"""
    if not re.fullmatch(r"[A-Za-z]:[/\\][^:*?\"<>|\x00-\x1f]+", root) or ".." in re.split(r"[/\\]", root):
        raise ValueError("--remote-root must be an absolute Windows workspace directory")
    destination = PureWindowsPath(root)
    if (len(destination.parts) < 2 or destination.is_relative_to(PureWindowsPath(r"E:\广济工作台"))
            or any(part.lower() in {"_edge_live", "_backup", ".workbench", "fonts", "outputs"}
                   for part in destination.parts)):
        raise ValueError("目标目录受保护")
    script = (script.replace("__ROOT__", root.replace("'", "''"))
              .replace("__RELEASE__", release)
              .replace("__PACK__", remote_pack.replace("'", "''")))
    encoded = base64.b64encode(script.encode("utf-16le")).decode("ascii")
    return "powershell.exe -NoLogo -NoProfile -NonInteractive -InputFormat None -EncodedCommand " + encoded


def release_diff(files, previous):
    """Compare only manifests, never infer ownership from a remote directory scan."""
    if not isinstance(previous, list) or not all(isinstance(n, str) for n in previous):
        raise ValueError("上次部署清单必须含 files 字符串数组")
    untracked = git("ls-files", "--others", "--exclude-standard", "-z").decode().split("\0")
    return {
        "omitted": sorted(n for n in untracked if n and managed(n)),
        "retired_candidates": sorted(set(previous) - set(files)),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--allow-dirty", action="store_true")
    parser.add_argument("--ssh-config", type=Path, default=ROOT.parent / "office-agent-setup/ssh_config")
    parser.add_argument("--host", default="office-win11")
    parser.add_argument("--remote-root", default="F:/agent")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--previous-manifest", type=Path, help="上一次成功发布保存的 JSON 清单")
    parser.add_argument("--save-manifest", type=Path, help="成功发布后保存清单，用于下次比对")
    args = parser.parse_args()
    if args.save_manifest and (args.dry_run or args.save_manifest.exists() or not args.save_manifest.parent.is_dir()):
        parser.error("--save-manifest 仅供正式发布，须为已有目录下的新文件")
    if git("status", "--porcelain") and not args.allow_dirty:
        parser.error("工作区有未提交改动，请先核对或指定 --allow-dirty")
    sha = git("rev-parse", "--short", "HEAD").decode().strip()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    release = f"sync-{stamp}-{sha}"
    remote_root_posix = args.remote_root.replace("\\", "/").rstrip("/")
    remote_pack_win = str(PureWindowsPath(args.remote_root) / "_backup" / f"{release}.tar")
    remote_pack_scp = f"{remote_root_posix}/_backup/{release}.tar"
    command = remote_command(args.remote_root, release, remote_pack_win)
    files = []
    for entry in git("ls-files", "--stage", "-z").decode("utf-8").split("\0"):
        if not entry:
            continue
        metadata, name = entry.split("\t", 1)
        if not managed(name):
            continue
        path = ROOT / name
        if (metadata.split()[0] not in {"100644", "100755"} or metadata.split()[2] != "0"
                or path.resolve() != path or not path.is_file()
                or any(re.search(r'[<>:"\\|?*\x00-\x1f]|[. ]$', part) for part in path.relative_to(ROOT).parts)):
            raise ValueError(f"受管路径不是普通源码文件：{name}")
        files.append(name)
    if not files:
        raise ValueError("未找到受管文件")
    if args.previous_manifest:
        manifest = json.loads(args.previous_manifest.read_text(encoding="utf-8-sig"))
        if (not isinstance(manifest, dict) or manifest.get("host") != args.host
                or PureWindowsPath(manifest.get("root") or "") != PureWindowsPath(args.remote_root)):
            raise ValueError("上次部署的主机或工作区不符")
        previous = manifest.get("files")
    else:
        previous = [n for n in git("ls-tree", "-r", "--name-only", "-z", "HEAD").decode().split("\0")
                    if n and managed(n)]
    diff = release_diff(files, previous)
    report = json.dumps({"host": args.host, "root": args.remote_root, "backup": "_backup/" + release,
                         "baseline": str(args.previous_manifest or "HEAD"), **diff,
                         "files": files}, ensure_ascii=False, indent=2)
    print(report, flush=True)
    if args.dry_run:
        return
    if diff["omitted"]:
        parser.error("有未纳入 Git 的受管文件，请核对 omitted 后再发布")
    with tempfile.TemporaryDirectory() as tmpdir:
        pack_path = Path(tmpdir) / f"{release}.tar"
        with tarfile.open(pack_path, mode="w", dereference=True) as archive:
            for name in files:
                archive.add(ROOT / name, arcname=name, recursive=False)
        subprocess.run(
            ["ssh", "-n", "-T", "-o", "BatchMode=yes", "-F", str(args.ssh_config), "--", args.host,
             f'cmd /c if not exist "{PureWindowsPath(args.remote_root) / "_backup"}" mkdir "{PureWindowsPath(args.remote_root) / "_backup"}"'],
            check=True,
        )
        subprocess.run(
            ["scp", "-q", "-o", "BatchMode=yes", "-F", str(args.ssh_config), str(pack_path),
             f"{args.host}:{remote_pack_scp}"],
            check=True,
        )
        subprocess.run(
            ["ssh", "-n", "-T", "-o", "BatchMode=yes", "-F", str(args.ssh_config), "--", args.host, command],
            check=True,
        )

    if args.save_manifest:
        with args.save_manifest.open("x", encoding="utf-8") as stream:
            stream.write(report + "\n")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(str(error))
