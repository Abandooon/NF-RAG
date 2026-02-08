from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple, Iterable, Sequence, Mapping
import hashlib
import xml.etree.ElementTree as ET
import re
# ===== replace in autovis/abox/arxml_index.py: imports line =====
from typing import Dict, List, Optional, Iterable, Any, Set, Tuple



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

    def __init__(self, root: ET.Element, max_snippet_chars: Optional[int] = None):
        self.root = root
        # None 或 <=0 表示不截断
        if max_snippet_chars is None:
            self.max_snippet_chars = None
        else:
            try:
                v = int(max_snippet_chars)
            except Exception:
                v = None
            self.max_snippet_chars = None if (v is None or v <= 0) else v

        self.by_id: Dict[str, Fact] = {}
        self.by_tag: Dict[str, List[str]] = {}

    @classmethod
    def from_file(cls, path: str, max_snippet_chars: Optional[int] = None) -> "ARXMLFactIndex":
        tree = ET.parse(path)
        return cls(tree.getroot(), max_snippet_chars=max_snippet_chars)

    def build(self, mode: str = "full", entity_cfg: Optional[dict] = None) -> None:
        """
        mode:
          - "full": 每个 XML 节点一个 Fact（原始细粒度）
          - "entity": 按“实体切分”产生 Fact（Ports按P/R/PR-PORT为单位，InternalBehavior按SWC-INTERNAL-BEHAVIOR，
                     Runnable按RUNNABLE-ENTITY及其一层容器，如DATA-SEND-POINTS等）
        """
        self.by_id.clear()
        self.by_tag.clear()

        if mode == "entity":
            self._build_entity(entity_cfg or {})
        else:
            self._build_full()

    def _build_full(self) -> None:
        for node, xpath, tag, _anc in self._walk_with_xpath(self.root):
            self._emit_fact(node, xpath, tag)

    def _build_entity(self, entity_cfg: dict) -> None:
        entity_tags, runnable_container_tags = self._extract_entity_sets(entity_cfg)

        # ✅ 新增：提取Runnable下的"叶子元素"集合（max=1且无wrapper的xml_tag）
        runnable_cfg = entity_cfg.get("runnable_entity_config") or {}
        runnable_elements = runnable_cfg.get("elements") or []
        runnable_leaf_tags = set()
        for e in runnable_elements:
            wrap = e.get("xml_wrapper_tag")
            xml_tag = e.get("xml_tag")
            mx = e.get("max", 1)
            # 叶子元素：无wrapper且max=1（如SYMBOL）
            if not wrap and xml_tag:
                try:
                    mx_i = int(mx)
                except:
                    mx_i = 1
                if mx_i == 1:
                    runnable_leaf_tags.add(str(xml_tag))

        for node, xpath, tag, ancestors in self._walk_with_xpath(self.root):
            in_runnable = ("RUNNABLE-ENTITY" in ancestors) or (tag == "RUNNABLE-ENTITY")

            # 1) 关键实体节点：直接收
            if tag in entity_tags:
                self._emit_fact(node, xpath, tag)
                continue

            # 2) Runnable 下的一层"容器级 wrapper"：收
            if in_runnable and (tag in runnable_container_tags):
                self._emit_fact(node, xpath, tag)
                continue

            # ✅ 3) 新增：Runnable下的叶子元素（无wrapper单值，如SYMBOL）
            if in_runnable and (tag in runnable_leaf_tags):
                self._emit_fact(node, xpath, tag)
                continue

    def _extract_entity_sets(self, entity_cfg: dict) -> tuple[set[str], set[str]]:
        """
        兼容 entity_cfg 为空/缺字段。
        """
        port_types = entity_cfg.get("port_types") or []
        event_types = entity_cfg.get("event_types") or []
        interface_types = (entity_cfg.get("interface_types") or {}).get("allowed_types") or []
        runnable_cfg = entity_cfg.get("runnable_entity_config") or {}
        runnable_elements = runnable_cfg.get("elements") or []

        port_tags = {x.get("name") for x in port_types if x.get("name")}
        event_tags = {x.get("name") for x in event_types if x.get("name")}
        interface_tags = {x for x in interface_types if x}

        # runnable 下“一层容器”的 tag：
        # - 优先用 xml_wrapper_tag（如 DATA-SEND-POINTS）
        # - 若 wrapper 为空但 max != 1（通常是 list 容器，如 SERVER-CALL-POINTS），则用 xml_tag
        runnable_container_tags: set[str] = set()
        for e in runnable_elements:
            wrap = e.get("xml_wrapper_tag")
            xml_tag = e.get("xml_tag")
            mx = e.get("max", 1)
            if wrap:
                runnable_container_tags.add(str(wrap))
            else:
                try:
                    mx_i = int(mx)
                except Exception:
                    mx_i = 1
                if xml_tag and mx_i != 1:
                    runnable_container_tags.add(str(xml_tag))

        # 实体级 tag 集合（你要的那套切分思想）
        entity_tags: set[str] = {
            "APPLICATION-SW-COMPONENT-TYPE",
            "SWC-INTERNAL-BEHAVIOR",
            "RUNNABLE-ENTITY",
            *port_tags,
            *event_tags,
            *interface_tags,
        }

        return entity_tags, runnable_container_tags

    def _walk_with_xpath(self, root: ET.Element):
        """
        生成 (node, xpath, tag, ancestors_tags)
        - xpath 带同名兄弟索引，保证可定位
        - tag 去 namespace（不依赖 main.py 的 _strip_ns）
        """

        def local(t: str) -> str:
            return t.split("}", 1)[-1] if t and "}" in t else t

        def rec(node: ET.Element, path: str, ancestors: list[str]):
            tag = local(node.tag)
            yield node, path, tag, ancestors

            # group children by local tag to assign [i]
            children = list(node)
            groups: dict[str, list[ET.Element]] = {}
            for ch in children:
                ct = local(ch.tag)
                groups.setdefault(ct, []).append(ch)

            for ct, nodes in groups.items():
                many = len(nodes) > 1
                for idx, ch in enumerate(nodes, start=1):
                    suffix = f"[{idx}]" if many else ""
                    yield from rec(ch, f"{path}/{ct}{suffix}", ancestors + [tag])

        root_tag = local(root.tag)
        yield from rec(root, f"/{root_tag}", [])

    def _emit_fact(self, node: ET.Element, xpath: str, tag: str) -> None:
        xml_snip = ET.tostring(node, encoding="unicode", method="xml")

        # 仅当 max_snippet_chars 为正整数时截断
        if self.max_snippet_chars is not None and len(xml_snip) > self.max_snippet_chars:
            xml_snip = xml_snip[: self.max_snippet_chars] + "..."

        fact_id = self._make_fact_id(xpath)
        f = Fact(fact_id=fact_id, tag=tag, xpath=xpath, text=xml_snip, xml=xml_snip)
        self.by_id[fact_id] = f
        self.by_tag.setdefault(tag, []).append(fact_id)

    def _make_fact_id(self, xpath: str) -> str:
        h = hashlib.sha1(xpath.encode("utf-8")).hexdigest()[:10]
        return f"F:{h}"

    def find_by_tags(self, tags: Iterable[str], top_k_per_tag: int = 5) -> List[Fact]:
        """
        top_k_per_tag:
          - >0: each tag returns at most top_k_per_tag facts (in document order)
          - <=0: return ALL facts for that tag
        """
        out: List[Fact] = []
        for t in tags:
            all_ids = self.by_tag.get(t, [])
            ids = all_ids if top_k_per_tag <= 0 else all_ids[:top_k_per_tag]
            for fid in ids:
                out.append(self.by_id[fid])
        return out

    def find_by_tags_ranked(
            self,
            tags: List[str],
            top_k_per_tag: int = 4,
            terms: Optional[List[str]] = None,
            tag_priority: Optional[Dict[str, float]] = None,
            dedup: bool = True,
    ) -> List[Fact]:
        tags = [t for t in (tags or []) if t]
        k = max(0, int(top_k_per_tag))
        terms_lc = [x.lower() for x in (terms or []) if x]
        tag_priority = tag_priority or {}

        out: List[Fact] = []
        seen = set()

        def term_hit(s: str) -> bool:
            s_lc = (s or "").lower()
            return any(t in s_lc for t in terms_lc)

        for t in tags:
            ids = self.by_tag.get(t, [])
            if not ids:
                continue

            scored: List[Tuple[float, int, str]] = []
            for pos, fid in enumerate(ids):
                f = self.by_id[fid]
                score = 0.0
                blob = f"{f.xpath}\n{f.text}\n{f.xml}"

                # term hits
                if terms_lc:
                    hit = sum(1 for term in terms_lc[:12] if term in blob.lower())
                    score += min(2.0, 0.4 * hit)

                # tag-level priority (from KG)
                score += float(tag_priority.get(t, 0.0))

                scored.append((score, pos, fid))

            scored.sort(key=lambda x: (-x[0], x[1]))
            for score, pos, fid in scored[:k]:
                if dedup and fid in seen:
                    continue
                out.append(self.by_id[fid])
                if dedup:
                    seen.add(fid)

        # -----------------------------
        # NEW: parent/child de-redundancy by xpath prefix
        # If a fact is a parent of any other selected fact and is "heavy",
        # compact it into context-only stub.
        # -----------------------------
        xpaths = [f.xpath for f in out]
        # precompute which are parents
        parent_idx = set()
        for i, fi in enumerate(xpaths):
            prefix = fi.rstrip("/") + "/"
            for j, fj in enumerate(xpaths):
                if i != j and fj.startswith(prefix):
                    parent_idx.add(i)
                    break

        compacted: List[Fact] = []
        for i, f in enumerate(out):
            if i in parent_idx:
                # "heavy" threshold: only compact when parent is large enough to cause duplication
                if len(f.xml or "") >= 1500:
                    compacted.append(self._compact_parent_fact_text(f))
                else:
                    compacted.append(f)
            else:
                compacted.append(f)

        return compacted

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

    def _compact_parent_fact_text(self, f: Fact) -> Fact:
        """
        Replace heavy parent XML with a lightweight context stub.
        This avoids duplication when children facts are also retrieved.
        No tag hard-coding: purely size- and xpath-structure-driven.
        """
        header = f"[PARENT-CONTEXT] tag={f.tag} xpath={f.xpath}\n"
        # Keep only the first few lines of XML as an anchor (works even if namespaces exist)
        xml_lines = (f.xml or "").splitlines()
        keep = "\n".join(xml_lines[:12]).strip()
        if keep:
            keep += "\n... (children omitted; see child facts for details)"
        else:
            keep = "(xml omitted; see child facts for details)"
        new_text = header + keep
        return Fact(
            fact_id=f.fact_id,
            tag=f.tag,
            xpath=f.xpath,
            text=new_text,
            xml=keep,
        )

