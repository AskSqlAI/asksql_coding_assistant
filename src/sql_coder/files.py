"""Publish a user export without exposing a half-written destination."""
import os
from pathlib import Path
from tempfile import NamedTemporaryFile


def publish_text(path, content, *, overwrite=False):
    path = Path(path)
    # Same directory keeps publication on one filesystem. This cannot use the
    # workspace outbox: scan also works without a runtime workspace.
    file = NamedTemporaryFile(mode='w', encoding='utf-8', newline='\n',
                             dir=path.parent, prefix='.coder-', delete=False)
    temporary = Path(file.name)
    try:
        with file:
            file.write(content)
            file.flush()
            os.fsync(file.fileno())
        if overwrite:
            os.replace(temporary, path)
        else:
            os.link(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
