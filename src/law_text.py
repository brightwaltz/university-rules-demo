"""法令の写し：版ごとに、項の文と別表を持つ。決めの根拠の文が変わったかを、指紋で比べる。

- 文は、ルビと空白と項番号を除き、項の単位で持つ。号は項の文に含める
- 別表の指紋は、額を除いた見出し・区分・備考から取る。額だけの改正では変わらない
- まだ施行されていない案は、変わる所だけを書き、``base`` の版に重ねる

写しは scripts/fetch_law.py が e-Gov 法令 API から作る。
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any

YEN = re.compile(r"[〇一二三四五六七八九、]+円")
DIGITS = {char: str(index) for index, char in enumerate("〇一二三四五六七八九")}


class LawTextError(ValueError):
    """法令の写しに、求めた条や版が無いことを示す。"""


def digest(text: str) -> str:
    """空白の入れ方と、全角・半角の違いによらない、文の指紋（PDF から写した文も比べるため）。"""
    plain = re.sub(r"\s+", "", unicodedata.normalize("NFKC", text))
    return "sha256:" + hashlib.sha256(plain.encode("utf-8")).hexdigest()


def yen(text: str) -> int:
    """別表の額（一五、〇〇〇円）を数にする。"""
    if not YEN.fullmatch(text):
        raise LawTextError(f"額として読めません: {text}")
    return int("".join(DIGITS[char] for char in text if char in DIGITS))


@dataclass(frozen=True)
class LawText:
    """1つの法令の、ある版。"""

    title: str
    provisions: dict[str, str]  # 第14条第4項 → 文
    tables: dict[str, list]  # 別表第二（本邦） → 行（備考は1列の行）

    def text(self, at: str) -> str:
        if at in self.provisions:
            return self.provisions[at]
        if at in self.tables:
            return "\n".join("\t".join(YEN.sub("（額）", cell) for cell in row) for row in self.tables[at])
        raise LawTextError(f"{self.title}に {at} がありません")

    def digest(self, at: str) -> str:
        return digest(self.text(at))

    def find(self, wanted: str) -> str | None:
        """この指紋の文がある所。番号だけが動いたかを調べる。"""
        return next((at for at in [*self.provisions, *self.tables] if self.digest(at) == wanted), None)


@dataclass(frozen=True)
class Version:
    """ある日に効いている（または案の）法令一式。"""

    name: str
    from_date: str
    draft: bool
    laws: dict[str, LawText]  # 決めの根拠で使う短い名前（支給規程）→ 写し

    def law(self, name: str) -> LawText:
        if name not in self.laws:
            raise LawTextError(f"版 {self.name} に {name} の写しがありません")
        return self.laws[name]


def load_version(folder: Path) -> Version:
    meta = json.loads((folder / "version.json").read_text(encoding="utf-8"))
    base = load_version(folder.parent / meta["base"]) if "base" in meta else None
    laws = dict(base.laws) if base else {}
    for name, filename in meta["laws"].items():
        raw: dict[str, Any] = json.loads((folder / filename).read_text(encoding="utf-8"))
        before = laws.get(name, LawText(raw["title"], {}, {}))
        laws[name] = LawText(raw["title"], {**before.provisions, **raw["provisions"]}, {**before.tables, **raw["tables"]})
    return Version(folder.name, meta["from"], bool(meta.get("draft")), laws)


def load_versions(folder: Path) -> list[Version]:
    """古い順。"""
    versions = [load_version(path.parent) for path in folder.glob("*/version.json")]
    if not versions:
        raise LawTextError(f"{folder} に版がありません")
    return sorted(versions, key=lambda version: version.from_date)
