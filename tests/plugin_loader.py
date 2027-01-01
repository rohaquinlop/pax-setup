"""Load a drop-in plugin module by name, the way Pax's loader reads it."""

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

PLUGINS_DIR = Path(__file__).resolve().parent.parent / 'plugins'


def load_plugin_module(name: str) -> ModuleType:
    path = PLUGINS_DIR / f'{name}.py'
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module
