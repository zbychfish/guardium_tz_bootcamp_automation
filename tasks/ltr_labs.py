#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import time
import traceback

from core.appliance_client import ApplianceClient
from core.appliance_config_loader import ApplianceConfigLoader
from core.appliance_operations import (
    _get_appliance_connection_params,
    setup_appnode as _setup_appnode,
)
from core.creds_manager import get_wallet_secret
from core.guardium_rest_api import import_definitions_files
from core.logger import get_logger
import secrets
from core.utils import execute_local_command, write_file

logger = get_logger(__name__)

def _header(logger, title: str) -> None:
    logger.info("=" * 60)
    logger.info(title)
    logger.info("=" * 60)

def setup_seaweedfs_on_raptor(
    config,
    logger,
    verbose: bool = False,
    *,
    seaweedfs_dir: str,
    raptor_fqdn: str,
    ca_cn: str,
    tls_cn: str,
    s3_port: int,
    s3_user: str,
    stabilize_seconds: int,
    debug: bool = False,
    **kwargs) -> bool:

    _header(logger, "SETUP SEAWEEDFS ON RAPTOR")

    raptor_ip = config.get_machine_ip("raptor", use_private=True)
    if not raptor_ip:
        logger.error("Could not determine raptor IP address")
        return False

    try:
        pwd = get_wallet_secret(config, 'pwd')
    except Exception as e:
        logger.error(f"✗ Failed to get 'pwd' from wallet: {type(e).__name__}: {e}")
        return False

    d = seaweedfs_dir
    cert_cmds = [
        f"mkdir -p {d}/{{data,certs,nginx}}",
        f"mkdir -p {d}/certs/ca",
        f"openssl genrsa -out {d}/certs/ca/ca.key 4096",
        f'openssl req -x509 -new -nodes -key {d}/certs/ca/ca.key -sha256 -days 3650 -subj "/CN={ca_cn}" -out {d}/certs/ca/ca.crt',
        f"cp {d}/certs/ca/ca.crt /etc/pki/ca-trust/source/anchors/",
        "update-ca-trust",
        f"openssl genrsa -out {d}/certs/tls.key 4096 && chmod 600 {d}/certs/tls.key",
        f'openssl req -new -key {d}/certs/tls.key -out {d}/seaweedfs.csr -subj "/CN={tls_cn}" -addext "subjectAltName=DNS:{raptor_fqdn},IP:{raptor_ip}"',
        f"openssl x509 -req -in {d}/seaweedfs.csr -CA {d}/certs/ca/ca.crt -CAkey {d}/certs/ca/ca.key -CAcreateserial -out {d}/certs/tls.crt -days 3600 -sha256 -copy_extensions copy",
        f"cat {d}/certs/tls.crt {d}/certs/ca/ca.crt > {d}/certs/fullchain.crt",
        f"chmod 644 {d}/certs/*",
        f"chmod 600 {d}/certs/tls.key {d}/certs/ca/ca.key",
        f"chcon -Rt container_file_t {d}",
    ]
    for cmd in cert_cmds:
        result = execute_local_command(cmd, logger=logger, verbose=verbose)
        if result["rc"] != 0:
            logger.error(f"✗ Failed: {cmd}\n{result['stderr']}")
            return False
    logger.info("✓ SeaweedFS certificates prepared")

    jwt_key = secrets.token_hex(32)
    files = {
        f"{seaweedfs_dir}/nginx/nginx.conf": NGINX_CONF.replace("/opt/seaweedfs", seaweedfs_dir).replace("raptor.demo.guardium", raptor_fqdn).replace("8333", str(s3_port)),
        f"{seaweedfs_dir}/s3.json": S3_JSON_TEMPLATE.format(pwd=pwd, s3_user=s3_user),
        f"{seaweedfs_dir}/security.toml": (
            f'[jwt.filer_signing]\nkey = "{jwt_key}"\n\n'
            f'[jwt.filer_signing.read]\nkey = "{jwt_key}"\n'
        ),
        "/etc/systemd/system/seaweedfs-stack.service": SEAWEEDFS_SERVICE.replace("/opt/seaweedfs", seaweedfs_dir).replace("8333", str(s3_port)),
    }
    for path, content in files.items():
        try:
            write_file(path, content)
            logger.info(f"✓ {path} created")
        except Exception as e:
            logger.error(f"✗ Failed to create {path}: {e}")
            return False

    perms_cmds = [
        f"chmod 644 {seaweedfs_dir}/nginx/nginx.conf",
        f"chmod 644 {seaweedfs_dir}/s3.json",
        f"chmod 644 {seaweedfs_dir}/security.toml",
        f"chcon -t container_file_t {seaweedfs_dir}/nginx/nginx.conf",
        f"chcon -t container_file_t {seaweedfs_dir}/s3.json",
        f"chcon -t container_file_t {seaweedfs_dir}/security.toml",
        f"firewall-cmd --permanent --add-port={s3_port}/tcp",
        "firewall-cmd --reload",
        "systemctl daemon-reload",
        "systemctl enable --now seaweedfs-stack",
        "systemctl start seaweedfs-stack",
    ]
    for cmd in perms_cmds:
        result = execute_local_command(cmd, logger=logger, verbose=verbose)
        if result["rc"] != 0:
            logger.error(f"✗ Failed: {cmd}\n{result['stderr']}")
            return False
    logger.info("✓ Permissions set, firewall opened, service started")

    logger.info(f"⌛ Waiting {stabilize_seconds}s for service to stabilize...")
    time.sleep(stabilize_seconds)

    verify_cmd = (
        f"openssl s_client -connect {raptor_fqdn}:{s3_port} -servername {raptor_fqdn}"
        " </dev/null 2>/dev/null"
        ' | openssl x509 -noout -text | grep -E "(Issuer:|Subject:|Not After|DNS:|IP Address:)"'
    )
    result = execute_local_command(verify_cmd, logger=logger, verbose=verbose)
    if result["rc"] != 0:
        logger.error(f"✗ TLS verification failed\n{result['stderr']}")
        return False
    logger.info(f"✓ TLS certificate verified:\n{result['stdout']}")

    return True

