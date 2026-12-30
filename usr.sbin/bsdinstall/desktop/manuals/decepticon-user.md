# Akita Decepticon · User manual

## Read a file from a trusted sender

1. Open **Akita Decepticon** and select **Decrypt (Reveal)**.
2. Under **Select the original carrier PNG**, choose **Browse**.
   Select the original, unchanged PNG supplied to you.
3. Enter the original passphrase exactly as supplied. Leave
   **Recover an older v2 PNG** off unless the sender confirms a v2
   file. That option takes longer and authenticates only the file.
4. Choose **Authenticate and recover file**. Pick a private destination
   and give the output a new name with the original extension. For
   example, use `minutes.pdf` if the sender confirmed a PDF. The reader
   cannot restore the original filename.
5. Wait for confirmation. Check that the result matches the file type
   and contents you expected. Keep unexpected attachments closed and
   confirm their origin with the sender.

## If the file won't open

**Image rejected.** Check the original image properties. The desktop
reader accepts PNGs up to 64 MiB and 24 million pixels. Request a
compatible original from the sender. Resizing or re-exporting a PNG
can make its contents unreadable.

**Authentication failed.** Confirm the version, the unchanged attachment
and the exact passphrase with the sender. The reader has no passphrase
recovery service. Never send a passphrase or private image to support.

**Unable to save.** Choose a folder you can write to, check available
space and use an unused filename.

## Remove the reader

Close the app, then choose **Uninstall…** in **Workstation Settings →
Akita Labs**. Your files and the state in
`~/.local/state/AreiosDecepticon` remain on disk.
