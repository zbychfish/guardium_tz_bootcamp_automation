#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import os
import re
import socket
import tempfile
import time
import traceback

import paramiko

from core.appliance_client import ApplianceClient
from core.appliance_config_loader import ApplianceConfigLoader
from core.appliance_operations import _get_appliance_connection_params
from core.creds_manager import get_wallet_secret
from core.guardium_rest_api import create_guardium_api, import_definitions_files
from core.guardium_rest_api_v2 import create_guardium_api_v2
from core.logger import get_logger
from core.ssh_client import SSHClient
from core.utils import ssh_dnf_install

logger = get_logger(__name__)


def _header(logger, title: str) -> None:
    logger.info("=" * 60)
    logger.info(title)
    logger.info("=" * 60)

def install_edge_patch_via_api(config, logger, verbose=True,
                               *,
                               cm_appliance: str,
                               patch_filename: str,
                               mode: str,
                               show_patch_attempts: int,
                               show_patch_first_timeout: int,
                               show_patch_timeout: int,
                               show_patch_retry_delay: int,
                               debug=False, **kwargs):
                               
    _header(logger, "INSTALL EDGE PATCH ON CM VIA REST API")

    m = re.search(r'12\.0p(\d+)', os.path.basename(patch_filename))
    if not m:
        logger.error(f"Cannot extract patch_number from filename: {patch_filename}")
        return False
    patch_number = int(m.group(1))
    logger.info(f"Patch number: {patch_number}")

    params = _get_appliance_connection_params(config, logger, cm_appliance)
    if not params:
        return False
    cm_ip = params['host']
    cli_pwd = params['password']
    cli_prompt = params['prompt_regex']

    def _show_patch_available(timeout_secs):
        cli = ApplianceClient(
            host=cm_ip, user='cli', password=cli_pwd,
            prompt_regex=cli_prompt, initial_pattern=None,
            timeout=timeout_secs, strip_ansi=True, debug=debug
        )
        if not cli.connect():
            raise RuntimeError("Failed to connect to CM CLI")
        try:
            return cli.execute_command("show system patch available", timeout=timeout_secs)
        finally:
            cli.disconnect()

    patch_output = None
    for attempt in range(1, show_patch_attempts + 1):
        timeout_secs = show_patch_first_timeout if attempt == 1 else show_patch_timeout
        logger.info(f"➜ show system patch available (attempt {attempt}/{show_patch_attempts}, timeout={timeout_secs}s)...")
        try:
            patch_output = _show_patch_available(timeout_secs)
            logger.info(f"Available patches:\n{patch_output}")
            logger.info("✓ Patches registered on CM")
            break
        except Exception as e:
            if attempt < show_patch_attempts:
                logger.warning(f"⚠ Attempt {attempt}/{show_patch_attempts} failed: {e} — retrying in {show_patch_retry_delay}s...")
                time.sleep(show_patch_retry_delay)
            else:
                logger.error(f"✗ CLI command failed after {show_patch_attempts} attempts: {e}")
                if debug:
                    logger.error(traceback.format_exc())
                return False

    api = create_guardium_api(config, logger, cm_appliance)
    try:
        pwd = get_wallet_secret(config, 'pwd')
    except Exception as e:
        logger.error(f"✗ Failed to get 'pwd' from wallet: {type(e).__name__}: {e}")
        return False
    api.get_token(username='demo', password=pwd)

    logger.info(f"➜ Calling patch_install API (patch_number={patch_number}, unit={cm_ip}, mode={mode})...")
    try:
        result = api.patch_install(patch_number=patch_number, unit_ip_list=cm_ip, mode=mode)
    except Exception as e:
        logger.error(f"✗ patch_install API call failed: {e}")
        if debug:
            logger.error(traceback.format_exc())
        return False

    logger.info(f"  API response: {result}")
    if result.get('ErrorCode') or result.get('errorCode'):
        logger.error(f"✗ patch_install returned error: {result}")
        return False

    logger.info("✓ Edge patch installation initiated via REST API on CM")
    return True

