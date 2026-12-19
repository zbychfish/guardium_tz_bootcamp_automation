#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Logger Module
Provides centralized logging configuration for the automation framework
"""

import logging
import shutil
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Optional


def clean_log_dir(log_dir: str = "logs") -> None:
    log_path = Path(log_dir)
    if not log_path.is_dir():
        return
    for item in log_path.iterdir():
        shutil.rmtree(item, ignore_errors=True) if item.is_dir() else item.unlink(missing_ok=True)


def setup_logger(
    name: str,
    log_file: Optional[str] = None,
    level: int = logging.INFO,
    log_dir: str = "logs",
    to_file: bool = True,
    max_logs: int = 5
) -> logging.Logger:
    """
    Set up and configure a logger instance.
    
    Args:
        name: Logger name (typically module name)
        log_file: Optional specific log file name
        level: Logging level (default: INFO)
        log_dir: Directory for log files (default: "logs")
        
    Returns:
        Configured logger instance
    """
    logger = logging.getLogger(name)
    logger.setLevel(level)
    
    # Avoid adding handlers multiple times
    if logger.handlers:
        return logger
    
    # Create formatters
    detailed_formatter = logging.Formatter(
        fmt='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
        datefmt='%Y-%m-%d %H:%M:%S'
    )

    # Console handler — only ERROR and above (warnings go to log file only)
    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setLevel(logging.ERROR)
    console_handler.setFormatter(logging.Formatter(fmt='%(levelname)s - %(message)s'))
    logger.addHandler(console_handler)
    
    if not to_file:
        return logger

    # File handler (if log directory exists or can be created)
    try:
        log_path = Path(log_dir)
        log_path.mkdir(parents=True, exist_ok=True)
        
        if log_file is None:
            log_file = "automation.log"
        
        file_handler = RotatingFileHandler(
            log_path / log_file,
            maxBytes=0,
            backupCount=max_logs - 1,
            encoding='utf-8',
            delay=True
        )
        if (log_path / log_file).exists():
            file_handler.doRollover()
        file_handler.setLevel(level)
        file_handler.setFormatter(detailed_formatter)
        logger.addHandler(file_handler)
        
    except (OSError, PermissionError) as e:
        logger.warning(f"Could not create file handler: {e}")
    
    return logger


def get_logger(name: str) -> logging.Logger:
    """
    Get an existing logger or create a new one.
    
    Args:
        name: Logger name
        
    Returns:
        Logger instance
    """
    return logging.getLogger(name)

# Made with Bob
