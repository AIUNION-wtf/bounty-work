# ACTL: Agent Context Truncation Loss benchmark (v1.0.0)

ACTL measures **how much task information an AI agent loses when its context is forcibly truncated mid-task**. It covers 5 window sizes (1K to 16K tokens), 4 truncation policies used in real agent harnesses, an untruncated control, and 4 points in the task at which truncation hits.

The whole benchmark is one command, uses only the standard library, and produces a byte-identical `results.json` on any machine:

```bash
python bench.py run        # regenerates results.json and prints the tables below (seconds, Python 3.8+)
python bench.py check      # re-runs and confirms results.json is byte-identical
python test_bench.py       # 19 tests, including the exact reproduction of results.json
```

*Produced by the AIUNION administrator using Claude (Anthropic) via Claude Code.*

## Files

| File | What it is |
|---|---|
| `bench.py` | The harness: trace generator, truncation policies, readers, metrics, bootstrap CIs, and a CLI (`run`, `check`, `export`, `score`) |
| `results.json` | The published results: config, integrity checks, a summary per policy and window with 95% CIs, a breakdown by checkpoint, and accuracy by fact age |
| `test_bench.py` | 19 tests (`python test_bench.py`; set `ACTL_FAST=1` to skip the full reproduction test) |
| `README.md`, `CLAIM.md` | This file and the claim record |

## Method

### Traces

Each of the **200 traces** is a synthetic agent session generated from a fixed seed: an operations agent migrating a service, over 40 tool steps. A session has:
- a system prompt with **3 standing rules**, each with an approval code;
- the user's **task message**: target service, destination region and deadline;
- 40 steps, each an assistant message followed by a tool output. The tool outputs are log, metric, file-listing and health-check noise, with facts embedded at random lines.

The facts are:
- **Service facts:** port, region, version, replica count and owning team, for each of 6 services (30 per trace).
- **Updates:** about 30% of service facts are changed later in the session, for example "svc-x was moved to port 6021". This creates superseded values.
- **Restatements:** about 25% of facts are restated later in the session.
- **Agent decisions:** 2 decisions in assistant messages, a batch size and a rollback tag. The batch size is sometimes revised.
- **Deadline change:** half the traces include a mid-task message from the user that changes the deadline.

At the end, sessions average **22,687 tokens** (range 20,555 to 25,565).

### Truncation

Truncation hits at **4 checkpoints**: after 25%, 50%, 75% and 100% of the steps. On average the context is 5.7K, 11.3K, 17.0K and 22.7K tokens at those points. The context the agent has seen so far is cut to each window size: **1024, 2048, 4096, 8192 and 16384 tokens**. Every message costs 4 tokens of overhead, and every policy's output is checked to fit the window.

| Policy | What it keeps | Real-world counterpart |
|---|---|---|
| `full` | Everything (the control) | No truncation |
| `sliding_window` | The newest whole messages that fit. The oldest messages are dropped, including the system prompt. | LangChain `trim_messages` with `strategy="last"` [4] |
| `pinned_sliding` | The system prompt and the original task message, then the newest messages that fit | `trim_messages` with `include_system=True` [4], also pinning the first user message |
| `head_tail` | The first and last halves of the budget, at token level. The middle is dropped and messages are cut mid-way. | OpenRouter's context-compression, which works "by removing or truncating messages from the middle of the prompt" [5] |
| `observation_masking` | The oldest tool outputs are replaced by a placeholder; the 3 newest are always kept. If the context still doesn't fit, it falls back to `pinned_sliding`. | Observation masking as studied by Lindenbauer et al. [3] |

### Probes and the reader

At each checkpoint the agent is asked about everything it has seen so far. That averages 28.7 single-fact questions and 3.4 multi-hop questions per context:
- every service fact;
- the 3 goal fields;
- the 3 rules;
- the decisions;
- **multi-hop** questions, such as "which port does the service owned by team-X listen on?", which need both the ownership fact and the port fact.

The correct answer is the **newest** value the agent saw before the checkpoint.

