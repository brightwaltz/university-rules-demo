"""e-Gov 法令 API から、法令の写しを版ごとに作る（src/law_text.py の形）。

    python scripts/fetch_law.py regulations/ryohi/versions/2026-04-01
    python scripts/fetch_law.py regulations/ryohi/versions/2026-04-01 --check   # 取り直して比べるだけ

どの法令をどの日付で取るかは、その版の version.json に書く。まだ施行されていない案は API に無いので、
意見公募の資料から手で写す（version.json に draft: true と出どころを書く）。

    {"from": "2026-04-01", "laws": {"支給規程": "kitei.json"}, "law_ids": {"支給規程": "325M50000040045"}}
"""

from __future__ import annotations

import json
import re
import sys
import urllib.request
from pathlib import Path
from typing import Any

API = "https://laws.e-gov.go.jp/api/2/law_data/{law_id}?asof={asof}&law_full_text_format=json"
SKIP = {"Rt", "ArticleTitle", "ParagraphNum", "ArticleCaption"}  # ルビの読みと、項の文に含めない見出し
DATE = re.compile(r"年[一二三四五六七八九十〇]+月[一二三四五六七八九十〇]+日")


def text_of(node: Any) -> str:
    if isinstance(node, str):
        return re.sub(r"\s+", "", node)
    return "" if node["tag"] in SKIP else "".join(text_of(child) for child in node.get("children", []))


def every(node: Any, tag: str) -> list[dict]:
    """木の中の、その種類の節をすべて（文書の順）。"""
    if isinstance(node, str):
        return []
    found = [node] if node["tag"] == tag else []
    return found + [hit for child in node.get("children", []) for hit in every(child, tag)]


def provisions_of(part: dict, prefix: str = "") -> dict[str, str]:
    """項の文。条の番号の枝（第6条の2）は 6_2 と書かれている。"""
    found = {}
    for article in every(part, "Article"):
        number, *branch = article["attr"]["Num"].split("_")
        name = f"{prefix}第{number}条" + "".join(f"の{item}" for item in branch)
        for index, paragraph in enumerate(every(article, "Paragraph"), start=1):
            found[f"{name}第{index}項"] = text_of(paragraph)
    return found


def tables_of(body: dict, names: list[str]) -> dict[str, list[list[str]]]:
    """別表の行。「一　本邦」「二　外国」のように分かれている表は、別表第二（本邦）のように分けて持つ。"""
    tables = {}
    for table in every(body, "AppdxTable"):
        [title] = [text_of(node) for node in every(table, "AppdxTableTitle")]
        if title not in names:
            continue
        for struct in every(table, "TableStruct"):
            heading = "".join(text_of(node) for node in struct["children"] if node["tag"] == "TableStructTitle")
            rows = [[text_of(cell) for cell in row["children"]] for row in every(struct, "TableRow")]
            rows += [[text_of(node)] for node in struct["children"] if node["tag"] == "Remarks"]
            tables[f"{title}（{heading.lstrip('一二三四五六七八九十')}）" if heading else title] = rows
    return tables


def convert(data: dict[str, Any], table_names: list[str]) -> dict[str, Any]:
    """API の答えから、比べるのに使う所だけを取り出す。"""
    revision, body = data["revision_info"], data["law_full_text"]
    [main] = every(body, "MainProvision")
    # 附則の側の番号には公布の月日が入っている（令和八年二月二六日財務省令第三号）
    latest = [
        part for part in every(body, "SupplProvision")
        if DATE.sub("年", part.get("attr", {}).get("AmendLawNum", "")) == revision["amendment_law_num"]
    ]
    provisions = provisions_of(main)
    for part in latest:
        provisions |= provisions_of(part, "附則")
    return {
        "title": revision["law_title"],
        "law_num": data["law_info"]["law_num"],
        "revision_id": revision["law_revision_id"],
        "amended_by": revision["amendment_law_num"],
        "provisions": provisions,
        "tables": tables_of(body, table_names),
    }


def fetch(law_id: str, asof: str) -> dict[str, Any]:
    with urllib.request.urlopen(API.format(law_id=law_id, asof=asof), timeout=60) as response:
        return json.load(response)


def main(argv: list[str]) -> int:
    folders = [item for item in argv if item != "--check"]
    if len(folders) != 1:
        print(__doc__, file=sys.stderr)
        return 2
    folder = Path(folders[0])
    meta = json.loads((folder / "version.json").read_text(encoding="utf-8"))
    if meta.get("draft"):
        print("案は API から取れません", file=sys.stderr)
        return 2
    same = True
    for name, filename in meta["laws"].items():
        law = convert(fetch(meta["law_ids"][name], meta["from"]), meta["tables"].get(name, []))
        text = json.dumps(law, ensure_ascii=False, indent=1) + "\n"
        path = folder / filename
        if "--check" in argv:
            matched = path.read_text(encoding="utf-8") == text
            same = same and matched
            print(f"{name}: {'同じ' if matched else '違う'}（{law['revision_id']}、{len(law['provisions'])}項）")
        else:
            path.write_text(text, encoding="utf-8")
            print(f"{name}: {path}（{law['revision_id']}、{len(law['provisions'])}項）")
    return 0 if same else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
