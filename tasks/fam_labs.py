#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import re
import time
import traceback

from core.appliance_config_loader import ApplianceConfigLoader
from core.creds_manager import get_wallet_secret
from core.guardium_rest_api import create_guardium_api, import_definitions_files
from core.logger import get_logger
from core.ssh_client import SSHClient

logger = get_logger(__name__)


def _header(logger, title: str) -> None:
    logger.info("=" * 60)
    logger.info(title)
    logger.info("=" * 60)


def configure_fam_on_raptor(config, logger, verbose=True, *,
                             cm_appliance: str,
                             installation_delay: int,
                             debug: bool = False, **kwargs) -> bool:
    _header(logger, "CONFIGURE FAM ON RAPTOR")

    stap_host = config.get_machine_ip('raptor', use_private=True)
    if not stap_host:
        logger.error("Raptor IP not found in machines config")
        return False

    try:
        pwd = get_wallet_secret(config, 'pwd')
    except Exception as e:
        logger.error(f"✗ Failed to get 'pwd' from wallet: {type(e).__name__}: {e}")
        return False

    api = create_guardium_api(config, logger, cm_appliance)
    api.get_token(username='demo', password=pwd)

    for param, value in [
        ("STAP_FAM_ENABLED",       "1"),
        ("STAP_FAM_INSTALLED",     "1"),
        ("STAP_UID_CHAIN_SSHD_IP", "1"),
        ("STAP_UID_CHAIN_TRACE",   "1"),
    ]:
        if verbose:
            logger.info(f"Setting {param}={value} on raptor ({stap_host})")
        api.gim_client_params(client_ip=stap_host, param_name=param, param_value=value)

    logger.info("➜ Scheduling GIM install on raptor...")
    api.gim_schedule_install(client_ip=stap_host, date="now")
    logger.info(f"✓ Scheduled. Waiting {installation_delay}s before monitoring...")
    time.sleep(installation_delay)

    logger.info("➜ Monitoring installation progress...")
    pending = ["initial"]
    check_count = 0
    while pending:
        check_count += 1
        logger.info(f"  Check #{check_count}: Querying module status...")
        modules = api.gim_list_client_modules(client_ip=stap_host)

        if "ErrorCode" in modules or "ErrorMessage" in modules:
            logger.error(f"  ✗ API Error: {modules.get('ErrorCode')} {modules.get('ErrorMessage')}")
            return False

        entries = [e.strip() for e in re.split(r"#+\s*ENTRY\s+\d+\s*#+", modules.get("Message", "")) if e.strip()]
        result_mods = []
        for entry in entries:
            m_name  = re.search(r"NAME:\s+([A-Z0-9\-]+)", entry)
            m_state = re.search(r"STATE:\s+([A-Z\-]+)", entry)
            result_mods.append({"name": m_name.group(1) if m_name else "?", "state": m_state.group(1) if m_state else "?"})

        pending = [m for m in result_mods if m["state"] != "INSTALLED"]
        if pending:
            logger.info(f"  ⌛ {len(pending)} module(s) still installing: {[m['name'] for m in pending]}")
            logger.info("  Waiting 30s before next check...")
            time.sleep(30)
        else:
            logger.info("  ✓ All modules installed successfully!")

    logger.info("✓ FAM configured on raptor")
    return True


def import_fam_policy(config, logger, verbose: bool = True, *,
                      cm_appliance: str,
                      definitions_dir: str,
                      debug: bool = False, **kwargs) -> bool:
    _header(logger, "IMPORT FAM POLICY ON CM")

    success = import_definitions_files(
        config=config,
        logger=logger,
        appliance_name=cm_appliance,
        definition_files=["exp_fam_policy.sql"],
        definitions_dir=definitions_dir,
        debug=debug
    )

    if success:
        logger.info("✓ FAM policy imported successfully")
    return success


