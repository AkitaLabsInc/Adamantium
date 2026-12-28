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
