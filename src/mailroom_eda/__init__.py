"""Mailroom Corpus EDA library."""
from . import config  # noqa: I001  (import order is deliberate: some modules set up sys.path on import)
from . import download
from . import integrity
from . import composition
from . import identity
from . import eval_contract
from . import matter
from . import bundles
from . import fixtures
from . import token_budget
from . import release_sections
from . import hardened
from . import hf_interface
from . import dataset_export
from . import docclass_uploader
from . import intent_backfill
from . import visualizations
from . import visualizations_interactive
from . import v8_build
from . import v9_build

__version__ = "0.1.0"
__all__ = [
    "bundles",
    "composition",
    "config",
    "dataset_export",
    "docclass_uploader",
    "download",
    "eval_contract",
    "fixtures",
    "hardened",
    "hf_interface",
    "identity",
    "integrity",
    "intent_backfill",
    "matter",
    "release_sections",
    "token_budget",
    "v8_build",
    "v9_build",
    "visualizations",
    "visualizations_interactive",
]