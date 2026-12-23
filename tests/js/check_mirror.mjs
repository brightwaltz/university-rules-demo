// docs/index.html の判定ロジック（<script id="engine">）を Node.js で実行し、
// 学生の射影・質問への回答・通知・読み下しをJSONで標準出力へ書き出す。
// tests/test_docs_mirror.py が、この出力を Python 実装の結果と突き合わせる。
//
//   node tests/js/check_mirror.mjs <docs/index.html> <questions.json>
//
// engine は docs/assets/horn.js（Horn 節の処理系）を使うので、先にそれを読み込む。

import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import vm from "node:vm";

const [htmlPath, questionsPath] = process.argv.slice(2);
const html = readFileSync(htmlPath, "utf8");
const questions = JSON.parse(readFileSync(questionsPath, "utf8"));

const blocks = new Map();
for (const match of html.matchAll(/<script[^>]*\bid="([a-z-]+)"[^>]*>([\s\S]*?)<\/script>/g)) {
  blocks.set(match[1], match[2]);
}

const engine = blocks.get("engine");
if (!engine) {
  console.error('docs/index.html に <script id="engine"> がありません。');
  process.exit(1);
}
if (!html.includes('<script src="assets/horn.js"></script>')) {
  console.error("docs/index.html が assets/horn.js を読み込んでいません。");
  process.exit(1);
}

globalThis.document = {
  getElementById: (id) => (blocks.has(id) ? { textContent: blocks.get(id) } : null),
};

const hornPath = join(dirname(htmlPath), "assets", "horn.js");
vm.runInThisContext(readFileSync(hornPath, "utf8"), { filename: "docs/assets/horn.js" });

const probe = `
;(() => {
  const forStudent = (target) => ({
    projection: {
      student_id: target.student_id,
      name: target.name,
      faculty: target.faculty,
      year_of_study: target.year_of_study,
      earned_credits: target.earned_credits,
      current_registered_credits: target.current_registered_credits,
      completed_courses: target.completed_courses,
      registered_courses: target.registered_courses,
      registration_completed: target.registration_completed,
    },
    completion_records: completionRecords(target.iri),
    answers: ${JSON.stringify(questions)}.map((question) => {
      const { intent, decision } = decide(question, target);
      return {
        question,
        intent,
        status: decision.status,
        message: decision.message,
        unmet: decision.unmet,
        waiting: decision.waiting,
        terms: decision.terms,
        horn_clause: decision.hornClause,
        premises: decision.premises,
        facts: decision.facts,
        calculation: decision.calculation,
        proof: decision.proof,
      };
    }),
    notifications: notificationsFor(target).map((notice) => ({
      level: notice.level, title: notice.title, message: notice.message,
    })),
  });
  // 画面で試す操作（index.html の「成績の確定を試す」）を、S004 で順に行う
  const runTrial = () => {
    const target = STUDENTS.find((item) => item.student_id === "S004");
    const before = JSON.stringify([...NODES]);
    const steps = [];
    const step = (name, action) => {
      let refused = null;
      try { action(); } catch (error) {
        if (!isDecisionError(error)) throw error;
        refused = error.message;
      }
      const { decision } = decide("修学指導の対象ですか？", target);
      steps.push({ name, refused, status: decision.status, message: decision.message, earned: target.earned_credits });
    };
    step("記録14", () => recordTrial(target, 1, 14));
    step("教員が確定", () => confirmTrial(target, 1, "urdi:role/instructor"));
    step("本人が確定", () => confirmTrial(target, 1, target.iri));
    step("記録33", () => recordTrial(target, 1, 33));
    step("教務課が確定", () => confirmTrial(target, 1, CONFIRMER));
    step("確定後に記録", () => recordTrial(target, 1, 10));
    step("二度目の確定", () => confirmTrial(target, 1, CONFIRMER));
    step("はじめに戻す", () => resetTrial(target));
    step("記録30", () => recordTrial(target, 1, 30));
    step("教務課が確定（30）", () => confirmTrial(target, 1, CONFIRMER));
    step("もう一度戻す", () => resetTrial(target));
    const restored = JSON.stringify([...NODES]) === before;
    // 既に記録のある学生・年次に試す値を足すと、合計が欄の値と食い違う
    const recorded = STUDENTS.find((item) => item.student_id === "S001");
    let refused = null;
    try { recordTrial(recorded, 2, 10); } catch (error) { refused = error.message; }
    const pendingNodes = [...NODES].length;
    confirmTrial(target, 1, CONFIRMER);
    const trialNode = NODES.get(trialIds(target)[2]);
    resetTrial(target);
    return { steps, restored, recorded: { refused, credits: recorded.earned_credits, pendingNodes }, trialNode };
  };
  const students = Object.fromEntries(STUDENTS.map((target) => [target.student_id, forStudent(target)]));
  return {
    students,
    trial: runTrial(),
    program: HORN_PROGRAM.clauses.map((clause) => ({
      origin: HORN_PROGRAM.origins.get(clause.head.key), source: clause.source,
    })),
    readings: Object.fromEntries(Object.keys(ONTOLOGY.rule_types).map((type) => [type, READER.readRuleType(type)])),
  };
})()
`;

const output = vm.runInThisContext(engine + probe, { filename: "docs/index.html#engine" });
process.stdout.write(JSON.stringify(output, null, 1));