def install_fammonitor_on_ceratops(config, logger, verbose=True, *,
                                   ceratops_machine: str,
                                   appliance_name: str,
                                   collector_name: str,
                                   module: str,
                                   module_version: str,
                                   installation_delay: int,
                                   debug: bool = False, **kwargs) -> bool:
    from core.appliance_operations import install_gim_module

    _header(logger, "INSTALL FAMMONITOR ON CERATOPS")

    client_ip = config.get_machine_ip(ceratops_machine, use_private=True)
    if not client_ip:
        logger.error(f"✗ IP not found for machine: {ceratops_machine}")
        return False

    appliance_loader = ApplianceConfigLoader(config_loader=config)
    collector_config = appliance_loader.get_appliance(collector_name)
    if not collector_config:
        logger.error(f"Collector '{collector_name}' not found in machines_info.json")
        return False

    sqlguard_ip = collector_config.get('ip')
    if not sqlguard_ip:
        logger.error(f"Collector '{collector_name}' has no IP address configured")
        return False

    logger.info(f"  - Client IP (ceratops): {client_ip}")
    logger.info(f"  - SQL Guard IP (collector '{collector_name}'): {sqlguard_ip}")
    logger.info(f"  - Module version: {module_version}")

    return install_gim_module(
        config=config,
        logger=logger,
        appliance_name=appliance_name,
        client_ip=client_ip,
        module=module,
        module_version=module_version,
        params={"FAMMONITOR_SQLGUARD_IP": sqlguard_ip},
        monitor_installation=True,
        installation_delay=installation_delay,
        debug=debug,
        verbose=verbose
    )


def enable_fam_protect_privileged_on_raptor(config, logger, verbose=True, *, stap_dir: str, **kwargs) -> bool:
    from core.utils import execute_commands

    _header(logger, "ENABLE FAM PROTECT PRIVILEGED ON RAPTOR")

    commands = [
        rf"sed -i 's/^fam_protect_privileged[[:space:]]*=.*/fam_protect_privileged=1/' {stap_dir}/guard_tap.ini",
        f"{stap_dir}/guard-config-update --restart stap",
    ]

    if not execute_commands(commands, logger, verbose):
        logger.error("Failed to enable fam_protect_privileged on raptor")
        return False

    logger.info("✓ fam_protect_privileged=1 set and STAP restarted on raptor")
    return True


def enable_fam_protect_privileged_on_ceratops(config, logger, verbose=True, *,
                                               ceratops_machine: str,
                                               ssh_username: str,
                                               ssh_port: int,
                                               ini_file: str,
                                               service_name: str,
                                               debug: bool = False, **kwargs) -> bool:
    _header(logger, "ENABLE FAM PROTECT PRIVILEGED ON CERATOPS")

    ceratops_ip = config.get_machine_ip(ceratops_machine, use_private=True)
    if not ceratops_ip:
        logger.error(f"✗ IP not found for machine: {ceratops_machine}")
        return False

    try:
        ssh = SSHClient(
            host=ceratops_ip,
            username=ssh_username,
            port=ssh_port,
            timeout=30
        )
        if not ssh.connect():
            logger.error(f"✗ Failed to connect to {ceratops_machine} ({ceratops_ip}) as {ssh_username}")
            return False

        try:
            steps = [
                (
                    f'powershell -Command "(Get-Content \'{ini_file}\') -replace \'FAM_PROTECT_PRIVILEGED=0\', \'FAM_PROTECT_PRIVILEGED=1\' | Set-Content \'{ini_file}\'"',
                    'set FAM_PROTECT_PRIVILEGED=1 in Guard_Tap.ini'
                ),
                (
                    f'net stop "{service_name}" && net start "{service_name}"',
                    f'restart {service_name}'
                ),
            ]

            for cmd, desc in steps:
                logger.info(f"  ➜ {desc}...")
                result = ssh.execute_command(cmd, timeout=60, print_output=verbose)
                if result['rc'] != 0:
                    logger.error(f"✗ Failed to {desc} (rc={result['rc']}): {result['stderr'].strip() or result['stdout'].strip()}")
                    return False
                logger.info(f"  ✓ {desc}")

            logger.info(f"✓ FAM_PROTECT_PRIVILEGED=1 set and service restarted on {ceratops_machine}")
            return True

        finally:
            ssh.disconnect()

    except Exception as e:
        logger.error(f"✗ Unexpected error: {e}")
        if debug:
            logger.error(traceback.format_exc())
        return False
