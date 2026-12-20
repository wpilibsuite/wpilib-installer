"""Offline TUF root setup/rotation. Never put root private keys in release CI."""

import argparse
import json
from pathlib import Path

from installer_tooling.common import atomic_json, keygen
from installer_tooling.root_signing import RootKeyBatch, RootSigner, copy_root
from installer_tooling.tuf_repository import ROLES, create_root


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    init = commands.add_parser(
        "init", help="Create a new two-of-three TUF root and its online keys"
    )
    init.add_argument("--repository-id", required=True)
    init.add_argument("--url", required=True, help="Public repository URL ending in /tuf")
    init.add_argument("--output", type=Path, required=True)
    init.add_argument(
        "--yubikey-identity",
        type=Path,
        action="append",
        default=[],
        metavar="FILE",
        help="Encrypt roots with one age-plugin-yubikey identity or specify three in root order",
    )
    rotate = commands.add_parser("rotate", help="Sign the next root with old and new root keys")
    rotate.add_argument("--previous", type=Path, required=True)
    rotate.add_argument(
        "--keys",
        type=Path,
        required=True,
        help="JSON role -> key path list including old_root signers",
    )
    rotate.add_argument(
        "--yubikey-identity",
        type=Path,
        action="append",
        default=[],
        metavar="FILE",
        help="Unlock .age roots with this age-plugin-yubikey identity (repeat for other devices)",
    )
    rotate.add_argument("--root-threshold", type=int, default=2)
    rotate.add_argument("--output", type=Path, required=True)
    generate = commands.add_parser(
        "generate-root", help="Generate a single encrypted root key for rotation"
    )
    generate.add_argument("--output", type=Path, required=True, help="New .pem.age file")
    check = commands.add_parser(
        "key-id", help="Unlock an encrypted root and print its public TUF key ID"
    )
    check.add_argument("--source", type=Path, required=True, help="Encrypted .pem.age file")
    for command in (generate, check):
        command.add_argument(
            "--yubikey-identity", type=Path, required=True, help="age-plugin-yubikey identity"
        )
    copy = commands.add_parser(
        "copy-root", help="Make a verified, separately encrypted copy of one offline root"
    )
    copy.add_argument("--source", type=Path, required=True, help="Root .pem or .pem.age file")
    copy.add_argument(
        "--source-identity",
        type=Path,
        help="Sender's age-plugin-yubikey identity for a .age source",
    )
    copy.add_argument(
        "--recipient-identity",
        type=Path,
        required=True,
        help="Recipient's age-plugin-yubikey identity",
    )
    copy.add_argument(
        "--expected-keyid", help="Check this reviewed TUF root key ID before encrypting the copy"
    )
    copy.add_argument(
        "--output", type=Path, required=True, help="New .pem.age file for the recipient"
    )
    args = parser.parse_args()
    if args.command == "init" and len(args.yubikey_identity) not in (0, 1, 3):
        parser.error("Specify one shared YubiKey identity or one per root (three total)")
    return args


def main():
    args = parse_args()
    if args.command in ("generate-root", "key-id"):
        if args.command == "generate-root":
            path = args.output
            keygen(path, root=True, yubikey_identity=args.yubikey_identity)
        else:
            path = args.source
        print(RootSigner(path, yubikey_identities=[args.yubikey_identity]).public_key.keyid)
        return
    if args.command == "copy-root":
        keyid = copy_root(
            args.source,
            args.output,
            source_identity=args.source_identity,
            recipient_identity=args.recipient_identity,
            expected_keyid=args.expected_keyid,
        )
        print(f"Verified root key ID {keyid}")
        return
    if args.command == "init":
        if args.output.exists():
            raise ValueError("Root setup output must be new")
        root_identities = args.yubikey_identity or [None]
        if len(root_identities) == 1:
            root_identities = root_identities * 3
        directory = args.output / "keys"
        batch = RootKeyBatch()
        keys = {
            "root": [
                batch.generate(directory, f"root-{index}", identity)
                for index, identity in enumerate(root_identities, 1)
            ]
        }
        for role in ROLES:
            path = directory / f"{role}-1.pem"
            keygen(path)
            keys[role] = [path]
        root = create_root(keys, root_threshold=2)
        atomic_json(args.output / "1.root.json", root)
        atomic_json(
            args.output / "trust.json",
            {"repository_id": args.repository_id, "url": args.url, "root": root},
        )
    else:
        if args.output.exists():
            raise ValueError("Refusing to replace a root file")
        previous = json.loads(args.previous.read_text())
        keys = json.loads(args.keys.read_text())
        root = create_root(
            keys,
            previous=previous,
            version=previous["signed"]["version"] + 1,
            root_threshold=args.root_threshold,
            yubikey_identities=args.yubikey_identity,
        )
        atomic_json(args.output, root)


if __name__ == "__main__":
    main()
