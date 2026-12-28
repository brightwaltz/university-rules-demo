"""docs/ 配下のページに埋め込むデータブロックを、data/ と src/ から再生成する。

GitHub Pages 版はサーバーを持たないため、ナレッジグラフ・ルール・語彙定義を
HTML内へ埋め込む。そのままだと Python 側と二重管理になるので、埋め込み部分は
必ずこのスクリプトで生成し、``tests/test_docs_mirror.py`` が同期を検証する。

    python scripts/sync_docs_data.py

判定は Horn 節（program_sources）を docs/assets/horn.js の処理系で評価するので、
節そのものはここから埋め込まれる。手で移植しているのは処理系と画面側の組み立てで、
その一致は tests/test_docs_mirror.py が Node.js で実行して確認する。
"""

from __future__ import annotations

import json
import re
import sys
from collections import Counter
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.score_unseen import frozen_sums, made_with  # noqa: E402
from src.examples import (  # noqa: E402
    EXAMPLE_RULE_LABELS,
    EXAMPLE_RULE_TYPES,
    ExampleRepository,
    describe_student,
    effective_expected,
    evaluate_example,
    matches,
)
from src.graph_document import GraphDocument  # noqa: E402
from src.knowledge_graph import KnowledgeGraph  # noqa: E402
from src.ontology import (  # noqa: E402
    CCSO_VERSION,
    CONDITION_TERM_LABELS,
    CONDITION_TERMS,
    CROSSWALK,
    GRAPH,
    GRAPH_PATH,
    JSONLD_CONTEXT,
    LOCAL_TERM_DEFINITIONS,
    RULE_TYPE_ONTOLOGY,
    SCHEMA_ORG_VERSION,
)
from src.rule_repository import RuleRepository  # noqa: E402
from src.ryohi import FOLDER as RYOHI  # noqa: E402
from src.ryohi import Lodging  # noqa: E402

DOCS = ROOT / "docs"
BLOCK = re.compile(
    r"(?P<head><!-- BEGIN (?P<name>[a-z-]+) .*?-->\s*<script [^>]*>)"
    r"(?P<body>.*?)"
    r"(?P<tail></script>\s*<!-- END (?P=name) -->)",
    re.DOTALL,
)


def knowledge_graph_block() -> str:
    return (ROOT / "data" / "university_graph.jsonld").read_text(encoding="utf-8").strip()


def default_rules_block() -> str:
    document = yaml.safe_load((ROOT / "data" / "rules.yaml").read_text(encoding="utf-8"))
    settings = dict(document["settings"])
    settings["evaluation_date"] = str(settings["evaluation_date"])
    rules = []
    for rule in document["rules"]:
        normalized = dict(rule)
        if "deadline" in normalized:
            normalized["deadline"] = str(normalized["deadline"])
        rules.append(normalized)
    return json.dumps({"settings": settings, "rules": rules}, ensure_ascii=False, indent=1)


def program_sources() -> list[dict[str, str]]:
    """HORN_PROGRAM の材料。src/ontology.py の _load_horn_program と同じ順・同じ原文。

    Pages 版（docs/assets/horn.js）はこれを parse・combine・check して同じプログラムを作る。
    """
    sources: list[dict[str, str]] = []
    for node in GRAPH.nodes_of_kind("rule-type"):
        if not bool(getattr(node, "executable", True)):
            continue
        sources.append({"origin": node.id, "text": str(getattr(node, "horn_clause"))})
    for node in GRAPH.terms():
        source = getattr(node, "horn_clause", None)
        if source:
            sources.append({"origin": node.id, "text": str(source)})
    return sources


def term_definitions() -> dict[str, dict[str, object]]:
    """読み下しに使う term ノードの情報（CURIE → id・label・reading・variables）。

    variables は定義節（horn_clause）を持つ用語だけ辞書、それ以外は null（src/horn_reading.py と同じ）。
    """
    terms: dict[str, dict[str, object]] = {}
    for node in GRAPH.terms():
        reading = getattr(node, "reading", None)
        terms[str(getattr(node, "curie"))] = {
            "id": node.id,
            "label": node.label,
            "reading": str(reading) if reading else None,
            "variables": (
                dict(getattr(node, "variables", None) or {})
                if getattr(node, "horn_clause", None)
                else None
            ),
        }
    return terms


def ontology_block() -> str:
    payload = {
        "schema_org_version": SCHEMA_ORG_VERSION,
        "ccso_version": CCSO_VERSION,
        "context": JSONLD_CONTEXT,
        "rule_types": {
            rule_type: {
                "label": ontology.label,
                "subject_class": ontology.subject_class,
                "rule_terms": ontology.rule_terms,
                "terms": ontology.terms(),
                "horn_clause": ontology.horn_clause,
                "executable": ontology.executable,
                "goal": ontology.goal,
                "readings": ontology.readings,
                "variables": ontology.variables,
            }
            for rule_type, ontology in RULE_TYPE_ONTOLOGY.items()
        },
        "program_sources": program_sources(),
        "terms": term_definitions(),
        "condition_terms": {
            term: {"type": kind.__name__, "label": CONDITION_TERM_LABELS.get(term, term)}
            for term, (_, kind) in CONDITION_TERMS.items()
        },
        "crosswalk": CROSSWALK,
        "local_terms": LOCAL_TERM_DEFINITIONS,
    }
    return json.dumps(payload, ensure_ascii=False, indent=1)


