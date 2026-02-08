# README 2.0 — AutoVis：Evidence‑Grounded & Auditable Engineering QA（AUTOSAR ARXML × TBox+K × Dual‑Citation）

> 面向 AUTOSAR ARXML 的工程问答/审计框架：把“回答”拆成**可复核的 Claims**，并对每条 Claim 给出**双证据引用**（ABox Facts + TBox/K Norms），最后再做“引用存在性/支持性校验”，保证输出可追溯、可审计。

---

## 0. 你能用它做什么？

- **组件/接口设计问答**：例如“某个 SWC 的 ports 设计是什么？提供/需要哪些接口？”
- **引用关系追踪**：例如“某个 `AUTOSAR-VARIABLE-IREF` 的 `PORT-PROTOTYPE-REF` 指向哪个端口？”
- **语义解释/规范依据**：例如“`VARIABLE-ACCESS` 在 runnable 行为里的意义是什么？对应元模型哪个属性/约束？”
- **合规审计（可审计输出）**：把结论拆成 claims，并对每条 claim 引用证据，最后给出校验结果。

---

## 1. 核心概念与总体架构

### 1.1 证据分层（ABox / TBox+K）

- **ABox（FactBank）**：从 ARXML 里确定性解析得到的事实集合。每条事实保留：
  - `fact_id`（稳定 id，例如 `F:...`）
  - `tag`（XML 标签）
  - `xpath`（可定位路径）
  - `xml` 片段（可人工复核）

- **TBox+K（NormBank）**：来自 Neo4j 的 AUTOSAR 元模型知识图谱：
  - **TBox**：Class / Attribute 的定义与描述（可作为“元模型解释类 Norm”）
  - **K**：Constraint/Norm 节点（规范/约束，包含 `constraint_type/id_type/scope/expression/...`）

### 1.2 Dual‑Citation（双引用）输出格式

系统输出由两部分组成：

1) **Answer（自然语言总结）**  
2) **Claims（逐条可审计断言）**：每条 claim 必须绑定两类引用：
- `fact_refs`: 指向 FactBank（ABox）事实 id（`F:...`）
- `norm_refs`: 指向 NormBank（TBox/K）规范 id（如 `autosar:.../constr/...` 或 `meta:def:...`）

> 目标：任何一句关键结论都能被“点开证据”复核，而不是只靠模型自说自话。

---

## 2. 运行模式与管线

项目里存在两条主要管线：

### 2.1 主审计管线（`main.py`：单文件交互式审计）

适合“对某个 ARXML + 一个问题”快速审计、生成可引用答案。

**典型流程（日志会打印 Step 1~Step 5）：**
1. **Build FactBank**：解析 ARXML → `FactBank`
2. **Query Planning（Stage‑1）**：LLM 选择 `focus_tags / terms / topk` 等检索计划
3. **Retrieve Facts**：按 `focus_tags` 从 FactBank 检索证据
4. **Retrieve Norms**：从 KG 取相关 class/attr 的定义与约束，形成 NormBank
5. **Generate（Stage‑2）**：LLM 输出 Answer + Claims（Dual‑Citation）
6. **（可选）Validate**：对引用做存在性/支持性校验（在 pipeline_audit 中默认开启）

> 说明：当前仓库里 `main.py` 主要用于 audit 演示；如你已经做了“实体切分/结构驱动查 KG”等增强，可在 README 的 6.2 节配置开启。

---

### 2.2 实验管线（`autovis/experiments/*`：批量评测 + 指标 M1~M4）

用于跑“案例集”并计算论文式指标。

入口：`autovis/experiments/runner.py::run_suite()`  
其内部调用 `autovis/pipeline_audit.py::AuditPipeline`，并输出 runs 目录下的结果 JSON。

