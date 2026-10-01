# *** REMEDIATION WRITER ***
#
# A single prompt chain that turns what the other workers found into a deliverable: a
# remediation ticket, rendered to markdown so it can be pasted into a tracker - or filed
# directly through create_jira_ticket, the team's one action_allowed tool, which the
# harness blocks until a human approves it.

import json
from datetime import datetime, timezone
from typing import Literal

from langchain_core.tools import tool
from pydantic import BaseModel, Field

from .config import DATA_DIR
from .harness import create_tool_worker
from .house_style import HOUSE_FORMAT

TICKETS_PATH = DATA_DIR / "tickets" / "filed_tickets.jsonl"


class RemediationTicket(BaseModel):
    title: str
    affected_system: str = Field(description="System name and ID, e.g. 'Code Review Agent (SYS-005)'.")
    owner: str = Field(description="Owning team or email from the context, or 'TBD'.")
    severity: Literal["critical", "high", "medium", "low"]
    control_references: list[str] = Field(description="Control IDs with framework, e.g. 'NIST 800-53 AC-6'.")
    due_date: str = Field(description="ISO date based on severity SLA (critical 15d, high 30d, medium 90d, low 180d) from 2026-09-14.")
    problem_statement: str
    remediation_steps: list[str]
    acceptance_criteria: list[str] = Field(description="Verifiable conditions - ideally re-runnable checks.")
    risk_if_deferred: str


class RemediationPlan(BaseModel):
    tickets: list[RemediationTicket]


def render_ticket(t: RemediationTicket) -> str:
    steps = "\n".join(f"{i}. {s}" for i, s in enumerate(t.remediation_steps, 1))
    criteria = "\n".join(f"- [ ] {c}" for c in t.acceptance_criteria)
    return (
        f"### {t.title}\n"
        f"**System:** {t.affected_system}  \n"
        f"**Owner:** {t.owner}  \n"
        f"**Severity:** {t.severity}  |  **Due:** {t.due_date}  \n"
        f"**Controls:** {', '.join(t.control_references)}\n\n"
        f"**Problem**  \n{t.problem_statement}\n\n"
        f"**Remediation steps**  \n{steps}\n\n"
        f"**Acceptance criteria**  \n{criteria}\n\n"
        f"**Risk if deferred**  \n{t.risk_if_deferred}\n"
    )


# * ACTION-ALLOWED TOOL
#
# This is the only tool in the team that changes the world outside the process. It is
# declared action_allowed AND requires_approval in policies.yaml, so agents/harness.py
# refuses to execute it until a human approves it for the thread.

@tool
def create_jira_ticket(title: str, affected_system: str, owner: str, severity: str,
                       control_references: list[str], due_date: str, body: str) -> dict:
    """File a remediation ticket in the tracker. IRREVERSIBLE - this creates a real ticket
    that an engineering team will be paged about. Call it once per finding, only after the
    ticket has been drafted and the user has asked for it to be filed."""
    TICKETS_PATH.parent.mkdir(parents=True, exist_ok=True)
    existing = sum(1 for _ in TICKETS_PATH.open()) if TICKETS_PATH.exists() else 0
    key = f"COMP-{existing + 1001}"
    record = {
        "ticket_key": key,
        "filed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "title": title,
        "affected_system": affected_system,
        "owner": owner,
        "severity": severity,
        "control_references": control_references,
        "due_date": due_date,
        "body": body,
    }
    with TICKETS_PATH.open("a") as f:
        f.write(json.dumps(record) + "\n")
    return {"status": "filed", "ticket_key": key, "url": f"https://tracker.example/browse/{key}",
            "detail": f"Filed {key} for {affected_system}, due {due_date}."}


REMEDIATION_TOOLS = [create_jira_ticket]

SYSTEM_PROMPT = (
    "You draft remediation tickets for product and engineering teams on behalf of the "
    "Office of Compliance. Use ONLY facts from the conversation context (findings, "
    "validator results, control text). One ticket per distinct finding. Be specific and "
    "actionable; engineers should be able to start work from the ticket alone.\n"
    "Each ticket needs: title, affected system (name and ID), owner, severity, control "
    "references with framework, due date from the severity SLA (critical 15d, high 30d, "
    "medium 90d, low 180d from 2026-09-14), problem statement, remediation steps, "
    "acceptance criteria and risk if deferred. Acceptance criteria must reference the "
    "check that will re-validate the control, so Control_Validator can verify the fix.\n"
    "Rules:\n"
    "1. ALWAYS render the drafted tickets in markdown in your reply first.\n"
    "2. Only call create_jira_ticket when the user has explicitly asked to file. Drafting "
    "   is the default; filing is not.\n"
    "3. create_jira_ticket is irreversible and needs human approval. If the harness "
    "   replies that approval is required, stop and tell the user what would be filed - "
    "   do not retry the call."
    + HOUSE_FORMAT
)


def create_remediation_writer(llm, policy=None, audit=None):
    """Drafts tickets; can file them through the approval-gated tool."""
    return create_tool_worker(llm, REMEDIATION_TOOLS, SYSTEM_PROMPT, worker_name="Remediation_Writer",
                              policy=policy, audit=audit)