def ontology_graph_block() -> str:
    document = GraphDocument(GRAPH_PATH)
    return json.dumps(document.to_dict(), ensure_ascii=False, indent=1)


def examples_block() -> str:
    """例題と、それに対するシステムの判定（証明木を含む）。並びと件数は examples.yaml のまま。

    Pages 版は判定を実行しないので、ここで Python の RuleEngine が計算した結果を埋め込む。
    1行に1例題（証明木が大きいため、字下げせずに詰める）。
    """
    graph = KnowledgeGraph(ROOT / "data" / "university_graph.jsonld")
    rules_path = ROOT / "data" / "rules.yaml"
    rules = RuleRepository(rules_path, graph).list_rules()
    items = []
    for example in ExampleRepository(ROOT / "data" / "examples.yaml", graph).load():
        rule_type = str(example["rule_type"])
        outcome = evaluate_example(example, rules_path, graph)
        legislation = []
        for rule in rules:
            if rule.rule_type not in EXAMPLE_RULE_TYPES[rule_type][2]:
                continue
            article = graph.legislation(getattr(rule, "legislation", None))
            if article is not None and article.text:
                legislation.append(
                    {"citation": article.citation, "name": article.name, "text": article.text}
                )
        items.append(
            {
                "id": example["id"],
                "rule_type": rule_type,
                "rule_label": EXAMPLE_RULE_LABELS[rule_type],
                "origin": example["origin"],
                "title": example["title"],
                "description": describe_student(example, graph),
                "expected": {
                    "status": example["expected"]["status"],
                    "reason": example["expected"].get("reason"),
                },
                "ai_note": example.get("ai_note"),
                "review": example["review"],
                "outcome": outcome.model_dump(mode="json"),
                "effective_expected": effective_expected(example),
                "matches": matches(example, outcome),
                "legislation": legislation,
            }
        )
    # reviewed_on は YAML から date で読まれるので default=str で ISO 形式にする
    lines = ",\n".join(json.dumps(item, ensure_ascii=False, default=str) for item in items)
    return "[\n" + lines + "\n]"


def decision_labels(lodging: Lodging) -> dict[str, str]:
    """決めの答え。施行済みの最新の条文の上で効いていないものは、その理由。"""
    book = lodging.books[[version for version in lodging.versions if not version.draft][-1].name]
    return {
        decision.id: book.blocked(decision, decision.effective_from) or dict(decision.choices)[decision.decided]
        for decision in lodging.decisions}


#: 別の係が正解の理由で使った、法令の名前の略し方
SHORT_LAWS = {"法": "旅費法", "令": "施行令", "規程": "支給規程"}


#: 手元に写しの無い公式FAQの代わりに出す条文。3(2) は、同じ論点の場面 s063 の理由が「FAQ3(2)・法6条」と並べて引いている
FAQ_ARTICLES = {"3(2)": "旅費法 第6条第1項"}


def cited(why: str) -> list[str]:
    """理由の文が引く条文の名前。「令10条・21条2項」の2つ目のように法令の名前が無ければ、直前と同じ法令とする。附則は除く。

    条文を引いていなければ、公式FAQ（第5）の番号。
    """
    names, law = [], ""
    for short, article, paragraph in re.findall(r"(規程|令|法|・)(\d+)条(?:(\d+)項)?", why):
        law = SHORT_LAWS.get(short, law)
        names.append(f"{law} 第{article}条第{paragraph or 1}項")
    return list(dict.fromkeys(names)) or [FAQ_ARTICLES.get(at, f"公式FAQ 第5の{at}") for at in re.findall(r"FAQ(\d+\(\d+\))", why)]


