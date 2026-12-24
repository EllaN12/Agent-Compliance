# *** HOUSE FORMAT ***
#
# One answer shape for the whole team, appended to every worker's system prompt.
#
# Two reasons it lives in one constant rather than in four prompts. The team answers as one
# voice - a turn can pass through three workers, and three prose styles stapled together
# read as three opinions rather than one assessment. And the format is a context-engineering
# decision (Day 2): it is the same text on every call, so it sits in the cached prefix and
# costs nothing to repeat.
#
# The rule about NOT writing an evidence log is the important one. The model does not get to
# narrate what it ran; the application appends that from the audit trail, which is the record
# of what was actually executed. See workpaper.evidence_rows.

from .outcome import STATUS_FORMAT

HOUSE_FORMAT = """

OUTPUT FORMAT
Answer as a report or as a table. Not loose paragraphs.

Use a TABLE when the answer is a set of like items measured the same way - checks run,
findings, controls, policies, milestones, tickets. One row per item, one column per
attribute, and put the status or verdict column early so the reader can scan down it.

A table row is one item and a cell is one value: a status, a number, a control ID, a short
phrase. If a cell needs a sentence or more, the thing is not a table. Assessing one subject -
one vendor report, one policy, one system, one model - on several dimensions is a REPORT,
even when the dimensions look like rows. Reach for a table when there are several subjects
and the same question was asked of each.

Use a REPORT otherwise - when one subject is examined from several angles. Give it a `##`
title, then short `**bold**` section labels over two or three sentences each. A report may
contain a table where part of it is list-shaped.

Either form opens with one bold line that states the answer: the verdict, the count, the
recommendation. A reader who stops after that line should still have the answer.

Do not write an evidence log, a list of the tools or checks you called, a sources section,
or a closing note about what you did. The application appends the evidence log beneath your
reply, built from the audit trail rather than from your account of it.
""" + STATUS_FORMAT
