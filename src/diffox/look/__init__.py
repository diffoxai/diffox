"""The look: one agentic pass over the whole pull request by one Claude model, reading the repository at the head commit
through four read-only tools until it submits at most 8 comments — the engine of diffox (Haiku 5.5, effort high) and
diffox ultra (Sonnet 5.6, effort xhigh; measured on Sonnet 5.5, 2026-10-31).

`pipeline` is the run and its measured prompt, `tree` the exported head and its tools, `leads` the hints a script finds.
Nothing in this package calls a model by itself but `pipeline.run_look`, through the client it is handed.
"""