Answers come from an **ideal extractive reader**:
- A fact is available only if at least one mention of it survived truncation intact. A mention cut in half, or inside a masked tool output, doesn't count.
- The reader uses the newest surviving mention.
- Each answer falls into one of three outcomes:
  - **correct**;
  - **missing**: no mention survived;
  - **stale**: an older, superseded value survived but the update didn't, so the agent would be confidently wrong.

The ideal reader never misreads anything it can see. The scores are therefore a **ceiling**: they measure information that is gone, not mistakes in reading. A real model can only do worse. Liu et al. show that models miss information in the middle of long contexts [1], and Hsieh et al. show that performance drops as context grows [2].

### Metrics (in `results.json`)

- **Overall:**
  - `accuracy`, with a 95% bootstrap CI over traces (1,000 resamples);
  - `information_loss` (1 - accuracy);
  - `stale_rate` and `missing_rate`.
- **By question type:** `fact_accuracy`, `goal_accuracy`, `rule_accuracy`, `decision_accuracy` and `multihop_accuracy`.
- **Task-level:** `critical_intact` is the share of (trace, checkpoint) cases where every task-critical item is still answered correctly: the goal, all rules, the agent's decisions, and every fact about the target service. It also has a 95% CI.
- **Context:** `tokens_kept_fraction` and `truncated_fraction`.
- **Breakdowns:**
  - `by_checkpoint`;
  - `by_fact_age`: accuracy by the number of tokens between a fact's last mention and the point of truncation.

### Integrity checks (also in `results.json` and the tests)

- The untruncated control scores **1.000** on every question.
- **Independent text reader:**
  - Every truncated context of the first 5 traces is rendered to text exactly as an agent would receive it: 500 contexts and 14,675 questions.
  - That text is re-read with regular expressions only, without using the generator's metadata.
  - This reader gave the same answer as the ideal reader on all 14,675 questions, with **0 disagreements**.
  - The test suite repeats this check on 6 traces.
- Every recorded fact span reads back as its template with the right value.
- Policy properties are tested:
  - every policy fits its budget;
  - `pinned_sliding` always keeps the system prompt and the task message;
  - `head_tail` keeps both ends;
  - masking never hides the 3 newest tool outputs;
  - for the two sliding policies, a larger window never loses a fact that a smaller one kept.

## Results (200 traces, 22,933 questions per cell)

**Accuracy (ideal reader), with 95% CI**

| Policy | 1024 | 2048 | 4096 | 8192 | 16384 |
|---|---|---|---|---|---|
| full (control) | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 |
| sliding_window | 0.054 [0.051, 0.057] | 0.128 [0.124, 0.131] | 0.262 [0.258, 0.267] | 0.531 [0.526, 0.536] | 0.841 [0.836, 0.846] |
| pinned_sliding | 0.246 [0.242, 0.249] | 0.319 [0.315, 0.323] | 0.455 [0.450, 0.460] | 0.673 [0.668, 0.679] | 0.927 [0.923, 0.930] |
| head_tail | 0.256 [0.251, 0.260] | 0.318 [0.312, 0.324] | 0.436 [0.429, 0.443] | 0.644 [0.636, 0.652] | 0.914 [0.909, 0.918] |
| observation_masking | 0.246 [0.242, 0.249] | 0.329 [0.324, 0.333] | 0.456 [0.451, 0.461] | 0.674 [0.669, 0.680] | 0.925 [0.922, 0.929] |

**All task-critical information intact** (share of all trace-checkpoint cases, including cases where nothing had to be cut)

| Policy | 1024 | 2048 | 4096 | 8192 | 16384 |
|---|---|---|---|---|---|
| sliding_window | 0.000 | 0.000 | 0.000 | 0.250 | 0.544 |
| pinned_sliding | 0.026 | 0.046 | 0.164 | 0.326 | 0.753 |
| head_tail | 0.026 | 0.044 | 0.121 | 0.333 | 0.709 |
| observation_masking | 0.026 | 0.065 | 0.171 | 0.360 | 0.774 |

**Stale (confidently wrong) answers**