SEAWEEDFS_SERVICE = """\
[Unit]
Description=SeaweedFS S3 + Nginx TLS Proxy Stack
After=network-online.target
Wants=network-online.target

[Service]
Restart=always
TimeoutStartSec=120

ExecStartPre=-/usr/bin/podman pod rm -f seaweedfs-pod
ExecStartPre=/usr/bin/podman pod create --name seaweedfs-pod -p 8333:8333 -p 9333:9333

ExecStartPre=/usr/bin/podman run -d --pod seaweedfs-pod --name seaweedfs-server \\
  -v /opt/seaweedfs/data:/data:z \\
  -v /opt/seaweedfs/s3.json:/etc/seaweedfs/s3.json:ro,z \\
  -v /opt/seaweedfs/security.toml:/etc/seaweedfs/security.toml:ro,z \\
  docker.io/chrislusf/seaweedfs:latest server -dir=/data -filer -s3 -s3.port=8332 -s3.iam.config=/etc/seaweedfs/s3.json

ExecStartPre=/usr/bin/sleep 2

ExecStart=/usr/bin/podman run --rm --pod seaweedfs-pod --name seaweedfs-proxy \\
  -v /opt/seaweedfs/nginx/nginx.conf:/etc/nginx/nginx.conf:ro,z \\
  -v /opt/seaweedfs/certs:/etc/nginx/certs:ro,z \\
  docker.io/library/nginx:alpine nginx -g "daemon off;"

ExecStop=/usr/bin/podman pod stop seaweedfs-pod
ExecStopPost=/usr/bin/podman pod rm -f seaweedfs-pod

[Install]
WantedBy=multi-user.target
"""