def set_purge_age_period(
    config,
    logger,
    verbose: bool = False,
    *,
    cm_appliance: str,
    purge_age_period: int,
    debug: bool = False,
    **kwargs) -> bool:

    _header(logger, "SET PURGE AGE PERIOD")

    params = _get_appliance_connection_params(config, logger, cm_appliance)
    if not params:
        return False

    client = ApplianceClient(
        host=params['host'], user=params['user'], password=params['password'],
        prompt_regex=params['prompt_regex'], initial_pattern=None,
        timeout=60, strip_ansi=True, debug=debug
    )
    try:
        if not client.connect():
            logger.error(f"✗ Failed to connect to {cm_appliance}")
            return False

        logger.info(f"➜ store purge_age_period {purge_age_period}")
        client.execute_command_simple_confirmation(
            command=f"store purge_age_period {purge_age_period}",
            confirmation_text="Are you sure you want to continue? (y/n)",
            response="y",
            timeout=30
        )

        logger.info("➜ show purge_age_period")
        result = client.execute_command("show purge_age_period", timeout=30)
        if debug:
            logger.info(f"  output: {result}")

        actual = None
        for line in result.splitlines():
            ls = line.strip()
            if ls.isdigit():
                actual = int(ls)
                break

        if actual != purge_age_period:
            logger.error(f"✗ Expected {purge_age_period}, got: {actual}")
            return False

        logger.info(f"✓ purge_age_period set to {actual}")
        return True

    except Exception as e:
        logger.error(f"✗ {e}")
        if debug:
            logger.error(traceback.format_exc())
        return False
    finally:
        client.disconnect()

def register_edge_gateway(config, logger, verbose=True,
                          cm_appliance="cm",
                          exports_to=None,
                          name=None,
                          namespace=None,
                          storageclass_rw_once=None,
                          version=None,
                          deploy_proxy=True,
                          purge_age=None,
                          debug=False, **kwargs):

    _header(logger, "REGISTER EDGE GATEWAY ON CM")

    logger.info(f"  name={name}, namespace={namespace}, exportsTo={exports_to}")
    logger.info(f"  storageclass_rw_once={storageclass_rw_once}, version={version}, deployProxy={deploy_proxy}")

    try:
        pwd = get_wallet_secret(config, 'pwd')
    except Exception as e:
        logger.error(f"✗ Failed to get 'pwd' from wallet: {type(e).__name__}: {e}")
        return False

    api = create_guardium_api(config, logger, cm_appliance)
    api.get_token(username='demo', password=pwd)

    try:
        result = api.register_edge(
            name=name,
            namespace=namespace,
            exports_to=exports_to,
            storageclass_rw_once=storageclass_rw_once,
            version=version,
            deploy_proxy=deploy_proxy,
            purge_age=purge_age,
        )
    except Exception as e:
        logger.error(f"✗ register_edge API call failed: {e}")
        if debug:
            logger.error(traceback.format_exc())
        return False

    if verbose:
        logger.info(f"  API response: {result}")
    if result.get('ErrorCode') or result.get('errorCode'):
        logger.error(f"✗ register_edge returned error: {result}")
        return False

    logger.info("✓ Edge gateway registered successfully on CM")
    return True

