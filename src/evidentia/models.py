"""One turn with an outside model (part 4 section on budgets, part 8 section 5): the gate sends, the ledger records.

Each send the gate writes as sent, whether the provider answered or failed, leaves one AgentStepRecorded{model_call}
carrying the line's gate_seq and the HMAC of the prompt (8.L4), so the gate log and the ledger can be checked against
each other, and the budget counts the tokens from the ledger (4.Q1). A send the gate denied called no model and leaves
no step: the gate log holds it.
"""

from __future__ import annotations

from .canon import content_hash
from .gate import Gate
from .tools import Toolbox


def model_turn(gate: Gate, tb: Toolbox, *, session: str, case_id: str, segments, agent_id: str, agent_version: str,
               phase: str = "investigating") -> dict:
    """Send through the gate and record the call. Returns the gate's answer with the step_id when a step was written."""
    got = gate.send(session=session, case_id=case_id, segments=segments)
    if got["decision"] == "denied":
        return got
    ok = got["decision"] == "sent"
    step_id = tb.record_model_call(
        agent_id=agent_id, agent_version=agent_version, case_id=case_id, phase=phase,
        prompt_hmac=got["prompt_hmac"], tokens_in=got["tokens_in"], tokens_out=got["tokens_out"] if ok else 0,
        status="ok" if ok else "error", error_class=None if ok else got["error_class"],
        output_hash=got["reply_hmac"] if ok else content_hash({"error": got["code"]}), gate_seq=got["gate_seq"],
        model=f"{got['provider']}/{got['model']}")
    return got | {"step_id": step_id}
