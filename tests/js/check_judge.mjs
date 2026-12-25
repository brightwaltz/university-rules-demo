// docs/assets/judge.js（場合分けの JS 版）を Node.js で動かし、ケースごとの結果を JSON で標準出力へ書き出す。
// tests/test_judge_js_mirror.py が、同じケースを src/judgment.py で評価した結果と突き合わせる。
//
//   node tests/js/check_judge.mjs <docs/assets> <cases.json>

import { readFileSync } from "node:fs";
import { join } from "node:path";
import vm from "node:vm";

const [assets, casesPath] = process.argv.slice(2);
for (const name of ["horn.js", "judge.js"]) {
  vm.runInThisContext(readFileSync(join(assets, name), "utf8"), { filename: `docs/assets/${name}` });
}
const { Program, FactBase, HornError, parseGoal } = globalThis.Horn;

const output = JSON.parse(readFileSync(casesPath, "utf8")).map(({ text, facts, goal, max_cases: maxCases }) => {
  try {
    const program = Program.parse(text, "test");
    program.check();
    return { ok: globalThis.Judge.judge(program, new FactBase(facts), parseGoal(goal), maxCases) };
  } catch (error) {
    if (error instanceof HornError) return { error: error.message };
    throw error;
  }
});
process.stdout.write(JSON.stringify(output));
