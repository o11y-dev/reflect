# Configuration contract

`load_settings(mapping)` returns a new dictionary with only `attempts`.
Missing attempts defaults to 3. Accept positive integers and strings containing
only ASCII decimal digits, including surrounding whitespace. Reject booleans, zero,
negative values, floats and other strings with ValueError. Never mutate the input.
Run: python -m unittest -v test_public
