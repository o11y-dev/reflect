def load_settings(raw):
    value = raw.get("attempts", 3)
    if isinstance(value, str):
        value = value.strip()
        if not value or not value.isascii() or not value.isdecimal():
            raise ValueError("attempts must be a positive integer")
        value = int(value)
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError("attempts must be a positive integer")
    return {"attempts": value}
