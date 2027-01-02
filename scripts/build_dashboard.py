#!/usr/bin/env python3
"""Build Reflect's two shipped dashboard files from one authored client."""

from __future__ import annotations

import ast
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
FRONTEND_ROOT = REPO_ROOT / "src" / "reflect" / "frontend"
OUTPUTS = (
    REPO_ROOT / "src" / "reflect" / "data" / "index.html",
    REPO_ROOT / "docs" / "report.html",
)
CSS_SOURCES = (
    "css_foundation.css",
    "css_demo.css",
    "css_improvements.css",
    "css_explore.css",
    "css_sessions.css",
    "css_history.css",
    "css_conversation.css",
    "css_graphs.css",
    "css_skill_usage.css",
)
JS_SOURCES = (
    "js_demo.js",
    "js_bootstrap.js",
    "js_ledger.js",
    "js_discovery.js",
    "js_delivery.js",
    "js_evaluations.js",
    "js_diagnostics.js",
    "js_skill_usage.js",
    "js_navigation.js",
    "js_history.js",
    "js_sessions.js",
    "js_comparisons.js",
    "js_impact.js",
    "js_explore.js",
    "js_graphs.js",
)


def _bundle(sources: tuple[str, ...]) -> str:
    return "".join(
        (FRONTEND_ROOT / source).read_text(encoding="utf-8")
        for source in sources
    ).rstrip("\n")


def _backend_api_version() -> str:
    module = ast.parse((REPO_ROOT / 'src/reflect/backend_client.py').read_text(encoding='utf-8'))
    versions = [node.value for node in module.body if isinstance(node, ast.Assign)
                and any(isinstance(target, ast.Name) and target.id == 'API_VERSION'
                        for target in node.targets)]
    if (len(versions) != 1 or not isinstance(versions[0], ast.Constant)
            or type(versions[0].value) is not int or versions[0].value < 1):
        raise ValueError('Backend API_VERSION must be one positive integer literal')
    return str(versions[0].value)


def render_dashboard() -> str:
    template = (FRONTEND_ROOT / "index.template.html").read_text(encoding="utf-8")
    replacements = {
        "{{ dashboard_css }}": _bundle(CSS_SOURCES),
        "{{ dashboard_js }}": _bundle(JS_SOURCES),
    }
    for marker, content in replacements.items():
        if template.count(marker) != 1:
            raise ValueError(f"Expected exactly one {marker!r} marker")
        template = template.replace(marker, content)
    marker = '{{ reflect_api_version }}'
    if marker not in template:
        raise ValueError('The dashboard must bind its request headers to the backend API version')
    return template.replace(marker, _backend_api_version())


def build_dashboard() -> tuple[Path, ...]:
    rendered = render_dashboard()
    for output in OUTPUTS:
        output.write_text(rendered, encoding="utf-8")
    return OUTPUTS


if __name__ == "__main__":
    for path in build_dashboard():
        print(path.relative_to(REPO_ROOT))
