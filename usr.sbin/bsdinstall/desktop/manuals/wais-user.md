# WAIS Catalog · User manual

## Find and save a file

1. In **Workstation Settings → Akita Labs → WAIS Catalog**, choose
   **Open web console**. Under **Sources**, choose **Refresh** and
   select the computer you trust.
2. Enter part of a name in **Search file names** and choose **Search**.
   Choose **Refresh catalog** if the publisher has changed the files.
3. Use **View** to preview a supported file. Use **Open** only for
   trusted files. Choose **Save** to download a copy.

Check your browser's downloads for the saved copy. If the built-in
window shows no download, keep the console running and open
`http://127.0.0.1:5000` in Falkon on the same computer. Select the
source again and use **Save** there.

## Share a catalog from this computer

The default catalog permits anonymous access. Only publish files approved
for everyone who can reach it. An administrator can check `server.data_dir`
in `/var/db/akita-wais/config.json` and place a copy of each approved
file in that folder. The default is `/var/db/akita-wais/wais_data`.
Make sure the `_akitawais` service account can read each copy.

Choose **Enable service** for startup at boot, then **Start service**
to publish now. Check for **Running** and refresh **Sources** on a
second computer. Use **Stop service** to pause publishing or
**Disable service** to keep it off after a restart.

## Finish a session

Closing the window leaves the local console running. Choose **Stop
console** to close it. The catalog service runs separately.
**Uninstall…** removes WAIS and preserves `/var/db/akita-wais`.
