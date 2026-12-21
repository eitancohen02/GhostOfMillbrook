"""Tool check 1: get one answer from Haiku through the Claude Agent SDK.

Run:  uv run checks/haiku_check.py
Uses the Claude Code login on this laptop (or CLAUDE_CODE_OAUTH_TOKEN elsewhere).
"""

import asyncio
import time

from claude_agent_sdk import AssistantMessage, ClaudeAgentOptions, ResultMessage, TextBlock, query

MODEL = "claude-haiku-5-5"
PROMPT = ("You are Mara, a nervous baker in the small town of Millbrook. "
          "At midnight you hear a scream from the house next door. "
          "In one sentence, say what you do and how you feel.")


async def main():
    options = ClaudeAgentOptions(
        model=MODEL,
        max_turns=1,
        tools=[],              # no tools needed for a plain answer
        setting_sources=[],    # don't load this project's Claude Code settings
    )
    start = time.monotonic()
    answer = ""
    async for message in query(prompt=PROMPT, options=options):
        if isinstance(message, AssistantMessage):
            for block in message.content:
                if isinstance(block, TextBlock):
                    answer += block.text
        elif isinstance(message, ResultMessage):
            elapsed = time.monotonic() - start
            usage = message.usage or {}
            print(f"model:    {MODEL}")
            print(f"answer:   {answer.strip()}")
            print(f"time:     {elapsed:.1f}s (API {message.duration_api_ms / 1000:.1f}s)")
            print(f"tokens:   in {usage.get('input_tokens')}, out {usage.get('output_tokens')}")
            if message.total_cost_usd is not None:
                print(f"cost:     ${message.total_cost_usd:.5f}")
            if message.is_error:
                print(f"error:    {message.subtype} {message.errors}")


if __name__ == "__main__":
    asyncio.run(main())
