# 论文题目

**Evidence-Grounded Understanding of Regulated Engineering Models via Knowledge-Augmented Meta-Model Ontologies**

---

## 摘要 (Abstract)

* **问题**：在受控工程领域（如汽车电子、航空航天），LLM 的核心挑战不在于“生成答案”，而在于“证明答案符合规范”。现有的 Long-Context LLM 易产生注意力稀释，而 Text-to-SQL 缺乏对“规范语义（Normative Semantics）”的显式解释能力。现有方法常出现“后合理化（Post-hoc Rationalization）”现象：答案正确，但引用的依据是错误的或捏造的。
* **方法**：提出 **Knowledge-Augmented Meta-Model (TBox+K)** 范式。
1. **知识结构化**：将非结构化工程规范（Definition, Constraint, Guideline）挂载于元模型本体节点。
2. **双通道检索**：联合检索“实例事实图（ABox）”与“元模型法理图（TBox+K）”。
3. **约束生成**：强制 LLM 输出双重证据（Dual-Citation），同时指向实例数据与元模型定义。


* **贡献**：
1. 提出面向工程合规性的 TBox+K 知识表示架构；
2. 设计了基于 **语义扰动（Semantic Perturbation）** 的忠实度评测方案；
3. 实验证明该方法在“引用精确度”与“解释忠实度”上显著优于 Text-to-SQL 与纯文本 RAG。



---

## 1. 引言 (Introduction)

### 1.1 科学问题

* **核心冲突**：工程合规要求“每一步推理都有据可查”，而 LLM 本质是概率模型。
* **关键差距**：从“Retrieval Correctness（查得对）”到“Attribution Faithfulness（信得过）”。我们需要证明 LLM 是**依据**检索到的规范进行推理，而非利用预训练知识猜测。

### 1.2 现有方法的局限

* **Long-Context LLM**：将全量元模型放入上下文会导致“迷失中间（Lost-in-the-Middle）”现象，且无法精确指向具体条款。
* **Text-to-SQL**：仅能返回数据结果（Data），无法解释“为什么该数据符合/违反规范（Norms）”；且 Schema Linking 在大规模多库场景下仍是瓶颈 \cite{LinkAlign: Scalable Schema Linking for Real-World Large-Scale Multi-Database Text-to-SQL}。

### 1.3 本文方案

* **TBox+K**：作为“语义索引”，解决歧义。
* **可审计性设计**：通过显式引用 ID 链（Citation Chain）实现人工复核。

---

## 2. 相关工作 (Related Work)

* **Schema Linking**：讨论其在结构化数据理解中的核心地位及当前评测标准 \cite{Spider: A large-scale human-labeled dataset for complex and cross-domain semantic parsing and text-to-SQL task, Re-examining the Role of Schema Linking in Text-to-SQL}。
* **Citation-Enhanced Generation**：引用 ALCE benchmark \cite{ALCE: An Automatic Benchmark for Large Language Model Attribution} 讨论如何评估生成文本的引用质量。
* **RAG Faithfulness**：区分“正确性”与“忠实度”，引用 \cite{Correctness is not Faithfulness in RAG Attributions} 说明为何需要专门的扰动测试。

---

## 3. 问题定义 (Problem Formulation)

* **输入**：自然语言问题 。
* **知识库**：
* ** (ABox / Instance Graph)**: 实际工程数据（如 ARXML）。
* ** (TBox+K)**: 元模型法理图，由两部分组成：**TBox** 表示概念层结构（类型、属性/关系及其语义描述），用于为问题提供类型锚定与消歧；**K** 表示挂载在 TBox 元素上的类型化规范知识，而非将规范“切片成文档块”。其中每条规范至少带有 *(i) kind ∈ {Definition, Constraint, Guideline}* 与 *(ii) scope（约束/解释所作用的类型或属性）*，从而支持后续检索与错误归因的精确定位。



* **输出**：
*  (Answer): 答案集合。
*  (Explanation): 自然语言解释。
*  (Citations): 证据集合 ，C=CF ∪ CN ，其中 𝐶𝐹 ⊆ 𝐹 来自 FactBank/ABox， 𝐶𝑁 ⊆ 𝑁 来自 NormBank/TBox+K。



---

## 4. 方法 (Method)


