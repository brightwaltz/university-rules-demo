"""規則を見ない係が作った場面で、宿泊の判定を採点する。

    python scripts/score_unseen.py regulations/ryohi/exam/2026-12-24-1            # 採点
    python scripts/score_unseen.py regulations/ryohi/exam/2026-12-24-1 --freeze   # 場面と答えを固める（1回だけ）

フォルダーには次を置く。固めた後に1字でも変わっていれば、採点しない。

- scenes.yaml  場面（id、category、story、scene。scene は語彙の項目だけで書く）
- gold.yaml    答え（id、lodging_total、allowance_total、asks）。asks が空でなければ「まだ決めない」が正しい
- ai.yaml      比べる相手：条文と公式FAQ を渡した AI の答え（gold.yaml と同じ形。無くてもよい）

宿泊費と宿泊手当を1つずつ比べ、両方が合って初めて正解とする。待つのが正しい場面では、決まるほうの額が合い、
正解に挙がった（だれに, 何を）が全部そろっていて初めて正解とする。
"""

from __future__ import annotations

import hashlib
import json
import sys
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import yaml  # noqa: E402

from src.ryohi import FOLDER, UNKNOWN, Lodging, ScenarioError  # noqa: E402

FROZEN = ("scenes.yaml", "gold.yaml")
ENGINE = ("horn", "judgment", "decisions", "law_text", "ryohi")  # 判定に使う src/*.py
RULES = ("lodging.pl", "decisions.yaml", "vocabulary.yaml")
CATEGORIES = {"common": "よくある出張", "decision": "決めで答えが変わる", "over": "上限を超える", "wait": "待つのが正しい"}
OUTCOMES = ("合った", "正しく待った", "言い切って間違えた", "よけいに待った", "聞くことが抜けた")


def outcome(answer: dict[str, Any], gold: dict[str, Any]) -> str:
    """答えと正解は {"lodging_total", "allowance_total", "asks": [(だれ, 何)]}。決まらない額は None。

    待つのが正しい場面でも、片方の額だけは決まることがある。額は1つずつ比べる。
    """
    pairs = [(answer[goal], gold[goal]) for goal in ("lodging_total", "allowance_total")]
    if any(given is not None and given != right for given, right in pairs):
        return "言い切って間違えた"
    if any(given is None and right is not None for given, right in pairs):
        return "よけいに待った"
    if not gold["asks"]:
        return "合った"
    return "正しく待った" if set(gold["asks"]) <= set(answer["asks"]) else "聞くことが抜けた"


def _asked(question: Any) -> tuple[str, str]:
    return question.owner, "reading" if question.input.startswith("reading_") else question.input