S3_JSON_TEMPLATE = """\
{{
  "identities": [
    {{
      "name": "{s3_user}",
      "credentials": [
        {{
          "accessKey": "{s3_user}",
          "secretKey": "{pwd}"
        }}
      ],
      "actions": [
        "Admin",
        "Read",
        "Write",
        "List"
      ]
    }}
  ]
}}
"""

NGINX_CONF = """\
events {
    worker_connections 1024;
}

http {
    upstream seaweedfs_s3 {
        server 127.0.0.1:8332;
    }

    server {
        listen 8333 ssl;
        server_name raptor.demo.guardium _;

        ssl_certificate /etc/nginx/certs/fullchain.crt;
        ssl_certificate_key /etc/nginx/certs/tls.key;

        # Zwiększenie limitu uploadu dla S3
        client_max_body_size 0;

        location / {
            proxy_pass http://seaweedfs_s3;
            proxy_set_header Host $http_host;
            proxy_set_header X-Real-IP $remote_addr;
            proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
            proxy_set_header X-Forwarded-Proto $scheme;

            # Wymagane dla streamingu dużych plików S3
            proxy_http_version 1.1;
            proxy_request_buffering off;
        }
    }
}
"""

def create_s3_bucket(
    config,
    logger,
    verbose: bool = False,
    *,
    awscli_url: str,
    seaweedfs_dir: str,
    s3_endpoint: str,
    s3_user: str,
    bucket_name: str,
    profile_name: str,
    region: str,
    debug: bool = False,
    **kwargs) -> bool:

    _header(logger, "CREATE S3 BUCKET ON SEAWEEDFS")

    install_cmds = [
        f'curl "{awscli_url}" -o "/tmp/awscliv2.zip"',
        "unzip -o /tmp/awscliv2.zip -d /tmp/",
        "/tmp/aws/install --update",
    ]
    for cmd in install_cmds:
        result = execute_local_command(cmd, logger=logger, verbose=verbose)
        if result["rc"] != 0:
            logger.error(f"✗ Failed: {cmd}\n{result['stderr']}")
            return False
    logger.info("✓ AWS CLI installed")

    try:
        pwd = get_wallet_secret(config, 'pwd')
    except Exception as e:
        logger.error(f"✗ Failed to get 'pwd' from wallet: {type(e).__name__}: {e}")
        return False

    configure_cmds = [
        f"aws configure set profile.{profile_name}.aws_access_key_id {s3_user}",
        f"aws configure set profile.{profile_name}.aws_secret_access_key {pwd}",
        f"aws configure set profile.{profile_name}.region {region}",
        f"aws configure set profile.{profile_name}.output json",
        f"aws configure set profile.{profile_name}.ca_bundle {seaweedfs_dir}/certs/ca/ca.crt",
    ]
    for cmd in configure_cmds:
        result = execute_local_command(cmd, logger=logger, verbose=verbose)
        if result["rc"] != 0:
            logger.error(f"✗ Failed: {cmd.replace(pwd, '***')}\n{result['stderr']}")
            return False
    logger.info(f"✓ AWS CLI profile '{profile_name}' configured")

    bucket_cmds = [
        f"aws --profile {profile_name} --endpoint-url {s3_endpoint} s3 mb s3://{bucket_name}",
        f"aws --profile {profile_name} --endpoint-url {s3_endpoint} s3 ls",
    ]
    for cmd in bucket_cmds:
        result = execute_local_command(cmd, logger=logger, verbose=verbose)
        if result["rc"] != 0:
            logger.error(f"✗ Failed: {cmd}\n{result['stderr']}")
            return False
        if result["stdout"]:
            logger.info(result["stdout"])
    logger.info(f"✓ S3 bucket {bucket_name} created and verified")

    return True

def setup_appnode(
    config,
    logger,
    verbose: bool = False,
    *,
    appliance_name: str,
    retry_interval: int,
    max_retries: int,
    debug: bool = False,
    **kwargs) -> bool:

    return _setup_appnode(
        config=config, logger=logger,
        appliance_name=appliance_name,
        retry_interval=retry_interval, max_retries=max_retries,
        debug=debug,
    )

