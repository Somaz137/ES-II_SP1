"""Build a settings file (src/config.yaml layout) for a test: one section with the given text."""

from pathlib import Path

SHIPPED = Path(__file__).resolve().parents[1] / "src" / "config.yaml"
EXAMPLE = Path(__file__).resolve().parents[1] / "src" / "config.example.yaml"


def section(name, text):
    """The text of one section, indented under its name. Other sections are absent."""
    return f"{name}:\n" + "".join("  " + line + "\n" for line in text.splitlines())
