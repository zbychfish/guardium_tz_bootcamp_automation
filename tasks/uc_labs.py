#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import glob
import os
import time
import traceback

from core.appliance_client import ApplianceClient
from core.appliance_operations import _get_appliance_connection_params
from core.creds_manager import get_wallet_secret
from core.guardium_rest_api import create_guardium_api
from core.logger import get_logger
from core.ssh_client import SSHClient
from core.utils import ssh_dnf_install

logger = get_logger(__name__)

def _header(logger, title: str) -> None:
    logger.info("=" * 60)
    logger.info(title)
    logger.info("=" * 60)

def install_filebeat_on_sauropod(
    config,
    logger,
    verbose: bool = False,
    *,
    rpms_dir: str,
    filebeat_pattern: str,
    ssh_port: int,
    ssh_username: str,
    remote_dir: str,
    cassandra_audit_log: str,
    logstash_hosts: str,
    debug: bool = False,
    **kwargs) -> bool:

    _header(logger, "INSTALL FILEBEAT ON SAUROPOD")

    sauropod_ip = config.get_machine_ip('sauropod', use_private=True)
    if not sauropod_ip:
        logger.error("✗ sauropod IP not found in machines config")
        return False

    filebeat_rpms = glob.glob(os.path.join(rpms_dir, filebeat_pattern))
    if not filebeat_rpms:
        logger.error(f"✗ no filebeat RPM found: {os.path.join(rpms_dir, filebeat_pattern)}")
        return False

    filebeat_rpm = filebeat_rpms[0]
    filebeat_filename = os.path.basename(filebeat_rpm)
    logger.info(f"  found: {filebeat_filename}")

    ssh = SSHClient(host=sauropod_ip, username=ssh_username, port=ssh_port, timeout=60)
    try:
        logger.info("➜ connect to sauropod")
        if not ssh.connect():
            logger.error("✗ failed to connect to sauropod")
            return False
        logger.info("✓ connected")

        result = ssh.execute_command(f"mkdir -p {remote_dir}", print_output=verbose)
        if result['rc'] != 0:
            logger.error(f"✗ mkdir failed: {result['stderr']}")
            return False

        remote_rpm_path = f"{remote_dir}/{filebeat_filename}"
        logger.info(f"➜ upload {filebeat_filename}")
        if not ssh.upload_file(filebeat_rpm, remote_rpm_path):
            logger.error("✗ failed to upload filebeat RPM")
            return False
        logger.info("✓ RPM uploaded")

        logger.info(f"➜ dnf install {remote_rpm_path}")
        if not ssh_dnf_install(ssh, remote_rpm_path, logger, timeout=300):
            return False
        logger.info("✓ filebeat installed")

        for cmd in [
            r"sed -i '/^- type: filestream/,/^[^[:space:]]/c\- type: filestream\n  id: \"cassandra\"\n  enabled: true\n  paths:\n    - " + cassandra_audit_log + r"\n  exclude_lines: [\"AuditLogManager\"]\n  tags: [\"cassandra\"]\n  multiline.type: pattern\n  multiline.pattern: \"^INFO\"\n  multiline.negate: true\n  multiline.match: after' /etc/filebeat/filebeat.yml",
            r"sed -i '/^output.elasticsearch:/,/^[^[:space:]]/ { s/^/# / }' /etc/filebeat/filebeat.yml",
            r"sed -i '/^#output.logstash:/,/^[^[:space:]]/ { s/^#output\.logstash:/output.logstash:/; s|^  #hosts:.*|  hosts: [\"" + logstash_hosts + r"\"]| }' /etc/filebeat/filebeat.yml",
        ]:
            result = ssh.execute_command(cmd, print_output=verbose)
            if result['rc'] != 0:
                logger.error(f"✗ config command failed (rc={result['rc']}): {cmd[:60]}…")
                logger.error(f"  stderr: {result['stderr']}")
                return False
        logger.info("✓ filebeat configured")

        logger.info("➜ systemctl start filebeat")
        result = ssh.execute_command("systemctl start filebeat", print_output=verbose)
        if result['rc'] != 0:
            logger.error(f"✗ start failed: {result['stderr']}")
            return False

        logger.info("➜ systemctl enable filebeat")
        result = ssh.execute_command("systemctl enable filebeat", print_output=verbose)
        if result['rc'] != 0:
            logger.warning(f"⚠ enable failed: {result['stderr']}")

        logger.info("✓ filebeat started and enabled")
        return True

    except Exception as e:
        logger.error(f"✗ {e}")
        if debug:
            logger.error(traceback.format_exc())
        return False
    finally:
        ssh.disconnect()

