"""Bounded, local work-category inference from captured user requests.

Mission labels describe subject matter, independently of Impact's comparable
execution archetypes. They are heuristics, never observed outcomes or objectives.
"""
from __future__ import annotations

import re
from collections.abc import Iterable
from itertools import islice
from typing import Literal

from pydantic import Field

from reflect.schema.base import ReflectModel

PROMPT_LIMIT = 8
PROMPT_CHAR_LIMIT = 2048

# Subject-specific categories take precedence over generic code vocabulary:
# implementing a vulnerability fix is Security, rather than two missions.
_DEFINITIONS = (
    ('coding', 'Coding', r'coding|code|codebase|refactor\w*|debug\w*|bugs?|frontend|backend|cli|mcp|pull request|merge request|commit (?:the )?fix\w*|unit tests?|integration tests?|python|javascript|typescript|api endpoints?|functions?|implement\w*.{0,40}(?:feature|pagination|support)|missing dependency'),
    ('devops', 'DevOps', r'devops|deploy\w*|kubernetes|terraform|docker|ci/cd|continuous (?:integration|delivery)|release (?:the |a )?(?:app|package|service|version)|infrastructure'),
    ('project_management', 'Project Management', r'project management|jira|sprint|kanban|(?:draft|create|file|refine|update)\w*.{0,40}(?:tickets?|work items?)|project plan'),
    ('security', 'Security', r'security|vulnerabilit\w*|sql injection|penetration test\w*|threat model\w*|cve-\d+|xss|csrf|credential leak\w*'),
    ('documentation', 'Documentation', r'documentation|readme|api docs?|user guide|(?:write|update|draft).{0,30}(?:guide|manual|runbook)'),
    ('research', 'Research', r'research|literature review|compare (?:the )?(?:alternatives|competitors)|investigate alternatives'),
    ('communication', 'Communication', r'(?:draft|write|send|reply to|compose).{0,40}(?:email|message|announcement)|meeting (?:agenda|notes)|team update'),
    ('content', 'Content', r'blog posts?|social media|copywriting|marketing copy|newsletter|press release|(?:write|draft).{0,25}article'),
    ('product_management', 'Product Management', r'product management|product roadmap|customer requirements|product requirements|user stor\w*|feature priorit\w*|product strategy'),
    ('data', 'Data', r'dataset\w*|data (?:analysis|pipeline|cleaning|visualization)|sql quer\w*|(?:analyze|analyse).{0,30}(?:data|metrics)|spreadsheet|statistical analys\w*'),
    ('customer_support', 'Customer Support', r'customer support|support (?:request|ticket|case)|helpdesk|troubleshoot.{0,25}customer'),
    ('design', 'Design', r'figma|wireframe\w*|mockup\w*|color palette|visual design|ux design|ui design|design system'),
    ('legal', 'Legal', r'legal|privacy policy|terms of service|(?:review|draft|negotiate).{0,25}contract|nda|licensing agreement'),
    ('operations', 'Operations', r'invoice\w*|expense report\w*|procurement|inventory management|business operations|purchase order\w*'),
    ('recruiting', 'Recruiting', r'recruit\w*|hiring|(?:screen|interview|shortlist|assess).{0,25}candidates?|resumes?|job description|interview (?:questions|feedback|schedule)'),
)
_PATTERNS = {key: re.compile(rf'\b(?:{pattern})\b', re.I) for key, _, pattern in _DEFINITIONS}
MISSION_LABELS = {key: label for key, label, _ in _DEFINITIONS} | {'mixed': 'Mixed', 'unknown': 'Unknown'}
_QUOTED_CONTEXT = re.compile(
    r'```.*?(?:```|$)|(?m:^\s*>[^\n]*)|'
    r'<(environment_context|user_instructions|system-reminder|instructions)\b[^>]*>.*?(?:</\1>|$)',
    re.I | re.S,
)


class SessionMission(ReflectModel):
    classifier_version: int = 1
    category: str = 'unknown'
    label: str = 'Unknown'
    state: Literal['inferred', 'mixed', 'unknown'] = 'unknown'
    categories: list[str] = Field(default_factory=list)
    sampled_prompts: int = 0
    reason: str = 'No clear work category in captured user requests.'


def classify_mission(requests: Iterable[str]) -> SessionMission:
    sampled = list(islice(requests, PROMPT_LIMIT))
    categories: set[str] = set()
    for request in sampled:
        clean = _QUOTED_CONTEXT.sub('', request[:PROMPT_CHAR_LIMIT])
        clean = re.sub(r"\b(?:do not|don't|never|avoid)\b[^,;.!?\n]*", '', clean, flags=re.I)
        matches = {key for key, pattern in _PATTERNS.items() if pattern.search(clean)}
        if len(matches) > 1:
            matches.discard('coding')
        categories.update(matches)
    ordered = [key for key in MISSION_LABELS if key in categories]
    category = ordered[0] if len(ordered) == 1 else 'mixed' if ordered else 'unknown'
    return SessionMission(
        category=category, label=MISSION_LABELS[category],
        state='inferred' if len(ordered) == 1 else category,
        categories=ordered, sampled_prompts=len(sampled),
        reason=(
            f'Inferred locally from up to {PROMPT_LIMIT} captured user requests; not a verified objective.' if len(ordered) == 1
            else 'Multiple work categories in captured user requests: ' + ', '.join(MISSION_LABELS[key] for key in ordered) + '.'
            if ordered else 'No clear work category in captured user requests.'
        ),
    )


