import argparse
import asyncio
from pathlib import Path

from ovid_core.config import ModelConfig, OvidConfig
from ovid_core.errors import CredentialError, ModelResolutionError

from coding_agent.server import serve


def main() -> None:
    parser = argparse.ArgumentParser(prog='coding_agent', description='Serve a coding agent on stdin and stdout.')
    parser.add_argument('provider', help='for example openai. Its API key comes from the environment.')
    parser.add_argument('model', help='for example gpt-6.1-sol')
    parser.add_argument('--root', type=Path, default=Path.cwd(), help='the project folder')
    parser.add_argument('--state', type=Path, default=Path.home() / '.coding-agent', help='conversations and snapshots')
    parser.add_argument('--approval', choices=('always_ask', 'ask', 'write', 'yolo'), default='ask')
    arguments = parser.parse_args()

    model = ModelConfig(provider=arguments.provider, model=arguments.model)
    config = OvidConfig(models={'main': model, 'explorer': model})
    try:
        asyncio.run(serve(arguments.root, state=arguments.state, config=config, mode=arguments.approval))
    except (CredentialError, ModelResolutionError) as error:
        parser.error(str(error))


if __name__ == '__main__':
    main()
