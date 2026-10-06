# -*- coding: utf-8 -*-
## Script to set up and validate connections and credentials that are needed
## for the Dispatch Mapping project.
## This is intended to be run once at the start of the project setup
## or whenever connection issues arise (including expired credentials)

import sys
import time
import threading
import argparse
import msvcrt
import ctypes
import ctypes.wintypes
from pathlib import Path
from arcgis.gis import GIS
import os
import configparser
import yaml


# ~~~~~~ User-defined variables ~~~~~~ #
AGOL_PROFILE_NAME = "agol"
PORTAL_PROFILE_NAME = "portal"
DEFAULT_AGOL_URL = "https://www.arcgis.com"
AUTH_TIMEOUT = 30  # Seconds to wait for GIS authentication before giving up


# ~~~~~~ Console helpers ~~~~~~ #

def _set_raw_console_mode():
    """Set the console to raw input mode (no line buffering, no echo).

    Returns:
        tuple: The input handle and original console mode, so they can
               be restored later with _restore_console_mode().
    """
    ENABLE_PROCESSED_INPUT = 0x0001
    ENABLE_LINE_INPUT = 0x0002
    ENABLE_ECHO_INPUT = 0x0004
    STD_INPUT_HANDLE = -10

    kernel32 = ctypes.windll.kernel32
    h_in = kernel32.GetStdHandle(STD_INPUT_HANDLE)
    old_mode = ctypes.wintypes.DWORD()
    kernel32.GetConsoleMode(h_in, ctypes.byref(old_mode))
    new_mode = (ENABLE_PROCESSED_INPUT) & ~(ENABLE_LINE_INPUT) & ~(ENABLE_ECHO_INPUT)
    kernel32.SetConsoleMode(h_in, new_mode)
    return h_in, old_mode


def _restore_console_mode(h_in, old_mode):
    """Restore the console to a previously saved input mode.

    Args:
        h_in: The console input handle returned by _set_raw_console_mode().
        old_mode: The original mode returned by _set_raw_console_mode().
    """
    ctypes.windll.kernel32.SetConsoleMode(h_in, old_mode)


def _read_char():
    """Read one logical keypress, discarding special-key sequences.

    Returns:
        str | None: The character, or None if it was a special key.
    """
    char = msvcrt.getwch()
    # Special keys (arrows, F-keys, etc.) emit a two-char sequence
    # starting with \\x00 or \\xe0 - consume and discard both chars
    if char in ("\x00", "\xe0"):
        msvcrt.getwch()
        return None
    return char


def _append_masked(chars, pwd):
    """Append characters to the password, printing an asterisk for each.

    Args:
        chars (str): Characters to append.
        pwd (str): The current password string.

    Returns:
        str: The updated password.
    """
    for c in chars:
        pwd += c
        sys.stdout.write("*")
    sys.stdout.flush()
    return pwd


# ~~~~~~ User input helpers ~~~~~~ #

def ask_yes_no(question):
    """Prompt the user for a yes or no response.

    Args:
        question (str): The question to display to the user.

    Returns:
        bool: True if the user answered yes, False if no.
    """
    while True:
        response = input(question + " (yes or no): ").strip().lower()
        if response in ["yes", "y", "aye"]:
            return True
        elif response in ["no", "n", "nay"]:
            return False
        else:
            print("Invalid response. Please answer 'yes' or 'no'.")


def get_password_masked(prompt="Enter password: "):
    """Prompt the user for a password, masking input with asterisks.

    Supports both typed input and pasted text via right-click. Each
    character is displayed as '*' and backspace removes characters.

    Args:
        prompt (str): The prompt to display before accepting input.

    Returns:
        str: The password entered by the user.
    """
    h_in, old_mode = _set_raw_console_mode()
    print(prompt.removesuffix(": ") + " (right-click to paste from clipboard): ",
          end="", flush=True)
    password = ""
    done = False

    try:
        while not done:
            char = _read_char()
            if char is None:
                continue

            # Enter - finish input
            if char in ("\r", "\n"):
                done = True

            # Backspace - remove last character
            elif char == "\x08":
                if password:
                    password = password[:-1]
                    sys.stdout.write("\b \b")
                    sys.stdout.flush()

            # Normal character
            else:
                password = _append_masked(char, password)

    finally:
        _restore_console_mode(h_in, old_mode)

    print()
    return password


