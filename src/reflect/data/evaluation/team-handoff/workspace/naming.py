import re


def slugify(value):
    return "-".join(part for part in re.split(r"[^a-z0-9]+", value.lower()) if part) or "untitled"
