# *** WORKER OUTCOME ***
#
# How a worker tells the supervisor whether asking again could help. Every worker ends its
# reply with one STATUS line; team.py reads it, removes it from the reply, and shows it to
# the supervisor. Without it, "I cannot see that file" and a real answer look alike, and the
# supervisor re-asks a worker that has no way to answer.
#
# This is the worker's account of its own reply, not a check result: PASS/FAIL still comes
# only from tools.

import re

ANSWERED, PARTIAL, CANNOT_ANSWER = "answered", "partial", "cannot_answer"

STATUS_FORMAT = """

LAST LINE
End every reply with exactly one line in this form. The application removes it before the
reader sees the reply:
STATUS: answered
STATUS: partial - <what is still missing>
STATUS: cannot_answer - <what you would need, and why you do not have it>

Judge it against what the user asked of you. Use answered when the question is answered,
including when the answer is negative or a check FAILS, and when the only things left out are
extras the user did not ask for. A definition or assumption you chose and stated in the reply
does not make it partial. Use partial when asking you again, with guidance, could fill
the gap. Use cannot_answer when the information is outside what you can reach, so that asking
you again would not help.
"""

_LINE = re.compile(r"\n?[ \t>*_`]*STATUS:[ \t*_`]*(answered|partial|cannot_answer)\b[*_`]*([^\n]*)\s*\Z")
_UNFINISHED = re.compile(r"(?:\A|\n)[ \t>*_`]*STATUS:[^\n]*\s*\Z")


def split_outcome(text: str) -> tuple[str, str, str]:
    """-> (reply without the status line, outcome, what is missing).

    A reply with no status line counts as answered: that is how every reply was read before
    the line existed, and the call cap in team.py still bounds the turn.
    """
    m = _LINE.search(text)
    if not m:
        return text, ANSWERED, ""
    return text[:m.start()].rstrip(), m.group(1), m.group(2).strip(" \t-\u2013\u2014:*_`")


def hide_status(text: str) -> str:
    """For text still streaming, where the status line may be half written."""
    return _UNFINISHED.sub("", text)
