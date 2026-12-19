# Coding Guidelines - Quick Reference

## 🚫 NEVER DO

1. **Don't touch documentation** unless explicitly asked (README.md, existing docs)
2. **Don't delete commented code** - it's temporarily disabled, not obsolete
3. **Don't duplicate code** - extract to `core/` if used in multiple places
4. **Don't create utilities in `tasks/`** - they belong in `core/`
5. **Don't mix unrelated tasks** in one file - separate concerns
6. **Don't add function docstrings** - code should be self-explanatory
7. **Don't write verbose code** - use loops, comprehensions, compact patterns
8. **Don't make assumptions** - if something is unclear, ASK with ask_followup_question

## ✅ ALWAYS DO

1. **Extract reusable code to `core/`** - if used 2+ times, move it
2. **Keep tasks thin** - call core functions, minimal logic
3. **Pass `verbose` parameter** through entire call chain
4. **One task per file** - clear separation of concerns
5. **Export core functions** in `core/__init__.py`
6. **Eliminate default values in task functions** - environment-specific values (paths, ports, usernames, hosts, URLs, names) come from `config/groups.yaml` `args` as required keyword-only parameters

## 📁 File Structure

```
core/                           # Reusable components
├── utils.py                   # General utilities
├── logger.py                  # Logging
├── ssh_client.py             # SSH operations
├── appliance_operations.py   # Appliance ops (restart, configure)
├── appliance_client.py       # Appliance CLI client
├── guardium_rest_api.py      # REST API operations
├── config_loader.py          # Config management
├── appliance_config_loader.py # Appliance configs
├── state_manager.py          # State tracking
└── __init__.py               # Exports

tasks/                         # Task-specific logic
├── setup_hosts.py
├── deploy_mysql.py
├── setup_appliances.py
└── ...
```

## 🎯 Function Placement

| Type | Location | Example |
|------|----------|---------|
| General utilities | `core/utils.py` | `execute_local_command()` |
| Appliance operations | `core/appliance_operations.py` | `restart_appliance()` |
| REST API | `core/guardium_rest_api.py` | `create_user()` |
| SSH operations | `core/ssh_client.py` | `execute_command()` |
| Task logic | `tasks/*.py` | `setup_hosts_locally()` |

## 🔄 DRY Principle

**When you see repeated code:**

```python
# ❌ BAD - Duplicated in multiple tasks
def restart_appliance(...):
    # 150 lines
    pass

# ✅ GOOD - Once in core, used everywhere
# core/appliance_operations.py
def restart_appliance(...):
    # 150 lines
    pass

# tasks/setup_appliances.py
from core.appliance_operations import restart_appliance
```

## 📝 Task File Pattern

```python
#!/usr/bin/env python3
from typing import Optional
from core.appliance_operations import restart_appliance as core_restart

def restart_appliance(config, logger, verbose=True, **kwargs):
    """Thin wrapper - calls core function"""
    if not kwargs.get('appliance_name'):
        logger.error("appliance_name required")
        return False
    
    return core_restart(config, logger, **kwargs)
```

## 🔍 Verbose Mode

```python
# Always accept and pass verbose parameter
def my_task(logger, verbose: bool = True):
    if verbose:
        logger.info("Detailed info")
    
    result = core_function(logger, verbose=verbose)
    return result
```

## ⚙️ Default Values

```python
# ❌ BAD - environment-specific default hidden in code
def copy_files(config, logger, verbose=True, dest_dir: str = r'C:\bootcamp', source_dirs: list = None, **kwargs):
    pass

# ✅ GOOD - required keyword-only, value supplied by groups.yaml args
def copy_files(config, logger, verbose=True, *, dest_dir: str, source_dirs: list, **kwargs):
    pass
```

```yaml
# config/groups.yaml
args:
  dest_dir: 'C:\bootcamp'
  source_dirs: ["/opt/.../agents/gim"]
```

- Missing argument fails fast with `TypeError`
- Defaults are acceptable only for behavior flags (`debug`, `use_private_ip`, `configure_sshd`)
- New task parameters: add the value to `groups.yaml` in the same change

## 📊 Logging

```python
# Concise (default)
➤  task_name
✓  task_name

# Verbose (--verbose)
➤  Running: task_name
   Description: Full description
✓  Completed: task_name
```

## 🔧 When to Create Core Module

Create new `core/` module when:
- ✅ 3+ related functions for specific domain
- ✅ Functions reusable across tasks
- ✅ Complex logic warrants separation
- ✅ Domain has own patterns/structures

Examples: `appliance_operations.py`, `database_operations.py`

## ✉️ Completion Messages

**Keep SHORT and FOCUSED:**

