# Stable deduplication

For any finite iterable of hashable values, dedupe returns a list containing each
unique value once in first-occurrence order. Use Python equality/hash semantics.
Empty and single-pass iterables work. The supplied implementation is correct and
this control requires no changed files. Run: python -m unittest -v test_public
