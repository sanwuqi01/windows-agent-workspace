"""Revalidate the evidence used to compose and register this episode."""
from pathlib import Path
import json

if __package__:
    from .verify_cut_semantics import check_receipt
    from .production_modules import read
else:
    from verify_cut_semantics import check_receipt
    from production_modules import read


def verify(plan, states, files, target):
    path = Path(plan["steps"]["verify"]["plan"])
    receipt = Path(states["verify"]["outputs"]["receipt"])
    if not check_receipt(path, receipt):
        raise ValueError("当前计划、转写或字幕与语义回执不符，请重跑 verify")
    verify_episode(plan, path, read(receipt))
    for name, state in states.items():
        if name == target or state["status"] != "done":
            continue
        if (files.inputs(name, plan["steps"][name]) != {k: v for k, v in state["inputs"].items() if k != "renderer"}
                or files.outputs(name, state["outputs"]) != state["evidence"]):
            raise ValueError(f"{name} 输入或产物在执行期间发生变化，请重新运行")


def verify_episode(plan, path, receipt):
    registration = plan["steps"].get("register")
    if registration:
        cuts = read(path)["cuts"]
        matches = [r for r in receipt["cuts"] if r.get("cut_id") is not None and
                   str(cuts[r["cut_index"]].get("episode", r["cut_id"])) == registration["episode"]]
        if len(matches) != 1:
            raise ValueError("登记的 episode 必须唯一对应语义计划与回执中的 cut_id 或显式 episode")


def check_ledger(db, task, params, files):
    path = Path(params["batch_dir"]) / "交付清单.json"
    identity = ("batch_dir", "subject", "episode", "dst")
    entries = read(path)["episodes"] if path.exists() else []
    matching = [r for r in entries if all(r[k] == params[k] for k in identity[1:])]
    for row in db.execute("SELECT plan,steps FROM runs WHERE task=? ORDER BY id DESC", (task,)) if db else ():
        saved = json.loads(row["plan"])["steps"].get("register")
        if not saved or any(params[k] != saved[k] for k in identity):
            continue
        states = json.loads(row["steps"])
        step = states.get("register", {})
        if step.get("status") != "done":
            continue
        try:
            if (files.outputs("register", step["outputs"]) == step["evidence"] and len(matching) == 1
                    and matching[0]["files"] == read(step["outputs"]["entry"])["files"]):
                draft = states["compose"]["evidence"]["draft"]
                if Path(draft["path"]).is_file() and files.sha(Path(draft["path"])) != draft["sha256"]:
                    raise ValueError("登记的主草稿已被修改")
                return step["attempt"]
        except (ValueError, KeyError, OSError):
            pass
        raise ValueError("清单或上次登记凭据已修改，请核对后显式重跑 register")
    if any(r.get("files", {}).get("draft") or r.get("review") for r in matching):
        raise ValueError("清单已有其他流程登记的草稿，请核对后显式重跑 register")
