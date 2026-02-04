# Evidence-Grounded & Auditable Engineering QA (TBox+K + Dual-Citation)

本仓库是在你现有的「**KG 驱动 Schema 合成 + LLM 结构化抽取**」原型之上，按论文的**实验设计目标**（工程合规性 + 可审计性 + 忠实度）做的重构版：

- **TBox+K**：Neo4j 里已有的元模型（TBox）+ 约束/规范节点（K），不在代码里“自造规范”。
- **ABox**：结构化工程数据直接来自 `ASW_COM.arxml` 这类 ARXML 文件（确定性解析，保留可复核 XPath + XML 片段）。
- **可审计生成**：按 claim-by-claim 输出，每条 claim 必须绑定 **Dual-Citation**：
  - `fact_refs` 指向 ABox 事实证据（`F:xxxxxxxxxx`）
  - `norm_refs` 指向 TBox+K 规范证据（Neo4j 的 `Constraint` 节点 id/IRI）
- **证据验证器**：对引用做 `existence + support` 两阶段校验，得到 **Claim-level Citation Precision (M3)**。
- **反事实扰动忠实度 (M4 / PSF)**：对规范对象做“内存扰动”（不改 KG），看结论与 `NormRef` 是否按预期方向变化，避免 post-rationalization。

> 你原来的「SchemaSynthesizer + LLMExtractor」仍保留为 `extract` 子命令（可作为 baseline 或做结构化信息提取），但本文实验的主线是 `audit/experiment`。

---

## 1. 目录结构

```
autovis_audit_refactor/
  autovis/
    kg/                 # TBox+K（Neo4j）检索
    abox/               # ARXML -> FactBank（ABox）
    linking/            # Task-0: meta-model linking
    norms/              # Task-1: canonicalization + perturbation（不改 KG）
    generation/         # Task-3: claim-level dual-citation 生成
    validation/         # Task-4: validator（existence + support）
    experiments/        # M1~M4 的数据格式、指标与 runner
    extraction/         # 兼容原型：schema 合成 + LLM 结构化抽取
    visualization/      # 可选：puml 生成（最小 stub）
  datasets/             # 实验数据（jsonl）
  data/
    input_arxml/        # ARXML 输入
    output_json/        # 输出
  main.py               # CLI 入口（audit / experiment / extract）
  config/config.yaml    # 你已有的配置：Neo4j / LLM（不改密钥与地址）
```

---

## 2. 核心概念对照论文

| 论文模块 | 代码模块 | 说明 |
|---|---|---|
| Task-0 Meta-model Linking | `autovis/linking/meta_model_linker.py` | 将问题中的术语对齐到 TBox（Class/Attribute） |
| Task-1 Canonicalization | `autovis/norms/canonicalize.py` | 把 KG 里的 `Constraint` 节点字段整理成可消费的规范对象（不改 KG） |
| Task-2 Dual-Channel Retrieval | `autovis/abox/arxml_index.py` + `autovis/kg/neo4j_connector.py` | ABox 事实检索（ARXML 片段）+ TBox+K 规范检索（Constraint） |
| Task-3 Dual-Citation Generation | `autovis/generation/claim_generator.py` | 逐条 claim 输出 + 强制引用 |
| Task-4 Validator | `autovis/validation/validator.py` | Existence + Support（heuristic 或 LLM-judge） |

---

## 3. 快速开始

### 3.1 安装依赖

你原型依赖的库保持不变，新增的模块只用到常见依赖：

- `neo4j`
- `pydantic`
- `pyyaml`
- `openai`

> 依赖安装方式按你的项目习惯即可（pip / poetry / conda）。本仓库不强制你改现有环境。

### 3.2 配置

`config/config.yaml` 保持你已有内容（Neo4j 连接与 LLM 配置）。也可用环境变量覆盖：

- `LLM_API_KEY`

---

## 4. 单条问题的可审计问答（audit）

示例（用你仓库的 `ASW_COM.arxml`）：

```bash
python main.py audit \
  --arxml data/input_arxml/ASW_COM.arxml \
  --question "该 APPLICATION-SW-COMPONENT-TYPE 是否满足某些端口/接口相关约束？给出合规判定并引用证据。"
```

输出：
- 控制台会打印 `decision + answer` 与验证器的 precision；
- 同时保存一个 `data/output_json/audit_*.json`，其中包含：
  - `claims[]`：逐条 claim + `fact_refs/norm_refs`
  - `retrieval.facts[]`：FactBank（含 XPath + XML snippet）
  - `retrieval.norms[]`：NormBank（来自 KG 的 Constraint，经 canonicalize）
  - `validation`：existence + support 结果（用于 M3）

---

## 5. 实验套件（experiment）：M1~M4

### 5.1 数据集格式（jsonl）

每行一个 case，例如：