def register_edge_gateway_v2(config, logger, verbose=True,
                             *,
                             cm_appliance: str,
                             edge_name: str,
                             exports_to: list,
                             namespace: str,
                             version: str,
                             sw_rw_once: str,
                             ingress_option: str,
                             cpu_limit=None,
                             mem_limit=None,
                             storage_limit=None,
                             backup_exports=None,
                             external_registry_name=None,
                             worker_nodes=None,
                             export_group_name=None,
                             default_export=None,
                             debug=False, **kwargs):

    _header(logger, "REGISTER EDGE GATEWAY ON CM (API v2)")

    logger.info(f"  edge_name={edge_name}, namespace={namespace}, exports_to={exports_to}")
    logger.info(f"  sw_rw_once={sw_rw_once}, version={version}, ingress_option={ingress_option}")

    try:
        pwd = get_wallet_secret(config, 'pwd')
    except Exception as e:
        logger.error(f"✗ Failed to get 'pwd' from wallet: {type(e).__name__}: {e}")
        return False

    api = create_guardium_api_v2(config, logger, cm_appliance)
    api.get_token(username='demo', password=pwd)

    try:
        result = api.register_edge(
            edge_name=edge_name,
            exports_to=exports_to,
            namespace=namespace,
            version=version,
            sw_rw_once=sw_rw_once,
            cpu_limit=cpu_limit,
            mem_limit=mem_limit,
            storage_limit=storage_limit,
            ingress_option=ingress_option,
            backup_exports=backup_exports,
            external_registry_name=external_registry_name,
            worker_nodes=worker_nodes,
            export_group_name=export_group_name,
            default_export=default_export,
        )
    except Exception as e:
        logger.error(f"✗ register_edge (v2) API call failed: {e}")
        if debug:
            logger.error(traceback.format_exc())
        return False

    if verbose:
        logger.info(f"  API response: {result}")

    logger.info("✓ Edge gateway registered successfully on CM (API v2)")
    return True

def install_k3s_on_sauropod(config, logger, verbose=True,
                            *,
                            ssh_username: str,
                            ssh_port: int,
                            k3s_version: str,
                            cm_appliance: str,
                            sauropod_fqdn: str,
                            cm_fqdn: str,
                            expected_pods: int, max_wait: int, check_interval: int,
                            debug=False, **kwargs):
    _header(logger, "INSTALL K3S ON SAUROPOD")

    sauropod_ip = config.get_machine_ip('sauropod', use_private=True)
    if not sauropod_ip:
        logger.error("Sauropod IP not found in machines config")
        return False

    appliance_loader = ApplianceConfigLoader(config_loader=config)
    cm_config = appliance_loader.get_appliance(cm_appliance)
    if not cm_config:
        logger.error(f"Appliance '{cm_appliance}' not found in machines_info.json")
        return False
    cm_ip = cm_config.get('ip')
    if not cm_ip:
        logger.error(f"Appliance '{cm_appliance}' has no IP")
        return False

    ssh = SSHClient(host=sauropod_ip, username=ssh_username,
                    port=ssh_port, timeout=60)
    try:
        logger.info(f"Connecting to sauropod ({sauropod_ip}:{ssh_port})...")
        if not ssh.connect():
            logger.error("Failed to connect to sauropod")
            return False
        logger.info("✓ Connected to sauropod")

        install_cmd = (
            f"curl -sfL https://get.k3s.io | "
            f"INSTALL_K3S_VERSION={k3s_version} sh -s -"
        )
        logger.info(f"➜ Installing k3s {k3s_version}...")
        result = ssh.execute_command(install_cmd, timeout=300, print_output=verbose)
        if result['rc'] != 0:
            logger.error(f"✗ k3s installation failed: {result['stderr']}")
            return False
        logger.info("✓ k3s installed")

        logger.info(f"➜ Waiting for {expected_pods} pods Running (max {max_wait}s, check every {check_interval}s)...")
        elapsed = 0
        while elapsed < max_wait:
            result = ssh.execute_command("kubectl get pods -A --no-headers 2>/dev/null", print_output=False)
            if result['rc'] == 0:
                lines = [l for l in result['stdout'].splitlines() if l.strip()]
                running = [l for l in lines if 'Running' in l]
                logger.info(f"  Pods Running: {len(running)}/{len(lines)} (elapsed {elapsed}s)")
                if debug:
                    for l in lines:
                        logger.info(f"    {l}")
                if len(running) >= expected_pods:
                    logger.info(f"✓ {len(running)} pods Running — k3s ready")
                    break
            time.sleep(check_interval)
            elapsed += check_interval
        else:
            logger.error(f"✗ Timeout: expected {expected_pods} pods Running after {max_wait}s")
            return False

        logger.info(f"➜ Patching CoreDNS (sauropod_ip={sauropod_ip}, cm_ip={cm_ip})...")

        node_hosts_value = (
            f"{sauropod_ip} {sauropod_fqdn}\\n"
            f"{cm_ip} {cm_fqdn}\\n"
            f"{cm_ip} {cm_fqdn}.demo.guardium\\n"
        )
        corefile_value = (
            ".:53 {\\n"
            "    errors\\n"
            "    health\\n"
            "    ready\\n"
            "    kubernetes cluster.local in-addr.arpa ip6.arpa {\\n"
            "        pods insecure\\n"
            "        fallthrough in-addr.arpa ip6.arpa\\n"
            "    }\\n"
            "    hosts {\\n"
            f"        {cm_ip} {cm_fqdn}\\n"
            f"        {cm_ip} {cm_fqdn}.demo.guardium\\n"
            "        fallthrough\\n"
            "    }\\n"
            "    prometheus :9153\\n"
            "    forward . /etc/resolv.conf\\n"
            "    cache 30\\n"
            "    loop\\n"
            "    reload\\n"
            "    loadbalance\\n"
            "}\\n"
        )

        coredns_cmds = [
            (
                f"kubectl -n kube-system patch configmap coredns --type='json' "
                f"-p='[{{\"op\":\"replace\",\"path\":\"/data/NodeHosts\",\"value\":\"{node_hosts_value}\"}}]'",
                "patch CoreDNS NodeHosts"
            ),
            (
                f"kubectl -n kube-system patch configmap coredns --type=json "
                f"-p='[{{\"op\":\"replace\",\"path\":\"/data/Corefile\",\"value\":\"{corefile_value}\"}}]'",
                "patch CoreDNS Corefile"
            ),
            (
                "kubectl -n kube-system rollout restart deployment coredns",
                "restart CoreDNS"
            ),
        ]

        for cmd, desc in coredns_cmds:
            logger.info(f"  ➜ {desc}...")
            result = ssh.execute_command(cmd, timeout=60, print_output=verbose)
            if result['rc'] != 0:
                logger.error(f"  ✗ Failed to {desc}: {result['stderr']}")
                return False
            logger.info(f"  ✓ {desc}")

        logger.info("✓ k3s installed and CoreDNS configured on sauropod")
        return True

    except Exception as e:
        logger.error(f"✗ SSH operation failed: {e}")
        if debug:
            logger.error(traceback.format_exc())
        return False
    finally:
        ssh.disconnect()

