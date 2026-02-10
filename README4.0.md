# AutoVis: Evidence-Grounded AUTOSAR Engineering Audit System

> 面向 AUTOSAR ARXML 的工程问答/审计框架，基于**双证据引用**（ABox Facts + TBox/K Norms）和**混合检索**（知识图谱拓扑 + 向量语义），实现可追溯、可审计的工程分析。

---

## 📋 目录

- [系统概述](#系统概述)
- [项目结构](#项目结构)
- [核心架构](#核心架构)
- [快速开始](#快速开始)
- [配置详解](#配置详解)
- [核心模块](#核心模块)
- [运行模式](#运行模式)
- [实验评测](#实验评测)
- [开发指南](#开发指南)

---

## 系统概述

### 能做什么？

| 应用场景 | 示例问题 |
|---------|----------|
| **组件设计分析** | "ASW_COM组件的设计是什么样的？它提供了哪些接口、事件和运行实体？" |
| **引用关系追踪** | "AUTOSAR-VARIABLE-IREF 的 PORT-PROTOTYPE-REF 指向哪个端口实例？" |
| **元模型语义解释** | "VARIABLE-ACCESS 标签的作用是什么？它在运行时行为中扮演什么角色？" |
| **合规性审计** | "所有端口命名是否符合AUTOSAR命名规范（驼峰命名法且不超过32字符）？" |

### 核心特性

```
┌─────────────────────────────────────────────────────────┐
│ 1. 双证据引用 (Dual-Citation)                          │
│    - ABox: ARXML 事实 (fact_id, xpath, xml)            │
│    - TBox+K: 元模型定义 + 约束 (norm_id, expression)   │
│                                                         │
│ 2. 混合检索 (Hybrid Retrieval)                         │
│    - 结构过滤: KG 拓扑确保"法律范围"正确                │
│    - 向量重排: Embedding 确保"语义意图"匹配             │
│                                                         │
│ 3. 可审计输出 (Auditable Claims)                       │
│    - 逐条 Claim 结构化输出                              │
│    - 引用存在性/支持性自动校验                          │
└─────────────────────────────────────────────────────────┘
```

---

## 项目结构

```
autovis/
├── abox/
│   └── arxml_index.py           # FactBank构建器（支持实体聚合）
├── kg/
│   └── neo4j_connector.py       # Neo4j KG接口（带距离查询）
├── linking/
│   └── meta_model_linker.py     # 概念对齐（词法检索）
├── norms/
│   ├── canonicalize.py          # Norm检索核心（baseline/hybrid）
│   └── perturb.py               # 扰动实验支持
├── generation/
│   ├── models.py                # Pydantic数据模型
│   └── claim_generator.py       # LLM规划器+生成器
├── validation/
│   └── validator.py             # 引用校验器
├── experiments/
│   ├── dataset.py               # 数据集定义
│   ├── metrics.py               # M1~M4指标
│   └── runner.py                # 批量实验入口
├── extraction/                  # （可选）结构化抽取
│   ├── schema_builder.py
│   └── llm_agent.py
├── config.py                    # 配置加载器
├── pipeline_audit.py            # 端到端管线
└── main.py                      # 单问题审计入口

config/config.yaml               # 主配置文件
datasets/*.jsonl                 # 实验数据集
data/
├── input_arxml/                 # ARXML输入
├── output_json/prompts/         # LLM调用记录
└── embeddings/                  # 向量缓存
runs/                            # 实验结果
```

---

## 核心架构

### 端到端流程

```
User Question
     ↓
┌────────────────────────────────┐
│ Stage-1: Query Planner         │
│  • profile (检索意图)           │
│  • focus_tags (实体类型)        │
│  • terms (关键词)               │
│  • topk_norms (约束数量)        │
└──────┬──────────────────┬──────┘
       ↓                  ↓
┌──────────────┐   ┌──────────────────────────┐
│ Fact Retrieval│   │ Norm Retrieval (核心)    │
│ (FactBank)    │   ├──────────────────────────┤
│               │   │ 1. 结构过滤              │
│ ARXML解析     │   │    Cypher查询            │
│ ↓             │   │    返回(constraint,dist) │
│ 实体聚合      │   │                          │
│ ↓             │   │ 2. 向量重排              │
│ Tag检索       │   │    Embed(query)          │
│ ↓             │   │    Embed(constraints)    │
│ 优先级排序    │   │    CosineSimilarity      │
│               │   │                          │
│               │   │ 3. 混合评分              │
│               │   │    0.4×Sim +             │
│               │   │    0.4×(1-Dist) +        │
│               │   │    0.2×Type              │
└──────┬────────┘   └──────┬───────────────────┘
       └────────┬───────────┘
                ↓
┌────────────────────────────────┐
│ Stage-2: Claim Generator       │
│  • Answer (自然语言总结)        │
│  • Claims (结构化断言)          │
│    - text                      │
│    - fact_refs (ABox引用)      │
│    - norm_refs (TBox+K引用)    │
└──────────┬─────────────────────┘
           ↓
┌────────────────────────────────┐
│ Citation Validator             │
│  • Existence: ID是否存在？     │
│  • Support: 内容是否支持？     │
└────────────────────────────────┘
```

### 混合检索详解

**问题**：如何从50+候选约束中找到最相关的10条？

**解决方案**：三维评分机制

```python
# 1. 结构距离评分 (Topology-Aware)
dist_score = 1.0 - distance × 0.25
# dist=0 (自身约束): 1.0
# dist=1 (父类约束): 0.75
# dist=2 (祖父类约束): 0.5

# 2. 向量语义评分 (Semantic Matching)
vector_sim = cosine_similarity(query_emb, constraint_emb)
# 例: "naming rules" 与 "Identifier uniqueness" → 0.82

# 3. 类型优先级 (Type Bonus)
type_priority = TYPE_MAP[constraint_type]
# Definition: 1.0 (元模型描述)
# Rule: 0.8 (业务规则)
# Cardinality: 0.7 (数量约束)

# 最终评分
final_score = w_sim·vector_sim + w_dist·dist_score + w_type·type_priority + relevance_bonus
其中：

dist_score = max(0, 1 - dist·distance_penalty)（距离越近得分越高）

type_priority 来自类型优先级（Definition/Rule/…）

relevance_bonus 为“类相关性奖励”（当 norm 的 scope/class 与检索焦点更匹配时加分）；此外对 dist==0 且 Definition 还有额外 boost。
```

---

## 快速开始

### 环境准备

```bash
# 1. 创建环境
conda create -n autovis python=3.10
conda activate autovis

# 2. 安装依赖
pip install openai neo4j pydantic pyyaml

# 3. 设置环境变量（推荐）
export LLM_API_KEY="your-api-key"
export NEO4J_PASSWORD="your-password"

注：Embedding 配置优先从 config.yaml 的 retrieval.vector 读取（key/url/model）；也支持环境变量：

EMBEDDING_API_KEY（或配置里的 retrieval.vector.key）

EMBEDDING_BASE_URL（或配置里的 retrieval.vector.url）
LLM_API_KEY 用于生成模型调用（与 embedding key 可不同）。
模型可用text-embedding-3-large。
```

### 第一次运行

```bash
# 1. 准备ARXML文件
cp your_component.arxml data/input_arxml/

# 2. 运行单问题审计
python main.py

# 3. 查看输出
cat data/output_json/prompts/*_stage2_explain_structured.json
```

### 运行实验套件

推荐两种运行方式：

PyCharm 一键运行：直接右键运行 runner.py（不带参数）。会进入 PyCharm Direct Mode，默认使用 datasets/minimal_test.jsonl，输出到 runs/。

命令行运行：
python runner.py --dataset datasets/minimal_test.jsonl --out_dir runs --support_mode llm_judge

---

## 配置详解

### 配置参数说明

#### 检索策略

| 参数 | 说明 | 值域 |
|------|------|------|
| `strategy` | 检索模式 | `baseline` (纯结构) / `hybrid` (结构+向量) |
| `max_inheritance_hops` | 继承层次限制 | `3` (推荐) |
| `distance_penalty_per_hop` | 距离衰减率 | `0.25` (每层-25%) |

#### 向量配置（hybrid模式）

| 参数 | 说明 | 推荐值 |
|------|------|--------|
| `model` | Embedding模型 | `text-embedding-3-small` |
| `cache_enabled` | 启用缓存 | `true` |
| `cache_dir` | 缓存路径 | `data/embeddings` |

#### 权重配置

| 参数 | 说明 | 默认值 |
|------|------|--------|
| `vector_sim` | 语义相似度权重 | `0.4` |
| `structure_dist` | 结构距离权重 | `0.4` |
| `type_bonus` | 类型优先级权重 | `0.2` |

---

## 核心模块

### arxml_index.py - FactBank构建器

**职责**：解析ARXML → 构建事实索引

**关键方法**：

```python
class ARXMLFactIndex:
    def build(self, mode: str = "full", entity_cfg: dict = None):
        """
        mode="entity": 实体聚合（推荐）
          - 将RUNNABLE-ENTITY及其子节点作为整体
          - 避免VARIABLE-ACCESS等碎片化
        
        mode="full": 节点级切分（调试用）
          - 每个XML节点一个Fact
        """
    
    def find_by_tags_ranked(
        self,
        tags: List[str],
        top_k_per_tag: int,
        terms: List[str],
        tag_priority: Dict[str, float]
    ) -> List[Fact]:
        """
        智能检索：
        1. Tag过滤
        2. 关键词打分
        3. 优先级排序
        4. 父子去重
        """
```

**实体聚合示例**：

```python
# entity模式下的输出
Fact {
  fact_id: "F:abc123",
  tag: "RUNNABLE-ENTITY",
  xpath: "/AUTOSAR/.../RUNNABLE-ENTITY[1]",
  xml: """
    <RUNNABLE-ENTITY>
      <SHORT-NAME>Run_1</SHORT-NAME>
      <DATA-SEND-POINTS>
        <VARIABLE-ACCESS>...</VARIABLE-ACCESS>
      </DATA-SEND-POINTS>
      ...
    </RUNNABLE-ENTITY>
  """
}
# LLM看到完整的业务逻辑，不会丢失上下文
```

---

### neo4j_connector.py - KG查询接口

**关键方法**：

```python
class MetaModelConnector:
    def get_constraints_with_distance(
        self,
        class_tags: List[str],
        max_hops: int = 3
    ) -> List[Tuple[Dict, int]]:
        """
        带距离的约束查询
        
        Cypher:
        MATCH (target:Class {xml_tag: $tag})
        MATCH path = (target)-[:SUBCLASS_OF*0..3]->(ancestor)
        MATCH (norm)-[:CONSTRAINS]->(ancestor)
        RETURN norm, length(path) AS dist
        
        返回: [(constraint_dict, distance), ...]
        """
```

**距离语义**：

| Distance | 含义 | 示例 |
|----------|------|------|
| 0 | 自身约束 | `P-PORT-PROTOTYPE` 的命名规则 |
| 1 | 直接父类约束 | `PORT-PROTOTYPE` 的通用约束 |
| 2 | 祖父类约束 | `IDENTIFIABLE` 的标识符规则 |
| ≥3 | 远亲约束 | 通常过滤掉 |

---

### canonicalize.py - 检索策略核心

**两种模式实现**：

#### Baseline模式

```python
def select_and_canonicalize_norms(
    kg, class_tags, plan, query=None, config=None
):
    if config['retrieval']['strategy'] == 'baseline':
        # 1. 循环查询
        for tag in class_tags:
            constraints = kg.get_constraints_for_class(tag)
        
        # 2. 去重
        unique = deduplicate(constraints)
        
        # 3. 类型排序
        norms.sort(key=lambda n: TYPE_ORDER[n.type])
        
        return norms[:topk]
```

#### Hybrid模式（推荐）

```python
def select_and_canonicalize_norms(...):
    if config['retrieval']['strategy'] == 'hybrid':
        # 1. 结构过滤
        candidates = kg.get_constraints_with_distance(
            class_tags, max_hops=3
        )  # [(constraint, dist), ...]
        
        # 2. 向量化
        embedder = OpenAIEmbedder(cache_dir="data/embeddings")
        query_emb = embedder.embed(query)
        cons_embs = embedder.embed_batch([c['expression'] for c,_ in candidates])
        
        # 3. 计算相似度
        sims = [cosine_sim(query_emb, c_emb) for c_emb in cons_embs]
        
        # 4. 混合评分
        for (constraint, dist), sim in zip(candidates, sims):
            dist_score = 1.0 - dist * 0.25
            type_priority = TYPE_PRIORITIES[constraint['type']]
            
            # 超级加成：自身Definition
            if dist == 0 and constraint['type'] == 'Definition':
                type_priority *= 1.5
            
            final_score = (
                0.4 * sim +
                0.4 * dist_score +
                0.2 * type_priority
            )
        
        # 5. Top-K
        return sorted(scored, key=lambda x: x[3], reverse=True)[:topk]
```

---

### claim_generator.py - LLM生成器

**两阶段设计**：

```python
class QueryPlanner:
    def plan(self, question, available_tags) -> QueryPlan:
        """Stage-1: 生成检索计划"""
        return QueryPlan(
            profile="compliance_check",
            focus_tags=["P-PORT-PROTOTYPE"],
            terms=["naming", "rules"],
            topk_norms=10
        )

class ClaimGenerator:
    def generate(self, question, facts, norms) -> AnswerBundle:
        """Stage-2: 生成答案+Claims"""
        return AnswerBundle(
            answer="...",
            claims=[
                Claim(
                    text="Port naming follows camelCase.",
                    fact_refs=["F:abc"],
                    norm_refs=["autosar:4.3.0/constr/..."]
                )
            ]
        )
```

**IDX引用机制**：

```python
# LLM看到的格式（简化版）
{
  "FactBank": [
    {"fact_id": "F:abc", "xml": "..."},  # Index 0
    {"fact_id": "F:def", "xml": "..."}   # Index 1
  ],
  "claims": [
    {
      "text": "...",
      "fact_ref_idx": [0, 1],  # 索引引用
      "norm_ref_idx": [0]
    }
  ]
}

# 后处理转换为ID
claim.fact_refs = ["F:abc", "F:def"]
claim.norm_refs = ["autosar:4.3.0/constr/..."]
```

---

### validator.py - 引用校验器

**两阶段校验**：

```python
class CitationValidator:
    def validate(self, answer, fact_index, norm_index):
        # 阶段1: Existence Check
        for claim in answer.claims:
            for fid in claim.fact_refs:
                if fid not in fact_index:
                    report.add_error(f"Invalid fact_ref: {fid}")
        
        # 阶段2: Support Check (LLM Judge)
        for claim in answer.claims:
            for fid in claim.fact_refs:
                fact = fact_index[fid]
                if not self._check_support(claim.text, fact.xml):
                    report.add_warning(f"Weak support: {fid}")
```

---

## 运行模式

### 单问题审计（main.py）

```bash
python main.py
```

**输出示例**：

```
>>> [AutoVis] Mode=audit
   [Q] ASW_COM组件的设计是什么样的？

>>> [Step 1] Building FactBank...
   [FactBank] Mode: entity
   [FactBank] Facts: 142 (from 8 entity types)

>>> [Step 2] Query Planning...
   [Plan] profile: open_search
   [Plan] focus_tags: ['P-PORT-PROTOTYPE', 'RUNNABLE-ENTITY']

>>> [Step 3] Retrieving Facts...
   [Facts] Retrieved 28 facts

>>> [Step 4] Retrieving Norms...
   [Norms] Strategy: hybrid
   [Norms] Candidates: 67
   [Norms] Vector reranking... Done
   [Norms] Top-10 selected

>>> [Step 5] Generating Answer...

============================================================
Decision: compliant

Answer:
ASW_COM定义了3个P-PORT和2个R-PORT，提供了
SENDER-RECEIVER-INTERFACE接口，包含5个TIMING-EVENT
和8个RUNNABLE-ENTITY。

Claims:
1. [fact] Component has 3 P-PORTs
   fact_refs: ['F:abc123', 'F:def456', 'F:ghi789']
   norm_refs: ['autosar:4.3.0/constr/SWCT_001']

2. [norm] Port naming follows AUTOSAR convention
   fact_refs: ['F:abc123']
   norm_refs: ['autosar:4.3.0/meta:def:P-PORT-PROTOTYPE']
============================================================
```

---

### 批量实验（runner.py）

```bash
python -m autovis.experiments.runner \
  --dataset datasets/example_suite.jsonl \
  --out_dir runs
```

**输出**：`runs/results_20240208_143022.json`

```json
{
  "system": "hybrid",
  "case_id": "case_001",
  "decision": "compliant",
  "metrics": {
    "M1_alignment_f1": 0.85,
    "M2_compliance_acc": 1.0,
    "M3_fact_citation_precision": 0.95,
    "M3_norm_citation_precision": 0.90,
    "M4_psf": 0.88
  }
}
```

---

## 实验评测

### 评测指标

| 指标 | 计算方法 | 含义 |
|------|----------|------|
| **M1** | F1(predicted_concepts, gold_alignment) | 元模型对齐准确率 |
| **M2** | EM(predicted_decision, gold_decision) | 合规性判断准确率 |
| **M3** | Support / Total_Citations | 引用支持性精度 |
| **M4** | 综合评分 | 扰动敏感度（防刷分） |

M4 PSF（Perturbation-based Semantic Faithfulness）：在对 Definition/Constraint 做语义扰动后，系统需要同时满足：
(i) 结论变化方向与扰动方向一致；
(ii) norm 引用应“跟随”被编辑的规范（引用到新的/对应的 norm）；
(iii) fact 引用应尽量稳定，除非逻辑上必须变化。
### 数据集格式

```jsonl
{
  "case_id": "case_001",
  "question": "ASW_COM的端口设计是什么？",
  "arxml_path": "data/input_arxml/ASW_COM.arxml",
  "gold_alignment": ["P-PORT-PROTOTYPE", "R-PORT-PROTOTYPE"],
  "gold_decision": "compliant",
  "perturbation": {
    "kind": "D-Flip",
    "norm_id": "autosar:4.3.0/constr/SWCT_001",
    "expected_direction": {"decision_flip": ["compliant", "non_compliant"]}
  }
}
```

---

## 开发指南

### 调试技巧

#### Norm检索不准确

**症状**：无关约束排在前面

**解决**：

1. 查看 `data/output_json/prompts/norm_retrieval_debug.json`
2. 检查评分：
   ```json
   {
     "rank": 1,
     "constraint_id": "...",
     "distance": 2,           // 太远？
     "vector_similarity": 0.3, // 太低？
     "final_score": 0.45
   }
   ```
3. 调整权重：
   ```yaml
   retrieval:
     weights:
       vector_sim: 0.5  # 提升语义权重
       structure_dist: 0.3
   ```

#### 向量化太慢

**优化**：

```yaml
retrieval:
  vector:
    cache_enabled: true  # 确保开启缓存
```

**首次运行**：慢（需embed 50+约束）  
**后续运行**：快（缓存命中）

---

### 扩展新问答类型

**示例**：添加"数据流追踪"支持

1. **定义实体**（config.yaml）：
   ```yaml
   entity:
     dataflow_types:
       - name: "DATA-ELEMENT-REF"
   ```

2. **扩展Profile**（models.py）：
   ```python
   QueryProfile = Literal[
       "explain",
       "compliance_check",
       "dataflow_tracing",  # 新增
       "open_search"
   ]
   ```

3. **测试**：
   ```yaml
   run:
     question: "DATA-ELEMENT-REF的传递路径是什么？"
   ```

---

## 性能优化

| 优化点 | 方法 | 效果 |
|--------|------|------|
| FactBank构建 | 使用`lxml`替代`xml.etree` | 2s → 0.5s |
| Norm检索 | Neo4j索引 | 0.5s → 0.2s |
| 向量化 | Embedding缓存 | 3s → 0.3s (缓存命中) |

**Neo4j索引**：

```cypher
CREATE INDEX idx_class_xml_tag FOR (c:Class) ON (c.xml_tag);
CREATE INDEX idx_constraint_type FOR (n:Constraint) ON (n.constraint_type);
```
