#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import time
import traceback
from typing import Optional

from core.appliance_config_loader import ApplianceConfigLoader
from core.appliance_operations import install_gim_module
from core.logger import get_logger
from core.ssh_client import SSHClient

logger = get_logger(__name__)

def _header(logger, title: str) -> None:
    logger.info("=" * 60)
    logger.info(title)
    logger.info("=" * 60)


def _require(logger, **kwargs) -> bool:
    for name, value in kwargs.items():
        if not value:
            logger.error(f"{name} is required")
            return False
    return True


def _ssh_ceratops(config, logger, ceratops_machine: str, ssh_username: str, ssh_port: int):
    """Return connected SSHClient to ceratops (key-auth) or None."""
    ceratops_ip = config.get_machine_ip(ceratops_machine, use_private=True)
    if not ceratops_ip:
        logger.error(f"✗ IP not found for machine: {ceratops_machine}")
        return None

    ssh = SSHClient(host=ceratops_ip, username=ssh_username, port=ssh_port, timeout=30)
    if not ssh.connect():
        logger.error(f"✗ Failed to connect to {ceratops_machine} ({ceratops_ip}) as {ssh_username}")
        return None

    return ssh

# ---------------------------------------------------------------------------

def extract_zip_on_ceratops(
    config,
    logger,
    verbose: bool = True,
    *,
    ceratops_machine: str,
    ssh_username: str,
    ssh_port: int,
    zip_path: str,
    dest_dir: str,
    extract_timeout: int,
    debug: bool = False,
    **kwargs) -> bool:

    _header(logger, "EXTRACT ZIP ON CERATOPS")

    ssh = _ssh_ceratops(config, logger, ceratops_machine, ssh_username, ssh_port)
    if ssh is None:
        return False

    try:
        cmd = f'powershell -Command "Expand-Archive -Path \'{zip_path}\' -DestinationPath \'{dest_dir}\' -Force"'
        logger.info(f"➜ Extracting {zip_path} → {dest_dir}")
        result = ssh.execute_command(cmd, timeout=extract_timeout, print_output=verbose)
        if result['rc'] != 0:
            logger.error(f"✗ Extraction failed (rc={result['rc']}): {result['stderr'].strip() or result['stdout'].strip()}")
            return False
        logger.info(f"✓ Extracted {zip_path} to {dest_dir} on {ceratops_machine}")
        return True

    except Exception as e:
        logger.error(f"✗ Unexpected error: {e}")
        if debug:
            logger.error(traceback.format_exc())
        return False
    finally:
        ssh.disconnect()

def install_gim_on_ceratops(
    config,
    logger,
    verbose: bool = True,
    *,
    ceratops_machine: str,
    ssh_username: str,
    ssh_port: int,
    setup_exe: str,
    appliance: str,
    setup_timeout: int,
    local_ip: Optional[str] = None,
    debug: bool = False,
    **kwargs) -> bool:

    _header(logger, "INSTALL GIM ON CERATOPS")

    ceratops_ip = config.get_machine_ip(ceratops_machine, use_private=True)
    if not ceratops_ip:
        logger.error(f"✗ IP not found for machine: {ceratops_machine}")
        return False

    if not local_ip:
        local_ip = ceratops_ip

    ssh = _ssh_ceratops(config, logger, ceratops_machine, ssh_username, ssh_port)
    if ssh is None:
        return False

    try:
        cmd = f'"{setup_exe}" -UNATTENDED -APPLIANCE {appliance} -LOCALIP {local_ip}'
        logger.info(f"➜ {cmd}")
        result = ssh.execute_command(cmd, timeout=setup_timeout, print_output=verbose)
        if result['rc'] != 0:
            logger.error(f"✗ GIM installation failed (rc={result['rc']}): {result['stderr'].strip() or result['stdout'].strip()}")
            return False
        logger.info(f"✓ GIM installed on {ceratops_machine}")
        return True

    except Exception as e:
        logger.error(f"✗ Unexpected error: {e}")
        if debug:
            logger.error(traceback.format_exc())
        return False
    finally:
        ssh.disconnect()

def install_winstap_on_ceratops(
    config,
    logger,
    verbose: bool = False,
    *,
    appliance_name: str,
    collector_name: str,
    ceratops_machine: str,
    module: str,
    module_version: str,
    sqlguard_param: str,
    gim_registration_delay: int,
    installation_delay: int,
    client_ip: Optional[str] = None,
    debug: bool = False,
    **kwargs) -> bool:
    
    _header(logger, "INSTALL WINSTAP ON CERATOPS")

    if not client_ip:
        client_ip = config.get_machine_ip(ceratops_machine, use_private=True)
        if not client_ip:
            logger.error(f"client_ip not provided and {ceratops_machine} not found in machines config")
            return False
        logger.info(f"  Auto-detected {ceratops_machine} IP: {client_ip}")

    loader = ApplianceConfigLoader(config_loader=config)
    collector_config = loader.get_appliance(collector_name)
    if not collector_config:
        logger.error(f"Collector '{collector_name}' not found")
        return False

    sqlguard_ip = collector_config.get('ip')
    if not sqlguard_ip:
        logger.error(f"Collector '{collector_name}' has no IP address configured")
        return False

    logger.info(f"  client IP ({ceratops_machine}): {client_ip}")
    logger.info(f"  SQL Guard IP (collector '{collector_name}'): {sqlguard_ip}")
    logger.info(f"  module version: {module_version}")

    logger.info(f"⌛ Waiting {gim_registration_delay}s for GIM client registration...")
    time.sleep(gim_registration_delay)

    return install_gim_module(
        config=config,
        logger=logger,
        appliance_name=appliance_name,
        client_ip=client_ip,
        module=module,
        module_version=module_version,
        params={sqlguard_param: sqlguard_ip},
        monitor_installation=True,
        installation_delay=installation_delay,
        debug=debug,
        verbose=verbose,
    )
