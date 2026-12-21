"""Local API-key vault stored in ``<home>/keys.json`` (never in the database)."""
from __future__ import annotations

import json
import os
import stat
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .paths import atomic_write, keys_path, now_iso
from .util import mask_key, parse_key_lines


class KeyVault:
    def __init__(self, home: Path):
        self.path = keys_path(Path(home))
        self._data: Dict[str, Dict[str, Any]] = {}
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            self._data = {}
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception as exc:
            raise RuntimeError(f"密钥文件损坏，无法读取 {self.path}: {exc}")
        if not isinstance(raw, dict):
            raise RuntimeError(f"密钥文件格式异常: {self.path}")
        self._data = raw

    def _save(self) -> None:
        payload = json.dumps(self._data, ensure_ascii=False, indent=2)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # Create/keep restrictive permissions where the OS supports it.
        if not self.path.exists():
            try:
                self.path.touch(mode=0o600, exist_ok=True)
            except Exception:
                pass
        atomic_write(self.path, payload)
        try:
            os.chmod(self.path, stat.S_IRUSR | stat.S_IWUSR)
        except Exception:
            pass

    def names(self) -> List[str]:
        return sorted(self._data)

    def add(self, name: str, key: str) -> str:
        """Add or replace one key. Returns 'added' or 'updated'."""
        existed = name in self._data
        self._data[name] = {"key": key.strip(), "added_at": self._data.get(name, {}).get("added_at") or now_iso(), "updated_at": now_iso()}
        self._save()
        return "updated" if existed else "added"

    def get(self, name: str) -> Optional[str]:
        item = self._data.get(name)
        return item.get("key") if item else None

    def remove(self, name: str) -> bool:
        if name in self._data:
            del self._data[name]
            self._save()
            return True
        return False

    def masked(self) -> List[Dict[str, Any]]:
        out = []
        for name in sorted(self._data):
            item = self._data[name]
            out.append({
                "name": name,
                "masked": mask_key(item.get("key", "")),
                "added_at": item.get("added_at"),
                "updated_at": item.get("updated_at"),
            })
        return out

    def import_text(self, text: str) -> Dict[str, Any]:
        pairs, errors = parse_key_lines(text, self.names())
        existing_keys = {v.get("key"): k for k, v in self._data.items()}
        added, updated, skipped = [], [], []
        seen_in_batch = {}
        for name, key in pairs:
            if key in existing_keys and existing_keys[key] != name:
                skipped.append({"name": name, "reason": f"与现有账号 {existing_keys[key]} 的密钥相同"})
                continue
            if key in seen_in_batch and seen_in_batch[key] != name:
                skipped.append({"name": name, "reason": f"与本批 {seen_in_batch[key]} 的密钥相同"})
                continue
            seen_in_batch[key] = name
            action = self.add(name, key)
            (added if action == "added" else updated).append(name)
        return {"added": added, "updated": updated, "skipped": skipped, "errors": errors}
