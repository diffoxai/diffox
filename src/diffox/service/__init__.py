"""The hosted half: a webhook that records, and a runner that reviews.

DELIBERATELY EMPTY OF IMPORTS. `diffox.service.app` needs FastAPI and
`diffox.service.db` will need psycopg, and both live in the optional `service`
extra — so importing either one from here would make `import diffox.service`
fail on a machine that installed only the engine, and `diffox.service.settings`
is exactly the module a test wants to reach without a web server present.

The dependency arrow points one way and only one way: the service imports the
engine, the engine never imports the service.
`test_the_engine_does_not_import_the_service.py` asserts that in a subprocess,
because this process has already imported both by the time any assertion runs.
"""
