#!/usr/bin/python3
"""The key Docket seals its records with, kept in the desktop keyring (Secret Service).

usage: keyring_key.py              print the key, creating it if there is none
       keyring_key.py --existing   print the key; never create one (used when records are already sealed)
       keyring_key.py --export     print the key so that you can keep a recovery copy somewhere safe
       keyring_key.py --import     store a recovery copy (typed or piped in); --replace to overwrite a different key
       keyring_key.py --delete     remove it (the encrypted records can then never be read again)

Run with the system python, which has `secretstorage`. The key is never written to a file or a log."""

import getpass
import re
import secrets
import sys

import secretstorage

ATTRS = {"application": "docket", "purpose": "record-key"}
KEEP_A_COPY = ("Keep a recovery copy of the key (--export). Without it, a new computer, a reinstalled system or a reset "
               "keyring cannot open your encrypted conversations and memory.")


def main():
    args = sys.argv[1:]
    bus = secretstorage.dbus_init()
    box = secretstorage.get_default_collection(bus)
    if box.is_locked() and box.unlock():
        sys.exit("keyring: unlocking was dismissed")
    held = list(box.search_items(ATTRS))
    if "--delete" in args:
        for item in held:
            item.delete()
        print("removed" if held else "there was no key", file=sys.stderr)
        return
    if "--import" in args:
        typed = getpass.getpass("Recovery key: ") if sys.stdin.isatty() else sys.stdin.readline()
        key = typed.strip().lower()
        if not re.fullmatch(r"[0-9a-f]{64}", key):
            sys.exit("that is not a recovery key (64 characters, 0-9 and a-f)")
        if held and held[0].get_secret().decode() != key:
            if "--replace" not in args:
                sys.exit("the keyring already holds a different key, which other encrypted records may need. "
                         "Export it first, then repeat with --import --replace.")
            for item in held:
                item.delete()
            held = []
        if not held:
            box.create_item("Docket record key", ATTRS, key.encode())
        print("the key is in your keyring", file=sys.stderr)
        return
    if "--export" in args:
        if not held:
            sys.exit("there is no key yet: it is made the first time encryption is used")
        print("Anyone with this key and your files can read your records. Keep it apart from the computer and its backups.",
              file=sys.stderr)
        print(held[0].get_secret().decode())
        return
    if held:
        print(held[0].get_secret().decode())
        return
    if "--existing" in args:
        sys.exit("your records are encrypted and the keyring holds no key: import your recovery key (--import)")
    key = secrets.token_hex(32)
    box.create_item("Docket record key", ATTRS, key.encode())
    print(KEEP_A_COPY, file=sys.stderr)
    print(key)


if __name__ == "__main__":
    main()
