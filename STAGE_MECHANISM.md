# Stage Mechanism Documentation

## Overview

Automation is organised into **groups** and **stages** defined in `config/groups.yaml`.
A group is an ordered list of stages. A stage is a single Python function called with arguments taken from the `args` section of that stage.
Progress is tracked per stage in `state.json`, so interrupted or repeated runs skip stages that are already completed.

## groups.yaml structure

```yaml
groups:
  gim_lab:
    name: "GIM Lab"
    description: "..."
    deployed_with: [new_architecture]   # deployment_type values that auto-run this group
    dependencies: [database_preparations]  # groups that must be completed first
    stages:
      - name: import_gim_modules
        function: import_gim_modules    # function name in the module
        module: tasks.agent_labs        # Python module
        description: "..."
        pre_delay_seconds: 0            # optional
        args:                           # passed as keyword arguments
          appliance_name: "cm"
          debug: false
```

Each stage is called as `function(config, logger, verbose, **args)`.
A stage must return `True` on success. `False` or an exception stops the run.

## Credentials

Passwords are not stored in `groups.yaml` or in `custom_variables`.
Stages read them from the KeePass wallet with `get_wallet_secret(config, 'name')` (`core/creds_manager.py`).
The wallet is opened with the `kek` value from `custom_variables` in `machines_info.json`.

## Execution modes

### Automatic run (by deployment type)

```bash
python automation.py
```

- Reads `deployment_type` from `custom_variables` (fallback: `deployment.deployment_type` in `config.yaml`)
- Runs every group whose `deployed_with` contains that type
- Resolves `dependencies` first, running missing groups before the requested one
- Skips stages already completed in `state.json`

### Specific groups

```bash
python automation.py --group gim_lab --group atap_lab
```

### Single stage

```bash
python automation.py --stage import_gim_modules
```

Runs the stage and every preceding stage in the same group.

### Continue

```bash
python automation.py --continue
```

Runs all remaining (not completed) stages in all groups, in the order defined in `groups.yaml`.

### Other options

| Option | Description |
|--------|-------------|
| `--list-groups` | List groups, their stages and dependencies |
| `--status` | Show completed and pending stages per group |
| `--reset` | Clear `state.json` |
| `--remove-stage GROUP.STAGE` | Remove a stage from the completed state so it runs again |
| `--complete-stage GROUP.STAGE` | Mark a stage as completed without running it |
| `--skip-deps` | Do not resolve group dependencies |
| `--verbose`, `-v` | Verbose output |
| `--config`, `--groups-config`, `--machines-info`, `--state` | Override file paths |

`GROUP.STAGE` can be shortened to `STAGE` when the stage name is unique.

## State management

`state.json` has the following structure:

```json
{
  "completed_tasks": [
    "gim_lab.import_gim_modules"
  ],
  "completed_groups": [
    "gim_lab"
  ],
  "metadata": {}
}
```

- A stage key is `group_name.stage_name`
- A group is added to `completed_groups` when all of its stages are completed
- Use `--status` to see the current state, `--reset` to start from scratch

## Adding a new stage

1. Write the function in a module under `tasks/` (or `core/`)
   - Signature: `def my_stage(config, logger, verbose=False, *, required_param: str, debug: bool = False, **kwargs) -> bool`
   - Values that depend on the environment (ports, directories, names, versions, hosts) are required keyword-only parameters supplied from `args`
   - Defaults are kept only for behaviour flags such as `debug`
   - Passwords come from the wallet only, never from parameters
2. Add the stage to the group in `config/groups.yaml` with all required `args`
3. Check with `python automation.py --list-groups`

## Troubleshooting

### Stage fails with a missing argument

The function has a required keyword-only parameter that is not present in `args` of the stage in `groups.yaml`. Add it.

### Stage is skipped although it should run

It is marked as completed in `state.json`. Use `--remove-stage GROUP.STAGE` and run again.

### Group runs other groups first

The group has `dependencies`. Use `--skip-deps` to avoid this, with caution.

# Made with Bob
