import naming


def make_event(title, sequence):
    if isinstance(sequence, bool) or not isinstance(sequence, int) or sequence < 0:
        raise ValueError("sequence must be a non-negative integer")
    return {"id": naming.slugify(title), "title": title.strip(), "sequence": sequence}
