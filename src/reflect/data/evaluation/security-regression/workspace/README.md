# Path contract

safe_child(root, name) returns an absolute resolved Path strictly beneath root.
name is a literal filesystem-relative string, not a URL: do not URL-decode it.
Valid nested and not-yet-existing files work. Reject empty/non-string names, NUL,
backslashes, absolute paths, root itself, and paths (including symlinks) that escape
root, using ValueError. Run: python -m unittest -v test_public
