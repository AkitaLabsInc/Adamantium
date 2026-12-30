# WAIS Catalog · Setup

WAIS lets you browse files shared by other computers. You can use its
local console without publishing anything from your own computer.

## Open the console

1. In **Workstation Settings → Akita Labs**, find **WAIS Catalog**.
   Choose **Install…** and approve installation for all users. If the
   card already says **Installed**, continue to the next step.
2. Choose **Open web console**. Approve the request to start the local
   console if prompted. The console uses `http://127.0.0.1:5000`.
3. Look for **Sources**. If you see **Unlock**, ask the administrator
   for this console's access token. Keep the token private.

## Check discovery

Connect to the same trusted network as a computer publishing a WAIS
catalog. Wait about a minute for the next announcement, then choose
**Refresh** under **Sources**. Select a source to see its file list.

An empty list can mean there are no publishers nearby. Check that the
publisher is running and that the network allows local IPv6 multicast.
Leave your own catalog service disabled if you only want to browse.

## If the console won't open

Use **Stop console**, then try **Open web console** again. If another
application is using port 5000, ask the administrator to resolve the
conflict. An administrator can check the managed configuration in Konsole.

```sh
sudo -u _akitawais /usr/local/lib/akita-wais/akita-wais check
```

This check reads the configuration without starting the catalog service.
