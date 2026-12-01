"""The audit trail is also the spend ledger, so where it lives decides whether a cap works.

agents/budget.py computes spend by reading the trail back. On a container filesystem that
trail is per-instance and lost on restart, which on Cloud Run at --min-instances 0 turns a
"monthly" cap into "since this container happened to start". Pointing it at shared storage
fixes that only if concurrent instances do not write the same file - object stores have no
append semantics. Hence one file per process, and reads that merge them.
"""

import importlib
import json
import os
from datetime import UTC

import pytest

import agents.harness as harness


@pytest.fixture
def audit_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_AUDIT_PATH", str(tmp_path / "trace.jsonl"))
    importlib.reload(harness)
    yield tmp_path
    monkeypatch.delenv("AGENT_AUDIT_SHARD", raising=False)
    importlib.reload(harness)


def make(shard=None):
    if shard is None:
        os.environ.pop("AGENT_AUDIT_SHARD", None)
    else:
        os.environ["AGENT_AUDIT_SHARD"] = shard
    return harness.AuditLog()


def test_unsharded_keeps_one_file(audit_dir):
    a = make()
    a.write({"span": "model", "thread_id": "t", "worker": "w"})
    assert a.path.name == "trace.jsonl"
    assert len(a.read()) == 1


def test_auto_gives_each_process_its_own_file(audit_dir):
    a, b = make("auto"), make("auto")
    assert a.path != b.path, "two processes would append to the same object"
    assert a.path.name.startswith("trace-") and a.path.name.endswith(".jsonl")


def test_a_read_sees_every_shard(audit_dir):
    """The point of the whole exercise: spend computed on one instance must include spend
    from the other, or max-instances 2 doubles the real cap."""
    a, b = make("one"), make("two")
    a.write({"span": "model", "thread_id": "t", "worker": "w", "output_tokens": 100})
    b.write({"span": "model", "thread_id": "t", "worker": "w", "output_tokens": 200})
    assert sorted(r["output_tokens"] for r in make("one").read()) == [100, 200]


def test_shards_merge_in_timestamp_order(audit_dir):
    """tool_trajectory feeds the trajectory evals and ui_stream slices a turn by ts."""
    a, _b = make("one"), make("two")
    (audit_dir / "trace-one.jsonl").write_text(
        json.dumps({"ts": "2026-10-01T10:00:02", "span": "tool", "tool": "second",
                    "thread_id": "t", "worker": "w"}) + "\n")
    (audit_dir / "trace-two.jsonl").write_text(
        json.dumps({"ts": "2026-10-01T10:00:01", "span": "tool", "tool": "first",
                    "thread_id": "t", "worker": "w"}) + "\n")
    assert [r["tool"] for r in a.tool_trajectory("t")] == ["first", "second"]


def test_a_half_written_line_does_not_lose_the_rest(audit_dir):
    """Another instance may be mid-flush on shared storage. One torn line must not take the
    ledger with it, or a partial write would read as zero spend."""
    a = make("one")
    a.write({"span": "model", "thread_id": "t", "worker": "w", "output_tokens": 50})
    with open(a.path, "a") as f:
        f.write('{"span": "model", "output_tok')      # torn
    assert [r["output_tokens"] for r in a.read()] == [50]


def test_spend_adds_up_across_shards(audit_dir):
    import agents.budget as budget
    importlib.reload(budget)
    from datetime import datetime
    a, b = make("one"), make("two")
    for log in (a, b):
        log.write({"span": "model", "thread_id": "t", "worker": "w",
                   "input_tokens": 1_000_000, "output_tokens": 0})
    since = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    assert budget.spend_since(a, since, "claude-sonnet-5") == pytest.approx(4.00)  # 2 x $2.00
