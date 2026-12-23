"""成績の確定と、第14条の判定の保留・対象外の検査。

確かめる振る舞い（分科会 2026-11-12 の指摘への対応）
- 教務課が1年次の成績を確定するまで、第14条は「満たさない」ではなく「保留」と答え、待つ相手を示す
- 確定してよいのは、節の入力の宣言に書かれた持ち主（教務課）だけ
- 確定した後に記録を書き換えたグラフは、読み込めない
- 編入学生には、確定の有無によらず「対象外」と答える
"""

import copy

import pytest

from src.confirmation import ConfirmationError, confirmation_node, record_digest
from src.examples import build_example_graph, example_student_iri
from src.knowledge_graph import KnowledgeGraph
from src.models import DecisionStatus
from src.ontology import HORN_PROGRAM
from src.rule_engine import RuleEngine
from tests.conftest import RULES_PATH

REGISTRAR = "urdi:organization/registrar"
OWNER = HORN_PROGRAM.inputs["urd:confirmedYear/2"].owner


def first_year_graph(graph: KnowledgeGraph, credits: int, **profile) -> KnowledgeGraph:
    """1年次に credits 単位を修得した、在籍1年目の学生（未確定）を足したグラフ。"""
    student = {
        "year_of_study": 1,
        "history": [{"academic_year": 2026, "year_of_study": 1, "other_credits": credits}],
        **profile,
    }
    return build_example_graph({"id": "T", "student": student}, graph)


def with_node(graph: KnowledgeGraph, node: dict) -> KnowledgeGraph:
    return KnowledgeGraph.from_document({"@context": dict(graph.context), "@graph": [*graph.nodes.values(), node]})


def judge(graph: KnowledgeGraph):
    student = next(item for item in graph.students() if item.iri == example_student_iri("T"))
    return RuleEngine(RULES_PATH, graph).evaluate_first_year_requirement(student)


def confirmed(graph: KnowledgeGraph, agent: str = REGISTRAR) -> KnowledgeGraph:
    return with_node(graph, confirmation_node(graph, example_student_iri("T"), 1, agent, "2027-03-31"))


@pytest.mark.parametrize("credits", [0, 14, 30, 31, 40])
def test_first_year_is_pending_until_the_registrar_confirms(graph, credits):
    result = judge(first_year_graph(graph, credits))
    assert result.status == DecisionStatus.PENDING
    assert result.message == (
        "1年次の修得単位要件は、まだ判定できません。教務課による1年次の成績の確定を待っています"
        f"（いまの記録 {credits}単位／必要 31単位）。"
    )
    assert [(wait.owner, wait.owner_name) for wait in result.waiting] == [(REGISTRAR, "教務課")]
    assert result.unmet_conditions == []
    assert result.proof["pending"] is True


@pytest.mark.parametrize("credits, status", [
    (0, DecisionStatus.NOT_ELIGIBLE), (30, DecisionStatus.NOT_ELIGIBLE), (31, DecisionStatus.ELIGIBLE)])
def test_confirmation_by_the_registrar_decides_the_answer(graph, credits, status):
    result = judge(confirmed(first_year_graph(graph, credits)))
    assert result.status == status
    assert result.waiting == []


@pytest.mark.parametrize("agent", ["urdi:role/instructor", example_student_iri("T"), "urdi:organization/engineering"])
def test_nobody_else_can_confirm(graph, agent):
    assert OWNER == REGISTRAR
    with pytest.raises(ConfirmationError, match="確定できるのは教務課だけです"):
        judge(confirmed(first_year_graph(graph, 31), agent))


def test_records_cannot_be_rewritten_after_confirmation(graph):
    source = confirmed(first_year_graph(graph, 14))
    document = {"@context": dict(source.context), "@graph": copy.deepcopy(list(source.nodes.values()))}
    course = next(node for node in document["@graph"] if node["@id"] == "urdi:example/T/course/2026")
    course["schema:numberOfCredits"] = 40
    with pytest.raises(ConfirmationError, match="確定の後に記録が変わっています"):
        judge(KnowledgeGraph.from_document(document))