def download_edge_bundle_via_api(config, logger, verbose=True,
                                 *,
                                 cm_appliance: str,
                                 ssh_username: str,
                                 ssh_port: int,
                                 edge_name: str,
                                 sauropod_dest: str,
                                 retry_count: int,
                                 retry_interval: int,
                                 debug=False, **kwargs):

    _header(logger, "DOWNLOAD EDGE BUNDLE VIA REST API TO SAUROPOD")

    try:
        pwd = get_wallet_secret(config, 'pwd')
    except Exception as e:
        logger.error(f"✗ Failed to get 'pwd' from wallet: {type(e).__name__}: {e}")
        return False

    api = create_guardium_api(config, logger, cm_appliance)
    api.get_token(username='demo', password=pwd)

    bundle_bytes = None
    for attempt in range(1, retry_count + 1):
        logger.info(f"➜ get_bundle(name={edge_name}) attempt {attempt}/{retry_count}...")
        try:
            bundle_bytes = api.get_bundle(name=edge_name)
        except Exception as e:
            logger.error(f"✗ get_bundle API call failed: {e}")
            if debug:
                logger.error(traceback.format_exc())
            return False
        if bundle_bytes:
            logger.info(f"✓ Bundle received ({len(bundle_bytes)} bytes)")
            break
        logger.warning(f"⚠ attempt {attempt}/{retry_count}: empty response — retrying in {retry_interval}s...")
        time.sleep(retry_interval)
    else:
        logger.error(f"✗ get_bundle returned empty response after {retry_count} attempts")
        return False

    sauropod_ip = config.get_machine_ip('sauropod', use_private=True)
    if not sauropod_ip:
        logger.error("Sauropod IP not found in machines config")
        return False

    tmp_path = os.path.join(tempfile.gettempdir(), os.path.basename(sauropod_dest))
    with open(tmp_path, 'wb') as f:
        f.write(bundle_bytes)
    logger.info(f"➜ Uploading to sauropod ({sauropod_ip}:{ssh_port}) → {sauropod_dest}...")

    ssh = SSHClient(host=sauropod_ip, username=ssh_username,
                    port=ssh_port, timeout=120)
    try:
        if not ssh.connect():
            logger.error("✗ Failed to connect to sauropod")
            return False
        if not ssh.upload_file(tmp_path, sauropod_dest):
            logger.error("✗ Failed to upload bundle to sauropod")
            return False
        logger.info(f"✓ Edge bundle uploaded to sauropod: {sauropod_dest}")
        extract_dir = os.path.dirname(sauropod_dest.rstrip('/'))
        for cmd, desc in [
            (f"tar -xzf {sauropod_dest} -C {extract_dir}", f"extract {sauropod_dest}"),
            (f"rm -f {sauropod_dest}", f"remove archive {sauropod_dest}"),
        ]:
            result = ssh.execute_command(cmd, print_output=False)
            if result['rc'] != 0:
                logger.error(f"✗ Failed to {desc}: {result['stderr']}")
                return False
            logger.info(f"  ✓ {desc}")
        logger.info(f"✓ Edge bundle extracted to {extract_dir}")
        return True
    except Exception as e:
        logger.error(f"✗ Upload/extract failed: {e}")
        if debug:
            logger.error(traceback.format_exc())
        return False
    finally:
        ssh.disconnect()
        try:
            os.remove(tmp_path)
        except OSError:
            pass

