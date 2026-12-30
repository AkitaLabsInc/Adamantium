# Akita Supermodem · Setup

Prepare two computers on a trusted network, or two compatible serial
radios. Both ends need a working link and matching security settings.

## Start the local console

1. On each computer, choose **Workstation Settings → Akita Labs →
   Akita Supermodem → Install…**. Approve installation for all users.
2. Have the administrator set the same random shared key of at least
   16 bytes in the `AKITA_SUPERMODEM_PSK` environment variable at both
   ends, or configure a trusted provider. Keep keys out of command
   history, screenshots and support reports.
3. Run `akita-supermodem doctor` in Konsole. Resolve reported setup
   issues before sending. Choose **Launch Akita Supermodem**. If the
   key is only set in Konsole, run `adam akita launch supermodem` from
   that session to start the console with the key.

Keep the console at `http://127.0.0.1:8080`. It has no sign-in screen.
Use the link settings below for traffic between computers.

## Choose a transport in Links

**UDP/IP** works over a LAN. Under **Transport adapter**, choose
**UDP/IP**. Replace the example addresses below with the actual LAN
addresses. Use **Peer mappings → Add peer** to enter each **Peer ID**
and **Remote endpoint**.

- On A, set **Local bind endpoint** to `192.0.2.10:9001` and map
  `station-b` to `192.0.2.20:9002`.
- On B, bind to `192.0.2.20:9002` and map `station-a` to `192.0.2.10:9001`.

**Mesh · serial radio** uses a compatible Meshtastic radio. Choose
**Find devices** and select the device path. Close other programs using
the radio. Check `akita-supermodem ports` if the list is empty.

Choose **Connect** at both ends. Check the adapter and local endpoint
or device in **Overview** before sending a small test file.
