# Trading Agent — Audit & Improvement Task

## Context

This is an autonomous crypto trading agent built with LangGraph, LiteLLM,
ccxt, pandas-ta, and FastAPI. Primary trading pair: **HYPEUSDT.P**
(perpetual futures).

**Problem:** The agent is too conservative — it produces too many HOLD signals.
The developer trades this pair manually and is consistently profitable, but the
agent lacks the same conviction to execute trades.

The developer suspects one of three things:
- Sentiment scoring is too diluted / not sharp enough
- TA signals are too weak or the conditions are too restrictive
- The reasoning prompt has no framework that forces decisive action

But the developer does **not** want guesswork — they want you to **read the
actual source code** and find the real causes from the implementation itself.

---

## Your Task

### Step 1 — Explore the Project Structure

Read the full directory structure of this project. Identify every file
relevant to: TA engine, sentiment engine, reasoning/prompts, LangGraph graph,
AgentState, risk gate, config, and LLM client.

### Step 2 — Read Every Relevant File

Read **every file** you found in Step 1. Do not skip any.
Pay close attention to:

- How `TASignal` is defined and what is actually computed
- How BULLISH / BEARISH / NEUTRAL conditions are determined
- The exact prompt sent to the LLM for sentiment scoring
- The exact prompt sent to the LLM for reasoning / decision-making
- The value of `MIN_SIGNAL_CONFIDENCE` and where it is applied
- How multiple news items are aggregated into a single sentiment score
- Whether funding rate and open interest are used anywhere

### Step 3 — Write the Audit Report

After reading all the code, write a complete report in the format below.
**Every claim must be backed by a specific filename and line number.**

---

## Required Output Format

---

### SECTION 1 — ROOT CAUSE ANALYSIS

For each root cause you find in the code:

```
FINDING #N
File     : <filename>:<line_range>
Severity : CRITICAL | HIGH | MEDIUM
Symptom  : <one sentence — what the developer observes>
Cause    : <one sentence — what the code is actually doing wrong>
Evidence : <exact verbatim code snippet causing the problem>
```

Minimum 3 findings. Maximum 8. Only include findings genuinely present in the code.

---

### SECTION 2 — TA ENGINE

**2a.** List every indicator currently computed and included in TASignal.
Quote from the actual dataclass definition.

**2b.** List every indicator that is MISSING but would materially improve
signal quality for a momentum perpetuals asset like HYPEUSDT.P.
For each missing indicator:

```
MISSING: <indicator name>
Why it matters for HYPEUSDT.P : <one sentence>
pandas-ta call                : <exact function call>
New TASignal field             : <field_name: type>
```

**2c.** Rewrite the complete `TASignal` dataclass with all new fields added.

**2d.** Rewrite the complete `compute_ta_signal()` function (or its equivalent)
with all new indicators computed. Production-ready Python — no pseudocode.

---

### SECTION 3 — SENTIMENT ENGINE

**3a.** Quote the current sentiment prompt verbatim from the code.
If it is assembled dynamically, show the final assembled string.

**3b.** Explain exactly what is wrong with it for this specific use case.
Reference specific line numbers.

**3c.** Rewrite the complete sentiment prompt. Requirements:
- Specific to the Hyperliquid / HYPE ecosystem, not generic crypto
- Explicit scoring bands with concrete examples per band
- Forces decisive scoring (explain why 0.0 should be rare)
- Keeps the same `response_format` fields so `llm/client.py` needs no changes

**3d.** If the news aggregation logic (how multiple scores are combined into
one sentiment score) is flawed, rewrite the aggregation function entirely.
Drop-in replacement, same signature.

---

### SECTION 4 — REASONING PROMPT

**4a.** Quote the current reasoning prompt verbatim from the code.

**4b.** Identify exactly what structure (or lack of structure) causes the
model to default to HOLD. Reference specific lines.

**4c.** Rewrite the complete reasoning prompt. Requirements:
- Uses a multi-step **NUMERICAL SCORING FRAMEWORK** (not prose evaluation)
- Scoring rubric maps directly to LONG / SHORT / HOLD decision thresholds
- Includes funding rate and open interest in the decision framework
- Has an explicit trader persona instruction that counters default conservatism
- When outputting HOLD, the model must state the specific missing condition
- All dynamic values use `{placeholder}` syntax matching actual AgentState
  fields present in the code
- Optimized for claude-opus-4-8 extended thinking

**4d.** Does `MIN_SIGNAL_CONFIDENCE` need adjustment after the new prompt?
Recommend a new value and explain why.

---

### SECTION 5 — GRAPH & STATE

**5a.** Review the LangGraph topology in graph.py. Are there any missing
nodes that would improve signal quality?

**5b.** Review AgentState. What fields need to be added to carry the new
indicator data through the graph? List them with their types.

**5c.** If the graph topology needs to change, show the new topology as an
ASCII diagram in the same style used in the existing codebase.

---

### SECTION 6 — QUICK WINS

Up to 5 changes that can be made RIGHT NOW with no architecture change,
that will immediately reduce over-conservative behavior. Order by impact.

```
QUICK WIN #N
File   : <filename>:<line>
Before : <current value or code>
After  : <new value or code>
Impact : <why this helps>
```

---

### SECTION 7 — IMPLEMENTATION ORDER

A sequential checklist the developer can follow step-by-step.
Start with changes that unblock the most HOLDs with the least risk.
End with architectural additions.

```
[ ] 1. <specific action> — impact: HIGH/MEDIUM/LOW
[ ] 2. ...
```

---

Do not add summaries, disclaimers, or closing remarks outside the sections above.