def prepare_sauropod_for_edge(config, logger, verbose=True,
                              *,
                              ssh_username: str,
                              ssh_port: int,
                              firewall_ports: list,
                              package: str,
                              debug=False, **kwargs):
    _header(logger, "PREPARE SAUROPOD FOR EDGE DEPLOYMENT")

    sauropod_ip = config.get_machine_ip('sauropod', use_private=True)
    if not sauropod_ip:
        logger.error("Sauropod IP not found in machines config")
        return False

    ssh = SSHClient(host=sauropod_ip, username=ssh_username,
                    port=ssh_port, timeout=60)
    try:
        if not ssh.connect():
            logger.error("✗ Failed to connect to sauropod")
            return False

        firewall_cmds = [
            (f"firewall-cmd --permanent --add-port={p}", f"allow {p}")
            for p in firewall_ports
        ]
        firewall_cmds += [
            ("firewall-cmd --permanent --add-masquerade", "enable masquerade"),
            ("firewall-cmd --reload",                     "reload firewall"),
        ]
        for cmd, desc in firewall_cmds:
            logger.info(f"➜ {desc}...")
            result = ssh.execute_command(cmd, print_output=verbose)
            if result['rc'] != 0:
                logger.error(f"✗ Failed to {desc}: {result['stderr']}")
                return False
            logger.info(f"  ✓ {desc}")

        logger.info(f"➜ Installing {package} on sauropod...")
        if not ssh_dnf_install(ssh, package, logger):
            return False
        logger.info(f"✓ {package} installed on sauropod")
        return True
    except Exception as e:
        logger.error(f"✗ Operation failed: {e}")
        if debug:
            logger.error(traceback.format_exc())
        return False
    finally:
        ssh.disconnect()

