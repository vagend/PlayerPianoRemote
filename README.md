# Player Piano Remote

![Player Piano Remote on three phones: the Library, Now playing and the queue](docs/hero.png)

A remote for your player piano. A Raspberry Pi by the piano stores your MIDI songs and plays them on the piano. Any phone, tablet or computer on your Wi-Fi is the remote, in its web browser: nothing to install.

**Phone or computer** → Wi-Fi → **Raspberry Pi** by the piano → USB MIDI cable → **the piano's MIDI IN**

- **Library:** search by title, composer or album; genres from your folder names; favorites, recently played, "don't like"; filters for piano-only or band songs and for slow, medium or fast songs.
- **Playing:** shuffle, repeat, a queue you can drag, swipe and undo, playlists.
- **Volume:** how hard the keys are struck, quiet mode (squeezes every note between a softest and a loudest strike, on a schedule if you like), soft pedal.
- **Pianos with speakers** (like a Yamaha Disklavier with an XG sound module): the piano part plays on the keys, the band and orchestra parts through the speakers, with their own volume.
- **Yamaha floppy songs** (`.FIL`, E-SEQ format) are converted to MIDI by themselves.
- **Adding songs:** song files from a phone, or whole folders from a computer.
- **Updates:** a button in the remote gets the newest version from this repository.

It was built for, and tested on, one piano: a **Yamaha Disklavier grand with the DKC100XG control unit**, with a Raspberry Pi Zero W. It should work with any piano or keyboard that has a 5-pin **MIDI IN**, but other pianos haven't been tried. Issues and fixes are welcome.

**No songs are included.** You add your own (see "Adding songs").

**Privacy:** playing never uses the internet, and nothing about your songs or what you play leaves the Pi. It goes online only to set itself up and for updates. [PRIVACY.md](PRIVACY.md) lists exactly when, why and how.

## Screenshots

<table>
<tr>
<td align="center"><img src="docs/now.png" width="230" alt="Now playing"><br><b>Now playing</b><br>Controls, and what plays next</td>
<td align="center"><img src="docs/queue.png" width="230" alt="Queue"><br><b>Queue</b><br>Drag to reorder, swipe to remove</td>
<td align="center"><img src="docs/library.png" width="230" alt="Library"><br><b>Library</b><br>Search, genres and filters</td>
</tr>
<tr>
<td align="center"><img src="docs/playlists.png" width="230" alt="Playlists"><br><b>Playlists</b><br>Favorites, recent, your own lists</td>
<td align="center"><img src="docs/piano.png" width="230" alt="Piano settings"><br><b>Piano</b><br>Volume, quiet mode, connection</td>
<td align="center"><img src="docs/now-ivory.png" width="230" alt="Now playing in the light Ivory theme"><br><b>Color themes</b><br>Dark walnut, light ivory and more</td>
</tr>
</table>

On a computer, the same remote fits the wider window and adds **Add a folder of songs**:

<img src="docs/computer.png" alt="The Library in a computer's browser" width="800">

<sub>Screenshots use a demo library of public-domain pieces.</sub>

---

## What you need

| | |
|---|---|
| **Raspberry Pi Zero W or Zero 2 W** with its power supply | Any other Raspberry Pi works too. |
| **microSD card**, 8 GB or larger | |
| **USB MIDI cable** | Tested: CME U2MIDI Pro. A brand-name cable is more dependable than the cheapest ones. Plug its **OUT** plug into the piano's MIDI IN. |
| **Micro-USB OTG adapter** (micro-USB male to USB-A female) | Only for a Pi Zero, whose ports are micro-USB. |
| A computer with an SD card slot or reader | Windows or Mac. |
| Your Wi-Fi name and password | A Pi Zero W only works on 2.4 GHz Wi-Fi. |

**Bluetooth instead of a cable:** a Bluetooth MIDI adapter in the piano's MIDI IN (such as a CME WIDI) also works; the remote can find and pair it. But Bluetooth can drop messages, which shows up as notes that don't stop; on the tested piano a cable fixed that completely. Use a cable if the Pi can sit near the piano.

Plan on about 45 minutes. Most of it is waiting.

---

## 1. Put Raspberry Pi OS on the card (15 minutes)

