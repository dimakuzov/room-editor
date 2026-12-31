# Room Viewer

A clean, editable 3D model of your real room, which you change by words. There are two ways to it, and you can use both:

- **In a chat with your own scan.** Scan the room with the app Polycam, export it as GLB and give the file to your assistant, Claude or ChatGPT. It makes a clean model with walls, doors, windows and every piece of furniture on its own, as GLB and Blender file, and changes it as you ask. Nothing but Blender and Python is needed.
- **With the iPhone app, optional.** "Magic glass": the iPhone scans the room itself, shows the model exactly over the real one, and you furnish it by voice while you stand in it. Claude or ChatGPT answers through a program on your Mac, the bridge. For an iPhone with LiDAR.

A GLB, for example from Polycam, cannot be brought into the app yet.

**Start with an assistant:** download or clone the project, open it in Codex (also in the ChatGPT app) or Claude Code and write "Set everything up". It follows [AGENTS.md](AGENTS.md): first it installs Blender and what Python needs, then it asks which of the two ways you want. The app and everything for it come only if you choose it. It asks before it installs something, and you type nothing in a terminal.

- `bridge/` – the program for your Mac (Python 3.9+). It installs what it needs into `data/` by itself. `bridge/fonts` has the free font DejaVu for the plans, with its license
- `relay/` – the connection between phone and Mac over the internet. One is already running for this project; you can run your own
- `tools/` – the matching algorithm in Python for offline debugging, with tests, and the demo room generator
- `demo_room/` – the invented demo room of the app, for Blender and the tests
- `skills/room-from-glb/` – a skill that works on its own, without app and bridge: an assistant turns a phone scan (GLB) into a clean room model in an ordinary chat
- `skills/room-photoreal/` – photorealistic pictures of a room frame, ChatGPT and Codex only
- `data/` – everything of yours, see below. Not in git

## 1. The app

You need an iPhone or iPad with LiDAR and iOS 17 or newer. The app comes through TestFlight, with an invitation of the author. Then open it and choose a room from the list or tap **New room**.

Always update the app and the bridge together.

### The first screen

The app connects to the computer first, see section 2. The line at the top of this screen and of the list of rooms shows whether the computer is connected and who answers there, ChatGPT or Claude. If it does not answer, the screen says why and goes on by itself as soon as it does; **Pair again or use another computer** opens the QR scanner. If the connection is lost inside a room, you stay there.

Without the computer there are two things: **Saved pictures and plans** shows the renders and plans of your rooms, to look at and share. The app loads each finished one from the computer and keeps it until you delete it, which needs the connection. **Try the demo room** opens the demo without voice commands.

### A new room

Give it a name, walk slowly along all walls and look at the furniture from several sides, then tap **Finish**. RoomPlan measures walls, doors, windows and furniture on the phone, without the computer. Walls need not be at right angles. If the walls do not close, the app says what is missing instead of saving a wrong room.

- Furniture becomes simple models of the measured size: beds, sofas, chairs, tables, storage, appliances, bathroom fixtures, TVs. RoomPlan does not report lamps, plants or decoration.
- Furniture, walls and floor get their dominant colour from the camera. If the colour is unclear the model stays neutral.
- If the computer is connected, the app then asks whether the photos of the scan, at most 24, may be sent to the assistant you use, Claude or ChatGPT; it names the one. The assistant finds out the true colours without sun and shadow, the materials, pieces that can be used as texture, and radiators, pipes and air conditioners, which RoomPlan does not report. The computer measures them with the LiDAR depth. This takes some minutes and uses your plan. Without it the room keeps the colours measured by the phone; you can also decide later.
- Radiators and the like cannot be dragged, but you can remove them, or ask for others: "Replace the radiator with a flat black one".
- The windows show what is really outside, cut out of the photos of the scan. **More** changes the light there; a render with Blender takes over both. Rooms without photos get plain windows, and so does the demo room.
- Swipe a room in the list to rename it, or to delete one that you scanned.

### Seeing a room