def deploy_edge_gateway(config, logger, verbose=True,
                        *,
                        ssh_username: str,
                        ssh_port: int,
                        edge_dir: str,
                        install_script: str,
                        script_timeout: int,
                        debug=False, **kwargs):

    _header(logger, "DEPLOY EDGE GATEWAY ON SAUROPOD")

    sauropod_ip = config.get_machine_ip('sauropod', use_private=True)
    if not sauropod_ip:
        logger.error("Sauropod IP not found in machines config")
        return False

    logger.info(f"➜ Running {edge_dir}/{install_script} with PTY (timeout={script_timeout}s)...")
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    try:
        client.connect(sauropod_ip, port=ssh_port, username=ssh_username,
                       look_for_keys=True, allow_agent=True, timeout=30)

        transport = client.get_transport()
        channel = transport.open_session()
        channel.get_pty(term="xterm", width=200, height=50)
        channel.settimeout(1.0)
        channel.exec_command(f"cd {edge_dir} && bash {install_script}")

        buf = ""
        deadline = time.time() + script_timeout
        last_activity = time.time()
        answers_sent = 0

        while time.time() < deadline:
            try:
                chunk = channel.recv(4096).decode('utf-8', errors='replace')
                if chunk:
                    buf += chunk
                    last_activity = time.time()
                    if verbose:
                        for line in chunk.splitlines():
                            if line.strip():
                                logger.info(f"  {line}")
                    while buf.count('[y/N]?') > answers_sent:
                        time.sleep(0.3)
                        logger.info("  >>> Sending: y")
                        channel.sendall(b"y\n")
                        answers_sent += 1
            except socket.timeout:
                if time.time() - last_activity > 60:
                    logger.warning("  ⚠ No output for 60s, still waiting...")
                    last_activity = time.time()
            if channel.exit_status_ready():
                try:
                    while True:
                        tail = channel.recv(4096).decode('utf-8', errors='replace')
                        if not tail:
                            break
                        buf += tail
                        if verbose:
                            for line in tail.splitlines():
                                if line.strip():
                                    logger.info(f"  {line}")
                except socket.timeout:
                    pass
                break

        if not channel.exit_status_ready():
            logger.error(f"✗ edge-install.sh timed out after {script_timeout}s")
            return False

        exit_code = channel.recv_exit_status()
        if exit_code != 0:
            logger.error(f"✗ edge-install.sh failed (rc={exit_code})")
            return False

        logger.info("✓ edge-install.sh completed successfully")
        return True

    except Exception as e:
        logger.error(f"✗ Operation failed: {e}")
        if debug:
            logger.error(traceback.format_exc())
        return False
    finally:
        client.close()

def monitor_edge_gateway_deployment(config, logger, verbose=True,
                                    *,
                                    ssh_username: str,
                                    ssh_port: int,
                                    namespace: str,
                                    pod_prefix: str,
                                    appear_interval: int, appear_max: int,
                                    log_interval: int, log_max: int,
                                    completion_marker: str,
                                    debug=False, **kwargs):

    _header(logger, "MONITOR EDGE GATEWAY DEPLOYMENT ON SAUROPOD")

    sauropod_ip = config.get_machine_ip('sauropod', use_private=True)
    if not sauropod_ip:
        logger.error("Sauropod IP not found in machines config")
        return False

    ssh = SSHClient(host=sauropod_ip, username=ssh_username,
                    port=ssh_port, timeout=60)
    try:
        if not ssh.connect():
            logger.error("✗ Failed to connect to sauropod")
            return False
        logger.info("✓ Connected to sauropod")

        logger.info(f"⬳ Phase 1: Waiting for pod '{pod_prefix}*' in namespace '{namespace}'")
        logger.info(f"   Checking every {appear_interval}s (max {appear_max} checks)...")
        pod_name = None
        for check in range(1, appear_max + 1):
            time.sleep(appear_interval)
            result = ssh.execute_command(
                f"kubectl get pods -n {namespace} --no-headers 2>/dev/null",
                print_output=False
            )
            for line in result['stdout'].splitlines():
                if line.strip().startswith(pod_prefix):
                    pod_name = line.split()[0]
                    break
            if pod_name:
                logger.info(f"  ✓ #{check}/{appear_max}: Pod found → {pod_name}")
                break
            logger.info(f"  #{check}/{appear_max}: Pod '{pod_prefix}*' not yet visible, waiting {appear_interval}s...")

        if not pod_name:
            logger.error(f"✗ Pod '{pod_prefix}*' did not appear after {appear_interval * appear_max}s")
            return False

        logger.info(f"⬳ Phase 2: Monitoring logs of {pod_name} (every {log_interval}s, max {log_max} checks)...")
        for check in range(1, log_max + 1):
            time.sleep(log_interval)
            logger.info(f"  Check #{check}/{log_max}: kubectl logs {pod_name} -n {namespace}...")
            result = ssh.execute_command(
                f"kubectl logs {pod_name} -n {namespace} 2>/dev/null | grep '{completion_marker}' | tail -n 1",
                print_output=False
            )
            line = result['stdout'].strip()
            if line:
                logger.info(f"  ✓ Completed: {line}")
                logger.info("✓ Edge gateway deployment completed successfully")
                return True
            logger.info(f"  Not yet completed, waiting {log_interval}s...")

        logger.error(f"✗ Timeout: completion marker not found after {log_interval * log_max}s")
        return False

    except Exception as e:
        logger.error(f"✗ Operation failed: {e}")
        if debug:
            logger.error(traceback.format_exc())
        return False
    finally:
        ssh.disconnect()

