// 場合分け（src/judgment.py の JS 版）。まだ決まっていない入力の値で結論が変わるときだけ、
// だれに何を聞くかを返す。horn.js を先に読み込む。文言・並び順とも Python 版と一致させる
// （tests/test_judge_js_mirror.py が照合する）。
(() => {
"use strict";

const { ANONYMOUS_PREFIX, Atom, HornError, Solver, Var, collectVars, formatTerm, indexKey } = globalThis.Horn;

const MAX_CASES = 1000;

class TooManyCases extends Error {}

// 木は、葉 { solutions, waits, error, identity } か、枝 { goal, children }（children は候補と同じ順）
const isLeaf = (tree) => tree.children === undefined;

/**
 * ゴールの結論が、まだ決まっていない入力によらないかを調べる。
 * 返すもの：{ status, solutions, questions, skipped, possible, note }。意味は src/judgment.py と同じ。
 */
function judge(program, facts, goal, maxCases = MAX_CASES) {
  return new Judge(program, facts, goal, maxCases).run();
}

const judgment = (status, fields = {}) => (
  { status, solutions: [], questions: [], skipped: [], possible: [], note: "", ...fields });

class Judge {
  constructor(program, facts, goal, maxCases) {
    this.program = program; this.facts = facts; this.goal = goal; this.maxCases = maxCases;
    const names = [];
    collectVars(goal, names);
    this.wantsValues = names.some((name) => !name.startsWith(ANONYMOUS_PREFIX));
    this.cases = 0;
    this.questions = new Map(); // 現れた順
    this.atoms = new Map();
  }

  run() {
    let tree;
    try {
      tree = this.explore(new Map());
    } catch (error) {
      if (!(error instanceof TooManyCases)) throw error;
      return judgment("pending", {
        questions: this.solve(new Map()).waits,
        note: `場合分けが${this.maxCases}通りを超えるため、まとめて待ちます`,
      });
    }
    const leaves = leavesOf(tree);
    const relevant = [...this.questions.values()].filter((q) => q.choices.length && matters(tree, q));
    const questions = distinct([...relevant, ...leaves.flatMap((leaf) => leaf.waits)]);
    const skipped = [...this.questions.values()].filter((q) => !questions.includes(q));
    if (isLeaf(tree) && !tree.waits.length) {
      if (tree.error !== null) throw new HornError(tree.error);
      return judgment(tree.solutions.length ? "true" : "false", { solutions: tree.solutions, skipped });
    }
    const settled = new Map();
    for (const leaf of leaves) {
      if (!leaf.waits.length && leaf.error === null) settled.set(leaf.identity, leaf.solutions);
    }
    const failed = leaves.find((leaf) => leaf.error !== null);
    const note = failed ? `当てはめる値によっては計算の誤りになります: ${failed.error}` : "";
    return judgment("pending", { questions, skipped, possible: [...settled.values()], note });
  }

  explore(assumed) {
    this.cases += 1;
    if (this.cases > this.maxCases) throw new TooManyCases();
    const leaf = this.solve(assumed);
    const question = leaf.waits.find((wait) => wait.choices.length);
    if (question === undefined) return leaf;
    if (assumed.has(question.goal)) throw new HornError(`当てはめた値を読めません: ${question.goal}`);
    const children = question.choices.map((value) => this.explore(new Map([...assumed, [question.goal, value]])));
    if (children.every((child) => isLeaf(child) && isLeaf(children[0]) && child.identity === children[0].identity)) {
      return children[0];
    }
    return { goal: question.goal, children };
  }

  solve(assumed) {
    const solver = new Solver(this.program, this.facts.extended([...assumed].map((item) => this.fact(...item))));
    let rows = new Map();
    let error = null;
    let pending;
    try {
      for (const row of solver.solve(this.goal)) {
        const key = JSON.stringify(Object.keys(row).sort().map((name) => [name, indexKey(row[name])]));
        if (!rows.has(key)) rows.set(key, row);
        if (!this.wantsValues) break; // 成り立つかだけの問いは、1つ見つかれば残りの入力によらない
      }
      pending = new Set(solver.unresolved.map((wait) => wait.goal));
    } catch (problem) {
      if (!(problem instanceof HornError)) throw problem;
      // 待っている入力しだいで、誤りの出る所まで進まないことがある
      error = problem.message;
      rows = new Map();
      pending = new Set(solver.awaited.keys());
    }
    const waits = distinct([...solver.awaited].filter(([text]) => pending.has(text))
      .map(([, found]) => this.question(...found)));
    const identity = JSON.stringify([error, [...rows.keys()].sort(), waits.map((wait) => wait.goal).sort()]);
    return { solutions: [...rows.values()], waits, error, identity };
  }

  question(declaration, args) {
    const shown = args.map((arg, index) => (declaration.modes[index] === "-" ? new Var(ANONYMOUS_PREFIX) : arg));
    const goal = formatTerm(new Atom(declaration.predicate, shown));
    if (!this.questions.has(goal)) {
      this.questions.set(goal, { goal, owner: declaration.owner, choices: declaration.choices });
      this.atoms.set(goal, [declaration, args]);
    }
    return this.questions.get(goal);
  }

  fact(goal, value) {
    const [declaration, args] = this.atoms.get(goal);
    return [declaration.predicate, args.map((arg, index) => (declaration.modes[index] === "-" ? value : arg))];
  }
}

const distinct = (items) => [...new Set(items)];

const leavesOf = (tree) => (isLeaf(tree) ? [tree] : tree.children.flatMap(leavesOf));

/** ほかの入力が同じで、この入力の値だけが違うとき、結論が変わることがあるか。 */
function matters(tree, question) {
  const [first, ...others] = question.choices.map((_value, index) => pinned(tree, question.goal, index));
  return others.some((other) => !same(first, other, new Map()));
}

function pinned(tree, goal, index) {
  if (isLeaf(tree)) return tree;
  if (tree.goal === goal) return tree.children[index]; // 1本の道に同じ入力は2度現れない
  return { goal: tree.goal, children: tree.children.map((child) => pinned(child, goal, index)) };
}

/** 2つの場合分けが、残りの入力のどの値でも同じ結論になるか。 */
function same(one, other, fixed) {
  if (!isLeaf(one)) {
    if (fixed.has(one.goal)) return same(one.children[fixed.get(one.goal)], other, fixed);
    return one.children.every((child, index) => same(child, other, new Map([...fixed, [one.goal, index]])));
  }
  if (!isLeaf(other)) return same(other, one, fixed);
  return one.identity === other.identity;
}

globalThis.Judge = { judge, MAX_CASES };
})();
