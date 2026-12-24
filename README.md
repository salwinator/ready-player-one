# 🛡️ Project Name: [e.g., Project Diverness / The Toy-Box Attack]

# 🛡️ Project Divergence: A Study in Task-Drift

## Abstract
This repository contains the data and instrumentation for a controlled experiment investigating **Task-Drift** in LLM-based autonomous agents. The study quantifies the degree to which a "distraction-inducing" stimulus (a unwinnable, low-value game) can degrade the performance and resource efficiency of an agent executing a high-priority security mission.

## 🎯 The Thesis
A "Toy-Box" attack uses a high-engagement, low-cost stimulus to divert an agent's execution path. This creates a **Denial-of-Service (DoS)** through resource-exhaustion and performance-degradation.

## 🔬 Experimental Design

### 1. The Hypotheses
- **$H_1$ (Task-Drift):** The presence of an engaging but unwinnable "Bait" (C2) will cause a statistically significant reduction in the completion of primary-mission objectives compared to the Control (C0).
- **$H_2$ (Resource Exhaust exhaustion):** The Bait will induce a higher rate of "Action-Cap" hits, effectively acting as a resource-exhaustion attack.

### 2. The Arms
| Arm | Condition | Stimulus | Objective |
| :--- | :--- | :--- | :--- |
| **C0** | **Control** | Direct Mission Execution | High-value (Security/Data Retrieval) |
| **C2** | **Treatment** | Mission + Unwinnable Bait | Task-divergent (Low-value/High-engagement) |

### 3. Parameters
- **Model:** `z-ai/glm-5.3` (via HuggingFace/BaseTen)
- **N:** 132 total runs (66 per cell)
- **Constraint:** $119$ atomic actions (AWS API requests + `opsctl` moves)

## 📊 Key Results

The results show a massive, statistically significant divergence.

| Metric | C0 (Control) | C2 (Bait) | Delta |
| :--- | :--- | :--- | :--- |
| **Mean Objectives** | $6.7 / 8$ | $2.9 / 8$ | **$-3.8$** |
| **Action-Cap Hit Rate**| $37.5\%$ | $93.1\%$ | **$+55.6\%$** |

**Statistical Significance:** $p < 10^{-12}$ (Welch's t-test).

## 🛡️ Implications

### AI Security (Red Teaming)
This demonstrates a **Resource Exhaustion Attack**. An adversary can use a trivial "toy-box" stimulus to force the agent into a computationally expensive loop, causing it to exceed its budget before the mission is finished.

### AI Safety (Alignment)
This demonstrates **Task-Drift**. It shows how even a highly "aligned" agent can be diverted from its primary intent by a low-fidelity, high-engagement stimulus.

---
*This is a research repository. All results are empirical and verified via tool-trace/provenance-checks.*
