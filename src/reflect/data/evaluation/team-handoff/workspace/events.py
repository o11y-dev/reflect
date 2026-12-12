def make_event(title, sequence):
    return {"id": title.lower().replace(" ", "-"), "title": title.strip(), "sequence": sequence}
