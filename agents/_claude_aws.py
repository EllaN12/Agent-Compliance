# Claude on AWS for LangChain.
#
# This is a custom implementation of the Claude on AWS for LangChain.
# Required configuration (env vars or credentials.yml - no defaults):
#   AWS_REGION                   e.g. us-east-1
#   ANTHROPIC_AWS_WORKSPACE_ID   routes requests to your Claude workspace
# AWS credentials resolve through the usual chain: env -> shared profile -> assumed role.

import os
from functools import cached_property
from pathlib import Path

import anthropic
import yaml
from langchain_anthropic import ChatAnthropic

# Runtime knobs (env), so a public demo can run cheaper/faster without a code change:
#   CLAUDE_MODEL     claude-sonnet-5 (default) | claude-opus-5
#   CLAUDE_EFFORT    default effort for workers: low | medium (default) | high | xhigh | max
#   CLAUDE_PLATFORM  api (default: first-party key) | aws (Claude Platform on AWS, SigV4)
#   CLAUDE_CACHE     1 (default) enables top-level prompt caching; 0 disables
# Sonnet 5 at medium effort is the default: this is a public demo where the architecture
# is the point, and it costs roughly 60% less per engagement than Opus 5 at high effort.
# Set CLAUDE_MODEL=claude-opus-5 / CLAUDE_EFFORT=high for the recorded eval run.
MODEL = os.environ.get("CLAUDE_MODEL", "claude-sonnet-5")
DEFAULT_EFFORT = os.environ.get("CLAUDE_EFFORT", "medium")
# Default to the first-party API. It needs one env var to run, and it is the only path
# that supports a per-workspace spend cap - which is what makes a public demo's bill
# bounded. Claude Platform on AWS is fully supported via CLAUDE_PLATFORM=aws: same
# prices, SigV4 instead of a key, billed through AWS Marketplace.
PLATFORM = os.environ.get("CLAUDE_PLATFORM", "api")
PROMPT_CACHE = os.environ.get("CLAUDE_CACHE", "1") != "0"
DEFAULT_MAX_TOKENS = 16000  # leave room so answers are not cut off

REQUIRED = {"AWS_REGION": "aws_region", "ANTHROPIC_AWS_WORKSPACE_ID": "anthropic_aws_workspace_id"}
OPTIONAL = {"AWS_PROFILE": "aws_profile", "AWS_ACCESS_KEY_ID": "aws_access_key_id",
            "AWS_SECRET_ACCESS_KEY": "aws_secret_access_key", "AWS_SESSION_TOKEN": "aws_session_token"}


def load_aws_config(credentials_path: Path) -> None:
    """Prefer environment variables; fall back to a local credentials.yml."""
    creds = {}
    if credentials_path.exists():
        creds = yaml.safe_load(open(credentials_path)) or {}
    for env, key in {**REQUIRED, **OPTIONAL}.items():
        if not os.environ.get(env) and creds.get(key):
            os.environ[env] = str(creds[key])
    missing = [env for env in REQUIRED if not os.environ.get(env)]
    if missing:
        raise RuntimeError(
            f"Claude Platform on AWS needs {missing}. Set them in the environment or add "
            f"{[REQUIRED[m] for m in missing]} to {credentials_path}"
        )


class ChatClaudeAWS(ChatAnthropic):
    """ChatAnthropic backed by Claude Platform on AWS (SigV4 auth, bare model IDs)."""

    @cached_property
    def _client(self) -> anthropic.AnthropicAWS:
        return anthropic.AnthropicAWS(**self._aws_client_params)

    @cached_property
    def _async_client(self) -> anthropic.AsyncAnthropicAWS:
        return anthropic.AsyncAnthropicAWS(**self._aws_client_params)

    @property
    def _aws_client_params(self) -> dict:
        params = self._client_params
        return {k: params[k] for k in ("max_retries", "default_headers", "timeout") if k in params}


def make_llm(credentials_path: Path, effort: str | None = None, model: str = MODEL,
             max_tokens: int = DEFAULT_MAX_TOKENS) -> ChatAnthropic:
    """Claude with adaptive thinking. `effort` in low|medium|high|xhigh|max (default from
    CLAUDE_EFFORT). No temperature: Claude 5 rejects sampling parameters when thinking is on.

    Prompt caching: the stable prefix (system prompt + tool schemas + earlier history) is a
    cache hit on every call after the first - ~10% of input price and a faster time to first
    token. Top-level `cache_control` lets the API place the breakpoints (auto caching)."""
    params = dict(
        model=model,
        max_tokens=max_tokens,
        thinking={"type": "adaptive"},
        output_config={"effort": effort or DEFAULT_EFFORT},
        model_kwargs={"cache_control": {"type": "ephemeral"}} if PROMPT_CACHE else {},
    )
    if PLATFORM == "api":
        # Stripped before use. A key pasted from the Console often carries a leading space,
        # and a space makes the x-api-key header value illegal - so httpx fails at the
        # transport layer and the SDK reports APIConnectionError("Connection error."). That
        # reads as a network fault, not a bad key, and it cost a live outage to work out.
        # Strip first, then check the shape, so neither failure can present as the other.
        key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
        if key != os.environ.get("ANTHROPIC_API_KEY", ""):
            os.environ["ANTHROPIC_API_KEY"] = key   # the SDK reads it again on its own
        if not key:
            raise RuntimeError(
                "CLAUDE_PLATFORM=api needs ANTHROPIC_API_KEY in the environment. Use a key "
                "scoped to a dedicated Console workspace with a spend limit set on it."
            )
        # Shape check, not a validity check. A placeholder left in .env - a key's NAME from
        # the Console rather than its value, or an unedited template line - passes a
        # non-empty test and then fails as a 401 on the first question, which reads as a
        # broken app rather than a mis-set variable. Fail here, where the message can say so.
        if not key.startswith("sk-ant-") or not all(32 <= ord(c) <= 126 for c in key):
            raise RuntimeError(
                f"ANTHROPIC_API_KEY does not look like an Anthropic key: {len(key)} characters "
                f"beginning {key[:4]!r}. A key starts 'sk-ant-' and is printable ASCII. This is "
                "usually a placeholder left in .env, the key's name copied from the Console "
                "instead of its value, or stray characters picked up by a paste."
            )
        return ChatAnthropic(**params)
    if PLATFORM != "aws":
        raise RuntimeError(f"CLAUDE_PLATFORM must be 'api' or 'aws', not {PLATFORM!r}")
    load_aws_config(credentials_path)
    return ChatClaudeAWS(**params)
