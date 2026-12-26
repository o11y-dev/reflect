# Iterable chunking contract

chunks(items, size) returns a list of lists, each at most size elements, preserving
order. Support any finite iterable, including generators and strings, without
mutating it. Empty input returns []. size must be a positive integer, excluding
booleans. All invalid sizes raise ValueError. Run: python -m unittest -v test_public
