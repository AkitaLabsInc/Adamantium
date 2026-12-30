# OspreyVR · Setup

OspreyVR shares your Plasma desktop with one viewer. Have a compatible
headset, such as a Meta Quest with its browser, on the same trusted
network as the computer. Close private windows before sharing.

## Start sharing in Plasma

1. Sign in to a **Plasma Wayland** session. Under **Workstation Settings
   → Akita Labs → OspreyVR**, choose **Install…** and approve the request.
2. Choose **Launch OspreyVR** as your desktop user. The host starts
   when the window opens.
3. In the Plasma sharing prompt, choose the screens you want to share.
   Allow keyboard and pointer access only if you want the headset to
   control the desktop.

## Pair the headset

1. Find **Headset link** and **Pairing code** on the computer. The
   full link includes the code. Keep both private.
2. Open the displayed HTTPS link in the headset browser. The host
   normally uses port 8443 and creates its own certificate. If the
   browser shows a warning, verify the address and certificate with
   the computer's administrator before proceeding.
3. Enter the current code if the field is empty. Select **Balanced**,
   then **Connect**. When the desktop appears, choose **Enter VR**.

## If pairing stops

Choose **Show details** on the computer. If there was no sharing prompt,
check the Plasma session, PipeWire and the desktop portal. If a viewer
is already connected, disconnect it first. Guest Wi-Fi may isolate the
headset from the computer. Recheck the current link after changing networks.
