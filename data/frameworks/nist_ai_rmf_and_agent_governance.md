# NIST AI Risk Management Framework (AI RMF 1.0) - selected subcategories, plus
# agentic-system governance guidance (summary)

Framework: NIST AI RMF. Summaries for RAG demonstration.

## GOVERN-1.1 - Legal and regulatory requirements
Legal and regulatory requirements involving AI are understood, managed, and documented.
Every AI system in production is recorded in an AI inventory with an accountable owner.

## GOVERN-1.7 - Decommissioning
Processes and procedures are in place for decommissioning and phasing out AI systems
safely.

## MAP-1.1 - Intended purpose and context
Intended purposes, potentially beneficial uses, context-specific laws, norms and
expectations, and prospective settings in which the AI system will be deployed are
understood and documented. For agentic systems this is captured in an agent manifest.

## MAP-3.4 - Operator and practitioner proficiency
Requirements for operators and practitioners, including oversight responsibilities, are
defined.

## MEASURE-2.6 - Safety and human oversight
The AI system is evaluated regularly for safety risks. Mechanisms for human oversight -
including a human-in-the-loop approval for irreversible or high-impact actions - are
implemented and tested.

## MEASURE-2.7 - Security and resilience
AI system security and resilience, including prompt injection and tool misuse, are
evaluated and documented.

## MANAGE-2.2 - Mechanisms to sustain value and deactivate
Mechanisms are in place and applied to sustain the value of deployed AI systems, and to
supersede, disengage, or deactivate AI systems that demonstrate performance or outcomes
inconsistent with intended use (a kill switch).

## MANAGE-4.1 - Post-deployment monitoring
Post-deployment AI system monitoring plans are implemented, including mechanisms for
capturing and evaluating input from users and incident response.

## Agent manifest standard (internal, illustrative)
Every autonomous or tool-using agent deployed to production must publish a manifest with:
- agent_id and accountable owner
- intended_purpose (MAP-1.1)
- allowed_tools - an explicit allowlist; wildcard tool access is not permitted (AC-6)
- irreversible_actions and the human_oversight gate applied to each (MEASURE-2.6)
- kill_switch procedure and who can invoke it (MANAGE-2.2)
- data_retention policy for prompts, tool outputs, and logs
- registered_in_ai_inventory = true (GOVERN-1.1)