def enable_ltr_on_appnode(
    config,
    logger,
    verbose: bool = False,
    *,
    appliance_name: str,
    service_start_attempts: int,
    status_attempts: int,
    status_delay: int,
    debug: bool = False,
    **kwargs) -> bool:

    _header(logger, f"ENABLE LTR ON APPNODE: {appliance_name}")

    params = _get_appliance_connection_params(config, logger, appliance_name)
    if not params:
        return False

    def _new_client():
        c = ApplianceClient(
            host=params['host'], user=params['user'], password=params['password'],
            prompt_regex=params['prompt_regex'],
            initial_pattern=None, timeout=300, strip_ansi=True, debug=debug,
        )
        if not c.connect():
            logger.error(f"Failed to connect to {appliance_name}")
            return None
        return c

    try:
        client = _new_client()
        if not client:
            return False

        steps = [
            ("store datalake install",       "Datalake installation was successful",       "install datalake"),
            ("store datalake all_in_one xsmall", "Datalake all_in_one was brought up correctly", "configure all_in_one"),
        ]
        try:
            for cmd, expected, desc in steps:
                logger.info(f"➜ {cmd}")
                result = client.execute_command(cmd, timeout=300)
                if expected not in result:
                    logger.error(f"✗ Failed to {desc}: {result}")
                    return False
                logger.info(f"✓ {desc}")

            started = False
            for start_attempt in range(1, service_start_attempts + 1):
                logger.info(f"➜ store datalake service start (attempt {start_attempt}/{service_start_attempts})")
                try:
                    start_out = client.execute_command("store datalake service start", timeout=300)
                    if "Broken pipe" in start_out or "client_loop" in start_out:
                        raise ConnectionError(start_out.strip())
                    started = True
                    break
                except Exception as e:
                    logger.warning(f"⚠ service start interrupted: {e}")
                    try:
                        client.disconnect()
                    except Exception:
                        pass
                    client = _new_client()
                    if not client:
                        return False
            if not started:
                logger.error(f"✗ store datalake service start failed after {service_start_attempts} attempts")
                return False

            for attempt in range(1, status_attempts + 1):
                logger.info(f"➜ show datalake status (attempt {attempt}/{status_attempts})")
                status = client.execute_command("show datalake status", timeout=60)
                logger.info(f"  {status.strip()}")
                if "Datalake is running" in status:
                    logger.info("✓ Datalake is running")
                    return True
                if attempt < status_attempts:
                    logger.info(f"⌛ Datalake still starting, waiting {status_delay}s...")
                    time.sleep(status_delay)

            logger.error(f"✗ Datalake is not running after {status_attempts} attempts: {status}")
            return False

        finally:
            client.disconnect()

    except Exception as e:
        logger.error(f"✗ Error enabling LTR on appnode: {e}")
        if debug:
            logger.error(traceback.format_exc())
        return False

