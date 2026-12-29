# Privacy: when, why and how Player Piano Remote uses the internet

**In short:** playing your piano never uses the internet. Your songs, what you play, your playlists and your settings stay on the Raspberry Pi in your house and are never sent anywhere. The program goes online only to set itself up, and to check for and install updates. There's no account, no tracking, no usage statistics and no ads.

## What stays in your home

- **The remote.** Your phone, tablet or computer loads the remote from the Pi and talks only to the Pi, over your own Wi-Fi. The page loads nothing from the internet: no outside fonts, scripts, pictures or ads. The QR code on the Piano tab is drawn on the page itself.
- **Your songs.** Songs you add from a phone or computer are copied to the Pi's memory card and stay there.
- **Your library and settings.** Favorites, playlists, recently played, "don't like", deleted songs, volume and every other setting are saved in files on the Pi.
- **The piano connection.** The USB MIDI cable, or a Bluetooth MIDI adapter if you use one, connects only the Pi and the piano.
- **The log.** The Pi keeps a log of what it did (`~/piano/log.txt`) for troubleshooting. It stays on the Pi.

## Every time the program uses the internet

| When | Why | How, and to where | What's sent |
|---|---|---|---|
| **Setup** (once, when you run `install.sh`) | To install what the program needs | System packages from the Raspberry Pi OS package servers. If two music libraries (mido and python-rtmidi) aren't available that way, they come from the Python Package Index (pypi.org). | Standard download requests for those packages. |
| **Checking for updates:** each time you open the **Piano** tab (you can switch this off), and each time you tap **Check for updates** | To tell you whether a newer version exists | A standard git request to GitHub (github.com), for the repository the Pi was installed from | Which version the Pi already has, so GitHub can answer with only what's new. Nothing else. |
| **Installing an update:** only when you tap **Install update** | To get the new version | Downloads it from GitHub the same way. If the update changes the installer, the installer runs again and may download system packages, as at setup. | The same as above. |
| **Get new songs from GitHub:** only when you tap it | To copy songs kept in the repository onto the Pi | Downloads them from GitHub. The button appears only if the repository the Pi was installed from contains songs; this public repository has none. | The same as above. |

That's all. The program never sends your songs, your library, your settings, what you play or the log anywhere.

**To stop the automatic check:** on the Piano tab, in the **Updates** card, switch off **Check for updates when this tab opens**. The Pi then contacts GitHub only when you tap a button.

**Without internet:** everything works except checking for and installing updates.

**What GitHub and the package servers can see:** like any website you visit, they can see your home's internet address and the time of each request. Their own privacy policies apply: GitHub, Raspberry Pi and the Python Package Index each publish one on their websites.

## On your home network

- **The remote has no password.** Anyone on your Wi-Fi can open it at `http://piano.local` and play, change settings, add or delete songs. It isn't reachable from the internet unless you set up your router to allow it. Don't do that.
- **The Pi announces its name** (`piano.local`) on your home network, so phones and computers can find it. This stays inside your network.
- **The Pi accepts logins** (ssh) from your network with the username and password you chose at setup, so pick a good password.

## Not this program

These come from Raspberry Pi's own software, not from Player Piano Remote:

- **Raspberry Pi Imager**, the app that writes the memory card, sends Raspberry Pi anonymous usage statistics by default: which system you wrote and your computer's type. You can switch this off in Imager's app options: turn off **Enable anonymous statistics (telemetry)**.
- **Raspberry Pi OS** sets the Pi's clock from internet time servers, and it can download system updates if you run them.

## Checking for yourself

The program is open source, so all of this can be checked in the code. Every internet connection it makes goes through `git` in `piano/server.py` and `auto-update.sh`, and through the package installs in `install.sh`.
