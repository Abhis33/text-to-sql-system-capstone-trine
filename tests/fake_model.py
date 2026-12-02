"""A scripted stand-in for the LLM, so the real Agents SDK loop can be tested offline.

Each step is either a tool call or a final structured reply. The SDK, the guardrail, the tool, the
validator and the database are all real; only the model's choices are scripted.
"""

from __future__ import annotations

import json
from typing import Any

from agents.items import ModelResponse
from agents.models.interface import Model
from agents.usage import Usage
from openai.types.responses import (
    ResponseFunctionToolCall,
    ResponseOutputMessage,
    ResponseOutputText,
)


def tool_call(sql: str) -> dict[str, Any]:
    return {"kind": "tool", "arguments": {"sql": sql}}


def final(status: str, message: str, chart: dict | None = None) -> dict[str, Any]:
    return {"kind": "final", "reply": {"status": status, "message": message, "chart": chart}}


def bar(x: str, y: str) -> dict[str, Any]:
    return {"kind": "bar", "x": x, "y": y, "title": None}


class ScriptedModel(Model):
    def __init__(self, *steps: dict[str, Any]) -> None:
        self.steps = list(steps)
        self.requests: list[dict[str, Any]] = []  # what the SDK sent, for assertions
        self._calls = 0

    async def get_response(  # signature is fixed by the SDK's Model interface
        self,
        system_instructions,
        input,
        model_settings,
        tools,
        output_schema,
        handoffs,
        tracing,
        *,
        previous_response_id=None,
        conversation_id=None,
        prompt=None,
    ) -> ModelResponse:
        self.requests.append(
            {"instructions": system_instructions, "input": input, "tools": [t.name for t in tools]}
        )
        step = self.steps.pop(0) if self.steps else final("cannot_answer", "script exhausted", None)
        self._calls += 1
        if step["kind"] == "tool":
            item: Any = ResponseFunctionToolCall(
                arguments=json.dumps(step["arguments"]),
                call_id=f"call_{self._calls}",
                name="run_sql",
                type="function_call",
            )
        else:
            item = ResponseOutputMessage(
                id=f"msg_{self._calls}",
                content=[
                    ResponseOutputText(
                        annotations=[], text=json.dumps(step["reply"]), type="output_text"
                    )
                ],
                role="assistant",
                status="completed",
                type="message",
            )
        usage = Usage(requests=1, input_tokens=100, output_tokens=20, total_tokens=120)
        return ModelResponse(output=[item], usage=usage, response_id=None)

    def stream_response(self, *args, **kwargs):  # not used by Runner.run
        raise NotImplementedError
