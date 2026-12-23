"""成績の確定：だれが、どの学生の、どの年次の記録を確定したか。

規則は、確定の有無を入力 ``urd:confirmedYear`` として読む（``:- input(...)``）。その事実は、
ナレッジグラフにある確定の行為（schema:EndorseAction）からだけ作り、次のときは受け付けない。

- 入力の宣言に書かれた持ち主（教務課）以外が確定している
- 確定の後に、その年次の修得の記録が変わっている
- 確定の行為を経ずに ``urd:confirmedYear`` が直接書かれている

記録の指紋（urd:recordDigest）は、書き換えに気づくためのもの。グラフのファイルを自由に
書ける人は指紋も書けるので、書き換えそのものを防ぐものではない。
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from src.horn import InputDecl
from src.knowledge_graph import KnowledgeGraph

CONFIRMED_YEAR = "urd:confirmedYear"


class ConfirmationError(ValueError):
    """確定の行為が受け付けられないことを示す。"""


def record_digest(graph: KnowledgeGraph, student_iri: str, year: int) -> str:
    """その年次の修得の記録（年度・科目・単位数）の指紋。記録の並び順にはよらない。

    処理系は多値の属性をすべて事実にするので、指紋も先頭の値だけでなく、すべての値を見る。
    """
    rows = [
        [str(graph.value(action, "ccso:academicYear", "")), iri, credits]
        for action in graph.nodes_of_type("schema:AchieveAction")
        if student_iri in graph.refs(action, "schema:agent")
        and year in graph.values(action, "urd:atYearOfStudy")
        for iri in graph.refs(action, "schema:object")
        for credits in graph.values(graph.node(iri), "schema:numberOfCredits") or [0]
    ]
    text = json.dumps(sorted(rows), ensure_ascii=False, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def confirmation_node(
    graph: KnowledgeGraph, student_iri: str, year: int, agent: str, on: str
) -> dict[str, Any]:
    """いまの記録に対する確定の行為。受け付けるかどうかは、読む側（input_facts）が決める。"""
    return {
        "@id": f"urdi:confirmation/{student_iri.removeprefix('urdi:')}/{year}",
        "@type": "schema:EndorseAction",
        "schema:name": f"{year}年次の成績の確定",
        "schema:agent": {"@id": agent},
        "schema:object": {"@id": student_iri},
        "schema:actionStatus": {"@id": "schema:CompletedActionStatus"},
        "schema:endTime": {"@value": on, "@type": "xsd:date"},
        "urd:atYearOfStudy": year,
        "urd:recordDigest": record_digest(graph, student_iri, year),
    }


def input_facts(graph: KnowledgeGraph, declaration: InputDecl) -> list[tuple[str, int]]:
    """入力の宣言に対して、受け付けてよい事実（引数の組）を返す。完了していない確定は数えない。"""
    if declaration.key != f"{CONFIRMED_YEAR}/2":
        raise ConfirmationError(f"入力 {declaration.key} の値の受け取り方が決まっていません")
    for node in graph.nodes.values():
        if CONFIRMED_YEAR in node:
            raise ConfirmationError(f"{CONFIRMED_YEAR} が確定の行為を経ずに直接書かれています: {node['@id']}")
    facts = []
    for action in graph.nodes_of_type("schema:EndorseAction"):
        student_iri = str(graph.ref(action, "schema:object"))
        year = int(graph.value(action, "urd:atYearOfStudy"))
        agent = graph.ref(action, "schema:agent")
        if agent != declaration.owner:
            raise ConfirmationError(
                f"{year}年次の成績を確定できるのは{graph.label_of(declaration.owner)}だけです"
                f"（{agent} による確定は受け付けません）: {action['@id']}"
            )
        if graph.value(action, "urd:recordDigest") != record_digest(graph, student_iri, year):
            raise ConfirmationError(f"確定の後に記録が変わっています: {action['@id']}")
        if graph.ref(action, "schema:actionStatus") == "schema:CompletedActionStatus":
            facts.append((student_iri, year))
    return facts
