// docs/ryohi.html の描画スクリプトを、最小限のDOMスタブの上で実行する。
//
//   node tests/js/check_ryohi_render.mjs <docs/ryohi.html>
//
// 描いた HTML を JSON で返す。中身の照合は tests/test_ryohi_page.py が行う。

import { readFileSync } from "node:fs";
import vm from "node:vm";

const html = readFileSync(process.argv[2], "utf8");
const block = (id) => html.match(new RegExp(`<script[^>]*\\bid="${id}"[^>]*>([\\s\\S]*?)</script>`))[1];

const elements = new Map();
const document = {
  getElementById(id) {
    if (!html.includes(`id="${id}"`)) throw new Error(`ページに無い id です: ${id}`);
    if (!elements.has(id)) {
      elements.set(id, { value: "", innerHTML: "", textContent: "", handlers: [], addEventListener(_type, f) { this.handlers.push(f); } });
    }
    return elements.get(id);
  },
};
document.getElementById("ryohi").textContent = block("ryohi");
vm.runInNewContext(block("ryohi-view"), { document });

const choose = (category, decision) => {
  document.getElementById("filter-category").value = category;
  document.getElementById("filter-decision").value = decision;
  document.getElementById("filter-category").handlers[0]();
  return document.getElementById("scenes").innerHTML;
};
const shown = (id) => document.getElementById(id).innerHTML;
console.log(JSON.stringify({
  score: shown("score"), decisions: shown("decisions"), scenes: shown("scenes"),
  waiting: choose("wait", "all"), home: choose("all", "ryohi-family-home"),
}));