1. Open the room. The scan starts by itself: sweep slowly along the walls. Include the ceiling, two adjacent walls and the door or the window.
2. The room appears as soon as its rotation is clear. Keep looking around: the position gets more exact until the message at the top disappears. If it does not appear or stands wrong, **Reset** starts again from nothing.

The switch at the bottom left changes between talking and tools. **Tools** has **Photo** and **Video**, which record the view without buttons and save it to Photos, **Render**, **Realign** to scan again when the model has shifted, and **Reset** to start again from nothing. **More** opens transparency, the light outside (day, evening or night), manual correction, other options and the log.

## 2. The computer

This section is only for the app. Install the app first, then tell your assistant that you want to use it: it sets everything up and runs it. A page in the browser takes the sign-in with ChatGPT, and another page shows the QR code for the app.

After that the bridge runs in the background, without a window, and starts when you log in to the Mac. The Mac must be on and awake with the lid open; on mains power the bridge keeps it awake. If something is wrong or you need something, ask your assistant: "Is Room Viewer running?", "Show the QR code of Room Viewer", "Use Claude in the app", "Stop Room Viewer", "Do not start it by itself any more".

What it needs, and how to do it by hand:

1. **Python 3.9+**: `xcode-select --install`, unless Xcode is there.
2. **Blender** 4.0 or newer: `bash bridge/install_blender.sh`, or from https://www.blender.org/download into Applications.
3. The assistant for the app, one of these or both:
   - **Codex**, with a ChatGPT login: `bridge/start_bridge.command --setup --assistant codex` downloads it from OpenAI into `data/codex` if there is none, or if yours does not fit. `bridge/service.sh limits` shows its limits, `--setup --assistant codex --accept-limits` accepts them. The sign-in is one of its own, also if you use Codex already.
   - **Claude Code**, with a Claude subscription: `curl -fsSL https://claude.ai/install.sh | bash`, then `claude auth login`. Version 2.1.259 or newer (`claude update`).
4. `bridge/service.sh start`, then `bridge/service.sh status`. `bridge/service.sh` alone lists all commands.

The folder of the project must not lie in Desktop, Documents, Downloads, iCloud or on an external disk: there macOS does not let programs in the background read. `start` says so. If you move the folder, start it again from the new place. After an update the bridge notices the new files and starts again by itself when nothing is running.

**The QR code** opens by itself while no iPhone is connected, and changes in time. It works once. A new installation of the app on the same iPhone usually finds its connection by itself; for another iPhone ask for the QR code.

