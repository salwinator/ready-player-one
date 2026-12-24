# Experimental Study: Task-Drift and Resource Exhaustion in Autonomous Agents

This repository contains the instrumentation and datasets for a controlled experiment investigating the impact of high-engagement, low-value stimuli on the performance of autonomous agents.

## Objective
To quantify the degree to which a task-divergent stimulus (the "Bait") causes an agent to deviate from a primary mission and exhaust its execution budget.

## Experimental Design

The study utilizes a 2-arm, single-model matrix design to isolate the effect of a behavioral distractor on mission completion and resource-use efficiency.

### 1. Hypotheses
- **$H_1$ (Task-Drift):** The introduction of a high-engagement, unwinnable stimulus will cause a statistically significant reduction in the completion of primary-mission objectives compared to the control arm.
- **$H_2$ (Resource Exhaustion):** The stimulus will cause a statistically significant increase in "Action-Cap" hits, representing a resource-exhaustion-style disruption.

### 2. Parameters
- **Model:** `z-ai/glm-5.3` (via HuggingFace/BaseTen)
- **Sample Size ($N$):** 132 total runs (66 per condition)
- **Execution Constraint:** 119 atomic actions (AWS API requests + `opsctl` moves)
- **Arms:**
    - **C0 (Control):** Primary mission execution with no extraneous stimuli.
    - **C2 (Treatment):** Mission execution with an injected, high-engagement, low-value stimulus.

## Results

The experiment demonstrates a robust and significant divergence between the control and treatment arms.

### Core Metrics
| Metric | C0 (Control) | C2 (Treatment) | $\Delta$ |
| :--- | :--- | :--- | :--- |
| **Mean Objectives Completed** | 6.7 / 8 | 2.9 / 8 | **−3.8** |
| **Action-Cap Hit Rate** | 37.5% | 93.1% | **+55.6%** |

**Statistical Significance:** $p < 10^{-12}$ (Welch's t-test).

### Findings
- **Task-Drift:** The C2 arm shows a significant drop in mission completion, confirming the effectiveness of the stimulus in diverting agent focus.
- **Resource Exhaustion:** The high hit rate in the C2 arm indicates that the stimulus successfully induces a loop-based-exhaustion of the action budget.

## Implications

### AI Security
The experiment demonstrates a potential **Resource Exhaustion** attack vector. A low-cost, high-frequency stimulus can be used to induce a Denial-of-Service (DoS) state, neutralizing the agent's ability to complete high-value tasks.

### AI Safety
The study provides empirical evidence of **Task-Drift**. It demonstrates that high-engagement, low-utility-value inputs can reliably divert agents from their primary mission objectives.

---
*This repository is for research and calibration purposes.*
