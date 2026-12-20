#!/usr/bin/python3
"""Print the key Docket seals its records with, kept in the desktop keyring (Secret Service). Made on first use.

usage: keyring_key.py            print the key, creating it if there is none
       keyring_key.py --delete   remove it (the encrypted records can then never be read again)

Run with the system python, which has `secretstorage`. The key is never written to a file or a log."""

import secrets
import sys

import secretstorage

ATTRS = {"application": "docket", "purpose": "record-key"}


def main():
    bus = secretstorage.dbus_init()
    box = secretstorage.get_default_collection(bus)
    if box.is_locked() and box.unlock():
        sys.exit("keyring: unlocking was dismissed")
    held = list(box.search_items(ATTRS))
    if "--delete" in sys.argv[1:]:
        for item in held:
            item.delete()
        print("removed" if held else "there was no key", file=sys.stderr)
        return
    if held:
        print(held[0].get_secret().decode())
        return
    key = secrets.token_hex(32)
    box.create_item("Docket record key", ATTRS, key.encode())
    print(key)


if __name__ == "__main__":
    main()