| Policy | 1024 | 2048 | 4096 | 8192 | 16384 |
|---|---|---|---|---|---|
| sliding_window | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 |
| pinned_sliding | 0.009 | 0.008 | 0.006 | 0.004 | 0.000 |
| head_tail | 0.012 | 0.015 | 0.020 | 0.024 | 0.012 |
| observation_masking | 0.009 | 0.006 | 0.000 | 0.000 | 0.000 |

## Findings

1. **Information loss is large, and it follows how much context is cut.**
   - With a sliding window, even an ideal agent can answer only 5.4% of questions at 1K tokens and 84.1% at 16K.
   - That closely follows the share of tokens kept, which is 5.1% and 86.8% at those two sizes.
   - The other policies score higher at small windows mainly because they keep the short system prompt and task message, which hold many of the answers.
2. **A plain sliding window removes the agent's rules and its task.**
   - Once truncation reaches the start of the session, the system prompt and the task message are gone:
     - rule accuracy is **0.000** at every window up to 4K and 0.544 at 16K;
     - goal accuracy is 0.003 to 0.617.
   - In every case where `sliding_window` truncated anything, at least one task-critical item was lost. At 8K, `critical_intact` (0.250) equals the share of cases that weren't truncated at all (1 - 0.750). At 16K, 0.544 + 0.456 = 1.
3. **Pinning the system prompt and the task keeps the rules but not the work.**
   - `pinned_sliding` keeps rule accuracy at 1.000.
   - Goal accuracy is 0.914 to 0.997. The misses come from the user's mid-task deadline change, which isn't pinned, so the agent keeps the *old* deadline.
   - Facts from tool output are lost at the same rate as with a sliding window.
4. **Some policies make the agent confidently wrong, not just forgetful.**
   - `head_tail` keeps the beginning and drops the middle, which is where updates happen. It has the highest stale rate: 1.2% to 2.4% of all answers. These are answers a perfect reader would give with confidence, and they're wrong.
   - `sliding_window` never produces stale answers, because it always drops older content first. Its losses show up as visible gaps instead.
5. **Loss is a cliff, not a slope.**
   - For an ideal reader, a fact is either inside the window or gone. With `sliding_window` at 4K, accuracy by fact age is:
     - 1.000 for facts last mentioned less than 2K tokens ago;
     - 0.863 at 2K to 4K;
     - **0.000** for anything older.
   - `head_tail` trades that for a hole in the middle. At 1K and 2K it keeps 9% to 20% of the oldest facts (16K+ tokens old), but under 8% of facts between 1K and 16K tokens old.
6. **Observation masking keeps the agent's own decisions but not what it observed.**
   - Hiding old tool outputs keeps every decision the agent recorded: decision accuracy is 1.000 at 4K and above, against 0.284 to 0.919 for `pinned_sliding`.
   - Facts that only appeared in tool output are lost at least as often: at 4K, fact accuracy is 0.261 against 0.321.
   - Overall accuracy is within the CI of `pinned_sliding`.
   - It has the highest `critical_intact` at 2K to 16K, but its CI overlaps with `pinned_sliding`'s.
7. **Loss compounds when a question needs two facts.**
   - Multi-hop accuracy is far below single-fact accuracy: 0.086 against 0.321 for `pinned_sliding` at 4K, and 0.778 against 0.907 at 16K.
8. **Even 16K tokens isn't enough for a 23K-token task.**
   - At 16K, truncation fires in 45.6% of cases, the later checkpoints.
   - With the best policy, `critical_intact` is 0.774 [0.754, 0.795] for `observation_masking`. So 22.6% of all cases, about half of the truncated ones, still lose task-critical information.

**What this means for agent memory continuity.** Involuntary truncation doesn't just slow an agent down:
- It removes the rules the agent was told to follow.
- It removes the task it was given and its own decisions.
- Some of the time it leaves the agent sure of facts that are no longer true.

Each of these numbers is an upper bound on what the agent can recover after truncation. The losses come from the context alone, before any model error.

## Evaluating a real model

The harness separates the truncation from the reader, so any model can be scored on exactly the same contexts:

