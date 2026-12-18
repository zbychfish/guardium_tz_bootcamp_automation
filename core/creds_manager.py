#!/usr/bin/env python3
from typing import List, Optional

WALLET_FILE = "/opt/guardium_tz_bootcamp_automation/upload/source_files/tools/gdp-learning.kdbx"


def list_titles(db_path: str, db_password: str, keyfile: Optional[str] = None) -> List[str]:
    from pykeepass import PyKeePass

    return [e.title for e in PyKeePass(db_path, password=db_password, keyfile=keyfile).entries]


def get_secret(db_path: str, db_password: str, entry_name: str, keyfile: Optional[str] = None) -> str:
    from pykeepass import PyKeePass

    entry = PyKeePass(db_path, password=db_password, keyfile=keyfile).find_entries(title=entry_name, first=True)
    if entry is None:
        raise KeyError(f"Credential '{entry_name}' not found in {db_path}")
    return entry.password


def get_wallet_secret(config, entry_name: str, wallet_file: str = WALLET_FILE) -> str:
    kek = config.get_custom_variable('kek')
    if not kek:
        raise ValueError("kek not found in custom_variables")
    return get_secret(wallet_file, kek, entry_name)

# Made with Bob
