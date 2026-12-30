# Coding agent

This example is a small coding agent that uses only `ovid-core` and `ovid-native`.
Copy the folder and change it, or [build it in small steps](https://github.com/EzyGang/ovid-core/blob/main/docs/content/guides/build-a-coding-agent.md) with an explanation of each part.

The agent can do these tasks:

- Read, search, edit and write the files of a project.
- Run commands, and start commands that continue in the background, such as a development server.
- Ask for approval before file changes and commands, with approval modes, rules and restricted folders.
- Ask you a question when it cannot decide something.
- Undo the file changes of the last prompt.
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

Send this line to undo the file changes of the last prompt that changed files:

```json
{"version": 1, "type": "command", "request_id": "3", "command_id": "undo", "arguments": {"conversation_id": "<id>"}}
```

The events `child_run.report_queued` and `shell_job.report_queued` tell that a background agent or a background command has a report.
Send a run request with `"continue_pending": true` and the `conversation_id` to give the report to the model.

The commands `shell-jobs-list` and `shell-jobs-cancel` list and stop the background commands of a conversation:

```json
{"version": 1, "type": "command", "request_id": "4", "command_id": "shell-jobs-cancel", "arguments": {"conversation_id": "<id>", "all": true}}
```

The [server guide](https://github.com/EzyGang/ovid-core/blob/main/docs/content/api/server.md) describes the protocol.

## Files

| File | Content |
| --- | --- |
| `agent.py` | The instructions, the tools, the capabilities and the permissions of the two agents |
| `project.py` | The rules of the project and the Git facts for the instructions |
| `server.py` | The parts that live as long as the process, and the stdio server |
| `store.py` | The conversations and the snapshot records in one SQLite file |
| `__main__.py` | The command line |

## Choices that you make

- **Tools:** `capabilities` in `agent.py` lists each tool group. Remove a line to remove its tools.
- **Approvals:** `--approval` selects the mode: `ask` asks before each file change and each command, `write` asks only before the commands, and `yolo` asks for neither. `build_permissions` in `agent.py` denies `git push`, and allows `git status` and the changes of the file tools in `docs`. A restricted folder asks in each mode. [Control permissions](https://github.com/EzyGang/ovid-core/blob/main/docs/content/guides/control-permissions.md) describes the policy and its limits.
- **Models:** The model `main` answers the user, and the model `explorer` works in the background. `__main__.py` gives both the same model. Select a cheaper one for `explorer`.
- **Project rules:** `InstructionFilesRequest` in `project.py` lists the names of the rule files. Add the names that your users have.
- **Summary:** `trigger_ratio` and `keep_tokens` of `CompactionCapability` tell when a summary replaces old messages, and how much stays.
- **Secrets:** The redactor knows the API keys of the model providers in the environment. Give the names of more variables to `extra_names`.
- **Storage:** `SqliteStore` implements the store protocols of `ovid_core.persistence` with `ConversationLog`. Write another class to use another database.
- **Interface:** `create_stdio_server` serves one parent process. `create_agent_app` from `ovid_core.server` serves HTTP.

## Not included

- A terminal or another user interface.
- A sandbox. A command that you approve can do everything that your user account can do.
- Background commands after a restart. The server stops each of them when it ends.
- An undo of the file changes that a background command makes after its run.
- A command that takes an undo back. The result of `undo` has the ID of a snapshot from directly before the undo in `backup_id`. `plan_redo` and `apply_undo` from `ovid_native.snapshots.undo` restore it.
- A limit for reads. The `read` tool can read each file that your user account can read. Only a restricted folder needs an answer. `WorkspaceFileReadsCapability(only_workspace=True)` limits an agent that only reads.
- A check whether you trust the project. The rules in its files go to the model. The Git facts are safe without trust: Git starts no program that the project configures.
- Stored approvals. A `GrantStore` in the policy adds them.
- A change of the conversation after an undo. The model still sees the messages about the changes.
- Encryption of the stored conversations. The SQLite file contains the text of the tool arguments and of your prompts.
