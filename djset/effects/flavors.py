"""Flavors: named chains that save, list and reload.

A flavor is a :class:`~djset.effects.chain.Chain` with a name and a description, stored as JSON.
Built-in flavors ship with the package; the user's live in ``~/.local/share/djset/effects/flavors``
(``DJSET_EFFECTS_HOME`` overrides the root, which is how the tests stay out of the real home).

Saving is validated before it is written: a chain that would not load is refused at save time,
with the same message ``apply`` would give. A preset that only fails when you use it is a preset
that wastes a render.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any

from .chain import (
    MODULE_DOCS,
    MODULE_SPECS,
    Chain,
    ChainError,
    Module,
    parse_chain,
)

__all__ = [
    "builtin_flavor_dir",
    "flavor_names",
    "flavor_path",
    "load_flavor",
    "save_flavor",
    "show_flavor",
    "user_flavor_dir",
]

_NAME = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")


def builtin_flavor_dir() -> Path:
    return Path(__file__).resolve().parent / "flavors"


def user_flavor_dir() -> Path:
    root = os.environ.get("DJSET_EFFECTS_HOME")
    base = Path(root).expanduser() if root else Path.home() / ".local" / "share" / "djset" / "effects"
    return base / "flavors"


def _check_name(name: str) -> str:
    if not isinstance(name, str) or not _NAME.match(name):
        raise ChainError(
            f"flavor name {name!r} is not allowed: lowercase letters, digits, '.', '_' and '-' "
            "only, starting with a letter or digit (it becomes a file name)"
        )
    return name


def flavor_names() -> list[str]:
    """Every flavor name, user flavors shadowing built-ins, sorted for stable output."""
    names: set[str] = set()
    for directory in (builtin_flavor_dir(), user_flavor_dir()):
        if directory.is_dir():
            names.update(p.stem for p in directory.glob("*.json") if p.is_file())
    return sorted(names)


def flavor_path(name: str, *, user: bool = False) -> Path:
    _check_name(name)
    return (user_flavor_dir() if user else builtin_flavor_dir()) / f"{name}.json"


def load_flavor(name: str) -> Chain:
    """Load a flavor by name. A user flavor of the same name wins over the built-in."""
    _check_name(name)
    for directory, source in ((user_flavor_dir(), "user"), (builtin_flavor_dir(), "builtin")):
        path = directory / f"{name}.json"
        if path.is_file():
            try:
                text = path.read_text()
            except OSError as exc:
                raise ChainError(f"cannot read flavor {name!r} at {path}: {exc}") from exc
            chain = parse_chain(text, source=f"flavor {name!r} ({source})")
            if chain.name is None:
                chain = Chain(chain.modules, name=name, description=chain.description)
            return chain
    known = ", ".join(flavor_names()) or "none"
    raise ChainError(f"no flavor named {name!r}. Known flavors: {known}")


def show_flavor(name: str) -> dict[str, Any]:
    """Everything about a flavor: where it came from, and each parameter against its default."""
    chain = load_flavor(name)
    source = "user" if flavor_path(name, user=True).is_file() else "builtin"
    path = flavor_path(name, user=(source == "user"))
    modules = []
    for module in chain.modules:
        spec = MODULE_SPECS[module.type]
        modules.append(
            {
                "type": module.type,
                "doc": MODULE_DOCS.get(module.type, ""),
                "set": dict(module.params),
                "defaults": {k: p.default for k, p in spec.items() if k not in module.params},
                "resolved": module.resolved(),
            }
        )
    return {
        "name": name,
        "source": source,
        "path": str(path),
        "description": chain.description,
        "fingerprint": chain.fingerprint(),
        "modules": modules,
        "master": chain.master_params(),
        "chain": chain.to_json(),
    }


def save_flavor(
    name: str,
    chain: Chain | str | Path,
    *,
    description: str | None = None,
    overwrite: bool = False,
) -> Path:
    """Validate and write a flavor. Refuses to overwrite a built-in, ever."""
    _check_name(name)
    if isinstance(chain, (str, Path)):
        from .chain import load_chain

        chain = load_chain(chain)
    if not isinstance(chain, Chain):
        raise ChainError("save_flavor needs a Chain or a path to a chain file")

    payload = chain.to_json()
    payload["version"] = 1
    payload["name"] = name
    if description is not None:
        payload["description"] = description
    # Re-validate the exact bytes that will land on disk, not the object we were handed.
    text = json.dumps(payload, sort_keys=True, indent=2) + "\n"
    parse_chain(text, source=f"flavor {name!r}")

    target = flavor_path(name, user=True)
    if target.exists() and not overwrite:
        raise ChainError(f"flavor {name!r} already exists at {target}; pass --force to replace it")
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(target.parent), suffix=".json.tmp")
    try:
        with os.fdopen(fd, "w") as fh:
            fh.write(text)
        os.replace(tmp, target)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return target
