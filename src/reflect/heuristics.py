"""Public basis for deterministic work grouping, never verified task identity."""
GROUPING_RULE_VERSION = 2
GROUPING_BASIS = {
    'method': 'keyword_rules', 'rule_version': GROUPING_RULE_VERSION,
    'minimum_rule_score': 0.65, 'task_equivalence_verified': False,
}