def ryohi_block(exam: Path = RYOHI / "exam" / "2026-12-24-1") -> str:
    """宿泊の決めと、見ていない100場面の採点。判定はせず、採点の結果（result.json）をそのまま載せる。"""

    def rows(name: str) -> dict[str, dict]:
        return {item["id"]: item for item in yaml.safe_load((exam / name).read_text(encoding="utf-8"))}

    result = json.loads((exam / "result.json").read_text(encoding="utf-8"))
    if result["made_with"] != made_with() or result["sha256"] != frozen_sums(exam):
        raise SystemExit(f"{exam.name} の採点の後に、規則か場面が変わっています。scripts/score_unseen.py で採点し直してください")
    lodging = Lodging()
    labels = decision_labels(lodging)
    faq = json.loads((RYOHI / "faq" / "2026-11.json").read_text(encoding="utf-8"))["answers"]
    law = [version for version in lodging.versions if not version.draft][-1].law

    def text(name: str) -> str | None:
        """条文か公式FAQの答えの本文。別表は行と額の並びで文にならないので、空にする。"""
        source, at = name.split()
        if source == "公式FAQ":
            return faq[at]["answer"] if at in faq else None
        return "" if at.startswith("別表") else law(source).provisions[at]

    decisions = [
        {
            "id": decision.id,
            "question": decision.question,
            "decided": labels[decision.id],
            "source": f"{decision.source.title} {decision.source.at}",
            "faq": faq[decision.source.at],
            "basis": [f"{basis.law} {basis.at}" for basis in decision.basis],
        }
        for decision in lodging.decisions
    ]
    stories, gold = rows("scenes.yaml"), rows("gold.yaml")

    def limits(scene: dict) -> list[dict]:
        """1泊の上限（宿泊費基準額）、その額で見る泊数、額の出どころの版。版は1泊ごとに決まる：旅行命令の変更の日からの泊は、変更の日の版。"""
        facts = lodging.facts(scene)
        one = {name: args[-1] for name, args in facts if name in ("grade", "changed_on")}
        dates, prefs = ({args[1]: args[-1] for name, args in facts if name == wanted} for wanted in ("night_date", "pref"))
        counted: Counter[tuple[str, int, str]] = Counter()
        for night, pref in prefs.items():
            changed = one.get("changed_on", "none") != "none" and dates[night] >= one["changed_on"]
            version = lodging.version_for([fact for fact in facts if changed or fact[0] != "changed_on"])
            year, month = version.name.split("-")[:2]
            edition = f"{year}年{int(month)}月の{'改正案' if version.draft else '版'}"
            counted[pref, lodging.base_amount(version.name, pref, one["grade"]), edition] += 1
        return [
            {"pref": pref, "amount": amount, "edition": edition, "nights": nights}
            for (pref, amount, edition), nights in counted.items()
        ]

    scenes = [
        {
            "id": row["id"],
            "category": row["category"],
            "story": stories[row["id"]]["story"],
            "scene": yaml.safe_dump(stories[row["id"]]["scene"], allow_unicode=True, sort_keys=False).strip(),
            "limits": limits(stories[row["id"]]["scene"]),
            "answers": row["answers"],
            "outcomes": row["outcomes"],
            "gold": row["gold"],
            "why": gold[row["id"]]["why"],
            # 手元の写しに無い FAQ（第5の5・6・7のほか）は載せない
            "cites": [name for name in cited(gold[row["id"]]["why"]) if text(name) is not None],
            "decided_by": gold[row["id"]]["decided_by"],
            **row["shown"],
        }
        for row in result["rows"]
    ]
    named = [name for item in decisions for name in item["basis"]] + [name for item in scenes for name in item["cites"]]
    laws = {name: text(name) for name in dict.fromkeys(named)}
    lines = ",\n".join(json.dumps(item, ensure_ascii=False) for item in scenes)
    return (
        '{"decisions":\n' + json.dumps(decisions, ensure_ascii=False)
        + ',\n"laws":\n' + json.dumps(laws, ensure_ascii=False)
        + ',\n"scenes": [\n' + lines + "\n]}"
    )


#: ページごとの生成ブロック
PAGES: dict[str, dict[str, object]] = {
    "index.html": {
        "knowledge-graph": knowledge_graph_block,
        "default-rules": default_rules_block,
        "ontology": ontology_block,
    },
    "graph.html": {
        "ontology-graph": ontology_graph_block,
    },
    "examples.html": {
        "examples": examples_block,
    },
    "ryohi.html": {
        "ryohi": ryohi_block,
    },
}


def render(html: str, builders: dict[str, object]) -> str:
    def replace(match: re.Match[str]) -> str:
        builder = builders.get(match.group("name"))
        if builder is None:
            return match.group(0)
        return f"{match.group('head')}\n{builder()}\n{match.group('tail')}"  # type: ignore[operator]

    return BLOCK.sub(replace, html)


def main() -> int:
    changed: list[str] = []
    for filename, builders in PAGES.items():
        path = DOCS / filename
        if not path.exists():
            print(f"{filename} がありません。", file=sys.stderr)
            return 1
        html = path.read_text(encoding="utf-8")
        names = {match.group("name") for match in BLOCK.finditer(html)}
        missing = set(builders) - names
        if missing:
            print(f"{filename} に生成ブロックがありません: {sorted(missing)}", file=sys.stderr)
            return 1
        updated = render(html, builders)
        if updated != html:
            path.write_text(updated, encoding="utf-8")
            changed.append(f"{filename}（{', '.join(sorted(builders))}）")
    if changed:
        print("更新しました: " + " / ".join(changed))
    else:
        print("docs/ は既に最新です。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
