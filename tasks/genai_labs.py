#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import traceback
from pathlib import Path

from core.appliance_client import ApplianceClient
from core.appliance_operations import _get_appliance_connection_params


def _header(logger, title: str) -> None:
    logger.info("=" * 60)
    logger.info(title)
    logger.info("=" * 60)


def create_gdp_mcp_api_key(
    config,
    logger,
    verbose: bool = False,
    *,
    appliance_name: str,
    key_name: str,
    key_file: str,
    debug: bool = False,
    **kwargs) -> bool:

    _header(logger, f"CREATE API KEY: {key_name}")

    params = _get_appliance_connection_params(config, logger, appliance_name)
    if not params:
        return False

    client = ApplianceClient(
        host=params['host'],
        user=params['user'],
        password=params['password'],
        prompt_regex=params['prompt_regex'],
        timeout=120,
        strip_ansi=True,
        debug=debug,
    )

    try:
        if not client.connect():
            logger.error(f"✗ Failed to connect to {appliance_name}")
            return False

        logger.info(f"➜ grdapi create_api_key name={key_name}")
        result = client.execute_command(f"grdapi create_api_key name={key_name}", timeout=60)
        if debug:
            logger.info(f"  output: {result}")

        api_key = None
        for line in result.splitlines():
            ls = line.strip()
            if ls.startswith('Encoded API key:'):
                api_key = ls.split('Encoded API key:', 1)[1].strip()
                break

        if not api_key:
            logger.error(f"✗ Failed to extract API key from response: {result}")
            return False

        logger.info(f"✓ API key created: {api_key[:10]}...")
        key_path = Path(key_file)
        key_path.write_text(api_key, encoding='utf-8')
        logger.info(f"✓ API key saved to: {key_file}")
        return True

    except Exception as e:
        logger.error(f"✗ {e}")
        if debug:
            logger.error(traceback.format_exc())
        return False
    finally:
        client.disconnect()