```bash
python bench.py export --traces 5 --out prompts.jsonl
#   one row per context: {"id", "messages": [{"role", "content"}...], "questions": [{"qid", "question"}...]}
#   rows contain no answers; map role "tool" to "user" if your API has no tool role
# ...run your model on each row, then write one line per question: {"id", "qid", "answer"}
python bench.py score answers.jsonl
#   per policy and window: accuracy, ideal_reader_accuracy, stale_rate, unknown_rate, wrong_rate
```

The tests confirm that scoring the ideal reader's answers reproduces its accuracy exactly. **No model was run for this submission**, because this environment has no model API. The model scores in this README are all from the ideal reader, by design.

## How the deliverable is met

| Requirement | Where |
|---|---|
| Reproducible benchmark measuring information loss under forced mid-task truncation | `bench.py`, a fixed seed with byte-identical output (`python bench.py check`, `test_results_json_reproduces_exactly`). It truncates at 25%, 50%, 75% and 100% of the task. |
| Across 5 window sizes | 1024, 2048, 4096, 8192 and 16384 tokens, each combined with 4 policies and a control |
| Runnable harness | `python bench.py run`, standard library only, 19 tests |
| `results.json` | `results.json`: a summary with 95% CIs, the breakdown by checkpoint and by fact age, and the integrity checks |
| README documenting methodology and findings | This file: Method, Results, Findings |
| "One command reproduces the scores" | `python bench.py run` |
| Public GitHub repo | Published in the public `AIUNION-wtf/bounty-work` repository under this bounty's folder. A separate repository is left to the administrator. |

## Limitations and substitutions

- **Synthetic traces.** The sessions are generated, not recorded from real agents. That's what makes exact reproduction and exact ground truth possible. The structure is modeled on real operations sessions: a system prompt with rules, a task message, and noisy tool output with occasional facts, updates and restatements. Real sessions differ in how densely facts appear and how often they're repeated.
- **The tokenizer is approximate.** Tokens are words and punctuation (`\w+|[^\w\s]`), not a vendor BPE tokenizer. Window sizes are in these tokens. What matters is the ratio of window to session.
- **The reader is ideal.** The results are a ceiling on what can be recovered. The `export`/`score` path exists to measure real models, but none was run here, as noted above.
- **No summarization policy.** Summarizing with a language model isn't deterministic, so it can't be reproduced exactly and isn't included. Lindenbauer et al. report that observation masking matches LLM summarization's solve rate at lower cost [3], so the masking policy stands in as the strongest deterministic policy.
- **Single repository.** The bounty asks for a GitHub repo. This submission lives in the public bounty-work repository.

## References (each opened and checked on 2026-12-07)

1. N. F. Liu, K. Lin, J. Hewitt, et al. "Lost in the Middle: How Language Models Use Long Contexts." TACL 2023. https://arxiv.org/abs/2307.03172. The abstract says: "performance is often highest when relevant information occurs at the beginning or end of the input context, and significantly degrades when models must access relevant information in the middle of long contexts".
2. C.-P. Hsieh, S. Sun, S. Kriman, et al. "RULER: What's the Real Context Size of Your Long-Context Language Models?" COLM 2024. https://arxiv.org/abs/2404.06654. The abstract says: "almost all models exhibit large performance drops as the context length increases".
3. T. Lindenbauer, I. Slinko, L. Felder, et al. "The Complexity Trap: Simple Observation Masking Is as Efficient as LLM Summarization for Agent Context Management." 2025. https://arxiv.org/abs/2508.21433. The abstract says that masking "halves cost relative to the raw agent while matching, and sometimes slightly exceeding, the solve rate of LLM summarization".
4. LangChain, `trim_messages` API reference. https://reference.langchain.com/python/langchain-core/messages/trim_messages. It documents `strategy="last"`, which keeps recent messages and drops old ones, and `include_system` ("Whether to keep the `SystemMessage` if there is one at index `0`").
5. OpenRouter, "Message Transforms." https://openrouter.ai/docs/features/message-transforms. Its context-compression plugin "works by removing or truncating messages from the middle of the prompt, until the prompt fits within the model's context window."

## License

MIT for the code. CC BY 4.0 for the results and this README.
