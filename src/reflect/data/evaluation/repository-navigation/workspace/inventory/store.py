def find_value(rows, key):
    for row in rows:
        if row["key"] == key:
            return row["value"]
    return None
