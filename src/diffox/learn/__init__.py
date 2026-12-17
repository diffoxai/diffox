"""Learning subpackage: distillation capture now, distilled-model training later.

Package marker. Do not delete: `pyproject.toml` uses
`[tool.setuptools.packages.find]` (regular-package discovery), so without this
file `diffox.learn` is NOT shipped by `pip install -e .` and any caller doing
`from diffox.learn.capture import capture_review` fails on an installed copy.
A bare `pytest` run masks the omission via implicit namespace packages.
"""