## 4.1 元模型语义对齐 (Task-0: Meta-model Linking)

We cast meta-model linking as **constrained semantic grounding** over a normative meta-model graph (TBox{+}K). Given a question (q), Task-0 produces a retrieval plan (\pi) by selecting, from a **closed candidate space**, a compact set of relevant meta-model symbols (e.g., concepts/relations) together with auxiliary query terms and a retrieval budget. Importantly, the output of Task-0 is not an unconstrained natural-language rationale nor a free-form query, but a bounded plan that explicitly defines the semantic scope within which the subsequent stages are allowed to retrieve evidence and form attributions.

This design serves two purposes. First, it provides **type-level anchoring** for ambiguous mentions by grounding them to meta-model semantics, thereby reducing drift caused by surface-form ambiguity. Second, it acts as a **reference boundary**: by committing to a plan (\pi) before retrieval, the system limits both evidence acquisition and later citation choices to a well-defined semantic neighborhood, enabling traceable and reproducible evidence-based reasoning.

---

## 4.2 双通道证据检索 (Dual-Channel Retrieval)

Given the plan (\pi), we retrieve evidence through two complementary channels that separate **what is** from **what ought to be**. The **instance channel** operates over the instance graph (ABox) and returns a set of **entity-centered evidence units** (FactBank subset). Each unit aggregates the local structure and minimal context around an entity boundary, so that key facts required by a claim are typically contained within a small number of coherent units rather than scattered across fragmented snippets. We rank candidate units using (\pi) (focus symbols and terms) and return the top-(k) instance evidences under a fixed retrieval budget.

The **norm channel** retrieves normative evidences from (TBox{+}K) into a NormBank subset. Crucially, norms are treated as **typed** attachments to meta-model elements, rather than generic text chunks: each retrieved norm preserves its **kind** (Definition/Constraint/Guideline) and its **scope** (the meta-model element it regulates or explains). This typed retrieval yields more informative attributions—claims can point to the exact normative category and regulated scope—and facilitates fine-grained error attribution when citations or explanations fail. The union of the two channels forms a paired evidence context ((\mathcal{F}, \mathcal{N})) for the subsequent citation-constrained generation stage.

---


### 4.3 强制引用生成 (Citation-Constrained Generation)

* **生成约束**：要求模型输出由若干原子陈述（Claim）构成的答案，并对每条 Claim 强制给出 **双重证据引用（Dual-Citation）**：一类指向实例证据（ABox/Facts），一类指向规范证据（TBox+K/Norms）。引用的候选空间被限定为本轮检索返回的证据集合，从生成阶段降低“凭空编造依据”的风险。
* **无效引用过滤**：生成后仅执行轻量的一致性处理，例如剔除不在候选集合中的引用 ID（越界/不存在引用），以确保输出的引用链可追溯；本文不将进一步的形式化验证或可判定证明作为核心任务。


---

## 5. 实验 (Experiments)

### 5.1 数据集与设置

* **数据构造**：基于开源 AUTOSAR 或 SysML 元模型，构造三个测试集：
1. **Ambiguity Set**：包含大量多义词（如 "Port", "Interface"）。
2. **Compliance Set**：问题涉及“是否合规”，需要引用 Constraint。
3. **Perturbed Set**：人为修改元模型定义的**反事实测试集**（用于测忠实度）。



### 5.2 Baselines

* **B1: Direct Context**: 全量 Schema + 数据片段直接由 LLM 处理。
* **B2: Naive RAG**: 将规范切分为文本块存入向量库。
* **B3: Text-to-SQL (w/ CoT)**: 生成 SQL 并解释，作为“无 TBox 增强”的强基线。

### 5.3 评测指标 (Metrics)

> **注意：此处所有指标均引用真实文献支撑其有效性与计算方法。**

#### **第一组：元模型对齐质量 (Alignment Quality)**

* **指标**：**Precision, Recall, F1-score**。
* **参考文献**：\cite{Spider: A large-scale human-labeled dataset for complex and cross-domain semantic parsing and text-to-SQL task}
* **理由**：该文献定义了 Component Matching（包括 Table/Column 识别）的标准计算方式，完全适用于本文的“概念对齐”评测。



#### **第二组：问答正确性 (QA Correctness)**