def import_seaweedfs_CA_certificate(
    config,
    logger,
    verbose: bool = False,
    *,
    appliance_name: str,
    certificate_file_path: str,
    debug: bool = False,
    **kwargs) -> bool:

    _header(logger, f"IMPORT DATALAKE S3 CERTIFICATE: {appliance_name}")

    try:
        with open(certificate_file_path, 'r') as f:
            cert_content = f.read()
        if not cert_content or 'BEGIN CERTIFICATE' not in cert_content:
            logger.error("Invalid certificate content")
            return False
        logger.info(f"✓ Certificate read from {certificate_file_path}")
    except FileNotFoundError:
        logger.error(f"Certificate file not found: {certificate_file_path}")
        return False
    except Exception as e:
        logger.error(f"Error reading certificate file: {e}")
        return False

    params = _get_appliance_connection_params(config, logger, appliance_name)
    if not params:
        return False

    try:
        client = ApplianceClient(
            host=params['host'], user=params['user'], password=params['password'],
            prompt_regex=params['prompt_regex'],
            initial_pattern=None, timeout=120, strip_ansi=True, debug=debug,
        )
        if not client.connect():
            logger.error(f"Failed to connect to {appliance_name}")
            return False

        try:
            logger.info("➜ store certificate application datalake s3 console")
            client.channel.send(b"store certificate application datalake s3 console\r")

            # Phase 1: wait for paste prompt or replace confirmation
            buf = ""
            deadline = time.time() + 30
            paste_prompt_found = False
            while time.time() < deadline:
                if client.channel.recv_ready():
                    buf += client.channel.recv(65535).decode(errors="replace")
                if "Please paste your Trusted certificate below in PEM encoded format" in buf:
                    logger.info("✓ Certificate prompt detected")
                    paste_prompt_found = True
                    break
                if "will not be replaced" in buf or "already exists" in buf.lower():
                    # Guardium asks to confirm replacement — send 'y'
                    logger.info("⚠ Certificate already exists — sending 'y' to replace")
                    client.channel.send(b"y\r")
                    buf = ""
                    # wait again for paste prompt
                    deadline2 = time.time() + 30
                    while time.time() < deadline2:
                        if client.channel.recv_ready():
                            buf += client.channel.recv(65535).decode(errors="replace")
                        if "Please paste your Trusted certificate below in PEM encoded format" in buf:
                            logger.info("✓ Certificate prompt detected after confirmation")
                            paste_prompt_found = True
                            break
                        time.sleep(0.1)
                    break
                time.sleep(0.1)

            if not paste_prompt_found:
                logger.error(f"✗ Certificate paste prompt not found, buf: {buf[:300]}")
                return False

            # Phase 2: send certificate content
            for line in cert_content.splitlines():
                client.channel.send((line + "\n").encode())
                time.sleep(0.01)
            time.sleep(0.5)
            client.channel.send(b"\x04")

            # Phase 3: wait for success or GUI restart
            time.sleep(2)
            buf = ""
            deadline = time.time() + 60
            while time.time() < deadline:
                if client.channel.recv_ready():
                    buf += client.channel.recv(65535).decode(errors="replace")
                if "SUCCESS: Certificate imported successfully" in buf:
                    logger.info("✓ Certificate imported successfully")
                    return True
                if "Restarting GUI service" in buf:
                    logger.info("✓ Certificate imported (GUI restarting)")
                    return True
                if client.prompt_re.search(buf):
                    break
                time.sleep(0.1)

            if "SUCCESS: Certificate imported successfully" in buf:
                logger.info("✓ Certificate imported successfully")
                return True
            if "Restarting GUI service" in buf:
                logger.info("✓ Certificate imported (GUI restarting)")
                return True
            logger.error(f"✗ Certificate import failed: {buf}")
            return False

        finally:
            client.disconnect()

    except Exception as e:
        logger.error(f"✗ Error importing certificate: {e}")
        if debug:
            logger.error(traceback.format_exc())
        return False