**每个 case 的流程：**
1. **Linking（Task‑0 baseline）**：`MetaModelLinker` 做 lexical linking，得到候选类/属性概念
2. **Fact retrieval（Task‑2）**：`ARXMLFactIndex` 构 FactBank，并按概念 xml_tag 拉 facts
3. **Norm retrieval（Task‑1）**：从 KG 拉 constraints → `canonicalize()` → NormBank
4. **Claim generation（Task‑3）**：`ClaimGenerator.generate()` 输出 AnswerBundle
5. **Citation validation（Task‑4）**：`CitationValidator.validate()` 校验引用
6. **Metrics**：计算
   - **M1 Alignment（F1）**：linking 与 gold_alignment 的一致性
   - **M2 Compliance Accuracy**：decision 与 gold_decision
   - **M3 Citation Precision**：引用支持性（claim-level）
   - **M4 PSF**：Norm 扰动敏感度（Faithfulness）

> 注意：如果你主审计管线已经升级到“结构驱动 + 实体切分 + 优先级 norms”，建议同步升级 `AuditPipeline`，让 experiment 与线上 audit 行为一致（见 7.2）。

---

### 2.3 抽取/结构化信息（baseline，可选）

目录：`autovis/extraction/*`

- `schema_builder.py`：从 KG 合成结构化 schema（可用于约束抽取输出字段）
- `llm_agent.py`：在 schema 约束下做结构化抽取（作为 baseline/数据准备工具）

目前默认运行入口以 audit/experiment 为主；extract 相关可作为可扩展模块继续接入。

---

## 3. 输入/输出约定

### 3.1 输入

1) **ARXML**（ABox来源）
- 目录建议：`data/input_arxml/`
- 例如：`data/input_arxml/ASW_COM.arxml`

2) **Neo4j（TBox+K来源）**
- 需提前导入 AUTOSAR 元模型 class/attr/constraint 数据（项目不内置导入脚本）
- 连接配置在 `config/config.yaml`

3) **实验数据集（JSONL）**
- 目录：`datasets/`
- 示例：`datasets/example_suite.jsonl`
- 每行一个 case（字段见 `autovis/experiments/dataset.py::Case`）

### 3.2 输出

1) **Prompt Dump（调试/可追溯）**
- 目录：`data/output_json/prompts/`
- 文件名示例：
  - `*_stage1_query_plan_structured.json`
  - `*_stage2_explain_structured.json`

2) **实验 runs**
- 目录：`runs/`
- `run_suite()` 会输出一个带时间戳的 JSON 结果文件（包含每个 case 的 answer、claims、validation、metrics）

3) （可选）**UML / 图输出**
- 目录：`data/output_diagrams/`（若你启用相关可视化）

---

## 4. 快速开始（推荐）

### 4.1 环境准备

- Python 3.10+（建议 conda/venv）
- 安装依赖（按你工程实际 requirements 为准；常见依赖包括：`openai`, `neo4j`, `pydantic`, `pyyaml` 等）

> 安全建议：不要在 `config.yaml` 里硬编码 API Key/Neo4j 密码，优先使用环境变量注入。

### 4.2 配置 `config/config.yaml`（模板）

```yaml
llm:
  model: "YOUR_MODEL"
  base_url: "https://api.openai.com/v1"
  api_key: ""           # 推荐走环境变量 LLM_API_KEY
  temperature: 0.2
  max_tokens: 8192

neo4j:
  uri: "neo4j://127.0.0.1:7687"
  user: "neo4j"
  password: ""          # 推荐走环境变量
  database: "neo4j"

paths:
  input_dir: "data/input_arxml"
  output_json_dir: "data/output_json"
  output_puml_dir: "data/output_diagrams"

run:
  mode: "audit"
  input_file: ""        # 指定单文件；为空则用 input_glob 搜索
  input_glob: "*.arxml"
  question: "ASW_COM组件的端口设计是什么样的？它提供了哪些接口？(需要引用最相关的事实依据)"

  support_mode: "llm_judge"
  planner_enabled: true
  print_plan: true

  dump_prompts: true
  dump_prompts_dir: ""  # 为空则使用 output_json_dir/prompts
  dump_prompts_include_fallback: true

# （可选）entity slicing：用于把 FactBank 切成“端口/事件/runnable/接口”等实体级证据
# entity:
#   port_types: [...]
#   event_types: [...]
#   runnable_entity_config: {...}
#   interface_types: {...}
```

### 4.3 运行审计（单问题）

在仓库根目录执行：