# ~~~~~~ Authentication helpers ~~~~~~ #

def _gis_with_timeout(timeout: int = AUTH_TIMEOUT, **gis_kwargs) -> GIS:
    """Instantiate a GIS object with a timeout to prevent indefinite blocking.

    GIS(profile=...) will hang waiting for interactive input if the profile
    is missing or expired. Running it in a daemon thread and joining with a
    timeout ensures the script fails fast in non-interactive or scheduled
    contexts instead of blocking forever.

    Args:
        timeout:     Seconds to wait before raising RuntimeError.
        **gis_kwargs: Keyword arguments forwarded directly to GIS().

    Returns:
        GIS: An authenticated GIS object.

    Raises:
        RuntimeError: If authentication times out or raises an exception.
    """
    result = {"gis": None, "error": None}

    def _auth():
        try:
            result["gis"] = GIS(**gis_kwargs)   # type: ignore
        except Exception as exc:
            result["error"] = exc   # type: ignore

    thread = threading.Thread(target=_auth, daemon=True)
    thread.start()
    thread.join(timeout=timeout)

    if thread.is_alive():
        raise RuntimeError(
            f"Authentication timed out after {timeout}s. "
            "The profile may be missing or expired. Re-run this setup script "
            "to create or refresh the profile."
        )
    if result["error"] is not None:
        raise RuntimeError(f"Authentication failed: {result['error']}")

    return result["gis"]    # type: ignore


# ~~~~~~ Profile management ~~~~~~ #

def _prompt_for_url(profile, configured_url=None):
    """Prompt for a URL, using the configured endpoint when available.

    Args:
        profile (str): The name of the profile being created.

    Returns:
        str: The URL to use for this profile.
    """
    if configured_url:
        print(f"The configured URL for '{profile}' is: {configured_url}")
        if ask_yes_no(f"Use the configured URL for '{profile}'?"):
            return configured_url
    return input(f"Enter URL for '{profile}': ").strip()


def _prompt_for_credentials(profile):
    """Prompt the user for a URL, username, and password for a profile.

    Args:
        profile (str): The name of the profile being created.

    Returns:
        tuple[str, str, str]: The URL, username, and password.
    """
    username = input(f"Enter '{profile}' username: ")
    password = get_password_masked("Enter password: ")
    return username, password


def validate_profile(profile: str, url: str) -> bool:
    """Attempt to connect to ArcGIS using an existing saved profile.

    Args:
        profile (str): The name of the ArcGIS profile to validate.

    Returns:
        bool: True if the connection succeeded, False otherwise.
    """
    try:
        gis = _gis_with_timeout(profile=profile, url=url)
        if gis.users.me:
            print(f"Successfully connected using profile '{profile}'.")
            return True
        return False
    except RuntimeError as exc:
        print(f"Could not connect using profile '{profile}': {exc}")
        print(
            "Reminder: profiles are saved in the .arcgisprofile file "
            "found at 'C:\\Users\\<User Name>'.\n"
        )
        return False


def create_profile(profile: str, configured_url: str | None = None) -> bool:
    """Create and validate an ArcGIS Online or Portal profile.

    If a valid saved profile already exists, it is reused. Otherwise,
    the user is prompted for a URL, username, and password to create
    a new profile.

    Args:
        profile (str): The name of the profile to create or validate.

    Returns:
        bool: True if the profile was created and verified, False otherwise.
    """
    print(f"Creating '{profile}' profile...")

    try:
        url = _prompt_for_url(profile, configured_url)
        if validate_profile(profile, url):
            return True
        username, password = _prompt_for_credentials(profile)
    except Exception as exc:
        print(f"Failed to gather credentials for '{profile}': {exc}")
        return False

    try:
        gis = _gis_with_timeout(
            url=url,
            username=username.strip(),
            password=password.strip(),
            profile=profile,
            verify_cert=True,
        )
        if gis and gis.users.me:
            print(f"Profile '{profile}' verified successfully.")
            return True
        print(
            f"Failed to validate profile '{profile}'. "
            "Please check your credentials and try again."
        )
        return False

    except RuntimeError as exc:
        print(f"Failed to validate profile '{profile}': {exc}")
        return False


