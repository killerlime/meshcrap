# Set up a new instance

The browser wizard creates a fresh private installation. It never connects to a
radio, installs a Pi bridge, sends RF requests or starts a public feed.

After installing the Python requirements, run:

```sh
python meshcrap.py setup-web
```

Open the link printed in that terminal. It contains a temporary setup code in the
URL fragment; the page removes that fragment immediately and does not store the
code in browser storage. The setup listener is local-only by default and closes
after saving or after 30 minutes.

For a new VM, log in through its console, change the unique first-boot password,
then run `sudo meshcrap-setup`. Choose the browser wizard. That wrapper enables
private-network setup using HTTPS with a fresh, temporary self-signed certificate.
Compare its SHA-256 fingerprint with the console before proceeding through your
browser's certificate warning. Open only a link belonging to the VM you just
started. No shared password, setup code or certificate is shipped in the VHDX.

The five steps cover:

1. Instance name, data folder, time zone and node-name prefix.
2. An optional direct TCP receiver or an existing Pi TCP bridge, with its actual
   node ID. Use one collector connection per receiver.
3. Local-only dashboard access or an explicitly allowed private client network,
   dashboard port and optional private home point for distance calculations.
4. An optional second dedicated receiver and existing private sniffer web page.
5. Server-validated review before writing the configuration.

Receiver controls, remote administration, weather integration and Potato/Tater
forwarding remain off. Each installation gets its own private data and generated
application keys when initialized. Do not copy another collector's databases,
radio identities, credentials or Tailscale state into a new appliance.

After saving, return to the console. On an appliance, the wrapper starts the
dashboard and separately asks whether to start collection. For a source install,
run `python meshcrap.py serve`, and start `collect` separately when ready.

Existing configuration is never replaced by the web wizard. Use
`python meshcrap.py setup` to review replacement through the console with a
private backup. The web wizard also refuses to overwrite a configuration that
appears while setup is in progress.
