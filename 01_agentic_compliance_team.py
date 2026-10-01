# AGENTIC COMPLIANCE TEAM - walkthrough script
#
# Run from this directory:  python 01_agentic_compliance_team.py
# Requires AWS_REGION + ANTHROPIC_AWS_WORKSPACE_ID (env or ../../credentials.yml) and AWS credentials.

from team import create_team, get_sqlite_checkpointer, run

# * BUILD THE TEAM (in-memory checkpointer keeps the walkthrough self-contained)

from langgraph.checkpoint.memory import InMemorySaver

app = create_team(checkpointer=InMemorySaver())

# app.get_graph().draw_mermaid_png()  # render the graph

# * 1. RISK ANALYSIS - which controls apply?

run(app, "An engineering team wants to deploy an agent that can merge pull requests on its own. "
         "Which controls apply, across all frameworks?", thread_id="demo")

# * 2. TRIAGE - what is overdue right now?

run(app, "Show me a bar chart of open findings past their SLA by owner team, and tell me "
         "which team is furthest behind.", thread_id="demo")

# * 3. VALIDATE - check the evidence

run(app, "Validate the code review agent manifest and the CI runner IAM policy.", thread_id="demo")

# * 4. REMEDIATE - turn failures into tickets

run(app, "Draft remediation tickets for everything that failed validation.", thread_id="demo")

# * PERSISTENT MEMORY across sessions
# app = create_team(checkpointer=get_sqlite_checkpointer())