def upgrade_profile_version(profile_path=None, managed_profiles=None):
    """Remove only old-format managed profiles so arcgis can recreate them correctly.

    Args:
        profile_path (str | None): Path to the .arcgisprofile file. Defaults
                                   to ~/.arcgisprofile if not specified.
    """
    if profile_path is None:
        profile_path = os.path.expanduser("~/.arcgisprofile")

    if not os.path.exists(profile_path):
        return

    config = configparser.ConfigParser()
    config.read(profile_path)

    if managed_profiles is None:
        managed_profiles = {AGOL_PROFILE_NAME, PORTAL_PROFILE_NAME}
    removed = []

    for section in list(config.sections()):
        if section not in managed_profiles:
            continue  # leave unrelated profiles untouched
        version = config[section].get("version", "0")
        try:
            if float(version) < 1.3:
                config.remove_section(section)
                removed.append(section)
        except ValueError:
            # Unparseable version — remove to be safe
            config.remove_section(section)
            removed.append(section)

    if removed:
        with open(profile_path, "w") as f:
            config.write(f)
        print(f"Removed old-format profiles: {removed}. They will be recreated correctly.")
    else:
        print("All managed profiles are up to date.")


# ~~~~~~ Entry point ~~~~~~ #

def load_profile_urls(config_path: Path) -> dict[str, str | None]:
    """Read authentication profile URLs, with support for the legacy VTPK URL."""
    if not config_path.is_file():
        raise FileNotFoundError(
            f"Config file not found: {config_path}. Copy scripts/templates/config.yaml "
            "to scripts/config.yaml and configure it first."
        )

    with config_path.open(encoding="utf-8") as config_file:
        config = yaml.safe_load(config_file) or {}

    authentication = config.get("authentication", {}) or {}
    configured_profiles = authentication.get("profiles", {}) or {}
    if not isinstance(configured_profiles, dict):
        raise ValueError("authentication.profiles must be a mapping of profile names to URLs.")

    profile_urls = {}
    for profile, value in configured_profiles.items():
        url = value.get("url") if isinstance(value, dict) else value
        if isinstance(url, str) and url.strip() and "REPLACE_ME" not in url:
            profile_urls[str(profile)] = url.strip()
        else:
            profile_urls[str(profile)] = None

    shared = config.get("vtpks", {}).get("shared", {}) or {}
    legacy_profile = shared.get("profile")
    legacy_url = shared.get("url")
    if legacy_profile and legacy_url and not profile_urls.get(legacy_profile):
        profile_urls[legacy_profile] = legacy_url

    profile_urls.setdefault(AGOL_PROFILE_NAME, DEFAULT_AGOL_URL)
    portal_profile = authentication.get("portal_profile", PORTAL_PROFILE_NAME)
    profile_urls.setdefault(portal_profile, None)
    return profile_urls

def main():
    """Validate connectivity for all required ArcGIS profiles.

    Runs through each profile defined for the Dispatch Mapping project,
    creating or re-validating credentials as needed, and reports the
    total time elapsed.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--config",
        default=Path(__file__).parent / "config.yaml",
        help="Path to the YAML config file.",
    )
    args = parser.parse_args()
    config_path = Path(args.config).expanduser().resolve()

    try:
        profile_urls = load_profile_urls(config_path)
    except (FileNotFoundError, ValueError, yaml.YAMLError) as exc:
        parser.error(str(exc))

    print(f"Validating configured ArcGIS profiles from {config_path}...")
    start_time = time.time()

    upgrade_profile_version(managed_profiles=set(profile_urls))

    for profile, url in profile_urls.items():
        create_profile(profile, url)

    end_time = time.time()
    print(f"Time elapsed: {(end_time - start_time) / 60:.2f} minutes.\n")


if __name__ == "__main__":
    main()