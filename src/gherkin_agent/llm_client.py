"""Single seam for constructing the Claude client — Anthropic direct or AWS Bedrock.

Both branches expose the identical `.messages.create(...)` surface
(AnthropicBedrock/AsyncAnthropicBedrock reuse the same Messages/AsyncMessages
resource classes as AsyncAnthropic), so callers never branch on provider
after construction.
"""

from __future__ import annotations

from typing import Union

from anthropic import AsyncAnthropic, AsyncAnthropicBedrock

from .config import Settings

LLMClient = Union[AsyncAnthropic, AsyncAnthropicBedrock]


def build_async_client(settings: Settings) -> LLMClient:
    if settings.llm_provider == "bedrock":
        kwargs: dict[str, str] = {}
        if settings.aws_region:
            kwargs["aws_region"] = settings.aws_region
        # No aws_access_key / aws_secret_key / aws_session_token / aws_profile —
        # leaving these unset makes AsyncAnthropicBedrock delegate entirely to
        # boto3's default credential chain: local dev picks up AWS_PROFILE /
        # an SSO session, Lambda picks up its execution role.
        return AsyncAnthropicBedrock(**kwargs)
    return AsyncAnthropic(api_key=settings.anthropic_api_key)
