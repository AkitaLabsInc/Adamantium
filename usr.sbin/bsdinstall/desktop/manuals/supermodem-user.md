# Akita Supermodem · User manual

## Send a small file

1. Open **Workstation Settings → Akita Labs → Akita Supermodem** and
   choose **Launch Akita Supermodem**. Check that both ends are connected
   in **Overview**.
2. Choose **New transfer**. For **Recipient**, enter the configured
   UDP peer ID, such as `station-b`, or the destination radio's node ID.
   Confirm the destination with the recipient before sending.
3. Enter the absolute **File path on this host**. In Dolphin, select a
   small text file you own and copy its location. Use a path such as
   `/home/alex/Documents/hello.txt` on the sending computer.
4. Leave packet settings at their defaults for the first transfer.
   Choose **Start encrypted transfer**.

## Confirm delivery

Watch **Transfers** through **In progress** and **Verifying**.
Wait for **Complete**. A queued packet can still be waiting to leave
your computer.

At the receiving end, open **Inbox → Refresh** and check the expected
name and size. Choose **Download** to save a copy. If the embedded
window offers no save prompt, open `http://127.0.0.1:8080` in a browser
on the receiving computer and check **Inbox** there.

## If progress stalls

Check the two peer mappings against the actual source addresses and
ports. For a radio, check the selected device and its permissions.
Use **System** to review diagnostics. Ask the administrator to confirm
the two endpoints use the same security settings.

**Cancel** stops a local send. It cannot recall a delivered file.
Finish active transfers before choosing **Disconnect**. Closing the
window can leave the local console running. **Uninstall…** removes the
dedicated runtime and leaves user files and keys in place.
