import importlib

import pytest

MODULES = [
    "inputs", "climate", "geometry", "envelope", "heating",
    "dhw", "baseload", "production", "balance", "resolver", "model",
]


@pytest.mark.parametrize("name", MODULES)
def test_engine_module_imports(name):
    importlib.import_module(f"engine.{name}")
