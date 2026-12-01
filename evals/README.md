# Evals

Scripted scenarios per role, run by `agent eval` against the real runtime: the specs, `config/*.yaml`, the
permission policies, the workspace tools, and `bin/qa-check.py`. The model is a `ScriptedModel` that replays
the `script` turns, so evals need no network and no API key. They test the harness (gates, policy, budgets,
handoffs, resume), not the quality of a live model's judgment.

Format: see the docstring of `src/agent/interfaces/evals.py`.
