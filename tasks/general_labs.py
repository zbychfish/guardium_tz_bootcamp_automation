#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import re
import time

from core.appliance_config_loader import ApplianceConfigLoader
from core.creds_manager import get_wallet_secret
from core.guardium_rest_api import create_guardium_api, import_definitions_files
from core.logger import get_logger
from core.utils import execute_local_command
from tasks.setup_appliances import install_policy_on_collector

logger = get_logger(__name__)


def _header(logger, title: str) -> None:
    logger.info("=" * 60)
    logger.info(title)
    logger.info("=" * 60)

def import_policies_reports_dashboard(config, logger, verbose: bool = True, *,
                                       cm_appliance: str,
                                       definitions_dir: str,
                                       definition_files: list,
                                       debug: bool = False, **kwargs) -> bool:

    _header(logger, "IMPORT POLICIES AND REPORTS DASHBOARD ON CM")

    success = import_definitions_files(
        config=config,
        logger=logger,
        appliance_name=cm_appliance,
        definition_files=definition_files,
        definitions_dir=definitions_dir,
        debug=debug
    )
    if success:
        logger.info("✓ Policies and Reports dashboard imported successfully")
    return success

def set_stap_firewall_flags_on_raptor(config, logger, verbose=True, *,
                                      cm_appliance: str,
                                      installation_delay: int,
                                      stap_dir: str,
                                      firewall_flags: dict,
                                      **kwargs):

    _header(logger, "SET STAP FIREWALL FLAGS ON RAPTOR")

    stap_host = config.get_machine_ip('raptor', use_private=True)
    if not stap_host:
        logger.error("✗ Raptor IP not found in machines config")
        return False

    try:
        pwd = get_wallet_secret(config, 'pwd')
    except Exception as e:
        logger.error(f"✗ Failed to get 'pwd' from wallet: {type(e).__name__}: {e}")
        return False

    api = create_guardium_api(config, logger, cm_appliance)
    api.get_token(username='demo', password=pwd)

    for param, value in firewall_flags.items():
        logger.info(f"➜ gim_client_params {param}={value} on {stap_host}")
        api.gim_client_params(client_ip=stap_host, param_name=param, param_value=value)

    logger.info("➜ gim_schedule_install on raptor")
    api.gim_schedule_install(client_ip=stap_host, date="now")
    logger.info(f"✓ Scheduled. Waiting {installation_delay}s before monitoring...")
    time.sleep(installation_delay)

    pending = ["initial"]
    check_count = 0
    while pending:
        check_count += 1
        logger.info(f"  Check #{check_count}: querying module status...")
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
            time.sleep(30)
        else:
            logger.info("  ✓ All modules installed successfully!")

    logger.info("➜ guard-config-update --restart STAP")
    result = execute_local_command(
        f"{stap_dir}/guard-config-update --restart STAP",
        logger=logger, verbose=verbose
    )
    if result['rc'] != 0:
        logger.error(f"✗ Failed to restart STAP: {result['stderr']}")
        return False

    logger.info("✓ STAP firewall flags set, modules installed, agent restarted on raptor")
    return True

def configure_engine_on_raptor(config, logger, verbose=True, *,
                               cm_appliance: str,
                               collector_appliance: str,
                               compute_average: bool,
                               inspect_data: bool,
                               log_records: bool,
                               record_empty: bool,
                               **kwargs):

    _header(logger, "CONFIGURE INSPECTION ENGINE ON RAPTOR")

    appliance_loader = ApplianceConfigLoader(config_loader=config)
    collector_config = appliance_loader.get_appliance(collector_appliance)
    if not collector_config:
        logger.error(f"✗ Collector '{collector_appliance}' not found")
        return False
    collector_ip = collector_config.get('ip')
    if not collector_ip:
        logger.error(f"✗ Collector '{collector_appliance}' has no IP")
        return False

    try:
        pwd = get_wallet_secret(config, 'pwd')
    except Exception as e:
        logger.error(f"✗ Failed to get 'pwd' from wallet: {type(e).__name__}: {e}")
        return False

    api = create_guardium_api(config, logger, cm_appliance)
    api.get_token(username='demo', password=pwd)

    logger.info(f"➜ engine_config api_target_host={collector_ip} compute_average={compute_average} inspect_data={inspect_data} log_records={log_records} record_empty={record_empty}")
    api.engine_config(
        compute_average=compute_average,
        inspect_data=inspect_data,
        log_records=log_records,
        record_empty=record_empty,
        api_target_host=collector_ip
    )
    logger.info("✓ Inspection Engine configured on raptor")
    return True

def run_dbtraffic_pgsql_on_raptor(config, logger, verbose=True, *,
                                  dbtraffic_dir: str,
                                  dbtraffic_config: str,
                                  run_duration: int,
                                  run_speed: str,
                                  **kwargs):

    _header(logger, "RUN DBTRAFFIC PGSQL ON RAPTOR")

    base = dbtraffic_dir
    for cmd in [
        f"bash -c 'cd {base} && source venv/bin/activate && guardium-notes-dbtraffic --config {dbtraffic_config} rebuild'",
        f"bash -c 'cd {base} && source venv/bin/activate && guardium-notes-dbtraffic --config {dbtraffic_config} run --duration {run_duration} --speed {run_speed}'",
    ]:
        logger.info(f"➜ {cmd}")
        result = execute_local_command(cmd, logger=logger, verbose=verbose)
        if result['rc'] != 0:
            logger.error(f"✗ Command failed: {result['stderr']}")
            return False
        logger.info("✓ done")

    logger.info("✓ dbtraffic pgsql completed on raptor")
    return True

