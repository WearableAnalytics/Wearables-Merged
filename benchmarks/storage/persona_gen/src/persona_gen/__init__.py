"""Synthetic wearable persona generator.

Layers: persona -> behaviour -> physiology -> devices -> delivery -> output -> uploads. Platform rules are parameters
(``params/platforms.toml``), not a package.
Ground truth and device observations are stored separately and linked by
``truth_kind``/``truth_seq``. Parameters live in versioned TOML files under ``params/``.

    from persona_gen import SyntheticRecipe, generate_dataset
    manifest = generate_dataset(Path(".local/personas"), SyntheticRecipe(date(2026, 1, 1), 28, 100, seed=42))
"""

from .api import GENERATOR_VERSION, TABLES, SyntheticRecipe, estimate_rows, generate_dataset
from .config import PARAMS_DIR, Params, load_params
from .dataset import Dataset, open_dataset
from .profiles import Profile, list_profiles, load_profile
from .uploads import UploadExport, UploadPolicy, export_uploads, open_export

__all__ = [
    "GENERATOR_VERSION",
    "PARAMS_DIR",
    "TABLES",
    "Dataset",
    "Params",
    "Profile",
    "SyntheticRecipe",
    "UploadExport",
    "UploadPolicy",
    "estimate_rows",
    "export_uploads",
    "generate_dataset",
    "list_profiles",
    "load_params",
    "load_profile",
    "open_dataset",
    "open_export",
]
