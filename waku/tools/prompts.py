"""Prompt templates — reusable prompt templates as a first-class primitive.

Inspired by MCP's three primitives: tools (functions), resources (data),
prompts (templates). Waku uses tools and resources (memory), but prompts
let the agent load context templates on demand — e.g. "code review template",
"post writing template", "research template".

Supports:
  - Local prompts from .waku/prompts/ directory (YAML files)
  - MCP prompts from connected MCP servers
  - Variable substitution in templates
  - Registration and lookup by name/description
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from waku.tools import mcp_client
from waku.tools.registry import Tool, ToolRegistry


@dataclass
class PromptTemplate:
    """A reusable prompt template."""
    name: str
    description: str
    template: str
    variables: list[dict] = field(default_factory=list)
    source: str = "local"  # "local" or "mcp:<server>"


class PromptRegistry:
    """Registry of reusable prompt templates."""

    def __init__(self, prompts_dir: Path | None = None):
        self._prompts: dict[str, PromptTemplate] = {}
        self._prompts_dir = prompts_dir

    def register(self, prompt: PromptTemplate) -> None:
        self._prompts[prompt.name] = prompt

    def get(self, name: str) -> PromptTemplate | None:
        return self._prompts.get(name)

    def list(self) -> list[PromptTemplate]:
        return list(self._prompts.values())

    def match(self, query: str) -> list[PromptTemplate]:
        """Find prompts matching a query by name or description."""
        q = query.lower()
        return [p for p in self._prompts.values()
                if q in p.name.lower() or q in p.description.lower()]

    def render(self, name: str, variables: dict[str, str] = None) -> str:
        """Render a prompt template with variable substitution."""
        prompt = self._prompts.get(name)
        if prompt is None:
            return f"Prompt '{name}' not found."
        text = prompt.template
        if variables:
            for key, val in variables.items():
                text = text.replace(f"{{{{{key}}}}}", val)
                text = text.replace(f"${{{key}}}", val)
        return text

    def load_from_yaml(self, yaml_path: Path) -> None:
        """Load prompt templates from a YAML file."""
        try:
            import yaml
            data = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
            if not data or not isinstance(data, list):
                return
            for entry in data:
                if not isinstance(entry, dict) or "name" not in entry:
                    continue
                self.register(PromptTemplate(
                    name=entry["name"],
                    description=entry.get("description", ""),
                    template=entry.get("template", ""),
                    variables=entry.get("variables", []),
                    source="local",
                ))
        except ImportError:
            # yaml not installed — skip
            pass
        except Exception:
            pass

    def load_from_directory(self) -> None:
        """Load all .yaml/.yml files from the prompts directory."""
        if self._prompts_dir is None or not self._prompts_dir.is_dir():
            return
        for f in sorted(self._prompts_dir.glob("*.yaml")) + sorted(self._prompts_dir.glob("*.yml")):
            self.load_from_yaml(f)

    def load_from_mcp(self, bridge: mcp_client.MCPBridge) -> None:
        """Load prompts from connected MCP servers."""
        try:
            for server, prompts in bridge.get_prompts().items():
                for p in prompts:
                    self.register(PromptTemplate(
                        name=f"mcp_{server}_{p.name}",
                        description=f"[MCP:{server}] {p.description}",
                        template="",  # templates are fetched dynamically
                        variables=p.arguments,
                        source=f"mcp:{server}",
                    ))
        except Exception:
            pass


def make_prompt_registry(settings) -> PromptRegistry:
    """Build the global prompt registry."""
    prompts_dir = settings.home / "prompts"
    registry = PromptRegistry(prompts_dir)

    # Load built-in templates
    _register_builtins(registry)

    # Load from directory
    registry.load_from_directory()

    return registry


def _register_builtins(registry: PromptRegistry) -> None:
    """Register built-in prompt templates."""
    builtins = [
        PromptTemplate(
            name="code_review",
            description="Review code changes for bugs, risks, and best practices",
            template="""Review the following code. Identify:
1. Bugs or logic errors
2. Security vulnerabilities
3. Performance issues
4. Style and best practices violations
5. Suggestions for improvement

Code to review:
{{code}}

Provide a numbered list of findings with severity (critical/important/cosmetic).""",
            variables=[{"name": "code", "description": "Code to review", "required": True}],
        ),
        PromptTemplate(
            name="post_writing",
            description="Write a social media post in a specific tone",
            template="""Write a {{tone}} social media post about {{topic}}.

Guidelines:
- Hook in the first sentence
- 3-5 sentences total
- Include a call to action
- {{style_notes}}

Topic: {{topic}}
Target audience: {{audience}}""",
            variables=[
                {"name": "topic", "description": "Post topic", "required": True},
                {"name": "tone", "description": "Tone (motivational/educational/sales)", "required": True},
                {"name": "audience", "description": "Target audience", "required": False},
                {"name": "style_notes", "description": "Additional style notes", "required": False},
            ],
        ),
        PromptTemplate(
            name="research_plan",
            description="Create a structured research plan for a topic",
            template="""Research plan for: {{topic}}

