from pathlib import Path


def safe_child(root, name):
    return Path(root) / name
