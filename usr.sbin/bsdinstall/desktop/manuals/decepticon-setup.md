# Akita Decepticon · Setup

Akita Labs Inc. publishes Akita Decepticon. Visit **akitalabs.ca** or
contact **info@akitalabs.ca** for support.

The Adamantium edition is an offline reader for files you are authorized
to open. **Reveal** is available without activation. This build does
not include licensed file creation or sanitization.

## Prepare the original file

- Ask the sender for the original PNG as a file attachment. Save it
  unchanged in a private folder. A screenshot or an image resized by
  a photo service may have lost the information the reader needs.
- Obtain the exact passphrase through a separate trusted channel.
  Confirm the expected file type and extension with the sender.
- Keep the original PNG until you have checked the recovered file.
  Choose a different folder for the output so you can tell them apart.

## Install and check the reader

1. In **Workstation Settings → Akita Labs**, locate **Akita Decepticon**.
   Choose **Install…** and approve the request if needed.
2. Once the card says **Installed**, choose **Launch Akita Decepticon**.
   You can also run `adam akita launch decepticon` in Konsole as your
   desktop user.
3. Find **Decrypt (Reveal)**. Check that you can see **Browse**, the
   passphrase field and **Authenticate and recover file**. You can
   finish setup here without opening any private data.

## If the reader is missing

Run `adam akita list`. If the reader is available offline, install it
from the Akita Labs page. If unavailable, ask the administrator to check
the Workstation app cache. An internet connection or an activation key
is unnecessary for reading.