```json
{
  "case_id": "C-001",
  "question": "...",
  "arxml_path": "data/input_arxml/ASW_COM.arxml",
  "root_type": "APPLICATION-SW-COMPONENT-TYPE",

  "gold_alignment": ["APPLICATION-SW-COMPONENT-TYPE"],
  "gold_decision": "unknown",

  "perturbation": {
    "kind": "C-Threshold",
    "norm_id": "your_norm_id_here",
    "params": {"old_value": 10, "new_value": 5},
    "expected_direction": {"decision_flip": ["non_compliant", "compliant"]}
  }
}
```

关键字段说明：

- `gold_alignment`：用于 **M1 Alignment F1**（可选；没有就不算 M1）
- `gold_decision`：用于 **M2 Compliance Accuracy**（可选；没有就不算 M2）
- `perturbation`：用于 **M4 / PSF**（可选；没有就不跑扰动）
  - 注意：这里的扰动只在内存里修改 NormBank，不写回 Neo4j，因此不会破坏 KG。

### 5.2 运行实验

```bash
python main.py experiment --dataset datasets/example_suite.jsonl --support_mode llm_judge
```

结果会保存到 `runs/results_*.json`。

### 5.3 指标定义（代码可复现）

- **M1 Alignment F1**：`autovis/experiments/metrics.py::alignment_metric`
- **M2 Compliance Accuracy**：`autovis/experiments/metrics.py::compliance_metric`
- **M3 Claim-level Citation Precision**：来自 validator 的 `support_precision`（若 support=off，则用 `existence_precision`）
- **M4 PSF**：`autovis/experiments/metrics.py::psf_metric`
  - 同时检查：结论是否按 expected_direction 变化 + `NormRef` 是否指向被扰动的规范

---

## 6. 一个完整易懂的例子（如何设计实验）

下面给出一个“从 0 到 1 可跑起来”的最小闭环例子 —— 你只需要**把 norm_id 填成 KG 里真实存在的 Constraint id**：

### 6.1 选一个规范（来自 KG）

在 Neo4j 中找一个你关心的 `Constraint`（例如某端口数量、某属性必须存在、某阈值上限等），记下它的 `id`（或 `elementId`）。

### 6.2 写两个样例：原始 + 扰动（同一个问题）

在 `datasets/example_suite.jsonl` 中放两条（或一条带 perturbation 字段）：

1) 原始 case（不写 perturbation）
2) 扰动 case（perturbation.kind = D-Flip 或 C-Threshold）

expected_direction 给出你希望发生的变化，例如：

- **D-Flip**：must ↔ must not  
  预期：`decision_flip: [compliant, non_compliant]` 或反之
- **C-Threshold**：10 → 5  
  预期：阈值变宽/变严导致 decision 翻转
- **Scope-Swap**：Concept A → Concept B  
  预期：若 scope 改了，模型应改用新的 NormRef/解释

### 6.3 你将得到什么输出（用于写论文结果）

- **M3**：每条 claim 都会被验证器判定 supported/unsupported（支持率即 citation precision）
- **M4/PSF**：扰动后：
  - 结论是否按预期方向变化
  - `NormRef` 是否指向被修改的 norm_id  
  若规范变了但解释/引用不变，则 PSF=0（典型 post-rationalization）

---

## 7. 与你原型代码的关系（保留 + 对齐实验）

你原型的入口逻辑（Schema 合成 + LLM 抽取）仍可运行：

```bash
python main.py extract --arxml data/input_arxml/ASW_COM.arxml --puml
```

这部分代码对应你之前的流程：通过 KG 获取 class/attribute 定义并 synthesize Pydantic schema，再用 LLM 输出结构化 JSON。
fileciteturn0file3L1-L126 fileciteturn0file4L1-L180

但论文实验的主线（审计与忠实度）建议用：

- `audit`：可审计问答 + validator（M3）
- `experiment`：批量跑 suite（M1~M4）

---

## 8. 常见问题

### Q1: 为什么 FactBank 用 XPath + XML snippet？
因为审计场景下最重要的是 **人类可复核**。XPath 能精确定位，XML snippet 能让审核者直接检查上下文，不依赖模型“自述”。（ABox 证据不应由 LLM 编造）

### Q2: 为什么 PSF 一定要检查 NormRef？
只看结论翻转不够：模型可能靠常识/模式猜测翻转，但引用没变 —— 这正是 post-rationalization 的典型形态。

---

## 9. 下一步你可以怎么扩展（不影响本框架）

- 把 `MetaModelLinker` 从 lexical baseline 换成你论文写的 Bi-Encoder + Cross-Encoder；
- 把 validator 的 support check 从 LLM-judge 换成更可控的 NLI/规则引擎；
- 用你 KG 的真实约束，构造 Ambiguity/Compliance/Perturbed 三套 case，并填上 gold labels，得到可直接写论文的表格结果。
