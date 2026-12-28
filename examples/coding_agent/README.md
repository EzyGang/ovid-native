# Coding agent

This example is a small coding agent that uses only `ovid-core` and `ovid-native`.
Copy the folder and change it.

The agent can do these tasks:

- Read, search, edit and write the files of a project.
- Run commands.
- Ask for approval before each file change and each command.
- Ask you a question when it cannot decide something.
- Undo the last file changes.
- Give a question about the code to a second agent that works in the background.
- Follow the rules in the `AGENTS.md` files and the `CLAUDE.md` file of the project.
- Know the Git branch, the changed files and the last commits at the start of each run.
- Replace old messages with a summary when the conversation becomes too long, and keep the list of the read and changed files.
- Hide known API keys from the model and from the client.
- Continue a conversation after a restart.

## Run the agent

You need Python 3.14, `git` on the `PATH`, and an API key of a model provider.

1. Set the API key in the environment, for example `OPENAI_API_KEY`.
2. Go to the `examples` folder of this repository.
3. Start the server with a provider and a model:

```bash
uv run python -m coding_agent openai gpt-6.1-sol --root /path/to/project
```

The server reads one JSON request on each line of stdin, and writes one JSON response on each line of stdout.
Send this line to start a run:

```json
{"version": 1, "type": "run", "request_id": "1", "agent_id": "coding", "request": {"prompt": "What does this project do?"}}
```

A run that needs an approval ends with `requests` in its result.
Send the answers with the `conversation_id` of that result:

```json
{"version": 1, "type": "run", "request_id": "2", "agent_id": "coding", "request": {"conversation_id": "<id>", "answers": {"<tool_call_id>": {"kind": "approved"}}}}
```

A question of the agent also ends with `requests`. Its answer has the form `{"kind": "returned", "value": "<text>"}`.

Send this line to undo the last file changes of a conversation:

```json
{"version": 1, "type": "command", "request_id": "3", "command_id": "undo", "arguments": {"conversation_id": "<id>"}}
```

The event `child_run.report_queued` tells that the background agent has a report.
Send a run request with `"continue_pending": true` and the `conversation_id` to give the report to the model.

The [server guide](https://github.com/EzyGang/ovid-core/blob/main/docs/content/api/server.md) describes the protocol.

## Files

| File | Content |
| --- | --- |
| `agent.py` | The instructions, the tools and the capabilities of the two agents |
| `project.py` | The rules of the project and the Git facts for the instructions |
| `server.py` | The parts that live as long as the process, and the stdio server |
| `shell.py` | The `shell` tool. Ovid Native has a command engine, but no shell tool for the model. |
| `undo.py` | The `undo` command |
| `store.py` | The conversations and the snapshot records in one SQLite file |
| `__main__.py` | The command line |

## Choices that you make

- **Tools:** `capabilities` in `agent.py` lists each tool group, and `tools` lists the single tools. Remove a line to remove its tools.
- **Approvals:** The `write`, `edit` and `shell` tools ask by default. Set `AgentDefinition.tool_approval` to change this for all tools, or add a tool hook for a rule of your own.
- **Models:** The model `main` answers the user, and the model `explorer` works in the background. `__main__.py` gives both the same model. Select a cheaper one for `explorer`.
- **Project rules:** `InstructionFilesRequest` in `project.py` lists the names of the rule files. Add the names that your users have.
- **Summary:** `trigger_ratio` and `keep_tokens` of `CompactionCapability` tell when a summary replaces old messages, and how much stays.
- **Secrets:** The redactor knows the API keys of the model providers in the environment. Give the names of more variables to `extra_names`.
- **Storage:** `SqliteStore` implements the store protocols of `ovid_core.persistence` with `ConversationLog`. Write another class to use another database.
- **Interface:** `create_stdio_server` serves one parent process. `create_agent_app` from `ovid_core.server` serves HTTP.

## Not included

- A terminal or another user interface.
- A sandbox. A command that you approve can do everything that your user account can do.
- A limit for reads. The `read` tool can read each file that your user account can read, without a question.
- A check whether you trust the project. The rules in its files go to the model. The Git facts are safe without trust: Git starts no program that the project configures.
- Stored approvals. Each file change and each command asks again.
- Commands in the background.
- A change of the conversation after an undo. The model still sees the messages about the changes.
- Encryption of the stored conversations. The SQLite file contains the text of the tool arguments and of your prompts.