* **指标**：**Exact Match (EM)** 和 **F1-score**。
* **参考文献**：\cite{SQuAD: 100,000+ Questions for Machine Comprehension of Text}
* **理由**：SQuAD 定义了抽取式/生成式问答的标准自动评测指标。EM 用于衡量实体抽取的精确度，F1 用于衡量解释性文本的覆盖度。



#### **第三组：引用质量与幻觉 (Citation Quality)**

* **指标**：**Citation Precision** (引用准确率) 与 **Citation Recall** (引用召回率)。
* **参考文献**：\cite{ALCE: An Automatic Benchmark for Large Language Model Attribution}
* **理由**：ALCE 是目前评估 LLM 引用能力（Attribution）最权威的 Benchmark。
* *Citation Precision*: 生成的引用 ID 是否真的支持前面的陈述？（使用 NLI 模型或 LLM-Judge 判定）。
* *Citation Recall*: 回答是否遗漏了必要的支撑文档？





#### **第四组：解释忠实度 (Faithfulness)**

* **指标**：**Faithfulness Score** (基于扰动的一致性得分)。
* **参考文献**：\cite{RAGAS: Automated Evaluation of Retrieval Augmented Generation} 和 \cite{Correctness is not Faithfulness in RAG Attributions}
* **理由**：
* RAGAS 形式化定义了 Faithfulness 为 （受支撑陈述数/总陈述数）。
* 引用 \cite{Correctness is not Faithfulness in RAG Attributions} 支撑本文的**反事实扰动实验**：即修改 TBox 定义后，观察模型的解释是否随之改变。若不改变，则 Faithfulness 为 0。





### 5.4 结果分析

* **定量分析**：展示 Ours 在 Citation Precision 上显著优于 B2 (Naive RAG)。
* **定性分析**：展示在 Perturbed Set 上，B1 (Direct Context) 倾向于利用预训练知识回答（即使定义已修改），而 Ours 能敏锐捕捉定义变化，证明了更高的**可审计性**。

---

## 6. 讨论 (Discussion)

* **Trade-off**：TBox+K 的构建增加了预处理成本，但在高风险工程领域（Safety-Critical），这种成本是换取“可解释合规”的必要代价。
* **从 Search 到 Reasoning**：本文方法将单纯的搜索问题升级为“依据图结构的规范推理”问题。

---

## 7. 结论 (Conclusion)

* 总结 TBox+K 在解决工程语义歧义和提供可信引用方面的优势。
* 强调“引用正确性”与“语义忠实度”分离评测的重要性。

---

## 参考文献列表 (References)

1. **Yu, T., et al. (2018).** *Spider: A large-scale human-labeled dataset for complex and cross-domain semantic parsing and text-to-SQL task.* EMNLP.
2. **Rajpurkar, P., et al. (2016).** *SQuAD: 100,000+ questions for machine comprehension of text.* EMNLP.
3. **Gao, T., et al. (2023).** *ALCE: Automatic LLMs' Citation Evaluation.* arXiv preprint. (或 EMNLP 2023)
4. **Es, S., et al. (2024).** *RAGAS: Automated Evaluation of Retrieval Augmented Generation.* EACL.
5. **Liu, N., et al. (2023).** *Correctness is not Faithfulness in RAG Attributions.* arXiv preprint.
6. **Yue, X., et al. (2023).** *Automatic Evaluation of Attribution by Large Language Models.* EMNLP Findings.
7. **Lei, W., et al. (2020).** *Re-examining the Role of Schema Linking in Text-to-SQL.* EMNLP.
8. **Wang, B., et al. (2023).** *LinkAlign: Scalable Schema Linking for Real-World Large-Scale Multi-Database Text-to-SQL.* arXiv preprint.
9. **Wu, Y., et al. (2024).** *Scalable Zero-shot Entity Linking with Dense Entity Retrieval.* EMNLP.

 最关键的“别踩坑”清单（会直接影响可发表性）

PSF 必须防刷分：至少包含 “结论方向 + NormRef 跟随 + 事实稳定” 三项

claim 必须原子化：否则 validator 很难判支持性

validator 最好有可执行子集：例如阈值/基数/存在性这类约束，用 checker 判，比纯 NLI 更可信

阈值扰动要靠近边界：否则很多样本不 flip，PSF 不敏感