def install_policy_on_sauropod(config, logger, verbose=True,
                               *,
                               cm_appliance: str,
                               policy_name: str,
                               units: str,
                               install_action: str,
                               max_retries: int,
                               retry_delay: int,
                               debug=False, **kwargs):

    _header(logger, "INSTALL POLICY ON SAUROPOD")
    
    logger.info(f"  policy={policy_name}, units={units}, install_action={install_action}")

    try:
        pwd = get_wallet_secret(config, 'pwd')
    except Exception as e:
        logger.error(f"✗ Failed to get 'pwd' from wallet: {type(e).__name__}: {e}")
        return False

    api = create_guardium_api(config, logger, cm_appliance)
    api.get_token(username='demo', password=pwd)

    logger.info(f"➜ Installing policy '{policy_name}' on units={units}...")
    result = api.install_policy(
        policy=policy_name,
        units=units,
        install_action=install_action,
        max_retries=max_retries,
        retry_delay=retry_delay,
        debug=debug
    )

    error_code = result.get('ErrorCode') or result.get('ID', '0')
    if str(error_code) not in ('0', ''):
        logger.error(f"✗ Policy installation failed: {result}")
        return False

    logger.info(f"✓ Policy '{policy_name}' installed on sauropod")
    return True

def import_edge_dashboard(config, logger, verbose=True,
                          *,
                          cm_appliance: str,
                          definitions_dir: str,
                          definition_files: list,
                          debug=False, **kwargs):
    _header(logger, "IMPORT EDGE DASHBOARD ON CM")

    success = import_definitions_files(
        config=config,
        logger=logger,
        appliance_name=cm_appliance,
        definition_files=definition_files,
        definitions_dir=definitions_dir,
        debug=debug
    )

    if success:
        logger.info("✓ Edge dashboard imported successfully")
    return success

