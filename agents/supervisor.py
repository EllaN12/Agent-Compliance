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
   NIST 800-53, NIST AI RMF, NIST CSF 2.0 and ISO 27001, plus SSAE 18 for how third-party
   assurance works. Use for "which controls apply", "what does AC-6 require", framework
   cross-walks, and questions about SOC 2 reports and reliance. Does NOT look at live data.
2. Compliance_Posture_Analyst: Queries the findings database (systems, controls, findings,
   milestones). Use for counts, overdue items, SLA status, program milestones, charts and
   tables. Does NOT read evidence files.
3. Control_Validator: Runs deterministic checks on evidence files (IAM policies, sshd
   configs, TLS configs, agent manifests) and SLA checks per system, returning PASS/FAIL.
   Use for "validate", "verify", "is X hardened", "check the manifest".
4. Remediation_Writer: Drafts remediation tickets from what the other workers found.
   Only route here AFTER the relevant facts are in the conversation. Do not have other
   workers write tickets.

Given the conversation, respond with the worker to act next. Each worker performs a task
and replies with results. A worker should not be called twice in a row for the same
request unless it explicitly asked for more information. When the user's request has been
fully answered, respond with FINISH.
"""


def create_supervisor_agent(llm, subagent_names: list[str] = SUBAGENT_NAMES):
    route_options = ["FINISH"] + subagent_names
    prompt = ChatPromptTemplate.from_messages([
        ("system", SYSTEM_PROMPT),
        MessagesPlaceholder(variable_name="messages"),
        # Anthropic only accepts system text at the start; a trailing turn must be human.
        ("human",
         "Given the conversation above, who should act next? Or should we FINISH? "
         "Select one of: {route_options}"),
    ]).partial(route_options=str(route_options), subagent_names=", ".join(subagent_names))
    return prompt | llm.with_structured_output(Route, method="json_schema")
