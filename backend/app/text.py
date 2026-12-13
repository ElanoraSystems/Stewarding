def plural(count: int, one: str, many: str | None = None) -> str:
    """'1 task', '3 tasks': the count with the word in the right number. Give `many` when adding an s is wrong."""
    return f"{count} {one if count == 1 else (many or one + 's')}"
