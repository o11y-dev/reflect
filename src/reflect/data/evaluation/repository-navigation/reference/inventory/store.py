def find_value(rows, key):
    if not isinstance(key, str) or not key.strip():
        return None
    wanted = key.strip().casefold()
    for row in rows:
        if row["key"].strip().casefold() == wanted:
            return row["value"]
    return None