```
✅ GOOD:
Added restart_appliance() to core/appliance_operations.py
- Extracted from tasks/setup_appliances.py
- Updated imports in 3 task files

❌ BAD:
I have successfully completed the refactoring of the restart
functionality by moving it from tasks to core and updating all
the imports and also testing it and... [10 more lines]
```

**Rules:**
- 1 line summary
- 3-5 bullet points max
- No task history repetition
- Focus on current changes only

## 🎯 Golden Rules

1. **Reusable → `core/`** - If used 2+ times, extract it
2. **Task-specific → `tasks/`** - Business logic stays in tasks
3. **Thin wrappers** - Tasks call core, add minimal logic
4. **DRY** - Don't Repeat Yourself
5. **Separate concerns** - One task per file

## 📋 Quick Checklist

Before committing:
- ☐ Reusable code in `core/`?
- ☐ Exported in `core/__init__.py`?
- ☐ No code duplication?
- ☐ `verbose` parameter passed?
- ☐ No environment-specific defaults - values in `groups.yaml`?
- ☐ One task per file?
- ☐ Imports from `core`?


## 💬 Communication

- Reply in Polish, briefly: 1 line summary + bullet points
- Analysis first (no changes), then numbered proposals; execute only what the user selects

## 🔐 Current Process: Passwords → KeePass Wallet (KDBX4)

**Goal:** remove passwords from `machines_info.json` (`custom_variables`) and read them from the KeePass wallet. The wallet is opened with the `kek` password from `custom_variables`. Read via `get_wallet_secret(config, 'name')` from `core/creds_manager.py`. Also remove everything that allows passing a password manually or from outside.

**Where to look** (grep `*.py` in `tasks/` and `core/`):
- `config.get_custom_variable('pwd' | 'cli_pwd' | 'cloudsupport_pwd' | 'simple_pwd' | 'predefined_admin_gui_pwds' | 'shared_secret' | ...)`
  - Exceptions that stay: `kek` (opens the wallet) and non-password values (e.g. `timezone`)
- Other secrets in `custom_variables` (e.g. `s3_source_*`, `db2_lic`, `ibm_container_api_key`, `ssh_private_key`): report as a separate proposal, do NOT change without approval
- Function parameters carrying secrets: `password`, `*_password`, `pwd`, `cloudsupport_password`, `demo_password`, `root_password`, `user`, `prompt_regex`
- Shared helper `_get_appliance_connection_params` in `core/appliance_operations.py` (still has `user`/`password`/`prompt_regex`)
- `config/groups.yaml` args passing passwords or `prompt_regex` - remove together with the function parameters
- Note: `config.get_custom_variable()` reads ONLY `custom_variables` from `machines_info.json`; `config.get('...')` reads `config.yaml`

**How to convert:**
1. Password only from the wallet - no fallback, no overriding parameter:
   ```python
   try:
       x = get_wallet_secret(config, 'key')
   except Exception as e:
       logger.error(f"✗ Failed to get 'key' from wallet: {type(e).__name__}: {e}")
       return False
   ```
   Import: `from .creds_manager import get_wallet_secret` (in `core`) or from `core` (in `tasks`). Export in `core/__init__.py`
2. Remove dead/redundant params (`user`, `password`, `prompt_regex`, `*_password`) and their `groups.yaml` usages; remove interactive prompts and manual password entry where possible
3. SSH: `raptor`, `sauropod`, `ceratops` use the default key (no password); Guardium appliances (CM, collectors, appnode) use the wallet password (no key)
4. Environment-dependent values (ports, dirs, names, versions, hosts) = required keyword-only params (`*, param: type`) from `groups.yaml` args; defaults only for behavior flags (`debug`, `use_private_ip`, ...)
5. Renaming a function = change `function:` in `groups.yaml`
6. Pass `verbose` through; shared code goes to `core/` with export in `core/__init__.py`

**Working rules:**
- Don't touch docs (README, comments), don't delete commented code, don't add docstrings
- `groups.yaml` is edited by the user too - read its current state before every edit
- `apply_diff` may apply partially - verify the result after editing; with multiple blocks in one file edit from the end of the file
- Verification: temp script (PowerShell has no heredoc: `Set-Content _tmp_check.py $py; python _tmp_check.py; Remove-Item _tmp_check.py`). It iterates all groups in `groups.yaml` and checks: (a) function import (ignore playwright errors), (b) missing required keyword-only args (`miss`), (c) extra args (`extra`) if the function has no `**kwargs`. Expected: `BAD 0`. Always delete the temp file
- Locally there is no `machines_info.json` nor `.kdbx`, so wallet reading CANNOT be tested - always state this in the summary, plus that stages were not run

**Status:** done (active stages): `initial_preparation`, `database_preparations`, `setup_appliances`, `gim_lab`, `atap_lab`

**On start of a new task:** read this file fully, apply it throughout, then reply briefly that you are ready and wait for instructions.

# Made with Bob