1. Search queries to try:
   - {{query1}}
   - {{query2}}
   - {{query3}}

2. Key sources to check:
   - Official documentation
   - Recent articles (last 6 months)
   - Community discussions

3. What to extract:
   - Core facts and numbers
   - Pros and cons
   - Practical examples

4. Expected output format: {{output_format}}""",
            variables=[
                {"name": "topic", "description": "Research topic", "required": True},
                {"name": "query1", "description": "First search query", "required": False},
                {"name": "query2", "description": "Second search query", "required": False},
                {"name": "query3", "description": "Third search query", "required": False},
                {"name": "output_format", "description": "Output format", "required": False},
            ],
        ),
        PromptTemplate(
            name="task_decomposition",
            description="Break a large task into smaller actionable steps",
            template="""Task: {{task}}

Break this down into:
1. The goal (what success looks like)
2. 3-7 concrete steps, ordered
3. Dependencies between steps
4. Tools needed for each step
5. How to verify each step is done

Context: {{context}}""",
            variables=[
                {"name": "task", "description": "The task to decompose", "required": True},
                {"name": "context", "description": "Additional context", "required": False},
            ],
        ),
        PromptTemplate(
            name="email_draft",
            description="Draft a professional email with a specified tone",
            template="""Draft a {{tone}} email about {{topic}}.

Recipient: {{recipient}}
Purpose: {{purpose}}

Structure:
1. Subject line (clear, actionable)
2. Opening line
3. Main message (2-3 sentences)
4. Call to action
5. Closing

Additional notes: {{notes}}""",
            variables=[
                {"name": "topic", "description": "Email topic", "required": True},
                {"name": "tone", "description": "Tone (formal/friendly/urgent)", "required": True},
                {"name": "recipient", "description": "Recipient name/role", "required": False},
                {"name": "purpose", "description": "Email purpose", "required": True},
                {"name": "notes", "description": "Additional notes", "required": False},
            ],
        ),
    ]
    for p in builtins:
        registry.register(p)


def make_tools(settings, bridge: mcp_client.MCPBridge | None = None) -> list[Tool]:
    """Create tools for the prompt registry. Enabled when WAKU_PROMPTS=1."""
    registry = make_prompt_registry(settings)

    # Load MCP prompts if bridge is available
    if bridge is not None:
        registry.load_from_mcp(bridge)

    prompts_enabled = os.getenv("WAKU_PROMPTS", "0") == "1"
    if not prompts_enabled:
        return []

    def list_prompts(query: str = "") -> str:
        """List available prompt templates, optionally filtered by query."""
        if query:
            matched = registry.match(query)
        else:
            matched = registry.list()
        if not matched:
            return "No prompt templates found."
        lines = ["Available prompt templates:"]
        for p in matched:
            source = f"[{p.source}]" if p.source != "local" else ""
            vars_info = f" ({len(p.variables)} variables)" if p.variables else ""
            lines.append(f"  - {p.name}{source}: {p.description}{vars_info}")
        return "\n".join(lines)

    def get_prompt(name: str = "", variables: str = "") -> str:
        """Get and render a prompt template by name."""
        if not name.strip():
            return "get_prompt needs a 'name' parameter."
        prompt = registry.get(name)
        if prompt is None:
            return f"Prompt '{name}' not found. Use list_prompts to see available templates."

        vars_dict = {}
        if variables.strip():
            try:
                vars_dict = json.loads(variables)
            except json.JSONDecodeError:
                return f"Invalid JSON in 'variables' parameter: {variables[:200]}"

        # For MCP prompts, fetch dynamically
        if prompt.source.startswith("mcp:"):
            server = prompt.source.split(":", 1)[1]
            if bridge is not None:
                return bridge.get_prompt(server, prompt.name.replace(f"mcp_{server}_", ""), vars_dict)
            return f"MCP server '{server}' not available."

        return registry.render(name, vars_dict)

    return [
        Tool(name="list_prompts",
             description="List available prompt templates. Optionally filter by query string.",
             input_schema={
                 "type": "object",
                 "properties": {
                     "query": {"type": "string",
                               "description": "Optional filter: show prompts matching this text"},
                 },
             },
             fn=list_prompts),
        Tool(name="get_prompt",
             description="Get and render a prompt template by name. Pass variables as JSON string.",
             input_schema={
                 "type": "object",
                 "properties": {
                     "name": {"type": "string",
                              "description": "Prompt name from list_prompts"},
                     "variables": {"type": "string",
                                   "description": "Optional JSON object with variable values, e.g. '{\"topic\": \"AI\", \"tone\": \"motivational\"}'"},
                 },
                 "required": ["name"],
             },
             fn=get_prompt),
    ]