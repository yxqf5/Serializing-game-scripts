# -*- coding: utf-8 -*-
"""Persist recovery records before changing display or game settings."""

import json
import os
import tempfile


def write_json(path, data):
    """Atomically replace a state file and verify it can be read back."""
    directory = os.path.dirname(os.path.abspath(path))
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=directory,
                prefix=".%s." % os.path.basename(path), suffix=".tmp",
                delete=False) as handle:
            temporary = handle.name
            json.dump(data, handle, ensure_ascii=False)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        temporary = None
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle) == data
    except (OSError, TypeError, ValueError):
        return False
    finally:
        if temporary is not None:
            try:
                os.unlink(temporary)
            except OSError:
                pass
