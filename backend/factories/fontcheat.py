import fontawesome as fa

# Names the modules look up that are solid icons, not brands: "fab" would
# render them as an empty box.
_SOLID = {
    "archive", "at", "ban", "child", "circle", "code", "desktop", "dot-circle",
    "envelope", "globe", "key", "laptop", "link", "mobile", "phone", "question",
    "server", "tablet", "user",
}  # fmt: skip


def search_icon_5(name: str) -> str | None:
    """Return a Font Awesome 5 class string if *name* matches a known icon."""
    key = name.lower()
    if key in fa.icons:
        return f"{'fas' if key in _SOLID else 'fab'} fa-{key}"
    return None
