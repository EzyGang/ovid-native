from ovid_core.redaction import SecretRedactor

from ovid_native.workspace.errors import WorkspaceWriteError


def reject_new_secret_label(redactor: SecretRedactor, text: str, *, current: str, place: str) -> None:
    """Refuse a text to write with a label of a known secret, unless the `current` text already contains this label."""
    while (label := redactor.find_label(text)) is not None:
        if label not in current:
            raise WorkspaceWriteError(
                f'{place}: the new text contains `{label}`. This is only a label for a secret value that you cannot '
                'see. The file would get the label in place of the value, so nothing was written. Keep the part with '
                'the label unchanged, and use an edit that changes only other lines.'
            )
        text = text.replace(label, '\n')
