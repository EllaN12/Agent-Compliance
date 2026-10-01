# NIST SP 800-53 Rev. 5 - selected controls (summary)

Framework: NIST 800-53. Control summaries for RAG demonstration.

## AC-2 - Account management
Accounts are defined, created, enabled, modified, disabled, and removed in accordance with
policy. Shared and service accounts are inventoried and reviewed.

## AC-3 - Access enforcement
Approved authorizations for logical access are enforced by the system.

## AC-6 - Least privilege
Only the authorizations necessary to accomplish assigned tasks are granted to users and
processes acting on behalf of users. Wildcard actions ("*") on wildcard resources ("*")
for non-break-glass principals violate least privilege.

## CM-2 - Baseline configuration
A current baseline configuration of the system is developed, documented, and maintained.

## CM-6 - Configuration settings
Mandatory configuration settings reflecting the most restrictive mode consistent with
operational requirements are established, documented, and enforced. Examples: SSH
PasswordAuthentication no, PermitRootLogin no.

## CM-7 - Least functionality
The system is configured to provide only mission-essential capabilities; unnecessary
functions, ports, protocols, and services are disabled.

## IA-2 - Identification and authentication
Users are uniquely identified and authenticated; multi-factor authentication is required
for privileged and network access.

## RA-5 - Vulnerability monitoring and scanning
Systems are monitored and scanned for vulnerabilities on a defined frequency and when new
vulnerabilities are identified. Legitimate vulnerabilities are remediated within
organization-defined response times (e.g., critical 15 days, high 30 days).

## SC-8 - Transmission confidentiality and integrity
The confidentiality and integrity of transmitted information is protected, typically via
TLS 1.2 or higher with approved cipher suites.

## SC-12 - Cryptographic key establishment and management
Cryptographic keys are established and managed, including rotation and destruction.

## SI-2 - Flaw remediation
System flaws are identified, reported, and corrected; software updates are tested and
installed within organization-defined time periods.

## SI-4 - System monitoring
The system is monitored to detect attacks, indicators of potential attacks, and
unauthorized connections.
