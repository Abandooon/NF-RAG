# README 3.0 — AutoVis: Structure-Constrained & Vector-Enhanced Engineering Audit

> **Version 3.0 Changes**: 引入了 **Context-Aware Fact Aggregation**（上下文感知的事实聚合）与 **Hybrid Retrieval**（混合检索策略）。解决了实体的过度切分问题，并将 Knowledge Graph 的拓扑结构与 Vector Embedding 的语义能力结合，实现了“找得准（Scope）”且“懂语义（Relevance）”的工程审计。

---

## 0. 核心价值：为什么需要 v3.0？

v2.0 存在“事实切太碎、规则找不准、定义满天飞”的问题。v3.0 通过以下机制解决：

1. **完整性 (Integrity)**: 不再把 XML 切成碎片。`Runnable` 包含其所有 `Access Points`，并注入父级上下文，LLM 看到的是完整的业务逻辑。
2. **拓扑感知 (Topology-Aware)**: 检索约束时，区分“亲儿子”（自身约束）和“远房亲戚”（父类约束）。
3. **混合检索 (Hybrid RAG)**:
* **Structure Filter**: 用 KG 确保“法律范围”正确（不引用隔壁组件的规则）。
* **Vector Rerank**: 用 Embedding 确保“语义意图”匹配（用户问“命名”时，命名规则自动排到前面）。



---

## 1. 架构升级概览

### 1.1 FactBank v3.0 (Context-Injected Aggregation)

* **No Truncation**: 移除 `max_snippet_chars` 限制，确保代码逻辑完整。
* **Entity Aggregation**: 停止独立提取微小节点（如 `VARIABLE-ACCESS`），将其聚合在父实体（如 `RUNNABLE-ENTITY`）中。
* **Context Injection**: 在 XML 事实块中自动注入注释，标记归属路径。
* *Example*: `<VARIABLE-ACCESS>...</...>`



### 1.2 NormBank v3.0 (Hybrid Retrieval Pipeline)

检索不再是一次简单的 Cypher 查询，而是一个 **Filter-then-Rerank** 流水线：

1. **Graph Traversal (Filter)**: 沿 `SUBCLASS_OF` 向上查找，圈定所有**合法**的约束候选集（Candidates）。
2. **Distance Calculation**: 计算约束距离当前实体的跳数（Hops）。
3. **Vector Reranking**: 计算 User Query 与 Candidate Constraints 的语义相似度。
4. **Final Scoring**: 综合 `SimScore` (语义) + `DistPenalty` (距离) + `TypeBonus` (类型) 输出 Top-K。

---

## 2. 详细处理流程

### Step 1: Fact Extraction (FactBank)

**修改点 (`arxml_index.py`, `config.yaml`):**

* **配置变更**: 在 `config.yaml` 中移除 `VARIABLE-ACCESS` 作为独立入口，只保留 `RUNNABLE-ENTITY`。
* **逻辑变更**:
* 遍历 ARXML 时，对大颗粒实体（Entity）保留完整 XML 树。
* 在生成 `Fact` 对象时，注入 `parent_xpath` 信息。



```python
# 伪代码逻辑
fact.xml = f"\n{original_xml_content}"
# 结果：LLM 既能看到细节，又不会迷失上下文。

```

### Step 2: Constraint Retrieval (NormBank Logic)

**修改点 (`neo4j_connector.py`, `canonicalize.py`):**

不再盲目拉取 Class 的所有约束，而是基于 **Path Distance**。

* **Cypher 查询升级**:
```cypher
MATCH (target:Class {xml_tag: $tag})
MATCH path = (target)-[:SUBCLASS_OF*0..3]->(ancestor)
MATCH (norm)-[:CONSTRAINS]->(ancestor)
RETURN norm, length(path) as dist  // 关键：返回距离

```



### Step 3: Hybrid Reranking (The "Secret Sauce")

**修改点 (`canonicalize.py` / `main.py`):**

系统获取到 50+ 条候选约束后，执行内存级重排：

* ****: 用户问题 "Naming" 与 约束文本 "Identifier uniqueness" 的向量相似度。
* ****: 0 (直接约束) 得分最高，父类约束逐级衰减。
* ****:
* `Definition` (meta-description): **Top Priority** (if dist=0).
* `Rule` (existence/cardinality): **High Priority**.



---

## 3. 配置指南 (`config.yaml`)

为了适配 v3.0，请更新配置文件：

```yaml
extraction:
  # 1. 关闭截断
  max_snippet_chars: null 
  
  # 2. 实体聚合策略
  entities:
    # 保留全景视图
    - RUNNABLE-ENTITY
    - SWC-INTERNAL-BEHAVIOR
    # 移除微小碎片 (VARIABLE-ACCESS, DATA-SEND-POINTS 等由父级包含)
    # - VARIABLE-ACCESS  <-- REMOVED

retrieval:
  # 3. 混合检索参数
  strategy: "hybrid" # options: structural_only, hybrid
  weights:
    vector_sim: 0.4    # 语义权重
    structure_dist: 0.4 # 结构权重
    type_bonus: 0.2     # 类型权重

```

---

## 4. 输出示例 (Auditable Claims)

得益于混合检索，Claims 现在既精准又相关：

```json
{
  "text": "The Runnable 'Run_1' explicitly accesses 'PPort_A', which complies with the naming convention defined for SymbolProps.",
  "fact_refs": [2],  // 指向完整的 RUNNABLE-ENTITY (FactBank)
  "norm_refs": [0]   // 指向经过向量重排后置顶的 Naming Constraint (NormBank)
}

```

*注意：LLM 依然只看到 JSON 列表，不需要知道向量化的存在。*

---

## 5. 实验与消融 (For Paper)

在论文或测试报告中，按照以下路径验证 v3.0 的有效性：

| 实验变体 (Variant) | 配置 (Config) | 预期现象 |
| --- | --- | --- |
| **Baseline (v2.0)** | Structure Only + Over-slicing | Recall 低（漏掉关键词不匹配的约束）；Context 丢失（Fact 太碎）。 |
| **Ablation A** | Structure Only + Aggregated Facts | Context 恢复，Claim 准确率提升；但仍无法处理语义鸿沟（Keyword mismatch）。 |
| **Ours (v3.0)** | **Hybrid Retrieval + Aggregated Facts** | **Best Performance**. 既不引用无关父类（Scope 准），又能抓取隐性语义规则（Recall 高）。 |

---

## 6. 开发者指引

### 6.1 如何调试 "找不准"？

1. 检查 `stage1_query_plan`，确认 planner 是否选对了 `focus_tags`。
2. 检查 `stage2_explain` 中的 `NormBank`。
* 如果全是 `dist > 1` 的父类约束 -> 调大 `structure_dist` 权重。
* 如果相关的约束没排在前面 -> 调大 `vector_sim` 权重。



### 6.2 如何引入 Vector DB？

目前方案使用内存级计算（NumPy/Faiss），因为候选集通常 <100 条。若约束量级超过 10k，建议在 `neo4j_connector.py` 写入时将 Embedding 存入 Neo4j 节点属性，查询时直接利用 Neo4j 的 Vector Index。