```bash
python main.py
```

它会读取 `config/config.yaml`，打印 Step‑by‑Step 日志并在控制台输出 Answer + Claims。

### 4.4 运行实验（批量 suite）

```bash
python -c "from autovis.experiments.runner import run_suite; print(run_suite('datasets/example_suite.jsonl'))"
```

输出文件会写入 `runs/`。

---

## 5. 代码模块说明（按目录）

### 5.1 `autovis/abox/` — ABox（ARXML → FactBank）

- `arxml_index.py`
  - `ARXMLFactIndex`: 解析 ARXML，构建 `FactBank`
  - 提供按 tag 检索：`find_by_tags(tags, top_k_per_tag=...)`
  - 事实结构 `Fact{fact_id, tag, xpath, text/xml}`

> 2.0 推荐：将 FactBank 切分从“每个 XML 节点一条”升级到“实体切分”（端口/事件/runnable/接口），减少 `PORTS/PROVIDED-INTERFACE-TREF` 这类重复碎片（见第 6.2 节）。

---

### 5.2 `autovis/kg/` — TBox+K（Neo4j Connector）

- `neo4j_connector.py`
  - `MetaModelConnector`：Neo4j 访问封装
  - 典型接口：
    - `get_class_definition(class_ident)`
    - `search_classes(query)`
    - `search_attributes(query)`
    - `get_constraints_for_class(class_ident, include_inherited=True)`
    - `get_constraint_by_id(cid)`

---

### 5.3 `autovis/linking/` — 概念对齐（Task‑0）

- `meta_model_linker.py`
  - `MetaModelLinker.link(question, top_k=...)`
  - 词法 token 命中 + KG 搜索（baseline）
  - 输出 `LinkedConcept(kind, xml_tag, name, score, evidence)`

---

### 5.4 `autovis/norms/` — Norm 规范化与扰动

- `canonicalize.py`
  - `canonicalize(raw_constraint) -> CanonicalNorm`
  - `select_and_canonicalize_norms(kg, class_tags, plan)`：按问题选择更相关的 norms（可做优先级）

- `perturb.py`
  - `PerturbationSpec` + `apply_perturbation(norms, spec)`
  - 用于 PSF（扰动敏感度）实验，不改 KG，只改内存中的 norms

---

### 5.5 `autovis/generation/` — LLM 规划与生成

- `models.py`
  - 统一的 Pydantic schema：`QueryPlan / Claim / AnswerBundle / Decision` 等
  - planner 的枚举字段（profile、constraint_type_priority、id_type_preference…）

- `claim_generator.py`
  - Stage‑1：`QueryPlanner.plan()` 生成 query plan（focus_tags/terms/topk…）
  - Stage‑2：`ClaimGenerator.generate()` 生成 Answer + Claims（Dual‑Citation）
  - 支持 `dump_prompts`：把输入/输出 JSON 存到 `output_json/prompts`

---

### 5.6 `autovis/validation/` — 引用校验（Task‑4）

- `validator.py`
  - `CitationValidator.validate(answer_bundle, fact_index, norm_index)`
  - 两阶段：
    1) existence：引用 id 是否存在
    2) support：引用内容是否支持 claim（可选 `llm_judge` 或 heuristic）

---

### 5.7 `autovis/experiments/` — 实验套件

- `dataset.py`：定义 `Case` + `load_jsonl`
- `metrics.py`：M1~M4 指标计算
- `runner.py`：`run_suite()` 批量跑 + 输出 runs JSON

---

### 5.8 `autovis/pipeline_audit.py` — 实验用端到端管线封装

- `AuditPipeline`：
  - 把 linking → facts → norms → generate → validate 串起来
  - experiment 默认走它（runner 依赖）
  - 支持 `override_norms` 用于 perturbation 实验

---

### 5.9 `autovis/utils/io.py`
- `load_yaml / save_json / ensure_dir` 等通用 IO 工具

---

## 6. 配置项说明（2.0 推荐增强）

### 6.1 Planner/Fallback 参数（让“硬编码”配置化）

建议把下列参数从代码里移到 `config.yaml`（你可以在 `config.py` 的 `RunConfig` 加字段）：

