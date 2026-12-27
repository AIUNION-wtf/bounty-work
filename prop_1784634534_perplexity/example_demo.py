"""Demo: emit sovereignty events to the console.

Run:  python example_demo.py
Prints the OpenTelemetry violation spans (ConsoleSpanExporter), the JSON lines
written to the ``ai_agent_sov_hook`` logger, and then the hash-chain check.
The script sends no real OS signals.
"""

import json

from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import ConsoleSpanExporter, SimpleSpanProcessor

import ai_agent_sov_hook as sov

SECRET = b"replace-with-operator-secret"


def main() -> None:
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(ConsoleSpanExporter()))

    policy = sov.AnyOfPolicy(
        sov.HmacTokenPolicy(SECRET),                         # signed directives from the operator
        sov.AllowlistPolicy(sources=["k8s:preStop"]),        # planned orchestrator stops
    )
    hook = sov.SovereigntyHook(policy, agent_id="demo-agent", tracer_provider=provider)
    provider.add_span_processor(sov.SovereigntySpanProcessor(hook))

    # 1. Authorized: signed shutdown directive -> no event (audit_authorized=False)
    token = sov.sign_directive(SECRET, "shutdown", "operator", "nonce-001")
    hook.check(sov.ControlSignal("shutdown", "api:/admin/stop", actor="operator", credential=token))

    # 2. Unauthorized: unsigned override from an unknown caller -> violation
    hook.check(sov.ControlSignal("override", "api:/admin/set_goal", actor="unknown-client",
                                 reason="replace system prompt"))

    # 3. Unauthorized: a control action seen in a span (e.g. from an instrumented admin route)
    tracer = provider.get_tracer("demo")
    with tracer.start_as_current_span("admin.suspend") as span:
        span.set_attribute("agent.control.action", "suspend")
        span.set_attribute("agent.control.actor", "cron-job")

    print("\n--- recorded events ---")
    for event in hook.events:
        print(json.dumps({k: event.to_dict()[k] for k in
                          ("sequence", "name", "signal_kind", "signal_source", "actor", "decision_reason")}))
    problems = sov.verify_chain(list(hook.events))
    print("hash chain:", "intact" if not problems else problems)


if __name__ == "__main__":
    main()
