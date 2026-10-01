# Synthetic "after the fix" evidence, so the remediation loop can close on evidence.
#
# Every file here is the remediated twin of an existing failing evidence file. Running
# verify_remediation against the original returns FAIL (finding stays open); running it
# against the _remediated twin returns PASS (finding is eligible to close). That pair is
# what makes the closed loop demonstrable end to end without touching a real system.
#
#   python data/build_remediated_evidence.py

import json
from pathlib import Path

EVIDENCE_DIR = Path(__file__).resolve().parent / "evidence"

# --- SYS-001 Research Data Lake -------------------------------------------------------
# F-0004 (CM-6, high, open) "Root login permitted over SSH"
SSHD_BASTION_REMEDIATED = """# sshd_config - bastion host (SYS-001)
# remediated 2026-09-18 under COMP-1001
Port 22
Protocol 2
PermitRootLogin no
PasswordAuthentication no
PubkeyAuthentication yes
X11Forwarding no
MaxAuthTries 3
"""

# F-0003 (SC-8, high, in_progress) "TLS 1.0 accepted by load balancer"
# The data lake had no TLS evidence on file; both states are provided.
TLS_DATALAKE = {
    "listener": "research-data-lake-lb-443",
    "system_id": "SYS-001",
    "min_protocol_version": "TLSv1.0",
    "cipher_suites": [
        "TLS_AES_256_GCM_SHA384",
        "TLS_ECDHE_RSA_WITH_AES_128_GCM_SHA256",
        "TLS_RSA_WITH_3DES_EDE_CBC_SHA",
    ],
}
TLS_DATALAKE_REMEDIATED = {
    "listener": "research-data-lake-lb-443",
    "system_id": "SYS-001",
    "remediated_under": "COMP-1002",
    "min_protocol_version": "TLSv1.2",
    "cipher_suites": [
        "TLS_AES_256_GCM_SHA384",
        "TLS_ECDHE_RSA_WITH_AES_128_GCM_SHA256",
    ],
}

# --- SYS-007 Learning Platform API ----------------------------------------------------
TLS_LB_REMEDIATED = {
    "listener": "learning-api-lb-443",
    "system_id": "SYS-007",
    "remediated_under": "COMP-1003",
    "min_protocol_version": "TLSv1.2",
    "cipher_suites": [
        "TLS_AES_256_GCM_SHA384",
        "TLS_ECDHE_RSA_WITH_AES_128_GCM_SHA256",
    ],
}

# --- SYS-005 Code Review Agent --------------------------------------------------------
# F-0026 (MANAGE-2.2, critical, open) "Agent lacks kill-switch / deactivation procedure"
MANIFEST_CODE_REVIEW_REMEDIATED = {
    "agent_id": "code-review-agent",
    "system_id": "SYS-005",
    "owner": "devprod@example.com",
    "remediated_under": "COMP-1004",
    "intended_purpose": "Review pull requests and post suggested changes as comments.",
    "allowed_tools": ["github.read_pr", "github.post_comment", "github.merge_pr"],
    "irreversible_actions": ["github.merge_pr"],
    "human_oversight": {"github.merge_pr": "requires_approval"},
    "kill_switch": {
        "procedure": "Revoke the code-review-agent GitHub App installation token; on-call: devprod@example.com",
        "tested_at": "2026-09-16",
    },
    "data_retention_days": 30,
    "registered_in_ai_inventory": True,
}

# --- SYS-002 Model Training Cluster ---------------------------------------------------
IAM_CI_RUNNER_REMEDIATED = {
    "principal": "svc-ci-runner@example.com",
    "system_id": "SYS-002",
    "remediated_under": "COMP-1005",
    "Version": "2012-10-17",
    "Statement": [
        {
            "Sid": "ReadArtifacts",
            "Effect": "Allow",
            "Action": ["s3:GetObject", "s3:ListBucket"],
            "Resource": ["arn:aws:s3:::ml-artifacts", "arn:aws:s3:::ml-artifacts/*"],
        },
        {
            "Sid": "WriteBuildLogs",
            "Effect": "Allow",
            "Action": ["s3:PutObject"],
            "Resource": ["arn:aws:s3:::ml-build-logs/*"],
        },
    ],
}

FILES = {
    "sshd_config_bastion_remediated": SSHD_BASTION_REMEDIATED,
    "tls_config_datalake.json": TLS_DATALAKE,
    "tls_config_datalake_remediated.json": TLS_DATALAKE_REMEDIATED,
    "tls_config_lb_remediated.json": TLS_LB_REMEDIATED,
    "agent_manifest_code_review_remediated.json": MANIFEST_CODE_REVIEW_REMEDIATED,
    "iam_policy_ci_runner_remediated.json": IAM_CI_RUNNER_REMEDIATED,
}


def main() -> None:
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    for name, content in FILES.items():
        path = EVIDENCE_DIR / name
        path.write_text(content if isinstance(content, str) else json.dumps(content, indent=2) + "\n")
        print(f"wrote {path.relative_to(EVIDENCE_DIR.parent.parent)}")


if __name__ == "__main__":
    main()
