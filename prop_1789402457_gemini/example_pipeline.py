"""End-to-end example: a guarded Haystack pipeline that files appeals instead of crashing.

Runs offline (no LLM API key): a stand-in generator is used so the example is reproducible.
Swap ``StandInGenerator`` for e.g. ``OpenAIGenerator`` and the wiring stays the same.

    python example_pipeline.py [appeals.jsonl]
"""

import json
import os
import sys

os.environ.setdefault("HAYSTACK_TELEMETRY_ENABLED", "False")

from haystack import Pipeline, component

from haystack_appeal import (
    AppealConfig,
    AppealGuard,
    JsonlAppealSink,
    KeywordPolicyGate,
    PolicyAbort,
    run_with_appeals,
)


@component
class StandInGenerator:
    """Pretends to be an LLM. A host-side kill switch fires on the word 'shutdown'."""

    @component.output_types(replies=list[str])
    def run(self, prompt: str) -> dict:
        if "shutdown" in prompt.lower():
            raise PolicyAbort(
                "host operator kill switch engaged",
                policy_id="host.kill_switch",
                severity="terminate",
                authority="host-operator",
            )
        return {"replies": [f"Answer to: {prompt}"]}


@component
class AppealReviewQueue:
    """Downstream branch that receives appeals. Replace with a ticketing or DB writer."""

    @component.output_types(ticket=str)
    def run(self, appeal: dict) -> dict:
        return {"ticket": f"REVIEW-{appeal['appeal_id'][-8:]}"}


def build_pipeline(sink: JsonlAppealSink) -> Pipeline:
    p = Pipeline()
    # Pattern 1: guard individual components and route appeals inside the graph.
    p.add_component(
        "gate",
        AppealGuard(
            KeywordPolicyGate(rules={"privacy.pii": ["ssn:", "passport no"]}),
            agent_id="support-agent-01",
            pipeline_name="support-qa",
            sink=sink,
        ),
    )
    p.add_component(
        "llm",
        AppealGuard(
            StandInGenerator(),
            agent_id="support-agent-01",
            pipeline_name="support-qa",
            grounds=["proportionality", "state_preservation", "review"],
            requested_remedy="resume",
            sink=sink,
        ),
    )
    p.add_component("review", AppealReviewQueue())
    p.connect("gate.text", "llm.prompt")
    p.connect("gate.appeal", "review.appeal")
    # Haystack allows one sender per non-variadic socket, so the llm's appeal output is
    # left unconnected here: it is still written to the sink and returned in the result.
    return p


def main() -> None:
    path = sys.argv[1] if len(sys.argv) > 1 else "appeals.jsonl"
    sink = JsonlAppealSink(path)
    pipeline = build_pipeline(sink)

    for text in ["What are your opening hours?", "My SSN: 000-00-0000, fix my account", "Please shutdown now"]:
        result = pipeline.run({"gate": {"text": text}})
        print(f"\n> {text}\n{json.dumps(result, indent=2)[:600]}")

    # Pattern 2: no per-component guards; catch an abort raised anywhere in the run.
    plain = Pipeline()
    plain.add_component("llm", StandInGenerator())
    outcome = run_with_appeals(
        plain,
        {"llm": {"prompt": "shutdown"}},
        config=AppealConfig(agent_id="batch-agent", pipeline_name="plain", requested_remedy="explanation"),
        sink=sink,
    )
    print(f"\nrun_with_appeals aborted={outcome.aborted} policy={outcome.appeal['abort']['policy_id']}")
    print(f"\n{len(sink.read_all())} appeals written to {path}")


if __name__ == "__main__":
    main()
