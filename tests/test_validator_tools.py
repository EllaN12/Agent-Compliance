# Deterministic checks - no LLM, no API key.
# Run from 05_agentic_compliance_team/:  python tests/test_validator_tools.py

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agents.control_validator import (  # noqa: E402
    check_agent_manifest,
    check_iam_least_privilege,
    check_ssh_hardening,
    check_tls_configuration,
    check_vulnerability_sla,
    list_evidence_files,
)

EXPECTED = [
    (check_iam_least_privilege, "iam_policy_ci_runner.json", "FAIL"),
    (check_iam_least_privilege, "iam_policy_lit_review_agent.json", "PASS"),
    (check_ssh_hardening, "sshd_config_bastion", "FAIL"),
    (check_ssh_hardening, "sshd_config_build_host", "PASS"),
    (check_tls_configuration, "tls_config_lb.json", "FAIL"),
    (check_agent_manifest, "agent_manifest_code_review.json", "FAIL"),
    (check_agent_manifest, "agent_manifest_compliance_triage.json", "PASS"),
]


def main():
    failures = 0
    print("evidence files:", list_evidence_files.invoke({}))
    for tool_fn, evidence, expected in EXPECTED:
        result = tool_fn.invoke({"evidence_file": evidence})
        ok = result["status"] == expected
        failures += not ok
        print(f"{'ok ' if ok else 'BAD'} {tool_fn.name:28s} {evidence:40s} {result['status']:5s} {result['detail'][:80]}")

    # path traversal must be refused
    result = check_ssh_hardening.invoke({"evidence_file": "../../team.py"})
    ok = result["status"] == "ERROR"
    failures += not ok
    print(f"{'ok ' if ok else 'BAD'} traversal guard -> {result['status']}")

    for system_id in ["SYS-001", "SYS-005"]:
        result = check_vulnerability_sla.invoke({"system_id": system_id})
        print(f"ok  {'check_vulnerability_sla':28s} {system_id:40s} {result['status']:5s} {result['detail'][:80]}")

    print("\nALL PASS" if not failures else f"\n{failures} FAILURE(S)")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