def setup_kafka_node(
    config,
    logger,
    verbose: bool = False,
    *,
    appliance_name: str,
    retry_interval: int,
    max_retries: int,
    wait_seconds: int,
    debug: bool = False,
    **kwargs) -> bool:

    _header(logger, "SETUP KAFKA NODE")

    params = _get_appliance_connection_params(config, logger, appliance_name)
    if not params:
        return False

    host = params['host']
    user = params['user']

    try:
        client = ApplianceClient(
            host=host, user=user, password=params['password'],
            prompt_regex=params['prompt_regex'], initial_pattern=None,
            timeout=60, strip_ansi=True, debug=debug, logger=logger
        )
        if not client.connect():
            return False

        logger.info(f"[{appliance_name}] ➜ store unit type kafka-node")
        try:
            # The command triggers an immediate reboot and does not require confirmation.
            # We use a short timeout and catch any exception/timeout caused by the reboot.
            client.execute_command("store unit type kafka-node", timeout=15)
            logger.info(f"[{appliance_name}] ✓ command sent, system restarting")
        except Exception as e:
            logger.info(f"[{appliance_name}] ✓ command initiated restart, connection closed/timed out as expected: {e}")

        try:
            client.disconnect()
        except Exception:
            pass

        logger.info(f"[{appliance_name}] ⌛ waiting online (max {max_retries * retry_interval}s)")
        start_time = time.time()

        reboot_success = False
        for retry_count in range(1, max_retries + 1):
            time.sleep(retry_interval)
            try:
                test_client = ApplianceClient(
                    host=host, user=params['user'], password=params['password'],
                    prompt_regex=params['prompt_regex'], initial_pattern=None,
                    timeout=30, strip_ansi=True, debug=False, logger=logger
                )
                if test_client.connect():
                    elapsed = int(time.time() - start_time)
                    logger.info(f"[{appliance_name}] ✓ back online ({elapsed}s, {retry_count} attempts)")
                    logger.info(f"[{appliance_name}] ➜ show unit type")
                    verify_result = test_client.execute_command("show unit type")
                    test_client.disconnect()
                    if "Kafka" in verify_result:
                        logger.info(f"[{appliance_name}] ✓ unit type=Kafka-Node")
                        reboot_success = True
                        break
                    else:
                        logger.error(f"[{appliance_name}] ✗ unexpected unit type: {verify_result.strip()}")
                        return False
            except Exception:
                pass

        if not reboot_success:
            elapsed = int(time.time() - start_time)
            logger.error(f"[{appliance_name}] ✗ timeout waiting online ({elapsed}s, {max_retries} attempts)")
            return False

        logger.info(f"⌛ waiting {wait_seconds}s ({wait_seconds // 60} min) for services to stabilize...")
        time.sleep(wait_seconds)
        logger.info("✓ SETUP KAFKA NODE — completed")
        return True

    except Exception as e:
        logger.error(f"[{appliance_name}] ✗ {e}")
        logger.error(traceback.format_exc())
        return False

def register_kafka_cluster(
    config,
    logger,
    verbose: bool = False,
    *,
    cm_appliance: str,
    cluster_name: str,
    member_list: str,
    apply_cruise_control: bool,
    stabilize_seconds: int,
    max_attempts: int,
    retry_delay: int,
    debug: bool = False,
    **kwargs) -> bool:

    _header(logger, "REGISTER KAFKA CLUSTER")

    try:
        pwd = get_wallet_secret(config, 'pwd')
    except Exception as e:
        logger.error(f"✗ Failed to get 'pwd' from wallet: {type(e).__name__}: {e}")
        return False

    api = create_guardium_api(config, logger, cm_appliance)
    api.get_token(username='demo', password=pwd)

    logger.info(f"  cluster={cluster_name} members={member_list} cruise_control={apply_cruise_control}")

    for attempt in range(1, max_attempts + 1):
        logger.info(f"➜ create_kafka_cluster (attempt {attempt}/{max_attempts})")
        result = api.create_kafka_cluster(
            cluster_name=cluster_name,
            member_list=member_list,
            apply_cruise_control=apply_cruise_control
        )
        if debug:
            logger.info(f"  API response: {result}")
        if isinstance(result, dict) and result.get('ErrorCode'):
            logger.warning(f"⚠ attempt {attempt}/{max_attempts} failed (ErrorCode {result['ErrorCode']}): {result.get('ErrorMessage', '')} — retrying in {retry_delay}s...")
            time.sleep(retry_delay)
        else:
            logger.info(f"✓ cluster registration accepted (attempt {attempt}/{max_attempts})")
            break
    else:
        logger.error(f"✗ Kafka cluster registration failed after {max_attempts} attempts")
        return False

    logger.info(f"⌛ waiting {stabilize_seconds}s ({stabilize_seconds // 60} min) for Kafka cluster to stabilize...")
    time.sleep(stabilize_seconds)
    logger.info("✓ Kafka cluster registration completed")
    return True

