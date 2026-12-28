from ovid_core.errors import AgentRunError, ToolExecutionError


class ShellJobError(ToolExecutionError, AgentRunError):
    """Ovid Core sends the text of an `AgentRunError` to the client, and replaces the text of other errors."""
