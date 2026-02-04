from __future__ import annotations
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple, Iterable
import hashlib
import xml.etree.ElementTree as ET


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
        # walk and assign xpath
        def walk(node: ET.Element, path: str):
            # count siblings by tag for indexing
            tag = _local(node.tag)
            # compute index among siblings
            # We'll add [i] only when needed (multiple same-tag siblings)
            yield node, path, tag
            counts = {}
            for child in list(node):
                ctag = _local(child.tag)
                counts[ctag] = counts.get(ctag, 0) + 1
                idx = counts[ctag]
                suffix = f"[{idx}]" if counts.get(ctag, 0) > 1 else ""
                child_path = f"{path}/{ctag}{suffix}"
                yield from walk(child, child_path)

        # We need accurate sibling indexing; do second pass per parent
        def walk2(node: ET.Element, path: str):
            tag = _local(node.tag)
            yield node, path, tag
            # group children by local tag
            groups: Dict[str, List[ET.Element]] = {}
            for ch in list(node):
                groups.setdefault(_local(ch.tag), []).append(ch)
            for ctag, nodes in groups.items():
                for i, ch in enumerate(nodes, start=1):
                    suffix = f"[{i}]" if len(nodes) > 1 else ""
                    yield from walk2(ch, f"{path}/{ctag}{suffix}")

        for node, xpath, tag in walk2(self.root, f"/{_local(self.root.tag)}"):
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
        out: List[Fact] = []
        for t in tags:
            ids = self.by_tag.get(t, [])[:top_k_per_tag]
            for fid in ids:
                out.append(self.by_id[fid])
        return out

    def exists(self, fact_id: str) -> bool:
        return fact_id in self.by_id

    def get(self, fact_id: str) -> Optional[Fact]:
        return self.by_id.get(fact_id)
