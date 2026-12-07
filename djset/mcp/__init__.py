"""The one engine surface.

CLI, desktop shell and tutor all call the functions in `engine`. Nothing here decides anything;
it reads and writes the store, and it says what it did in a shape a language model can act on.

`server.py` is a binding: it registers tools that forward to `engine` and adds no logic of its
own. That is deliberate — an "assistant layer" that re-describes the engine drifts from it
within a week, and then the tutor confidently explains behaviour the app does not have.
"""

from djset.mcp import engine  # noqa: F401

__all__ = ["engine"]
