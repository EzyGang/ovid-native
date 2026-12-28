# Document assistant

This example answers questions about a folder of documents over HTTP.
It uses only `ovid-core` and `ovid-native`, and it shows that the libraries also fit an agent that writes no code.

- The agent reads and searches the text files of the folder. It cannot change a file, and it cannot open a file outside the folder.
- Each answer has a text and the files that contain it.
- A client continues a conversation with its ID, also after a restart of the server.

## Run the assistant

You need Python 3.14, the extra `ovid-core[server]`, and an API key of a model provider.

1. Set the API key in the environment, for example `OPENAI_API_KEY`.
2. Set `ASSISTANT_TOKEN` to a long random text. Each client sends it.
3. Go to the `examples` folder of this repository.
4. Start the server with a provider, a model and a folder:

```bash
uv run python -m document_assistant openai gpt-6.1-sol /path/to/documents
```

Then ask a question:

```bash
curl -N http://127.0.0.1:8000/agents/documents/events \
  -H "Authorization: Bearer $ASSISTANT_TOKEN" -H 'Content-Type: application/json' \
  -d '{"prompt": "Who approves a trip?"}'
```

The response is a stream of events. The last event, `run_result`, has the answer in `output`, and the `conversation_id` for the next question.
The [server guide](https://github.com/EzyGang/ovid-core/blob/main/docs/content/api/server.md) describes the protocol.

## Choices that you make

- **Files:** `only_workspace=True` in `assistant.py` keeps the reads in the folder. Without it, a client can ask for each file that the account of the server can read.
- **Users:** All clients share one token, so they are one user. A client that knows the ID of a conversation can continue it. The callback `authorize` does not see this ID, so an assistant with several users needs a check of its own before the server.
- **Limits:** `AgentRunPolicy` ends an answer after 20 model requests or 300 seconds.
- **Storage:** `MessageStore` in `store.py` keeps the messages in `document-assistant.db` in the current folder. The file is not encrypted.
- **Formats:** The agent reads only text files. A [format handler](https://github.com/EzyGang/ovid-core/blob/main/docs/content/guides/read-resources.md#format-handlers) adds others, for example PDF.
