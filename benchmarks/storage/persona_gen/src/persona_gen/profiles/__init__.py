"""Named dataset profiles: a recipe plus the parameter changes that shape its load.

A profile is a TOML file with a ``[recipe]`` table (defaults for ``SyntheticRecipe``) and optional
``[params.<file>...]`` tables, which are applied as a parameter overlay. The bundled ones are in this
folder; a path to your own file works everywhere a name does.
"""

import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, fields
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ..api import SyntheticRecipe

FOLDER = Path(__file__).parent


@dataclass(frozen=True, slots=True)
class Profile:
    name: str
    description: str
    defaults: Mapping[str, Any]
    overlays: tuple[Path, ...]

    def recipe(self, **overrides: Any) -> SyntheticRecipe:
        """The profile's recipe; an override of ``None`` keeps the profile's value."""
        from ..api import SyntheticRecipe

        return SyntheticRecipe(**{**self.defaults, **{k: v for k, v in overrides.items() if v is not None}})


def load_profile(name: str | Path) -> Profile:
    """Load a bundled profile by name, or a profile file by path."""
    path = FOLDER / f"{name}.toml"
    if not path.is_file():
        path = Path(name)
    if not path.is_file():
        raise ValueError(f"Unknown profile {str(name)!r}; bundled: {', '.join(p.name for p in list_profiles())}")
    return _read(path)


def list_profiles() -> list[Profile]:
    return [_read(path) for path in sorted(FOLDER.glob("*.toml"))]


def _read(path: Path) -> Profile:
    from ..api import SyntheticRecipe

    data = tomllib.loads(path.read_text(encoding="utf-8"))
    recipe = data.pop("recipe", {})
    if unknown := {*recipe} - {f.name for f in fields(SyntheticRecipe)}:
        raise ValueError(f"{path.name}: unknown recipe settings {', '.join(sorted(unknown))}")
    if missing := {"start", "days", "personas", "seed"} - {*recipe}:
        raise ValueError(f"{path.name}: [recipe] needs {', '.join(sorted(missing))}")
    if not isinstance(recipe["start"], date):
        raise ValueError(f"{path.name}: start must be a TOML date")
    if "metrics" in recipe:
        recipe["metrics"] = tuple(recipe["metrics"])
    if unknown := {*data} - {"meta", "params"}:
        raise ValueError(f"{path.name}: unknown tables {', '.join(sorted(unknown))}")
    overlays = (path,) if data.get("params") else ()
    return Profile(path.stem, data.get("meta", {}).get("description", ""), recipe, overlays)
