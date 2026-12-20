# Protect offline root keys with a YubiKey

The offline administrator keeps an encrypted `.pem.age` file for each SLH-DSA
root. The YubiKey holds the key that unlocks the file. Python still generates
and signs with the SLH-DSA key on the administration machine. The scripts pass
the private PEM through memory and pipes, without a plaintext temporary file.
Use a trusted offline host with controlled swap and crash dumps. Python cannot
guarantee erasure of every copy in memory.

Keep **all** root files, including encrypted copies, outside the checkout,
Actions, caches and artifacts. The online, archival and bundle keys remain
ordinary ML-DSA PEMs for the existing CI jobs.

## Prepare each device

Install [age](https://github.com/FiloSottile/age) with plugin support and
[age-plugin-yubikey](https://github.com/str4d/age-plugin-yubikey) on the trusted
host. Both executables must be on the trusted `PATH`. On Linux, start `pcscd`.
Use an interactive terminal so each person can handle their own PIN and touch
prompts. Never pass PINs to these scripts.

Each person runs `age-plugin-yubikey` with their own PIV-capable device connected.
For a new identity, choose an unused slot, require a PIN and touch, and save the
identity file. For an existing identity, recover the file with the plugin's
`--identity --serial SERIAL --slot SLOT` options. Confirm the device serial,
slot and recipient with its owner. Use a separate trusted file per slot containing
one `AGE-PLUGIN-YUBIKEY-1…` line and any plugin comments. The file identifies
the device and slot. It cannot recover a lost device.

The [age identity option](https://github.com/FiloSottile/age/blob/main/doc/age.1.ronn)
works for encryption and decryption. The device must be available for both.
The storage protection depends on the chosen plugin identity type. In particular,
a classic P-256 identity does not provide post-quantum protection for the stored PEM.

## Generate protected roots

For [production provisioning](production-setup.md), add
`--yubikey-identity /secure/operator.txt` to `production_setup trust`. This
protects all 11 independent roots with one device. Leave it connected through
the entire run. With PIN and touch set to `always`, expect one PIN and touch
prompt for the first root. The secret inventory excludes every root.

Both `trust` and `tuf_admin.py init` test recovery once per distinct YubiKey
identity by decrypting the first ciphertext and comparing it to the original
PEM. They sign initial metadata with each freshly generated key in memory.
Each file is encrypted separately and checked against the ciphertext after
writing. The remaining files are not individually test-decrypted. To check
a specific saved file, use `key-id` as shown below. The scripts never cache
your PIN. Opening existing files for rotation or handoff still requires an
unlock for each encrypted root.

For [a single TUF repository](tuf.md#initial-keys-and-configuration), use three
different devices to keep the two-of-three threshold split across custodians.
The identity order corresponds to `root-1.pem.age` through `root-3.pem.age`.

```sh
python tools/tuf_admin.py init \
  --repository-id elastic-2027-stable-linux-x64 \
  --url https://downloads.example.org/elastic/2027/stable/linux-x64/tuf \
  --output /secure/elastic-tuf \
  --yubikey-identity /secure/first.txt \
  --yubikey-identity /secure/second.txt \
  --yubikey-identity /secure/third.txt
```

Supplying the flag once gives one device access to all three roots. Omitting
it keeps the plaintext generation behavior. Encryption or unlock failures stop
provisioning. Treat any partial output as private and retry with a new directory.

## In-person handoff

Both people meet at the trusted offline machine with their own YubiKeys and
identity files. The example copies the registry authority root to a second
custodian. Each copy grants the power to sign as **the same TUF key**. A copy
does not add a vote toward a threshold. Keep different threshold keys under
separate custody.

1. Agree on the authority and the exact root key ID from the reviewed current
   root metadata. For a standalone root, look under `signed.roles.root.keyids`.
   For the initial production registry, look under
   `tuf.root.signed.roles.root.keyids` in the matching
   `public/deployment/registries/<target>.json`. After a rotation, use the latest
   verified root for that authority. Set `ROOT_KEY_ID` to the selected ID.
2. Connect both devices. Match the sender and recipient identity files to their
   devices and choose a new output path on the recipient's private media. Run
   the following from the checkout with the tooling installed.

   ```sh
   python tools/tuf_admin.py copy-root \
     --source /secure/trust/private/registry-authority/root.pem.age \
     --source-identity /secure/sender.txt \
     --recipient-identity /secure/recipient.txt \
     --expected-keyid "$ROOT_KEY_ID" \
     --output /media/recipient/registry-root.pem.age
   ```

3. The sender authorizes decryption. The command checks the selected ID, then
   encrypts only for the recipient. The recipient authorizes a test decryption
   with their own device. The command compares the recovered PEM byte for byte
   before creating the new file. It refuses an existing destination and leaves
   the sender's original intact.
4. Both people check the printed key ID. Disconnect the sender's YubiKey.
   With just the recipient's device, check the saved copy from the recipient's
   media. This prints only the public TUF key ID.

   ```sh
   python tools/tuf_admin.py key-id \
     --source /media/recipient/registry-root.pem.age \
     --yubikey-identity /secure/recipient.txt
   ```

5. Record the authority, public key ID, date and custodians. The recipient keeps
   their encrypted file, identity file and device under their control, with the
   device separate from the ciphertext. Repeat for each authorized root. Never
   transfer the whole provisioning tree or share a PIN.

For an existing plaintext root, use `copy-root` with the original `.pem` source
and omit `--source-identity`. Verify the new copy before retiring plaintext
originals and backups according to your custody procedure. Copying does not
revoke access. If a copy is compromised, follow [TUF root rotation](tuf.md#root-rotation).

## Sign a rotation

When replacing a root, generate just the new key and check its public ID.
This leaves the existing child keys untouched.

```sh
python tools/tuf_admin.py generate-root \
  --output /secure/new-root.pem.age --yubikey-identity /secure/recipient.txt
```

Use the encrypted paths in the `root` and `old_root` lists of the rotation
JSON. List a retained root once under `root`. Its signature also counts toward
the previous threshold. Keep `targets`, `snapshot` and `timestamp` as PEM paths.
For a single-root production authority, explicitly retain its threshold of one.

```sh
python tools/tuf_admin.py rotate \
  --previous /secure/1.root.json --keys /secure/rotation-keys.json \
  --root-threshold 1 --output /secure/2.root.json \
  --yubikey-identity /secure/recipient.txt
```

Repeat `--yubikey-identity` for additional devices when needed. Verify both
thresholds and review the next root before publishing it. A handoff alone
requires no metadata change or CI secret update.