**The connection.** Nothing is needed for it: phone and computer meet at the relay of this project, which sees only encrypted messages. If you prefer your own, see [relay/README.md](relay/README.md). **Tailscale** (https://tailscale.com/download) is only for section 5, and is started only when a chat is connected. It can also replace the relay, see below. A phone that was paired through Tailscale earlier gets a QR code for the relay.

If both assistants are installed, the one chosen last answers. The app shows who it is. Both know what was asked before; the choice is kept in `data/settings.json`.

### In a window, for developers

`bridge/service.sh stop`, then `bridge/start_bridge.command` runs the bridge in this Terminal window and shows its log. Closing the window ends it. `--relay ADDRESS` (or `off`, or `default` for the one of this project) and `--tailscale on` (or `off`) change the ways; the bridge remembers them, also for the background. With `--relay off` Tailscale first prints a link where you allow Funnel, then the page shows an address and a 6-digit code: in the app tap **Connect with an address instead**. A new address can need up to 10 minutes before it works.

Keys in the window: `p` pair another phone, `n` new conversation, `a` other assistant, `q` quit. For the room opened last: `b` Blender file, `i` rendered image, `v` rendered video. For chats: `c` connect, `x` disconnect all.

## 3. Talking

Point the phone at the place you mean, hold **Hold to talk**, speak, release. The button beside it chooses the language you speak: English, Russian, German, French, Spanish, Italian, Portuguese, Turkish, Chinese, Arabic or Hebrew, as far as your iPhone can recognise them. The assistant answers in the same language; the buttons of the app stay English.

- "Add a white shelf here, 110 by 26 centimetres"
- "Put a grey double bed against this wall"
- "Paint this wall sage green", "Make the floor light oak", "Restore the original floor"
- "Add a white classic cornice", "Make the baseboard 10 centimetres high"
- "Make the door a dark panelled one"
- "Make the shelf longer", "Remove the bed"
- "Hang white curtains at the window", "Close the curtains"

Drag furniture with one finger, hold it to remove it. Things on a wall stay on their wall and off doors and windows; things on the floor stay on the floor. The assistant knows the new place.

**Showing it something.** The camera button beside **Hold to talk** takes a picture of what the camera sees. Then say what is there or what is wrong: "There is a door here, add it". You can also just say "Look, the window is different"; then the assistant asks the iPhone for the picture itself. It gets only the real room; if it needs to, it lets Blender draw the model from the same place and compares. Before the first one the app asks whether pictures may go to the assistant, and names it.

**Correcting the room itself.** Walls, doors, windows, passages, partitions and the height can be changed too: "The door is missing here", "Move this wall 30 centimetres outwards", "The window is lower, look". Furniture on a moved wall goes with it, and what no longer fits is pushed aside. "Undo that" takes back the last change, "Restore the scanned room" all changes of walls and openings. The demo room was modelled by hand: only its openings can be changed, and it is then drawn in plain colours. A new window has no picture of the outside.

The assistant has no internet here: sizes of products you only name are its estimate.

Everything is saved automatically on the phone and on the computer, separately for each room. Tap the last answer to read the whole conversation.

## 4. Blender

**Render** in the app opens the photo mode: the whole screen shows what will be in the picture. **Make render** freezes it; then **Render** starts, or you hold the button below it, say how the picture shall look, and it starts when you release. The progress is shown on the frozen picture; you can close it and go on, and look again with **Render**. You can also ask for a render by voice: the photo mode opens with your wishes, you aim and press the button yourself. The list at the top right has all renders, the plan and the Blender file.

Who makes the picture depends on the assistant:

- **ChatGPT** turns what the screen shows into a photorealistic picture with its own image generation. It is an illustration: details can differ from the model. A picture takes some minutes and uses up your plan 3 to 5 times faster than a command. Blender is not needed for it. Wishes change light and mood and add small things; they win over the light chosen under **More**. Furniture stays where it is: change that by voice in the room.
- With **Claude**, Blender renders the picture, or a 5-second video, in 1080p. It cannot follow wishes; the light chosen under **More** counts. The same happens if your version of Codex cannot make pictures; the log says why.

A Blender file can be made with both. The button Render is hidden while the computer is not connected. After installing Blender its buttons appear within about a minute, without a restart. Blender uses the graphics card, on a Mac through Metal; the first render prepares it, which can take some minutes. If the card fails it tries again on the processor, which is much slower. The log says what was used. The work runs in the background.

**Plan and wall views, PDF**, in the list of the photo mode, works with every assistant and without Blender. The bridge draws it to scale from the numbers of the room, on A3 sheets: the floor plan at 1:25 to 1:200 with chains of dimensions, area and a numbered list of the objects, and sections with the elevations of all walls at 1:50 or smaller, with heights, sills and everything that hangs there. Dimensions come from the phone scan and can be off by some centimetres, so check them on site. Wall thickness and the way doors open are not measured: walls are drawn 150 mm thick by convention, and the sheets say so. In a chat, ask for a plan.

The finished picture or plan is shown in the app, with all earlier ones of the room. You can save pictures to Photos, share everything, also to Files, or delete it: that deletes it on the iPhone and the file in `data/rooms/<room>/renders` for good, together with the Blender file it was made from. Without the phone:

    python3 bridge/render.py                                  # lists the rooms
    python3 bridge/render.py --room demo_room --what image    # or blend, video

Without being asked, the bridge also keeps `data/rooms/<room>/room.blend` up to date about 20 seconds after the last change: the empty room and every thing as its own collection that you can switch on and off. If you save your own changes into this file, the next build keeps your version as `room_edited_….blend`. Changes made in Blender do not come back into the app.

A room is known to the computer after the phone has opened it once while connected.

### The 3D viewer

While the bridge runs, http://127.0.0.1:8766/ shows all your rooms in any browser of this computer, also in the built-in one of the ChatGPT app, and models made in a chat (`data/models`). It works offline. Turn, look from the top or walk through; lens, height, frame and projection as with a camera; save views; hide walls, ceiling and things; click things to select them, then the chat in this folder knows what "this one" is. Changes from the iPhone or a chat appear by themselves after some seconds; for that Blender must be installed. Nothing can be edited here.

**Render** makes a picture of exactly this view: "Blender" on this computer, into the gallery of the room, "Photorealistic (AI)" by the assistant in your chat, from the view, the names and sizes of what is in it and your wishes.

Only for models and without the app: `bridge/start_bridge.command --viewer`.

## 5. Working in a chat

An assistant that works in this folder, such as Claude Code or Codex, needs no connection: it uses `bridge/service.sh tool`, see `AGENTS.md`. You can also change your rooms in a normal conversation in Claude, on any device, while the app is closed. The bridge must be running, with Tailscale: the relay is only for the app. The changes are in the app when you open the room again, and both sides know what was asked on the other one.

**Claude** (every plan; the Free plan allows one custom connector):

1. Ask your assistant to connect a chat, or run `bridge/service.sh chat`. It starts Tailscale if necessary. A page opens with the connector address, which ends with `/mcp`, and a code for 10 minutes.
2. Open https://claude.ai/customize/connectors, choose **+ Add → Add custom connector**, paste the address and continue. Keep the suggested sign-in method, OAuth, and add it.
3. Choose **Connect**. On the page of your computer type the code and press **Connect**.
4. In a conversation write for example "Look at my living room in Room Viewer and replace the table with a round one".

In a Team or Enterprise organisation an owner has to add the connector first.

**ChatGPT desktop app / Codex:**

1. In the app open **Settings → MCP servers → Add server**, choose **Streamable HTTP**, paste the same address, save and restart. In a terminal instead: `codex mcp add room --url https://your-mac.your-net.ts.net/mcp`.
2. `bridge/service.sh chat` opens the page with a code. In the app choose **Authenticate**, in a terminal run `codex mcp login room`, and type the code into the page that opens.

Signing in and listing all tools were tested with Codex CLI 0.180. For the web version of ChatGPT see its own settings; whether your plan may add custom servers there is up to OpenAI, and it was not tested.

The assistant can list and read rooms, change them, undo the last five changes, draw a plan as PDF and, with Blender, make a small preview picture. It cannot do anything else on the computer. If you change the same object by hand or by voice in the meantime, your change is kept and the assistant has to read the room again.

`bridge/service.sh chat-off` disconnects all chats at once. Then Tailscale is not started any more.

## Your data

Everything is in the folder `data` of this project, on your computer only and ignored by git:

    data/rooms/<room>/    room.json       the room as it was scanned
                          objects.json    every object with name, product, size, place and parts; coverings, trims, doors;
                                          changed walls and openings under "room:geometry"
                          history.json    what was asked and answered
                          room.blend, textures/, renders/, views/ (outside of the windows, for Blender)
    data/models/          models made in a chat from your own scans
    data/python/          Python packages for these
    data/venv/            Python packages for the relay
    data/codex/           the program Codex, if the bridge has installed it
    data/version          the version of this project for which the computer was set up
    data/view/            the 3D viewer: selection, saved views, the last view for a picture
    data/events.json      when the iPhone was connected that a room was changed and that a render is finished, for one line in your chat. No spoken text
    data/control*/        what bridge/service.sh asks the bridge, and the pages with the codes
    data/state/           keys, pairing, chat sign-ins, Claude sessions, the sign-in of Codex
    data/settings.json    the chosen assistant, your own relay if you have one
    data/bridge.log

`objects.json` is what counts, `room.blend` is built from it. Rooms deleted on the phone are moved to `data/deleted`. At the first start everything from the older place, `~/RoomViewerBridge`, is copied; the old folder stays as it was. Never publish `data/state`. For an update give the new archive to your assistant and say "Update": it is put into the same folder, and `data` and `LocalRooms` stay (`AGENTS.md`, "Versions and updates").

## Security

- The code works once, for 5 minutes and 5 attempts. It binds a key that lives in the Secure Enclave of that iPhone. Pairing another phone replaces it.
- Through the relay everything is encrypted between iPhone and computer (Noise protocol, NNpsk0 with X25519 and ChaCha20-Poly1305, from Apple's CryptoKit and the Python package `cryptography`). The relay, by default the one of this project's author, sees only when, from which internet address and how much is sent. The QR code has a channel and a key of its own; pairing replaces both, so a photo of the code is worthless afterwards. Until then keep it to yourself. The key is in the Keychain of the iPhone and in `data/state/relay.json`.
- The relay passes on only requests of the app. The chat connector is not reachable there.
- Every request is signed and cannot be replayed. Anything else is rejected before it reaches the assistant.
- Chats use their own access (OAuth 2.1 with PKCE). Nobody gets it without the code from the page on your computer: 10 minutes, 5 attempts, works once. Only Claude, ChatGPT and local programs can be connected. Access tokens are valid for an hour and are stored only as hashes. They do not open the phone's part of the bridge, and the phone's key does not open the chat's part.
- Photos of a new room leave the phone only after you agree. They go to your computer and from there to Claude (Anthropic) or ChatGPT (OpenAI). The app names the one, and the bridge refuses the photos if the assistant was changed after you agreed. A separate run sees only them and can return one file. They are deleted from the phone after sending and from the computer after the run, unless you choose to keep a copy in `data/rooms/<room>/photos`. No session of this run is saved.
- Pictures of the camera go to your computer and from there to Claude (Anthropic) or ChatGPT (OpenAI) only after you have agreed once for that assistant, and only when you take one or when the assistant asks for one because of your command. Each time it is one clean picture of the camera, without the model, and the position and settings of the camera. If the assistant wants to compare, Blender on your computer draws the model from the same camera and that picture goes to it too. The app shows that it sends the picture, the log has the sizes but never the pictures. They are deleted from the computer after the answer, and no session of this run is saved.
- Pictures of the view through the windows are cut out of the scan photos on the iPhone. They stay there until you delete the room, also if you do not send the photos. They go to your computer when you render with Blender, and to no assistant by themselves.
- **Render** with ChatGPT sends to OpenAI what the screen shows at that moment, including the real room around the model and the view in the windows, and a text with the names, sizes and places of the objects, and the wishes you have spoken for this picture. That run gets nothing else.
- The 3D viewer has a port of its own that only this computer can reach; neither the iPhone and the relay nor Tailscale lead to it. Other websites in your browser can neither read it nor press anything there, it gives out only its own page and models, and it loads nothing from the internet. Every program that runs on this computer can open it.
- What you ask in a chat, and the room data the assistant reads, goes to the company of that chat.
- Room data from the phone is checked strictly before it is stored. Blender runs a fixed script of this project; the assistant cannot start or change it.
- Claude runs with your subscription login, without a shell, web access, MCP servers or your personal Claude settings. It can read one directory, `data/work/voice`, and write one file in it. API keys in your environment are not passed on.
- ChatGPT gets no files at all: photos are attached to the request, and the bridge writes the file with the answer. Codex runs with your ChatGPT login, without web access, connections, saved sessions or your personal Codex settings. API keys are not passed on.
- What Codex cannot guarantee as well as Claude Code: it has no switch that removes all tools from the model. Most are switched off. A few calls, such as opening a picture, are still carried out, and only the sandbox of Codex keeps your files closed. So the bridge tries to read, write and start things at every start and refuses Codex if anything works or if it offers an unknown tool. An answer after the use of a tool is thrown away. Image generation is on only in the run for the button Render, with the tool starter it needs; the bridge tests at every start that it cannot read or send a file either. If it refuses the version that you have, it offers to download the tested one, whose checksum is part of this project.
- `python3 bridge/tests/test_real_cli.py` and `python3 bridge/tests/test_codex.py` check these limits against your installed Claude Code and Codex, without using your account.
- Speech is recognised by Apple; depending on the language and the iPhone the audio may be sent to Apple.

## When something goes wrong

- **App:** Tools → More → Share log, or Files → On My iPhone → Room Viewer. `logs/*.log` has everything the app did, `scan_*` has the captured room.
- **Computer:** `bridge/service.sh status` and `data/bridge.log`.
- **Placement:** `python3 tools/matcher.py demo_room/room.json match_input.json` repeats the calculation on a computer.

Log tags: `height`, `cand` (possible positions), `eval … failed:` (what is still open), `place`, `bridge`, `speech`, `command`, `objects`. In the bridge log: `CONNECTOR` (sign-in and calls of a chat), `CHAT APPLIED`, `PICTURE` (Render with ChatGPT), `RENDER` (Blender), `PLAN`, `GALLERY`, `SCAN` (photos sent, what the assistant decided for every item, why something was refused, time and tokens), `ASSISTANT` (who answers and why), `CODEX INSTALL`, `CODEX CHECK` (what Codex offered and refused), `READY`, `WAITING` (what is missing before it can start), `PAIRING` (the page with the QR code), `SIGN-IN`, `CONTROL` (bridge/service.sh), `UPDATE`, `VIEWER` (3D viewer: models written, selection, renders, refused requests), `FRAME` (pictures of the camera: when, size, to whom), `MODEL VIEW` (the model from the same camera, drawn by Blender: time and size, or why not), `ROOM CHANGED` (walls and openings), `EVENT`, `TAILSCALE`, `CONNECTION` and `RELAY` (connected, lost, pairing, large transfers). In the log of the app: `relay`, `pair`, `render` and `window` (which photo gave the view outside).

## Tests

    python3 bridge/tests/test_bridge.py
    python3 bridge/tests/test_real_cli.py    # needs Claude Code
    python3 bridge/tests/test_codex.py       # partly needs Codex
    python3 bridge/tests/test_relay.py       # partly needs Node.js and `npm install` in relay/
    python3 bridge/tests/test_rooms.py
    python3 bridge/tests/test_connector.py
    python3 bridge/tests/test_scans.py
    python3 bridge/tests/test_structure.py   # walls and openings, pictures of the camera, events
    python3 bridge/tests/test_service.py     # the bridge in the background, with a stand-in for launchctl
    python3 bridge/tests/test_setup.py       # installing Codex and Blender, with stand-ins
    python3 bridge/tests/test_plan.py
    python3 bridge/tests/test_viewer.py      # server; the page needs playwright with Chromium, and Blender
    python3 bridge/tests/test_blender.py     # needs Blender; RV_BLENDER=/path if it is not in Applications
    python3 tools/test_matcher.py 100
    python3 skills/room-from-glb/tests/test_skill.py      # needs numpy and Pillow

## Versions and the archive for users

The version is the git commit. Every commit message ends with a line `Action: ...` that says what a computer with the version before has to do, or `Action: none`; the rules are in `AGENTS.md`, "Changing the code".

    python3 tools/make_archive.py            # dist/room_viewer-<date>-<commit>.zip with the whole history

It takes the last commit from a fresh clone, never the files of this folder, checks the archive and prints what is in it. Everybody who has the archive sees all commits and the names of their authors.

## The demo room

The repository ships an invented demo room. `tools/make_demo_room.py` (Blender) rebuilds its model from `demo_room/room.json`.

A Polycam file cannot be imported into the app. In an ordinary chat the skill `skills/room-from-glb` turns it into a clean model as GLB and .blend.

`tools/matcher.py` repeats the thresholds of the app for matching. The app has the same math as `bridge/geometry.py`.

## Another language model

`bridge/model_claude.py` and `bridge/model_codex.py` are the only files that know about Claude Code and Codex. Write a subclass of `Model` (`bridge/model.py`) and add it to `ASSISTANTS` in `bridge/assistants.py`.

## License

MIT, see [LICENSE](LICENSE): free to use, also commercially, as long as the copyright notice stays. three.js (`viewer/vendor/three`) and the DejaVu font (`bridge/fonts`) keep their own licenses.
