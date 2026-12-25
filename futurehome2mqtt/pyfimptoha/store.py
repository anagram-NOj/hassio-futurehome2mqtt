"""
Small JSON store. /data survives restarts and updates of the add-on.
"""
import json
import os


class Store:
    def __init__(self, path):
        self._path = path
        self._data = {}
        try:
            with open(path) as f:
                data = json.load(f)
            if isinstance(data, dict):
                self._data = data
        except FileNotFoundError:
            pass
        except (OSError, ValueError) as e:
            print(f"Could not read {path}, starting empty: {e}")

    def get(self, key, default=None):
        return self._data.get(key, default)

    def set(self, key, value):
        if self._data.get(key) == value:
            return
        self._data[key] = value
        try:
            tmp = f"{self._path}.tmp"
            with open(tmp, "w") as f:
                json.dump(self._data, f)
            os.replace(tmp, self._path)
        except OSError as e:
            print(f"Could not save {self._path}: {e}")
