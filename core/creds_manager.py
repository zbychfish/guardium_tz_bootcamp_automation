#!/usr/bin/env python3
from typing import List, Optional


def list_titles(db_path: str, db_password: str, keyfile: Optional[str] = None) -> List[str]:
    from pykeepass import PyKeePass

    return [e.title for e in PyKeePass(db_path, password=db_password, keyfile=keyfile).entries]


def get_secret(db_path: str, db_password: str, entry_name: str, keyfile: Optional[str] = None) -> str:
    from pykeepass import PyKeePass

    entry = PyKeePass(db_path, password=db_password, keyfile=keyfile).find_entries(title=entry_name, first=True)
    if entry is None:
        raise KeyError(f"Credential '{entry_name}' not found in {db_path}")
    return entry.password

# Made with Bob