def configure_stap_for_edge_on_ceratops(config, logger, verbose=True,
                                        *,
                                        cm_appliance: str,
                                        edge_name: str,
                                        ssh_username: str,
                                        ssh_port: int,
                                        installation_delay: int,
                                        check_interval: int,
                                        debug=False, **kwargs):
    _header(logger, "CONFIGURE WINSTAP FOR EDGE ON CERATOPS")

    ceratops_ip = config.get_machine_ip('ceratops', use_private=True)
    if not ceratops_ip:
        logger.error("Ceratops IP not found in machines config")
        return False

    sauropod_ip = config.get_machine_ip('sauropod', use_private=True)
    if not sauropod_ip:
        logger.error("Sauropod IP not found in machines config")
        return False

    try:
        pwd = get_wallet_secret(config, 'pwd')
    except Exception as e:
        logger.error(f"✗ Failed to get 'pwd' from wallet: {type(e).__name__}: {e}")
        return False

    api_v2 = create_guardium_api_v2(config, logger, cm_appliance)
    api_v2.get_token(username='demo', password=pwd)

    logger.info(f"➜ Getting edge ports for '{edge_name}' via REST API v2...")
    try:
        ports_response = api_v2.get_edge_ports(edge_name=edge_name)
    except Exception as e:
        logger.error(f"✗ Failed to get edge ports: {type(e).__name__}: {e}")
        if debug:
            logger.error(traceback.format_exc())
        return False

    port_map = {p.get('service'): p.get('port') for p in ports_response.get('portMap', [])}
    logger.info(f"  portMap: {port_map}")
    win_port = port_map.get('WIN')
    win_tls_port = port_map.get('WIN_TLS')
    if not win_port:
        logger.error("✗ Port for service WIN not found in edge ports response")
        return False
    if not win_tls_port:
        logger.error("✗ Port for service WIN_TLS not found in edge ports response")
        return False
    logger.info(f"  WIN → {win_port}")
    logger.info(f"  WIN_TLS → {win_tls_port}")

    logger.info(f"➜ Opening ports {win_port}/tcp and {win_tls_port}/tcp on sauropod...")
    ssh = SSHClient(host=sauropod_ip, username=ssh_username,
                    port=ssh_port, timeout=30)
    try:
        if not ssh.connect():
            logger.error("✗ Failed to connect to sauropod")
            return False
        for cmd, desc in [
            (f"firewall-cmd --permanent --add-port={win_port}/tcp",     f"allow {win_port}/tcp"),
            (f"firewall-cmd --permanent --add-port={win_tls_port}/tcp", f"allow {win_tls_port}/tcp"),
            ("firewall-cmd --reload",                                   "reload firewall"),
        ]:
            logger.info(f"  ➜ {desc}...")
            result = ssh.execute_command(cmd, print_output=False)
            if result['rc'] != 0:
                logger.error(f"✗ Failed to {desc}: {result['stderr']}")
                return False
            logger.info(f"  ✓ {desc}: {result['stdout'].strip()}")
    finally:
        ssh.disconnect()

    api = create_guardium_api(config, logger, cm_appliance)
    api.get_token(username='demo', password=pwd)

    for param, value in [
        ("WINSTAP_USING_EDGE",        "1"),
        ("WINSTAP_SQLGUARD_IP",       sauropod_ip),
        ("WINSTAP_SQLGUARD_PORT",     str(win_port)),
        ("WINSTAP_SQLGUARD_TLS_PORT", str(win_tls_port)),
    ]:
        logger.info(f"  Setting {param}={value} on ceratops ({ceratops_ip})")
        api.gim_client_params(client_ip=ceratops_ip, param_name=param, param_value=value)

    logger.info("➜ Scheduling GIM install on ceratops...")
    api.gim_schedule_install(client_ip=ceratops_ip, date="now")
    logger.info(f"✓ Scheduled. Waiting {installation_delay}s before monitoring...")
    time.sleep(installation_delay)

    logger.info("➜ Monitoring installation progress...")
    check_count = 0
    while True:
        check_count += 1
        logger.info(f"  Check #{check_count}: Querying module status...")
        modules = api.gim_list_client_modules(client_ip=ceratops_ip)

        if "ErrorCode" in modules or "ErrorMessage" in modules:
            logger.error(f"  ✗ API Error: {modules.get('ErrorCode')} {modules.get('ErrorMessage')}")
            return False

        entries = [e.strip() for e in re.split(r"#+\s*ENTRY\s+\d+\s*#+", modules.get("Message", "")) if e.strip()]
        result_mods = []
        for e in entries:
            m_name = re.search(r"NAME:\s+([A-Z0-9\-]+)", e)
            m_state = re.search(r"STATE:\s+([A-Z\-]+)", e)
            result_mods.append({"name": m_name.group(1) if m_name else "?", "state": m_state.group(1) if m_state else "?"})
        pending = [m for m in result_mods if m["state"] != "INSTALLED"]
        if pending:
            logger.info(f"  ⌛ {len(pending)} module(s) still installing: {[m['name'] for m in pending]}")
            logger.info(f"  Waiting {check_interval}s before next check...")
            time.sleep(check_interval)
        else:
            logger.info("  ✓ All modules installed successfully!")
            break

    logger.info("✓ WinSTAP configured for Edge on ceratops")
    return True
