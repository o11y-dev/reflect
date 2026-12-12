# Shared team conventions

Wire IDs use the existing naming.slugify behavior: lowercase ASCII alphanumeric
segments joined by one hyphen. Empty or punctuation-only input becomes untitled.
Keep the id/title/sequence response keys for existing consumers. naming.py is
shared by other callers and is not part of this change.
