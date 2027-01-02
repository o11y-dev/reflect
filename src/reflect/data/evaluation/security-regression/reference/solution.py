from pathlib import Path


def safe_child(root, name):
    if (
        not isinstance(name, str)
        or not name
        or "\x00" in name
        or "\\" in name
        or Path(name).is_absolute()
    ):
        raise ValueError("a relative child path is required")
    base = Path(root).resolve()
    target = (base / name).resolve()
    if target == base or not target.is_relative_to(base):
        raise ValueError("path escapes the root")
    return target