def add_postgres_app_profile_member(config, logger, verbose=True, *,
                                    cm_appliance: str,
                                    group_desc: str,
                                    tuple_parameter2: str,
                                    tuple_parameter3: str,
                                    tuple_parameter5: str,
                                    **kwargs):

    _header(logger, "ADD POSTGRES APP PROFILE MEMBER")

    raptor_ip = config.get_machine_ip('raptor', use_private=True)
    if not raptor_ip:
        logger.error("✗ Raptor IP not found in machines config")
        return False

    try:
        pwd = get_wallet_secret(config, 'pwd')
    except Exception as e:
        logger.error(f"✗ Failed to get 'pwd' from wallet: {type(e).__name__}: {e}")
        return False

    member = f"{raptor_ip}+{tuple_parameter2}+{tuple_parameter3}+{raptor_ip}+{tuple_parameter5}"

    api = create_guardium_api(config, logger, cm_appliance)
    api.get_token(username='demo', password=pwd)

    logger.info(f"➜ create_group_member desc='{group_desc}' member={member}")
    api.create_group_member(desc=group_desc, member=member)
    logger.info(f"✓ Member added to group '{group_desc}'")
    return True

def update_tuple_for_policy(config, logger, verbose=True, *,
                            cm_appliance: str,
                            group_desc: str,
                            tuple_parameter2: str,
                            tuple_parameter3: str,
                            tuple_parameter5: str,
                            reinstall_policy_name: str,
                            reinstall_target_host: str,
                            debug: bool = False, **kwargs):

    _header(logger, "UPDATE TUPLE FOR POLICY")

    raptor_ip = config.get_machine_ip('raptor', use_private=True)
    if not raptor_ip:
        logger.error("✗ Raptor IP not found in machines config")
        return False

    try:
        pwd = get_wallet_secret(config, 'pwd')
    except Exception as e:
        logger.error(f"✗ Failed to get 'pwd' from wallet: {type(e).__name__}: {e}")
        return False

    api = create_guardium_api(config, logger, cm_appliance)
    api.get_token(username='demo', password=pwd)

    logger.info(f"➜ create_tuple_group_member desc='{group_desc}' tupleParameter1={raptor_ip} tupleParameter2={tuple_parameter2} tupleParameter3={tuple_parameter3} tupleParameter4={raptor_ip} tupleParameter5={tuple_parameter5}")
    result = api.create_tuple_group_member(
        desc=group_desc,
        tupleParameter1=raptor_ip,
        tupleParameter2=tuple_parameter2,
        tupleParameter3=tuple_parameter3,
        tupleParameter4=raptor_ip,
        tupleParameter5=tuple_parameter5,
    )
    if debug:
        logger.info(f"  API response: {result}")
    logger.info(f"✓ Tuple member added to group '{group_desc}'")

    logger.info(f"➜ reinstall_policy policy='{reinstall_policy_name}' api_target_host={reinstall_target_host}")
    result = api.reinstall_policy(policy=reinstall_policy_name, api_target_host=reinstall_target_host)
    if debug:
        logger.info(f"  API response: {result}")
    logger.info(f"✓ Policy '{reinstall_policy_name}' reinstalled on {reinstall_target_host}")
    return True


def install_app_data_access_policy(config, logger, verbose=True, *,
                                   cm_appliance: str,
                                   collector_appliance: str,
                                   policy_name: str,
                                   definitions_dir: str,
                                   definition_files: list,
                                   install_max_retries: int,
                                   install_retry_delay: int,
                                   max_attempts: int,
                                   debug: bool = False, **kwargs):

    _header(logger, "INSTALL APP DATA ACCESS POLICY")

    appliance_loader = ApplianceConfigLoader(config_loader=config)
    collector_config = appliance_loader.get_appliance(collector_appliance)
    if not collector_config:
        logger.error(f"✗ Collector '{collector_appliance}' not found")
        return False
    collector_ip = collector_config.get('ip')
    if not collector_ip:
        logger.error(f"✗ No IP for collector '{collector_appliance}'")
        return False

    try:
        demo_password = get_wallet_secret(config, 'pwd')
    except Exception as e:
        logger.error(f"✗ Failed to get 'pwd' from wallet: {type(e).__name__}: {e}")
        return False

    api = create_guardium_api(config, logger, appliance_name=cm_appliance)
    api.get_token(username='demo', password=demo_password)
    logger.info("✓ Authenticated")

    for outer_attempt in range(1, max_attempts + 1):
        logger.info(f"➜ install_policy attempt {outer_attempt}/{max_attempts}")
        result = api.install_policy(
            policy=policy_name,
            api_target_host=collector_ip,
            max_retries=install_max_retries,
            retry_delay=install_retry_delay,
            debug=debug
        )
        error_code = result.get('ErrorCode') or result.get('ID', '0')
        error_message = result.get('ErrorMessage') or result.get('Message', '')

        if error_code == '0':
            logger.info(f"✓ Policy '{policy_name}' installed on {collector_appliance}")
            return True

        if error_code == '3001':
            logger.warning(f"⚠ Policy not found (Code=3001) — re-importing definitions (attempt {outer_attempt}/{max_attempts})")
            if not import_policies_reports_dashboard(
                config=config, logger=logger, verbose=verbose,
                cm_appliance=cm_appliance, definitions_dir=definitions_dir,
                definition_files=definition_files, debug=debug
            ):
                logger.error("✗ Re-import of definitions failed")
                return False
            logger.info("✓ Definitions re-imported, retrying install_policy...")
            continue

        logger.error(f"✗ install_policy failed: Code={error_code}, Message={error_message}")
        return False

    logger.error(f"✗ install_policy failed after re-import retry")
    return False
