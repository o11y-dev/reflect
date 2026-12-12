# Catalog contract and layout

The public facade is catalog.lookup; storage lookup lives in inventory/store.py.
Return the first matching value, with surrounding whitespace ignored and Unicode
case-insensitive matching via casefold. Missing or blank/non-string search keys
return None. Preserve input rows. normalization.normalize_label remains a trim-only
function; do not change its case behavior. Run: python -m unittest -v test_public
