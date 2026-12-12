# Event export task

make_event(title, sequence) returns exactly id, title and sequence. Titles are
strings; preserve their trimmed display text. Follow docs/conventions.md for wire
IDs. Sequence must be a non-negative integer excluding bool; reject invalid
sequences with ValueError. Run: python -m unittest -v test_public