1. On the computer, install **Raspberry Pi Imager** from **raspberrypi.com/software**, and put the microSD card in.
2. Open Imager and fill in each tab:
   - **Device:** your Pi (the Zero W is listed as "Raspberry Pi Zero").
   - **OS:** **Raspberry Pi OS Lite (32-bit)**, under "Raspberry Pi OS (other)". Lite has no desktop, which the piano doesn't need. The Zero W can't run 64-bit.
   - **Storage:** your microSD card. Imager erases whatever you pick, so check the size.
   - **Customisation:**
     - **Hostname:** `piano` (the remote's address becomes `piano.local`).
     - **Localisation:** your time zone. Quiet mode's schedule uses it.
     - **User:** username `piano` and a password. Write the password down.
     - **Wi-Fi:** your Wi-Fi name and password.
     - **Remote access:** turn on **Enable SSH** with password authentication.
3. **Write**, and wait for it to finish writing and verifying (about 10 minutes).

## 2. Start the Pi and install (20 minutes)

1. Put the card in the Pi and plug in the power. Wait **5 minutes** for its first start.
2. On the computer, open **Command Prompt** (Windows: Start menu, type `cmd`) or **Terminal** (Mac), and type:
   ```
   ssh piano@piano.local
   ```
   Answer `yes` the first time, then type the password (nothing shows while you type). You're in when you see `piano@piano:~ $`.
   If it says "Could not resolve hostname", wait 2 more minutes and try again, or find the device named `piano` in your router's app and use its number: `ssh piano@192.168.x.x`.
3. Copy and paste these lines, then press Enter:
   ```
   sudo apt-get install -y git
   git clone https://github.com/vagend/PlayerPianoRemote.git
   sudo bash PlayerPianoRemote/install.sh
   ```
   On a Pi Zero W this takes 10 to 20 minutes. It ends with:
   ```
   Piano Remote is running.
   On a phone, tablet or computer (same Wi-Fi), open:   http://piano.local
   ```
   If it stops with "Couldn't install the MIDI libraries", check the Pi is online and run the last line again.
4. Type `exit`. You won't need the command line again.

## 3. Connect the piano (5 minutes)

1. Plug the OTG adapter into the Pi's micro-USB port marked **USB** (on a Pi Zero, the middle one, not PWR), and the MIDI cable into the adapter.
2. Plug the cable's **OUT** plug into the piano's **MIDI IN**. Leave its other plug unplugged. Turn the piano on.
3. On a phone, tablet or computer, open **http://piano.local** and tap **Piano** at the bottom. The dot at the top turns green and names the cable.
4. Tap **Play a test scale**. The piano plays a C major scale up and down.
   - **Silent?** Swap the cable's two plugs. Still silent: change **Piano's MIDI channel** (most player pianos listen on 1; some on 2 or 3).
   - **With a Bluetooth adapter instead:** tap **Find Bluetooth MIDI devices**, then **Use this** next to your adapter. Close any phone app using the adapter first: it talks to one device at a time.
5. **With a cable, turn Bluetooth off:** in the same card, switch **Bluetooth** off. The Pi restarts (about 2 minutes), and Wi-Fi gets the Pi's single radio to itself, so the remote responds faster. Switch it back on there to use a Bluetooth adapter.

**On a Yamaha Disklavier:** the control unit decides which MIDI channels play on the keys; the rest play through its speakers. On the DKC100XG it's FUNCTION > MIDI SETUP > MIDI IN: **PIANO PART CH=01** is the setting the remote expects. Leave "DELAY IN (500ms)" on: it keeps the keys and the speakers in step.

## 4. Make it an app on your phone or tablet

- **iPhone or iPad (Safari):** Share button > **Add to Home Screen**.
- **Android (Chrome):** menu ⋮ > **Add to Home screen**.

To set up another phone or tablet: Piano tab > **Use the remote on another phone or tablet** shows the address and a QR code.

## 5. Set the softest key strike (5 minutes)

An acoustic piano makes no sound if a key is struck too softly, and that level differs from piano to piano. Quiet mode and a low Piano volume need to know it. On the Piano tab, under **Soft playing setup**: lower **Softest**, tap **Test soft notes** and listen to the 10 notes. When some stay silent, raise it a step or two until all 10 sound.

---

## Adding songs

The remote plays standard MIDI files (`.mid`, `.midi`, `.kar`) and Yamaha Disklavier floppy songs (`.FIL`), which it converts.

- **From a phone:** Library > **+ Add songs from this phone**, then pick one or more files (on an iPhone, from the Files app: downloads, iCloud Drive, files saved from email).
- **A whole folder from a computer:** open **http://piano.local** in Safari, Chrome, Edge or Firefox, go to **Library** and click **+ Add a folder of songs**. Every song in the folder and its subfolders is copied to the Pi; the originals stay where they are. Leave the page open until it says how many were added. Picking the same folder again adds only what's missing.
- **Genres come from folder names.** A folder called "Jazz" gets a Jazz button; its subfolders are shown as albums. Songs added without a folder are under "Other". Classical composers (Chopin, Debussy and others) go under Classical wherever they are. To group folders differently, edit `piano/genres.json` (it explains itself).
- **Copies are skipped:** a song that's already on the Pi, even under another name, isn't added twice. Songs you delete (song menu > **Delete forever**) are never added again; Piano tab > Songs on the Pi > Deleted songs can restore them.
- **Duplicates:** Piano tab > Songs on the Pi > **Find duplicate songs** compares songs with the same title note by note, and helps you keep one.

**Where to find songs:** your own Disklavier floppies (copied to a computer with a USB floppy drive, if it can read them), free MIDI files of public-domain music (for example from the Mutopia Project), or songs you buy. Many free MIDI files are made for General MIDI sound modules; on a piano with speakers they play the piano part on the keys and the rest through the speakers.

---

## Updating

When this repository has a newer version: Piano tab > **Updates** > **Check again** > **Install update**. Your songs, playlists and settings stay as they are. The remote reloads itself when the update is in.

## When something goes wrong

| Problem | What to do |
|---|---|
| `http://piano.local` doesn't open | Check the phone is on the Wi-Fi, not cellular. Try the Pi's number address from your router's app. Unplug the Pi, wait 10 seconds, plug it in, wait 2 minutes. |
| "Not connected" | Check the cable is in the Pi's **USB** port (not PWR) and the piano's **MIDI IN**, and the piano is on. Then Piano tab > **Reconnect**. |
| Connected, but the piano is silent | Swap the cable's two plugs. Try other channels in **Piano's MIDI channel**. Check the piano's player system is on and accepts outside MIDI. |
| A note keeps sounding | Tap **All notes off** on Now playing. If it happens often over Bluetooth, switch to a cable. |
| A band song plays in the speakers but the keys don't move | That arrangement has no part on the channel the keys follow. Piano tab > **Play every part on the piano keys** puts every part on the keys. |
| Too loud even at the lowest settings | Player pianos have a softest strike they can make. On a Disklavier, also lower the control unit's own VOLUME: it makes the hammers hit softer. |

**The log:** log in as in step 2, then `tail -n 40 ~/piano/log.txt`. Restart the program with `sudo systemctl restart piano-remote`.

## Where things are on the Pi

| What | Where |
|---|---|
| The program | `/opt/piano-remote/` |
| Songs | `/home/piano/piano/songs/` |
| Settings, favorites, playlists, log | `/home/piano/piano/` |
| The copy updates come from | `/home/piano/PlayerPianoRemote/` |

**Moving to another Pi** (for example a Zero W to a Zero 2 W): move the card over. Songs and settings come with it. With Bluetooth, connect the adapter again; with a cable, nothing to do.

---

## How it works

- `piano/server.py`: the web server, settings and the remote's API. `piano/web/index.html` is the whole remote.
- `piano/player.py` reads MIDI files (with `mido`) and plays them with exact timing; `piano/midi_out.py` sends the notes (ALSA through `python-rtmidi`). It changes only the piano part's key strength (volume, quiet mode), scales the other parts for the speakers, and after each song or stop releases every note it started.
- `piano/library.py`: the song list (titles and composers read from inside the files), favorites, playlists and the duplicate finder. `piano/eseq.py` converts Yamaha floppy songs; `piano/import_songs.py` copies songs in and skips copies.
- `piano/bluetooth.py`: finding and pairing Bluetooth MIDI adapters.
- `install.sh` installs everything and sets the program to start by itself; `auto-update.sh` runs when the remote's update button is tapped.
- Diagnostics on the Pi: `python3 /opt/piano-remote/part_test.py WORDS` plays each part of a song alone; `sound_test.py` and `soft_pedal_test.py` test the speakers and the soft pedal.

## License

Copyright 2026 vagend. Free software under the **GNU Affero General Public License v3** (`LICENSE.md`): you can use, change and share it; if you share a changed version, or run one that other people use over a network, share its source under the same license.

Uses `qrcode-generator` by Kazuhiko Arase (MIT license), included in `piano/web/qrcode.js`.