def rewritten(graph: KnowledgeGraph, iri: str, **changes) -> KnowledgeGraph:
    """グラフのノード iri の述語を書き換える（値が None なら消す）。"""
    nodes = copy.deepcopy(list(graph.nodes.values()))
    node = next(item for item in nodes if item["@id"] == iri)
    for term, value in changes.items():
        node[term] = value
        if value is None:
            del node[term]
    return KnowledgeGraph.from_document({"@context": dict(graph.context), "@graph": nodes})


@pytest.mark.parametrize("iri, term, value", [
    ("urdi:achievement/S002/2024", "urd:atYearOfStudy", [2, 1]),
    ("urdi:course/GEN-01", "schema:numberOfCredits", [2, 30]),
    ("urdi:achievement/S001/2024", "schema:agent", [{"@id": "urdi:student/S001"}, {"@id": "urdi:student/S002"}]),
])
def test_a_second_value_added_after_confirmation_is_noticed(graph, iri, term, value):
    """処理系は多値の属性をすべて事実にする。先頭の値だけの指紋では、足された値に気づけない。"""
    with pytest.raises(ConfirmationError, match="確定の後に記録が変わっています"):
        RuleEngine(RULES_PATH, rewritten(graph, iri, **{term: value}))


@pytest.mark.parametrize("status", ["schema:PotentialActionStatus", "schema:FailedActionStatus", None])
def test_only_a_completed_confirmation_counts(graph, status):
    source = confirmed(first_year_graph(graph, 40))
    node = next(n for n in source.nodes_of_type("schema:EndorseAction") if "example" in n["@id"] or "/T" in n["@id"])
    changed = rewritten(source, node["@id"], **{"schema:actionStatus": {"@id": status} if status else None})
    assert judge(changed).status == DecisionStatus.PENDING


def test_a_student_without_a_program_is_not_called_a_transfer_student(graph):
    lost = rewritten(first_year_graph(graph, 14), example_student_iri("T"), **{"ccso:enrolledIn": None})
    with pytest.raises(ValueError, match="1年次に修得すべき単位数"):
        judge(lost)


def test_the_confirmed_fact_cannot_be_written_directly(graph):
    source = first_year_graph(graph, 40)
    document = {"@context": dict(source.context), "@graph": copy.deepcopy(list(source.nodes.values()))}
    student = next(node for node in document["@graph"] if node["@id"] == example_student_iri("T"))
    student["urd:confirmedYear"] = 1
    with pytest.raises(ConfirmationError, match="直接書かれています"):
        judge(KnowledgeGraph.from_document(document))


def test_digest_covers_every_record_of_that_year_and_nothing_else(graph):
    def digest(*history):
        built = build_example_graph(
            {"id": "T", "student": {"year_of_study": 3, "history": [
                {"academic_year": year, "year_of_study": at, "other_credits": credits}
                for year, at, credits in history]}}, graph)
        return record_digest(built, example_student_iri("T"), 1)

    base = digest((2024, 1, 20), (2025, 1, 15))
    assert base == digest((2025, 1, 15), (2024, 1, 20)) == digest((2024, 1, 20), (2025, 1, 15), (2026, 2, 9))
    assert len({base, digest((2024, 1, 20)), digest((2024, 1, 20), (2025, 1, 16)), digest()}) == 4


@pytest.mark.parametrize("credits", [0, 40])
def test_transfer_student_is_outside_the_article_whether_confirmed_or_not(graph, credits):
    result = judge(first_year_graph(graph, credits, admission="transfer", year_of_study=3))
    assert result.status == DecisionStatus.NOT_APPLICABLE
    assert result.message == "編入学のため、履修規程第14条（第1年次の修得単位）の対象外です。"
    assert (result.waiting, result.unmet_conditions) == ([], [])
    pending_year = first_year_graph(graph, credits, admission="transfer", year_of_study=1)
    assert judge(pending_year).status == DecisionStatus.NOT_APPLICABLE


def test_demo_data_holds_confirmed_and_waiting_students(graph, engine):
    statuses = {s.student_id: engine.evaluate_first_year_requirement(s).status.value for s in graph.students()}
    assert statuses == {
        "S001": "eligible", "S002": "not_eligible", "S003": "eligible", "S004": "pending", "S005": "not_applicable"}