def create_uc_credential_for_oracle_container(
    config,
    logger,
    verbose: bool = False,
    *,
    cm_appliance: str,
    credential_name: str,
    credential_type: str,
    cred_username: str,
    debug: bool = False,
    **kwargs) -> bool:

    _header(logger, "CREATE UC CREDENTIAL FOR ORACLE CONTAINER")

    try:
        cred_password = get_wallet_secret(config, 'simple_pwd')
    except Exception as e:
        logger.error(f"✗ Failed to get 'simple_pwd' from wallet: {type(e).__name__}: {e}")
        return False

    try:
        pwd = get_wallet_secret(config, 'pwd')
    except Exception as e:
        logger.error(f"✗ Failed to get 'pwd' from wallet: {type(e).__name__}: {e}")
        return False

    api = create_guardium_api(config, logger, cm_appliance)
    api.get_token(username='demo', password=pwd)

    logger.info(f"➜ create_uc_credential name={credential_name} type={credential_type} username={cred_username}")
    result = api.create_uc_credential(
        name=credential_name,
        credential_type=credential_type,
        parameters={"username": cred_username, "password": cred_password}
    )
    if debug:
        logger.info(f"  API response: {result}")
    logger.info("✓ UC credential created")
    return True

def import_uc_profile_oracle_container(
    config,
    logger,
    verbose: bool = False,
    *,
    cm_appliance: str,
    csv_path: str,
    jar_file: str,
    update_mode: bool,
    test_connections: bool,
    wait_seconds: int,
    max_attempts: int,
    retry_delay: int,
    debug: bool = False,
    **kwargs) -> bool:

    _header(logger, "IMPORT UC PROFILE")

    logger.info(f"  csv={csv_path}")
    logger.info(f"  jar={jar_file}")
    logger.info(f"  update_mode={update_mode} test_connections={test_connections}")

    try:
        pwd = get_wallet_secret(config, 'pwd')
    except Exception as e:
        logger.error(f"✗ Failed to get 'pwd' from wallet: {type(e).__name__}: {e}")
        return False

    api = create_guardium_api(config, logger, cm_appliance)
    api.get_token(username='demo', password=pwd)

    for attempt in range(1, max_attempts + 1):
        logger.info(f"➜ import_profiles_from_file (attempt {attempt}/{max_attempts})")
        result = api.import_profiles_from_file(
            csv_path=csv_path,
            jar_file=jar_file,
            update_mode=update_mode,
            test_connections=test_connections
        )
        if debug:
            logger.info(f"  API response: {result}")

        err_code = result.get('ErrorCode')
        err_msg = result.get('ErrorMessage')
        if err_code and err_code != '0':
            logger.error(f"✗ API returned ErrorCode {err_code}: {err_msg}")
            return False

        msg = result.get('Message', '')
        if 'no uploads found' in msg:
            logger.warning(f"⚠ attempt {attempt}/{max_attempts}: jar not yet available — retrying in {retry_delay}s...")
            time.sleep(retry_delay)
            continue
        logger.info("✓ UC profile imported")
        break
    else:
        logger.error(f"✗ import_profiles_from_file failed after {max_attempts} attempts (jar not found)")
        return False

    logger.info(f"⌛ waiting {wait_seconds}s ({wait_seconds // 60} min) for UC profile to be processed...")
    time.sleep(wait_seconds)
    logger.info("✓ Wait completed")
    return True

def test_uc_profile_connection(
    config,
    logger,
    verbose: bool = False,
    *,
    cm_appliance: str,
    profile_name: str,
    debug: bool = False,
    **kwargs) -> bool:

    _header(logger, "TEST UC PROFILE CONNECTION")

    params = _get_appliance_connection_params(config, logger, cm_appliance)
    if not params:
        return False

    cmd = f"grdapi universal_connector_test_profile_connection name={profile_name}"
    client = ApplianceClient(
        host=params['host'], user=params['user'], password=params['password'],
        prompt_regex=params['prompt_regex'], initial_pattern=None,
        timeout=120, strip_ansi=True, debug=debug, logger=logger
    )
    try:
        if not client.connect():
            logger.error(f"✗ failed to connect to {cm_appliance}")
            return False
        logger.info(f"➜ {cmd}")
        result = client.execute_command(cmd, timeout=120)
        if debug:
            logger.info(f"  output: {result}")
        logger.info("✓ test_profile_connection executed")
        return True
    except Exception as e:
        logger.error(f"✗ {e}")
        logger.error(traceback.format_exc())
        return False
    finally:
        client.disconnect()

def bulk_install_uc_profile(
    config,
    logger,
    verbose: bool = False,
    *,
    cm_appliance: str,
    profile_names: str,
    bulk_install_hosts: str,
    debug: bool = False,
    **kwargs) -> bool:

    _header(logger, "BULK INSTALL UC PROFILE")
    
    logger.info(f"  profileNames={profile_names} hosts={bulk_install_hosts}")

    params = _get_appliance_connection_params(config, logger, cm_appliance)
    if not params:
        return False

    client = ApplianceClient(host=params['host'], user=params['user'], password=params['password'],
                             prompt_regex=params['prompt_regex'],
                             initial_pattern=None, timeout=300, strip_ansi=True, debug=debug)
    if not client.connect():
        logger.error(f"✗ Failed to connect to {cm_appliance}")
        return False

    cmd = f"grdapi universal_connector_bulk_install profileNames={profile_names} hosts={bulk_install_hosts}"
    logger.info(f"➜ {cmd}")
    result = client.execute_command(cmd, timeout=120)
    if verbose:
        logger.info(f"  Output: {result}")
    client.disconnect()
    logger.info("✓ UC bulk install completed")
    return True
