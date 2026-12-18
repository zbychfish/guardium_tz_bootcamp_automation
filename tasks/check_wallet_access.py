#!/usr/bin/env python3
from core.creds_manager import get_secret, list_titles

WALLET_FILE = "/opt/guardium_tz_bootcamp_automation/upload/source_files/tools/gdp-learning.kdbx"


def check_wallet_access(config, logger, verbose=True, wallet_file=WALLET_FILE, entry_name="cloudsupport_pwd", **kwargs) -> bool:
    kek = config.get_custom_variable('kek')
    if not kek:
        logger.error("kek not found in custom_variables")
        return False

    if verbose:
        logger.info(f"Opening wallet {wallet_file}, entry '{entry_name}'")

    try:
        titles = list_titles(wallet_file, kek)
        secret = get_secret(wallet_file, kek, entry_name)
    except Exception as e:
        logger.error(f"✗ Wallet access failed: {type(e).__name__}: {e}")
        return False

    logger.info(f"Wallet titles ({len(titles)}): {', '.join(titles)}")
    logger.info(f"✓ Wallet access OK: '{entry_name}' retrieved ({len(secret)} chars)")
    return True

# Made with Bob
