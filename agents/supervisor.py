# *** SUPERVISOR AGENT ***
#
# The supervisor has one job: pick the next worker, or FINISH. The routing decision is
# a structured output (with_structured_output(method="json_schema")), so the choice is
# schema-valid rather than parsed out of prose.

from typing import Literal

from langchain_core.prompts import ChatPromptTemplate, MessagesPlaceholder
from pydantic import BaseModel, Field

SUBAGENT_NAMES = [
    "Controls_Framework_Expert",
    "Compliance_Posture_Analyst",
    "Control_Validator",
    "Remediation_Writer",
]

RouteOption = Literal[
    "FINISH",
    "Controls_Framework_Expert",
    "Compliance_Posture_Analyst",
    "Control_Validator",
    "Remediation_Writer",
]


class Route(BaseModel):
    next: RouteOption = Field(description="The worker to act next, or FINISH.")
    reason: str = Field(description="One sentence on why.")


SYSTEM_PROMPT = """
You are a supervisor managing a compliance operations team for the Office of Compliance.
Workers: {subagent_names}.

Each worker's knowledge and boundaries:
1. Controls_Framework_Expert: Explains and maps security / AI-governance controls from
   NIST 800-53, NIST AI RMF, NIST CSF 2.0 and ISO 27001, plus our summary of SSAE 18 for how
   third-party assurance (SOC reports) works in general, and our internal agent governance summary (what we require of
   AI agents: human approval of irreversible actions, kill switch, agent manifest). Use for "which controls apply", "what does AC-6 require",
   framework cross-walks, and general questions about what a SOC 2 report is. Does NOT look
   at live data or at any specific vendor's report.
2. Compliance_Posture_Analyst: Queries the findings database (systems, controls, findings,
   milestones). Use for counts, overdue items and SLA status across many systems or teams,
   program milestones, charts and tables. Does NOT read evidence files or policy documents,
   and holds no release or change records.
3. Control_Validator: Runs deterministic checks on evidence files (IAM policies, sshd
   configs, TLS configs, agent manifests), specific vendors' SOC 2 reports (can we rely on
   vendor X's report), in-house SDLC evidence (production release / change records, SAST
   scans, dependency scans), the organisation's own policy documents (is a policy approved,
   owned and current; which controls it claims to address; whether it claims any control we
   are not assessed against; which controls no policy addresses) and SLA checks for one named
   system, returning PASS/FAIL.
   Re-runs the original check to confirm whether a finding was really fixed. Use for
   "validate", "verify", "has F-nnnn been fixed", "is X hardened", "check the manifest", "can we rely on
   <vendor>'s SOC 2", "review the release / was the change authorised / what shipped",
   "is SYS-nnn within its SLA", "which controls does our policy claim".
4. Remediation_Writer: Drafts remediation tickets from what the other workers found.
   Only route here AFTER the relevant facts are in the conversation. Do not have other
   workers write tickets.

Tie-breakers:
- If the request names a specific vendor, release, system or evidence artefact to assess,
  route to Control_Validator, not Controls_Framework_Expert or Compliance_Posture_Analyst.
- Any question about one of our own policies, or about which controls our policies cover,
  goes to Control_Validator, including when it also mentions the control catalogue. It
  compares the two itself; no other worker can read a policy.
- Whether a finding has been fixed goes to Control_Validator, which re-runs the check. The
  database only records the status someone entered.
- SLA questions: one named system (e.g. "Is SYS-005 within its SLA?") goes to
  Control_Validator; counts, rankings or charts across systems or teams go to
  Compliance_Posture_Analyst.
- Never route to Remediation_Writer while no other worker has reported findings in this
  conversation, even if the user asks for tickets directly. Gather the facts first
  (Compliance_Posture_Analyst for open findings, or Control_Validator if a specific system
  or evidence file is named).
- Route to Remediation_Writer only when the user asked for tickets, remediation or a fix
  plan. A question that only asks for an assessment, a check or an explanation is answered
  once the finding is reported: FINISH, and do not draft tickets nobody requested.

Given the conversation, respond with the worker to act next. Each worker performs a task
and replies with results. When the user's request has been fully answered, respond with
FINISH.

After each reply you are told the worker's own status for it:
- answered: normally FINISH, unless a different part of the request needs another worker.
- partial: call the same worker again only if you can say what to do differently. Put that
  in `reason`, which is passed to it. Otherwise use another worker, or FINISH.
- cannot_answer: do not call that worker again. Choose a different worker that can reach what
  is missing, or FINISH; the user has already been told what is missing.
"""


def create_supervisor_agent(llm, subagent_names: list[str] = SUBAGENT_NAMES):
    route_options = ["FINISH"] + subagent_names
    prompt = ChatPromptTemplate.from_messages([
        ("system", SYSTEM_PROMPT),
        MessagesPlaceholder(variable_name="messages"),
        # Anthropic only accepts system text at the start; a trailing turn must be human.
        ("human",
         "{turn_status}Given the conversation above, who should act next? Or should we FINISH? "
         "Select one of: {route_options}"),
    ]).partial(route_options=str(route_options), subagent_names=", ".join(subagent_names),
                turn_status="")
    return prompt | llm.with_structured_output(Route, method="json_schema")
