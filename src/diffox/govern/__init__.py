# Regular package (NOT a namespace package): pyproject.toml uses
# [tool.setuptools.packages.find], so a wheel only ships directories that carry an
# __init__.py. Deleting this file would make `pip install -e .` drop
# diffox.govern entirely while a bare pytest run still passed via namespace
# packages — the failure would only appear on an installed copy.
