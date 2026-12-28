# SPDX-License-Identifier: BSD-2-Clause
"""Connection dialogs and VPN controls used by Workstation Settings."""

from pathlib import Path
import re

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
                             QInputDialog, QLabel, QLineEdit, QMessageBox, QSpinBox)

import vpnsettings


PROTOCOLS = {"wireguard": "WireGuard", "openvpn": "OpenVPN"}
DNS_MODES = {"automatic": "Automatic", "manual": "Manual", "doh": "DNS over HTTPS",
             "dot": "DNS over TLS", "custom": "Administrator managed"}
SERVERS = {"quad9": "Quad9", "cloudflare": "Cloudflare", "google": "Google Public DNS"}


def note(text):
    result = QLabel(text)
    result.setTextFormat(Qt.TextFormat.PlainText)
    result.setWordWrap(True)
    return result


def buttons(dialog, text):
    group = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    group.button(QDialogButtonBox.StandardButton.Ok).setText(text)
    group.accepted.connect(dialog.accept)
    group.rejected.connect(dialog.reject)
    return group


class NetworkPanel:
    @staticmethod
    def resolver_summary(net, provider=True):
        mode = net.get("mode", "automatic")
        title = DNS_MODES.get(mode, "Unknown")
        if mode in ("dot", "doh"):
            if provider and net.get("provider") in SERVERS:
                title += " · " + SERVERS[net["provider"]]
            if not net.get("running"):
                title += " · Service offline"
        return title

    def vpn_page(self, body):
        self.vpn_query = None
        self.vpn_output = ""
        group = self.group(body, "VPN connections")
        self.data(group, "Connection", "tunnel")
        self.profiles = QComboBox()
        self.profiles.setAccessibleName("Saved VPN profile")
        self.profiles.setPlaceholderText("No profiles saved")
        group.addRow("Saved profile", self.profiles)
        self.data(group, "Protocol", "protocol")
        self.connect_vpn = self.button("Connect", self.toggle_vpn, "network-vpn", True)
        self.edit_vpn = self.button("Edit…", self.edit_profile, admin=True)
        self.remove_vpn = self.button("Remove…", self.remove_profile, admin=True)
        self.actions(group, self.connect_vpn, self.edit_vpn, self.remove_vpn)
        self.add_wg = self.button("New WireGuard…", self.wireguard_dialog, "list-add", True)
        self.import_vpn = self.button("Import profile…", self.import_profile, "document-open", True)
        self.actions(group, self.add_wg, self.import_vpn)
        group.addRow(note("Import a WireGuard .conf or a certificate-based OpenVPN .ovpn file. "
                          "Saved connections are shared on this computer. Connect one at a time."))
        self.profiles.currentIndexChanged.connect(self.vpn_controls)
        privacy = self.group(body, "DNS privacy")
        self.data(privacy, "Resolver", "resolver")
        self.data(privacy, "Provider", "provider")
        self.actions(privacy, self.button("DNS settings…", self.edit_dns, "preferences-system-network", True))
        privacy.addRow(note("Encrypted DNS uses a local resolver and tests the provider before switching. "
                            "Automatic restores the network’s DNS servers."))
        tor = self.group(body, "Tor routing")
        self.data(tor, "Routing", "tor_status")
        self.data(tor, "Virtual machines", "tor_vms")
        self.tor_toggle = self.button("Enable Tor routing", self.toggle_tor, "network-vpn", admin=True)
        self.actions(tor, self.tor_toggle)
        tor.addRow(note("Transparent Tor routes IPv4 traffic through the local Tor service. "
                        "It conflicts with encrypted DNS, Mullvad VPN and Tailscale VPN. Per-VM "
                        "Tor routing is configured in VM Manager while the VM is stopped."))
        mullvad = self.group(body, "Mullvad VPN")
        self.data(mullvad, "Connection", "mullvad_status")
        self.data(mullvad, "Account", "mullvad_account")
        self.data(mullvad, "Software", "mullvad_version")
        self.mullvad_daemon = self.button("Start daemon", self.toggle_mullvad_daemon, admin=True)
        self.mullvad_connect = self.button("Connect", self.toggle_mullvad, "network-vpn", admin=True)
        self.mullvad_login = self.button("Log in…", self.mullvad_login, admin=True)
        self.mullvad_logout = self.button("Log out", self.mullvad_logout, admin=True)
        self.actions(mullvad, self.mullvad_daemon, self.mullvad_connect,
                     self.mullvad_login, self.mullvad_logout)
        self.mullvad_lockdown = self.button("Lockdown: off", self.toggle_mullvad_lockdown, admin=True)
        self.mullvad_auto = self.button("Auto-connect: off", self.toggle_mullvad_auto, admin=True)
        self.actions(mullvad, self.mullvad_lockdown, self.mullvad_auto)
        mullvad.addRow(note("Mullvad VPN is optional. The account number is requested in a hidden field "
                            "and passed only over standard input. Install updates with the system package manager."))
        tailscale = self.group(body, "Tailscale VPN")
        self.data(tailscale, "Connection", "tailscale_status")
        self.data(tailscale, "Device", "tailscale_device")
        self.data(tailscale, "Address", "tailscale_address")
        self.data(tailscale, "Software", "tailscale_version")
        self.tailscale_install = self.button("Install Tailscale", self.install_tailscale, admin=True)
        self.tailscale_daemon = self.button("Start daemon", self.toggle_tailscale_daemon, admin=True)
        self.tailscale_connect = self.button("Connect", self.toggle_tailscale, "network-vpn", admin=True)
        self.tailscale_login = self.button("Log in…", self.tailscale_login, admin=True)
        self.tailscale_logout = self.button("Log out", self.tailscale_logout, admin=True)
        self.actions(tailscale, self.tailscale_install, self.tailscale_daemon, self.tailscale_connect,
                     self.tailscale_login, self.tailscale_logout)
        tailscale.addRow(note("Tailscale is optional and installed from the signed Ports source. "
                              "Sign in through your browser, then connect. Starting the daemon "
                              "enables it at boot; stopping it disables boot startup. State and "
                              "logs stay on this computer. It conflicts with transparent Tor routing."))
        for title in ("Tailscale", "Tailscale VPN"):
            self.destinations[title] = (self.tabs.count(), tailscale.parentWidget())
        for title in ("WireGuard", "OpenVPN", "VPN", "Tunnel"):
            self.destinations[title] = (self.tabs.count(), group.parentWidget())
        for title in ("DoH", "DoT", "Encrypted DNS", "DNS over TLS", "DNS over HTTPS"):
            self.destinations[title] = (self.tabs.count(), privacy.parentWidget())

    def vpn_controls(self):
        net = self.inventory.get("connections", {})
        vpn = net.get("vpn", {})
        current = vpn.get("active")
        name = self.profiles.currentText()
        kind = vpn.get("profiles", {}).get(name)
        admin = self.admin_ready()
        available = vpn.get("available", [])
        selected = bool(current and current == name)
        self.connect_vpn.setText("Disconnect" if selected else "Connect")
        self.connect_vpn.setEnabled(admin and (selected or (not current and kind in available)))
        self.connect_vpn.setToolTip(f"Disconnect {current} first" if current and not selected else "")
        self.edit_vpn.setEnabled(admin and bool(kind) and current != name)
        self.remove_vpn.setEnabled(admin and bool(kind) and current != name)
        self.add_wg.setEnabled(admin and "wireguard" in available)
        self.import_vpn.setEnabled(admin and bool(available))
        self.profiles.setEnabled(self.profiles.count() > 0)
        state = vpn.get("state", "Disconnected") if available else "VPN packages unavailable"
        self.set_fields({"tunnel": f"{current} · {state}" if current else state,
                         "protocol": PROTOCOLS.get(kind, "No profile selected"),
                         "resolver": self.resolver_summary(net, provider=False),
                         "provider": SERVERS.get(net.get("provider"), "—")})
        self.tor_controls()
        self.mullvad_controls()
        self.tailscale_controls()

    def tor_controls(self):
        tor = self.inventory.get("connections", {}).get("tor", {})
        if not isinstance(tor, dict):
            tor = {}
        installed = bool(tor.get("installed"))
        enabled = bool(tor.get("enabled"))
        running = bool(tor.get("running"))
        custom = bool(tor.get("custom"))
        managed = bool(tor.get("managed"))
        vms = tor.get("vms") if isinstance(tor.get("vms"), dict) else {}
        if custom and not managed:
            status = "Administrator-managed configuration"
        elif not installed and not enabled:
            status = "Tor is not installed"
        elif enabled and running:
            status = "Enabled · running"
        elif enabled:
            status = "Enabled · Tor is not running"
        elif vms and running:
            status = "Per-VM routing · running"
        elif vms:
            status = "Per-VM routing · Tor is not running"
        else:
            status = "Off"
        vm_text = ", ".join(sorted(vms)) if vms else "Off"
        self.set_fields({"tor_status": status, "tor_vms": vm_text})
        admin = self.admin_ready()
        self.tor_toggle.setText("Disable Tor routing" if enabled else "Enable Tor routing")
        self.tor_toggle.setEnabled(admin and (enabled or (installed and not custom)))
        self.tor_toggle.setToolTip("An administrator manages the existing Tor configuration."
                                   if custom and not tor.get("managed") else "")

    def mullvad_controls(self):
        mullvad = self.inventory.get("connections", {}).get("mullvad", {})
        if not isinstance(mullvad, dict):
            mullvad = {}
        tor = self.inventory.get("connections", {}).get("tor", {})
        tor_active = isinstance(tor, dict) and bool(tor.get("managed") or tor.get("enabled"))
        installed = bool(mullvad.get("installed"))
        daemon = bool(mullvad.get("daemon"))
        service = bool(mullvad.get("service", daemon))
        running = bool(mullvad.get("running"))
        logged_in = bool(mullvad.get("logged_in"))
        state = str(mullvad.get("state") or "Unknown")
        connected = bool(mullvad.get("connected")) or state == "Connected"
        lockdown = bool(mullvad.get("lockdown"))
        auto_connect = bool(mullvad.get("auto_connect"))
        location = mullvad.get("location") or ""
        endpoint = mullvad.get("endpoint") or ""
        error = mullvad.get("error") or ""
        if not installed:
            status = "Mullvad is not installed"
        elif not daemon or not service:
            status = "Mullvad daemon is unavailable"
        elif not running:
            status = "Daemon stopped"
        else:
            status = " · ".join(part for part in (state, location, endpoint) if part)
            if error:
                status += f" · {error}"
        account = ("Logged in" if logged_in else "Not logged in") if installed else "Unavailable"
        version = mullvad.get("version") or ""
        repository = mullvad.get("repository") or ""
        software = version or "Unknown"
        if mullvad.get("update_available") and repository:
            software = f"{software} · Update available ({repository})"
        elif repository:
            software += f" · Repository {repository}"
        self.set_fields({"mullvad_status": status, "mullvad_account": account,
                         "mullvad_version": software})
        admin = self.admin_ready()
        self.mullvad_daemon.setText("Stop daemon" if running else "Start daemon")
        self.mullvad_daemon.setEnabled(admin and daemon and service)
        self.mullvad_daemon.setToolTip("" if daemon and service else
                                       "Install the Mullvad VPN package to manage its daemon.")
        if connected or state in ("Connected", "Connecting"):
            action = "Disconnect"
        elif state in ("Error", "Disconnected") and mullvad.get("error"):
            action = "Reconnect"
        else:
            action = "Disconnect" if state == "Disconnecting" else "Connect"
        self.mullvad_connect.setText(action)
        can_connect = admin and installed and daemon and service and running and logged_in
        if tor_active and not connected:
            can_connect = False
        self.mullvad_connect.setEnabled(can_connect)
        if tor_active and not connected:
            self.mullvad_connect.setToolTip("Disable Tor routing before connecting Mullvad VPN.")
        elif not installed or not running or not logged_in:
            self.mullvad_connect.setToolTip("Start the daemon and log in to Mullvad first.")
        else:
            self.mullvad_connect.setToolTip("")
        self.mullvad_login.setEnabled(admin and installed and not logged_in)
        self.mullvad_logout.setEnabled(admin and installed and logged_in)
        tor_block = tor_active and not lockdown
        self.mullvad_lockdown.setText("Lockdown: on" if lockdown else "Lockdown: off")
        self.mullvad_lockdown.setEnabled(admin and installed and running and not tor_block)
        self.mullvad_lockdown.setToolTip("Disable Tor routing before enabling Mullvad lockdown mode."
                                        if tor_block else "")
        auto_block = tor_active and not auto_connect
        self.mullvad_auto.setText("Auto-connect: on" if auto_connect else "Auto-connect: off")
        self.mullvad_auto.setEnabled(admin and installed and running and not auto_block)
        self.mullvad_auto.setToolTip("Disable Tor routing before enabling Mullvad auto-connect."
                                     if auto_block else "")

    def tailscale_controls(self):
        tailscale = self.inventory.get("connections", {}).get("tailscale", {})
        if not isinstance(tailscale, dict):
            tailscale = {}
        tor = self.inventory.get("connections", {}).get("tor", {})
        tor_active = isinstance(tor, dict) and bool(tor.get("managed") or tor.get("enabled"))
        installed = bool(tailscale.get("installed"))
        daemon = bool(tailscale.get("daemon"))
        service = bool(tailscale.get("service", daemon))
        running = bool(tailscale.get("running"))
        signed_in = tailscale.get("logged_in")
        logged_in = bool(signed_in)
        state = str(tailscale.get("state") or "Unknown")
        connected = bool(tailscale.get("connected")) or state == "Connected"
        active = connected or state in ("Connected", "Connecting", "Starting")
        hostname = tailscale.get("hostname") or ""
        dns_name = tailscale.get("dns_name") or ""
        tailnet = tailscale.get("tailnet") or ""
        addresses = tailscale.get("ips") if isinstance(tailscale.get("ips"), list) else []
        addresses = [str(address) for address in addresses if isinstance(address, str)]
        error = tailscale.get("error") or ""
        if not installed:
            status = "Tailscale is not installed"
        elif not daemon or not service:
            status = "Tailscale daemon is unavailable"
        elif not running:
            status = "Daemon stopped"
        else:
            status = " · ".join(part for part in (state, tailnet) if part)
            if error:
                status += f" · {error}"
        device = " · ".join(part for part in (hostname, dns_name) if part) or "—"
        address = " · ".join(addresses) or "—"
        version = tailscale.get("version") or ""
        repository = tailscale.get("repository") or ""
        software = version or "Unknown"
        if tailscale.get("update_available") and repository:
            software = f"{software} · Update available ({repository})"
        elif repository:
            software += f" · Repository {repository}"
        self.set_fields({"tailscale_status": status, "tailscale_device": device,
                         "tailscale_address": address, "tailscale_version": software})
        admin = self.admin_ready()
        self.tailscale_install.setText("Installed" if installed else "Install Tailscale")
        self.tailscale_install.setEnabled(admin and not installed)
        self.tailscale_install.setToolTip("" if not installed else "Tailscale is already installed.")
        self.tailscale_daemon.setText("Stop daemon" if running else "Start daemon")
        self.tailscale_daemon.setEnabled(admin and installed and daemon and service)
        if not installed or not daemon or not service:
            daemon_tip = "Install the Tailscale package to manage its daemon."
        elif running:
            daemon_tip = "Stop the daemon and disable it at boot."
        else:
            daemon_tip = "Start the daemon and enable it at boot."
        self.tailscale_daemon.setToolTip(daemon_tip)
        self.tailscale_connect.setText("Disconnect" if active else "Connect")
        if active:
            can_connect = admin and installed and daemon and service and running
        else:
            can_connect = admin and installed and daemon and service and running and logged_in
            if state == "Machine approval required" or tor_active:
                can_connect = False
        self.tailscale_connect.setEnabled(can_connect)
        if tor_active and not active:
            self.tailscale_connect.setToolTip("Disable Tor routing before connecting Tailscale VPN.")
        elif state == "Machine approval required" and not active:
            self.tailscale_connect.setToolTip(
                "Approve this device in the Tailscale admin console first.")
        elif not active and (not installed or not daemon or not service or not running):
            self.tailscale_connect.setToolTip("Start the Tailscale daemon first.")
        elif not active and signed_in is None:
            self.tailscale_connect.setToolTip("Refresh the Tailscale status and try again.")
        elif not active and not logged_in:
            self.tailscale_connect.setToolTip("Log in to Tailscale first.")
        else:
            self.tailscale_connect.setToolTip("")
        can_login = (admin and installed and daemon and service and running
                     and signed_in is False and not tor_active)
        self.tailscale_login.setEnabled(can_login)
        if tor_active and signed_in is False:
            self.tailscale_login.setToolTip("Disable Tor routing before signing in to Tailscale.")
        elif installed and logged_in:
            self.tailscale_login.setToolTip("Already signed in to Tailscale.")
        elif not installed or not daemon or not service or not running:
            self.tailscale_login.setToolTip("Start the Tailscale daemon first.")
        elif signed_in is None:
            self.tailscale_login.setToolTip("Refresh the Tailscale status and try again.")
        else:
            self.tailscale_login.setToolTip("")
        self.tailscale_logout.setEnabled(admin and installed and daemon and service
                                         and running and logged_in)

    def toggle_tor(self):
        tor = self.inventory.get("connections", {}).get("tor", {})
        if not isinstance(tor, dict):
            return
        self.privileged("network", "tor", "system", "off" if tor.get("enabled") else "on")

    def toggle_mullvad(self):
        mullvad = self.inventory.get("connections", {}).get("mullvad", {})
        if not isinstance(mullvad, dict):
            return
        state = mullvad.get("state")
        if mullvad.get("connected") or state in ("Connected", "Connecting", "Disconnecting"):
            self.privileged("network", "mullvad", "disconnect")
        elif state == "Error" and mullvad.get("error"):
            self.privileged("network", "mullvad", "reconnect")
        else:
            self.privileged("network", "mullvad", "connect")

    def toggle_mullvad_daemon(self):
        mullvad = self.inventory.get("connections", {}).get("mullvad", {})
        if not isinstance(mullvad, dict):
            return
        self.privileged("network", "mullvad", "daemon", "off" if mullvad.get("running") else "on")

    def install_tailscale(self):
        self.privileged("network", "tailscale", "install")

    def toggle_tailscale_daemon(self):
        tailscale = self.inventory.get("connections", {}).get("tailscale", {})
        if not isinstance(tailscale, dict):
            return
        self.privileged("network", "tailscale", "daemon",
                        "off" if tailscale.get("running") else "on")

    def toggle_tailscale(self):
        tailscale = self.inventory.get("connections", {}).get("tailscale", {})
        if not isinstance(tailscale, dict):
            return
        state = tailscale.get("state")
        if tailscale.get("connected") or state in ("Connected", "Connecting", "Starting"):
            self.privileged("network", "tailscale", "disconnect")
        else:
            self.privileged("network", "tailscale", "connect")

    def tailscale_login(self):
        if not self.admin_ready():
            return
        self.tailscale_login_pending = True
        self.tailscale_login_opened = False
        self.tailscale_login_output = ""
        self.privileged("network", "tailscale", "login")

    def tailscale_logout(self):
        if QMessageBox.question(
                self, "Log out of Tailscale",
                "Disconnect and sign out of Tailscale on this computer?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        self.privileged("network", "tailscale", "logout")

    def mullvad_login(self):
        account, ok = QInputDialog.getText(
            self, "Mullvad account", "Enter the 16-digit Mullvad account number:",
            QLineEdit.EchoMode.Password)
        if not ok:
            return
        account = account.strip()
        if not re.fullmatch(r"[0-9]{16}", account):
            QMessageBox.warning(self, "Check Mullvad account",
                                "Enter the 16-digit account number without spaces.")
            return
        self.privileged("network", "mullvad", "login",
                        input_data=(account + "\n").encode("ascii"))

    def mullvad_logout(self):
        self.privileged("network", "mullvad", "logout")

    def toggle_mullvad_lockdown(self):
        mullvad = self.inventory.get("connections", {}).get("mullvad", {})
        if not isinstance(mullvad, dict):
            return
        self.privileged("network", "mullvad", "lockdown",
                        "off" if mullvad.get("lockdown") else "on")

    def toggle_mullvad_auto(self):
        mullvad = self.inventory.get("connections", {}).get("mullvad", {})
        if not isinstance(mullvad, dict):
            return
        self.privileged("network", "mullvad", "auto-connect",
                        "off" if mullvad.get("auto_connect") else "on")

    def toggle_vpn(self):
        vpn = self.inventory.get("connections", {}).get("vpn", {})
        current = vpn.get("active")
        if current and current == self.profiles.currentText():
            self.privileged("network", "vpn", "disconnect", current)
        elif not current and self.profiles.currentText():
            self.privileged("network", "vpn", "connect", self.profiles.currentText())

    def remove_profile(self):
        name = self.profiles.currentText()
        if name and QMessageBox.question(self, "Remove VPN", f"Remove {name} and its saved keys from this computer?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes:
            self.privileged("network", "vpn", "remove", name)

    def import_profile(self, replace=""):
        path, _ = QFileDialog.getOpenFileName(self, "Import VPN profile", "",
            "VPN profiles (*.conf *.ovpn)" if not replace else "OpenVPN (*.ovpn)")
        if not path:
            return
        file = Path(path)
        kind = "openvpn" if file.suffix == ".ovpn" else "wireguard"
        try:
            if not file.is_file() or file.stat().st_size > vpnsettings.LIMIT:
                raise ValueError("Choose a regular VPN configuration of at most 256 KiB.")
            with file.open("rb") as stream:
                data = stream.read(vpnsettings.LIMIT + 1)
            if not data.isascii() or len(data) > vpnsettings.LIMIT:
                raise ValueError("Use a plain ASCII VPN configuration of at most 256 KiB.")
            if kind not in self.inventory["connections"]["vpn"]["available"]:
                raise ValueError("This VPN client is unavailable.")
            validate = vpnsettings.openvpn if kind == "openvpn" else vpnsettings.wireguard
            validate(data.decode("ascii"))
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, "Cannot import VPN", str(error))
            return
        name = replace
        if not replace:
            name, ok = QInputDialog.getText(self, "Save VPN", "Profile name", text=file.stem)
            if not ok:
                return
            if not vpnsettings.NAME.fullmatch(name):
                QMessageBox.warning(self, "Check profile name", "Use up to 40 letters, digits, underscores or dashes.")
                return
            saved = self.inventory["connections"]["vpn"]["profiles"].get(name)
            if saved:
                if saved != kind:
                    QMessageBox.warning(self, "Profile name in use", "Choose a different name for this protocol.")
                    return
                replace = name
        if replace and QMessageBox.question(
                self, "Replace VPN", f"Replace the settings and keys saved for {name}?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        self.privileged("network", "vpn", "replace" if replace else "save", name, kind, input_data=data)

    def edit_profile(self):
        name = self.profiles.currentText()
        if self.inventory["connections"]["vpn"]["profiles"].get(name) == "openvpn":
            self.import_profile(name)
            return
        self.vpn_query = name
        self.vpn_output = ""
        self.privileged("network", "vpn", "edit", name)

    def wireguard_dialog(self, name="", config=""):
        dialog = QDialog(self)
        dialog.setWindowTitle("Edit WireGuard" if name else "New WireGuard")
        form = QFormLayout(dialog)
        fields = {}
        existing = dict(re.findall(r"(?m)^(\w+) = (.+)$", config))
        for key, caption, hint in (
            ("Name", "Profile name", "Office"), ("Address", "Local address", "10.0.0.2/32"),
            ("PrivateKey", "Private key", "WireGuard private key"), ("DNS", "Tunnel DNS", "Optional IP addresses"),
            ("MTU", "MTU", "Automatic"), ("ListenPort", "Listen port", "Automatic"),
            ("PublicKey", "Peer public key", "WireGuard public key"), ("Endpoint", "Endpoint", "vpn.example.org:51820"),
            ("AllowedIPs", "Allowed IPs", "10.0.0.0/24"), ("PresharedKey", "Preshared key", "Optional"),
            ("PersistentKeepalive", "Keepalive", "Optional seconds")):
            if key == "PublicKey":
                form.addRow(note("Peer settings"))
            field = fields[key] = QLineEdit()
            value = existing.get(key, "")
            if key in ("PrivateKey", "PresharedKey"):
                field.setEchoMode(QLineEdit.EchoMode.Password)
            if value == vpnsettings.RETAIN:
                hint = "Saved key · leave blank to keep"
            else:
                field.setText(value)
            field.setPlaceholderText(hint)
            field.setMinimumWidth(255)
            form.addRow(caption, field)
        fields["Name"].setText(name)
        fields["Name"].setReadOnly(bool(name))
        form.addRow(buttons(dialog, "Save"))
        while dialog.exec() == QDialog.DialogCode.Accepted:
            title = fields["Name"].text().strip()
            rows = ["[Interface]"]
            for key, field in fields.items():
                if key == "Name":
                    continue
                if key == "PublicKey":
                    rows += ["", "[Peer]"]
                value = field.text().strip()
                if not value and existing.get(key) == vpnsettings.RETAIN:
                    value = vpnsettings.RETAIN
                if value:
                    rows.append(key + " = " + value)
            text = "\n".join(rows) + "\n"
            try:
                if not vpnsettings.NAME.fullmatch(title) or not text.isascii():
                    raise ValueError("Use an ASCII configuration and a short profile name without spaces.")
                vpnsettings.wireguard(text, config, redacted=bool(name))
            except ValueError as error:
                QMessageBox.warning(self, "Check WireGuard settings", str(error))
                continue
            self.privileged("network", "vpn", "replace" if name else "save", title, "wireguard",
                            input_data=text.encode())
            return

    def edit_mtu(self):
        name = self.ethernet.currentText()
        row = next((r for r in self.inventory.get("connections", {}).get("links", [])
                    if r["interface"] == name), {})
        if not row.get("mtu"):
            return
        dialog = QDialog(self)
        dialog.setWindowTitle(f"Advanced network settings · {name}")
        dialog.setMinimumWidth(410)
        form = QFormLayout(dialog)
        for title, value in (("Hardware address", row.get("mac")), ("Media", row.get("media")),
                             ("Wi-Fi radio", row.get("parent")), ("IPv4", row.get("address")),
                             ("IPv6", "\n".join(row.get("ipv6", [])))):
            if value:
                field = note(value)
                field.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
                form.addRow(title, field)
        mtu = QSpinBox()
        mtu.setRange(1280, 9000)
        mtu.setSuffix(" bytes")
        mtu.setValue(row["mtu"])
        form.addRow("MTU", mtu)
        form.addRow(note("The maximum packet size must be supported by this network. A change may interrupt traffic."))
        form.addRow(buttons(dialog, "Apply"))
        if (dialog.exec() == QDialog.DialogCode.Accepted and self.admin_ready() and
                self.ethernet.currentText() == name and mtu.value() != row["mtu"]):
            self.privileged("network", "mtu", name, input_data=f"{mtu.value()}\n".encode())

    def edit_dns(self):
        from networksettings import dns_values
        net = self.inventory.get("connections", {})
        if net.get("mode") == "custom":
            QMessageBox.information(self, "DNS settings", "A custom configuration manages DNS on this computer.")
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("DNS settings")
        form = QFormLayout(dialog)
        mode = QComboBox()
        for key, caption in DNS_MODES.items():
            if key != "custom":
                mode.addItem(caption, key)
        mode.setCurrentIndex(max(0, mode.findData(net.get("mode", "automatic"))))
        servers = QLineEdit(net.get("preferred", ""))
        servers.setPlaceholderText("Up to three addresses, separated by spaces")
        providers = QComboBox()
        for key, caption in SERVERS.items():
            providers.addItem(caption, key)
        providers.setCurrentIndex(max(0, providers.findData(net.get("provider"))))
        form.addRow("DNS mode", mode)
        form.addRow("Servers", servers)
        form.addRow("Provider", providers)
        detail = note("")
        form.addRow(detail)
        group = buttons(dialog, "Apply")
        form.addRow(group)

        def update():
            encrypted = mode.currentData() in ("doh", "dot")
            form.setRowVisible(servers, mode.currentData() == "manual")
            form.setRowVisible(providers, encrypted)
            missing = encrypted and not net.get("encrypted")
            group.button(QDialogButtonBox.StandardButton.Ok).setEnabled(not missing)
            detail.setText("The encrypted DNS service is missing from this installation." if missing else
                           "All connections use the selected provider. DNS stops if the encrypted service is unavailable."
                           if encrypted else "This setting applies to all connections.")
        mode.currentIndexChanged.connect(update)
        update()
        dialog.setMinimumWidth(410)
        while dialog.exec() == QDialog.DialogCode.Accepted and self.admin_ready():
            values = [mode.currentData()]
            if values[0] == "manual":
                try:
                    values += dns_values(servers.text().replace(",", " ").split())
                    if len(values) == 1:
                        raise ValueError("Enter a server or select Automatic.")
                except ValueError as error:
                    QMessageBox.warning(self, "Check DNS settings", str(error))
                    continue
            elif values[0] != "automatic":
                values.append(providers.currentData())
            self.privileged("network", "dns", input_data=(" ".join(values) + "\n").encode())
            return