def distribute_seaweedfs_certificate(
    config,
    logger,
    verbose: bool = False,
    *,
    appliance_name: str,
    ltr_appnode: str,
    check_interval: int,
    max_checks: int,
    debug: bool = False,
    **kwargs) -> bool:

    _header(logger, f"DISTRIBUTE SEAWEEDFS CERTIFICATE FROM {appliance_name}")

    loader = ApplianceConfigLoader(config_loader=config)
    all_appliances = loader.get_all_appliances()
    others = [n for n in all_appliances if n != appliance_name and n != ltr_appnode]

    CM_ALIASES      = {"datalake-catalog", "datalake-gui", "datalake-s3-gui"}
    APPNODE_ALIASES = {"datalake-catalog", "datalake-gui", "datalake-s3-gui"}
    S3_ALIAS        = "datalake-s3-gui"

    logger.info(f"  ltr_appnode={ltr_appnode}  others={others}")

    # domain suffix z ltr_appnode hostname
    appnode_cfg = loader.get_appliance(ltr_appnode)
    domain = ""
    if appnode_cfg:
        fqdn = appnode_cfg.get('hostname', '')
        parts = fqdn.split('.', 1)
        domain = '.' + parts[1] if len(parts) > 1 else ""

    def _parse(output):
        cm_ok      = set()
        appnode_ok = set()
        others_ok  = {n: False for n in others}
        for line in output.splitlines():
            cols = line.split()
            if len(cols) < 4:
                continue
            hostname, alias, status = cols[1], cols[2], cols[3]
            short = hostname.split('.')[0]
            if status == "INFO" and "finished" in line and short == appliance_name:
                cm_ok.add(alias)
            elif status == "Success" and short == ltr_appnode:
                appnode_ok.add(alias)
            elif status == "Success" and alias == S3_ALIAS and short in others_ok:
                others_ok[short] = True
        missing = []
        if not CM_ALIASES.issubset(cm_ok):
            missing.append(f"CM missing: {CM_ALIASES - cm_ok}")
        if not APPNODE_ALIASES.issubset(appnode_ok):
            missing.append(f"{ltr_appnode} missing: {APPNODE_ALIASES - appnode_ok}")
        for n, ok in others_ok.items():
            if not ok:
                missing.append(f"{n} missing {S3_ALIAS}")
        return missing

    params = _get_appliance_connection_params(config, logger, appliance_name)
    if not params:
        return False

    try:
        client = ApplianceClient(
            host=params['host'], user=params['user'], password=params['password'],
            prompt_regex=params['prompt_regex'],
            initial_pattern=None, timeout=120, strip_ansi=True, debug=debug,
        )
        if not client.connect():
            logger.error(f"Failed to connect to {appliance_name}")
            return False

        try:
            cmd = f"distribute application certificate datalake all_managed --metastore_unit={ltr_appnode}{domain}"
            logger.info(f"➜ {cmd}")
            client.execute_command(cmd, timeout=300)
            logger.info("✓ distribute command executed")

            missing = ["initial"]
            for attempt in range(1, max_checks + 1):
                logger.info(f"⌛ check {attempt}/{max_checks} (waiting {check_interval}s)...")
                time.sleep(check_interval)
                output = client.execute_command("distribute certificate showlog all", timeout=300)
                missing = _parse(output)
                if missing:
                    logger.info(f"  waiting: {missing}")
                else:
                    logger.info(f"✓ distribution complete (attempt {attempt})")
                    return True

            logger.error(f"✗ timeout after {max_checks} checks, missing: {missing}")
            return False

        finally:
            client.disconnect()

    except Exception as e:
        logger.error(f"✗ Error during certificate distribution: {e}")
        if debug:
            logger.error(traceback.format_exc())
        return False

