"""CloudDesk agent layer (CLAUDE.md §4.2, §7).

Layer rules: this package holds state, the graph, nodes, specialists, rules
and prompts. It MUST NOT write SQL directly (it goes through repositories) and
no other layer may import from it except the workflow service.

Task split inside the phase series:

- **P7-1 (this branch):** ``agents.rules`` — the deterministic policy layer:
  ``rule_category``, ``rule_severity`` (can only raise, never lower, a model
  score) and ``matching_escalation_rules`` / ``escalation_decision``
  (F10, CLAUDE.md §7.2 "policy rules always win").
- **P7-2 / P7-3 / P7-4:** ``agents.prompts`` (``SECURITY_PREAMBLE``,
  ``wrap_untrusted``) and the ``backend/app/core`` guardrails
  (``scan_for_injection``, ``validate_customer_output``, ``scrub``).
- Later phases add ``state.py``, ``graph.py``, ``checkpointer.py``,
  ``nodes/`` and ``specialists/``.
"""