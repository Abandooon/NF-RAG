from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple, Iterable, Sequence, Mapping
import hashlib
import xml.etree.ElementTree as ET
import re


def _local(tag: str) -> str:
    # Handle namespaces: {uri}TAG -> TAG
    if tag and tag.startswith("{") and "}" in tag:
        return tag.split("}", 1)[1]
    return tag or ""


@dataclass
class Fact:
    fact_id: str
    tag: str
    xpath: str
    text: str
    xml: str


class ARXMLFactIndex:
    """Build a simple fact bank from ARXML.

    This is NOT a full semantic parser; for auditability we preserve:
      - deterministic XPaths
      - stable fact ids
      - raw XML snippets for manual review
    """

    def __init__(self, root: ET.Element, max_snippet_chars: int = 1200):
        self.root = root
        self.max_snippet_chars = max_snippet_chars
        self.by_id: Dict[str, Fact] = {}
        self.by_tag: Dict[str, List[str]] = {}

    @classmethod
    def from_file(cls, path: str) -> "ARXMLFactIndex":
        tree = ET.parse(path)
        return cls(tree.getroot())

    def build(self):
        # We need accurate sibling indexing; do pass per parent
        def walk(node: ET.Element, path: str):
            tag = _local(node.tag)
            yield node, path, tag

            # group children by local tag to index same-tag siblings
            groups: Dict[str, List[ET.Element]] = {}
            for ch in list(node):
                groups.setdefault(_local(ch.tag), []).append(ch)

            for ctag, nodes in groups.items():
                for i, ch in enumerate(nodes, start=1):
                    suffix = f"[{i}]" if len(nodes) > 1 else ""
                    yield from walk(ch, f"{path}/{ctag}{suffix}")

        for node, xpath, tag in walk(self.root, f"/{_local(self.root.tag)}"):
            xml_snip = ET.tostring(node, encoding="unicode", method="xml")
            if len(xml_snip) > self.max_snippet_chars:
                xml_snip = xml_snip[: self.max_snippet_chars] + "...(truncated)"
            txt = (node.text or "").strip()
            fact_id = self._make_fact_id(xpath)
            fact = Fact(
                fact_id=fact_id,
                tag=tag,
                xpath=xpath,
                text=txt,
                xml=xml_snip,
            )
            self.by_id[fact_id] = fact
            self.by_tag.setdefault(tag, []).append(fact_id)

    def _make_fact_id(self, xpath: str) -> str:
        h = hashlib.sha1(xpath.encode("utf-8")).hexdigest()[:10]
        return f"F:{h}"

    def find_by_tags(self, tags: Iterable[str], top_k_per_tag: int = 5) -> List[Fact]:
        """Legacy behavior: take first K facts per tag in traversal order."""
        out: List[Fact] = []
        for t in tags:
            ids = self.by_tag.get(t, [])[:top_k_per_tag]
            for fid in ids:
                out.append(self.by_id[fid])
        return out

    # -----------------------------
    # New: ranked retrieval
    # -----------------------------
    def find_by_tags_ranked(
        self,
        tags: Sequence[str],
        top_k_per_tag: int = 5,
        terms: Optional[Sequence[str]] = None,
        tag_priority: Optional[Mapping[str, float]] = None,
        per_tag_k: Optional[Mapping[str, int]] = None,
        dedup: bool = True,
    ) -> List[Fact]:
        """
        Ranked retrieval instead of "first K".

        Scoring signals (simple + deterministic):
          - term match in (xpath + xml + text)
          - per-tag priority boosts (e.g., derived from KG description/definition norms)
          - stable tie-breaker by original traversal order
        """
        terms_lc = [t.lower() for t in (terms or []) if t and t.strip()]
        tag_priority = tag_priority or {}
        per_tag_k = per_tag_k or {}

        out: List[Fact] = []
        seen: set[str] = set()

        for t in tags:
            ids = self.by_tag.get(t, [])
            if not ids:
                continue

            k = int(per_tag_k.get(t, top_k_per_tag))
            if k <= 0:
                continue

            scored: List[Tuple[float, int, str]] = []
            for pos, fid in enumerate(ids):
                f = self.by_id[fid]
                blob = f"{f.xpath}\n{f.text}\n{f.xml}".lower()

                score = 0.0
                # term matches: reward each matched term (cap to keep stable)
                hit = 0
                for term in terms_lc:
                    if term in blob:
                        hit += 1
                score += min(hit, 6) * 10.0

                # extra: prefer facts closer to ports/interfaces keywords
                if "PORT" in f.xpath.upper() or "PORT" in f.xml.upper():
                    score += 2.0
                if "INTERFACE" in f.xpath.upper() or "INTERFACE" in f.xml.upper():
                    score += 2.0

                # tag-level priority (from KG)
                score += float(tag_priority.get(t, 0.0))

                scored.append((score, pos, fid))

            scored.sort(key=lambda x: (-x[0], x[1]))  # high score first, stable by traversal order
            for score, pos, fid in scored[:k]:
                if dedup and fid in seen:
                    continue
                out.append(self.by_id[fid])
                if dedup:
                    seen.add(fid)

        return out

    def find_by_keyword_in_tag(self, tag: str, keyword: str, top_k: int = 5) -> List[Fact]:
        """Targeted search within one tag (e.g., SHORT-NAME) by substring match on XML/text/xpath."""
        kw = (keyword or "").strip()
        if not kw:
            return []
        kw_lc = kw.lower()
        ids = self.by_tag.get(tag, [])
        scored: List[Tuple[int, int, str]] = []
        for pos, fid in enumerate(ids):
            f = self.by_id[fid]
            blob = f"{f.xpath}\n{f.text}\n{f.xml}".lower()
            s = 1 if kw_lc in blob else 0
            if s:
                scored.append((s, pos, fid))
        scored.sort(key=lambda x: (-x[0], x[1]))
        return [self.by_id[fid] for _, _, fid in scored[: max(0, top_k)]]

    def exists(self, fact_id: str) -> bool:
        return fact_id in self.by_id

    def get(self, fact_id: str) -> Optional[Fact]:
        return self.by_id.get(fact_id)