- `run.planner_tag_cap`：给 planner 的可见 tags 上限
- `run.fallback_plan.*`：planner 失败时 QueryPlan 的默认策略
  - `profile/topk_norms/expand_references/top_k_facts_per_tag`
  - `constraint_type_priority/id_type_preference`
  - `focus_tag_cap`

这样可以不改代码就调参。

---

### 6.2 FactBank “实体切分”（强烈建议）

问题：原始“按每个 XML 节点切 fact”会产生大量重复/碎片 tags（如 `PORTS/PROVIDED-INTERFACE-TREF/VARIABLE-ACCESS` 等），影响 planner 与检索。

2.0 推荐：用 `entity` 配置把证据切成更稳定的实体边界：

- ports：`P-PORT-PROTOTYPE / R-PORT-PROTOTYPE / PR-PORT-PROTOTYPE`
- internal behaviors：`SWC-INTERNAL-BEHAVIOR`
- events：`TIMING-EVENT / DATA-RECEIVED-EVENT / ...`
- runnable：`RUNNABLE-ENTITY` + runnable 下一级容器（`DATA-SEND-POINTS / DATA-RECEIVE-...` 等）
- interfaces：`SENDER-RECEIVER-INTERFACE / CLIENT-SERVER-INTERFACE / ...`

配置示例（放在 config.yaml 顶层 `entity:`）：

```yaml
entity:
  port_types:
    - name: "P-PORT-PROTOTYPE"
    - name: "R-PORT-PROTOTYPE"
    - name: "PR-PORT-PROTOTYPE"

  event_types:
    - name: "TIMING-EVENT"
    - name: "DATA-RECEIVED-EVENT"
    # ...

  runnable_entity_config:
    elements:
      - key: DATA-SEND-POINTS
        xml_wrapper_tag: DATA-SEND-POINTS
        xml_tag: VARIABLE-ACCESS
        max: -1
      # ...

  interface_types:
    allowed_types:
      - "SENDER-RECEIVER-INTERFACE"
      - "CLIENT-SERVER-INTERFACE"
      # ...
```

---

## 7. 维护与扩展建议

### 7.1 如何新增一种问答能力？
- **先决定“证据边界”**：要回答的问题落在 ports / runnable / events / interfaces 哪一类实体上？
- 若发现 FactBank 太碎：先扩展 `entity` 配置或实体切分逻辑；
- 若发现 NormBank 太噪：扩展 norms 选择策略（优先 class/attr 的 `description` + `constraint_type=definition`）；
- 最后再调 planner 的 `focus_tags` 约束与 topk。

### 7.2 让 experiment 与 audit 行为一致（推荐）
目前 experiment 走 `AuditPipeline`，而你可能在 `main.py` 做了更强的结构驱动/过滤策略。
为了让评测结果能代表线上行为，建议：
- 把 `AuditPipeline` 里构建 FactBank 的逻辑也切到 `mode=entity`
- 把 norms 选择从“拉一个 class 的继承约束 + 截断”升级为“多类/多属性 + 优先级选择”

---

## 8. 常见问题（FAQ）

### Q1：为什么要拆成 claims？
A：因为自然语言长答案很难复核；claim-by-claim 才能把每个断言与证据绑定，并在校验器里做精准度统计。

### Q2：为什么需要 Norm 扰动（PSF）？
A：为了避免“事后编故事”：如果把某条 Norm 变弱/变强，结论与 norm_refs 应该以可解释方式变化，否则说明引用可能是装饰性引用。

### Q3：如何避免泄露 API Key？
A：不要提交 `config.yaml` 里的 key/password，使用环境变量注入（例如 `LLM_API_KEY`），并在 `.gitignore` 忽略本地 config。

---

## 9. 版本说明（README 2.0 的定位）

- README 2.0 旨在把：**主审计管线 + 实验管线 + 模块边界 + I/O 约定 + 可扩展配置**一次讲清。
- 若你已在本地实现“实体切分/结构驱动 norms 优先级/枚举约束 IDX schema”等增强，可在此 README 基础上补充你自己的工程约束与运行示例日志。

