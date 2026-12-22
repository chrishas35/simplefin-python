# Set up

You will first need to get a setup token and convert it to an access URL.

1. Create a new application connection in your SimpleFIN Bridge account.
2. Copy the provided setup key to your clipboard.
3. Run `simplefin setup` and paste the setup key from above.

`simplefin setup` stores the Access URL in your system keychain (macOS
Keychain, Windows Credential Locker, or a Secret Service such as GNOME Keyring
on Linux). If no keychain is available, or you pass `--print`, it prints the
Access URL instead. Store it securely, as setup tokens can only be used once.

Run `simplefin logout` to remove the stored Access URL.

Commands use the Access URL in the `SIMPLEFIN_ACCESS_URL` environment variable
when it's set, and the one in your keychain otherwise.