def activate_ltr(
    config,
    logger,
    verbose: bool = False,
    *,
    appliance_name: str,
    appnode_name: str,
    s3_endpoint: str,
    s3_user: str,
    bucket_name: str,
    result_schema: str,
    region: str,
    cold_catalog_endpoint: str,
    cold_catalog_schema: str,
    cold_storage_name: str,
    query_engine_host: str,
    debug: bool = False,
    **kwargs) -> bool:

    _header(logger, f"ACTIVATE LTR ON {appliance_name}")

    try:
        admin_pwd = get_wallet_secret(config, 'pwd')
    except Exception as e:
        logger.error(f"✗ Failed to get 'pwd' from wallet: {type(e).__name__}: {e}")
        return False

    appnode_params = _get_appliance_connection_params(config, logger, appnode_name)
    if not appnode_params:
        return False

    try:
        appnode_client = ApplianceClient(
            host=appnode_params['host'], user=appnode_params['user'], password=appnode_params['password'],
            prompt_regex=appnode_params['prompt_regex'],
            initial_pattern=None, timeout=300, strip_ansi=True, debug=debug,
        )
        if not appnode_client.connect():
            logger.error(f"Failed to connect to {appnode_name}")
            return False
        try:
            logger.info(f"➜ restart gui on {appnode_name}")
            output = appnode_client.execute_command_with_confirmation(
                command="restart gui",
                confirmation_pattern=r"Are you sure you want to restart GUI \(y/n\)\?",
                response="y",
            )
            if "GUI restart succeeded" not in output:
                logger.error(f"✗ GUI restart failed: {output}")
                return False
            logger.info("✓ GUI restarted on appnode1")
        finally:
            appnode_client.disconnect()
    except Exception as e:
        logger.error(f"✗ Error restarting GUI on appnode1: {e}")
        if debug:
            logger.error(traceback.format_exc())
        return False

    params = _get_appliance_connection_params(config, logger, appliance_name)
    if not params:
        return False

    cmd = (
        f'grdapi configure_complete_cold_storage '
        f'protocol="CUSTOM" '
        f'objectStorageEndpoint="{s3_endpoint}" '
        f'accessKey={s3_user} '
        f'secretKey="{admin_pwd}" '
        f'dataBucket={bucket_name} '
        f'resultSchema="{result_schema}" '
        f'region="{region}" '
        f'coldCatalogEndpoint="{cold_catalog_endpoint}" '
        f'coldCatalogSchema="{cold_catalog_schema}" '
        f'coldStorageName="{cold_storage_name}" '
        f'queryEngineHost="{query_engine_host}" '
        f'debug=3'
    )
    logger.info(f"➜ {cmd.replace(admin_pwd, '***')}")

    success_indicator = "Complete cold storage configuration successful. All four steps completed."

    try:
        client = ApplianceClient(
            host=params['host'], user=params['user'], password=params['password'],
            prompt_regex=params['prompt_regex'],
            initial_pattern=None, timeout=300, strip_ansi=True, debug=debug,
        )
        if not client.connect():
            logger.error(f"Failed to connect to {appliance_name}")
            return False

        try:
            output = client.execute_command(cmd, timeout=300)
        finally:
            client.disconnect()

    except Exception as e:
        logger.error(f"✗ Error activating LTR: {e}")
        if debug:
            logger.error(traceback.format_exc())
        return False

    if success_indicator not in output:
        logger.error(f"✗ LTR activation failed\n{output}")
        return False
    logger.info("✓ LTR activated — all four steps completed")

    verify_steps = [
        ("grdapi get_cold_storage_app_nodes", query_engine_host),
        ("grdapi list_cold_storages",         f"cold storage name = {cold_storage_name}"),
    ]
    try:
        client = ApplianceClient(
            host=params['host'], user=params['user'], password=params['password'],
            prompt_regex=params['prompt_regex'],
            initial_pattern=None, timeout=60, strip_ansi=True, debug=debug,
        )
        if not client.connect():
            logger.error(f"Failed to connect for verification")
            return False
        try:
            for cmd_v, expected in verify_steps:
                logger.info(f"➜ {cmd_v}")
                out = client.execute_command(cmd_v, timeout=60)
                if expected not in out:
                    logger.error(f"✗ Verification failed for '{cmd_v}': expected '{expected}'\n{out}")
                    return False
                logger.info(f"✓ {cmd_v}")
        finally:
            client.disconnect()
    except Exception as e:
        logger.error(f"✗ Verification error: {e}")
        if debug:
            logger.error(traceback.format_exc())
        return False

    logger.info("✓ LTR verified")
    return True

def import_ltr_dashboard(
    config,
    logger,
    verbose: bool = True,
    *,
    cm_appliance: str,
    definitions_dir: str,
    definition_files: list,
    debug: bool = False,
    **kwargs) -> bool:
    
    _header(logger, "IMPORT LTR DASHBOARD ON CM")

    success = import_definitions_files(
        config=config, logger=logger,
        appliance_name=cm_appliance,
        definition_files=definition_files,
        definitions_dir=definitions_dir,
        debug=debug,
    )
    if success:
        logger.info("✓ LTR dashboard imported successfully")
    return success