def by_rules(lodging: Lodging, scene: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """(採点する答え, 人が読むための根拠・問い・注記)。"""
    verdicts = {goal: lodging.judge(scene, goal) for goal in ("lodging_total", "allowance_total")}
    asks = {_asked(question) for verdict in verdicts.values() for question in (*verdict.questions, *verdict.followups)}
    answer = {**{goal: verdict.amount for goal, verdict in verdicts.items()}, "asks": sorted(asks)}
    used = {decision.id for verdict in verdicts.values() for decision in verdict.grounds}
    ask = {when: list(dict.fromkeys(
        (question.owner_label, question.text, question.night) for verdict in verdicts.values() for question in getattr(verdict, part)
    )) for when, part in (("now", "questions"), ("later", "followups"))}
    ask["later"] = [question for question in ask["later"] if question not in ask["now"]]
    notes = dict.fromkeys(note for verdict in verdicts.values() for note in verdict.notes)
    return answer, {
        "grounds": [decision.id for decision in lodging.decisions if decision.id in used], "ask": ask, "notes": list(notes)}


def by_sum(lodging: Lodging, scene: dict[str, Any]) -> dict[str, Any]:
    """上限も決めも見ず、払った額に手当を足すだけ。払った額が分からない夜は 0 円と数える。"""
    nights = scene["nights"]
    paid = [scene.get(name, 0) for name in ("total_room", "package_paid")] + [night.get("room", 0) for night in nights]
    version = lodging.version_for([("ordered_on", ("t", int(str(scene["ordered_on"]).replace("-", ""))))]) if (
        scene.get("ordered_on", UNKNOWN) != UNKNOWN) else lodging.versions[-2]
    daily = lodging.daily_amount(version.name) * len(nights)
    return {"lodging_total": sum(item for item in paid if item != UNKNOWN), "allowance_total": daily, "asks": []}


def _normal(item: dict[str, Any]) -> dict[str, Any]:
    asks = sorted({(ask["owner"], "reading" if ask["item"].startswith("reading") else ask["item"]) for ask in item.get("asks") or []})
    return {"lodging_total": item.get("lodging_total"), "allowance_total": item.get("allowance_total"), "asks": asks}


def _score_one(entry: dict[str, Any]) -> dict[str, Any]:
    full, bare = Lodging(), Lodging(decisions=[])
    answers, shown = {}, {}
    for name, lodging in (("規則と決め", full), ("決めを外した規則", bare)):
        try:
            answers[name], shown[name] = by_rules(lodging, entry["scene"])
        except ScenarioError as error:
            answers[name] = {"lodging_total": None, "allowance_total": None, "asks": [("-", str(error))]}
    answers["払った額に手当を足すだけ"] = by_sum(full, entry["scene"])
    return {"id": entry["id"], "category": entry["category"], "answers": answers, "shown": shown.get("規則と決め", {})}


def frozen_sums(folder: Path) -> dict[str, str]:
    return {name: hashlib.sha256((folder / name).read_bytes()).hexdigest() for name in FROZEN}


def made_with() -> str:
    """採点に使った規則・決め・条文・公式FAQ・処理系の指紋。1字でも変われば変わる。"""
    src = Path(__file__).resolve().parent.parent / "src"
    files = [*(FOLDER / name for name in RULES), *FOLDER.glob("versions/*/*.json"), *FOLDER.glob("faq/*.json"),
             *(src / f"{name}.py" for name in ENGINE)]
    sums = [f"{path.name} {path.parent.name} {hashlib.sha256(path.read_bytes()).hexdigest()}" for path in sorted(files)]
    return hashlib.sha256("\n".join(sums).encode()).hexdigest()


def _load(path: Path) -> dict[str, Any]:
    return {item["id"]: item for item in yaml.safe_load(path.read_text(encoding="utf-8"))}


def score(folder: Path) -> dict[str, Any]:
    scenes, gold = _load(folder / "scenes.yaml"), {key: _normal(item) for key, item in _load(folder / "gold.yaml").items()}
    if set(scenes) != set(gold):
        raise SystemExit(f"場面と答えの id が合いません: {sorted(set(scenes) ^ set(gold))}")
    with ProcessPoolExecutor(8) as pool:
        rows = list(pool.map(_score_one, scenes.values()))
    if (folder / "ai.yaml").exists():
        ai = _load(folder / "ai.yaml")
        for row in rows:
            row["answers"]["条文とFAQを渡したAI"] = _normal(ai[row["id"]])
    for row in rows:
        row["gold"] = gold[row["id"]]
        row["outcomes"] = {name: outcome(answer, row["gold"]) for name, answer in row["answers"].items()}
    return {"sha256": frozen_sums(folder), "made_with": made_with(), "rows": rows}


def report(result: dict[str, Any]) -> str:
    lines = []
    for name in result["rows"][0]["outcomes"]:
        lines.append(f"\n## {name}\n| 区分 | 件数 | " + " | ".join(OUTCOMES) + " |\n|---|" + "---|" * (len(OUTCOMES) + 1))
        for category, label in [*CATEGORIES.items(), ("", "合計")]:
            counts = Counter(row["outcomes"][name] for row in result["rows"] if category in ("", row["category"]))
            lines.append(f"| {label} | {sum(counts.values())} | " + " | ".join(str(counts[item]) for item in OUTCOMES) + " |")
    missed = [row for row in result["rows"] if row["outcomes"]["規則と決め"] not in OUTCOMES[:2]]
    lines.append(f"\n合わなかった場面（規則と決め）：{len(missed)}件")
    lines += [f"- {row['id']} {row['outcomes']['規則と決め']}：出した答え {row['answers']['規則と決め']}、正解 {row['gold']}" for row in missed]
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    folder, lock = Path(argv[0]), Path(argv[0]) / "frozen.json"
    if "--freeze" in argv:
        if lock.exists():
            raise SystemExit("もう固めてあります")
        lock.write_text(json.dumps(frozen_sums(folder), indent=1) + "\n", encoding="utf-8")
        return 0
    if not lock.exists() or json.loads(lock.read_text(encoding="utf-8")) != frozen_sums(folder):
        raise SystemExit("場面か答えが、固めた後に変わっています（または、まだ固めていません）")
    result = score(folder)
    (folder / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(report(result))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
