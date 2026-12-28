"""Serve the agent of a guide step with a scripted model. The first argument has the steps of the model as JSON."""

import asyncio
import json
import sys
from pathlib import Path

from example_client import CONFIG
from ovid_core.testing import ScriptedModel

from coding_agent.server import serve


if __name__ == '__main__':
    steps, root, *state = sys.argv[1:]
    model = ScriptedModel(*(step if isinstance(step, str) else tuple(step) for step in json.loads(steps)))
    keywords = {'state': Path(state[0])} if state else {}
    asyncio.run(serve(Path(root), config=CONFIG, model_factory=model, **keywords))
