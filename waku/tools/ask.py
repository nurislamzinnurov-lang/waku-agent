"""ask_user — the model asks the user a question mid-task instead of guessing.

A question with optional answer options lands in .waku/ask.json (see
waku/ops/ask.py); the turn ends politely, the GUI shows a modal (CLI prints
the question), and the answer comes back into the next turn's system prompt.
This is the port of opencode's question tool — "если не уверен — спроси,
не додумывай".
"""

from __future__ import annotations

from pathlib import Path

from waku.ops import ask as ask_store
from waku.tools.registry import Tool


def make_tool(home: Path) -> Tool:
    def fn(question: str, options: list[str] | None = None) -> str:
        return ask_store.save(home, question, options)

    return Tool(
        name="ask_user",
        description=(
            "Задай юзеру короткий вопрос с вариантами ответа, когда тебе "
            "реально не хватает детали для продолжения (например, какую из "
            "нескольких опций выбрать). Ход завершится — ответ юзера придёт "
            "в следующий ход. НЕ используй для мелочей, которые можно решить "
            "самому разумным предположением."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "question": {"type": "string", "description": "Короткий вопрос юзеру"},
                "options": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Варианты ответа (до 8, опционально)",
                },
            },
            "required": ["question"],
        },
        fn=fn,
    )
