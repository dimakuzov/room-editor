# Room Editor

A clean, editable 3D model of your real room, which you change by words in a chat with your AI assistant.

Scan the room with your phone, for example with the app Polycam, and export it as GLB. Give the file to your assistant. It makes a clean model with walls, doors, windows and every piece of furniture as its own item, asks you about everything that a scan cannot tell, and shows it in a 3D viewer in your browser. Then say what you want: "Replace the sofa with a smaller one in green", "Move this wall unit 30 centimetres to the left", "What would a light oak floor look like?"

Three skills, which work together, and one for Gaussian splats:

| Skill | What it does | Works with |
|---|---|---|
| `room-from-glb` | Scan to model: measures, draws, builds `room.glb` and `room.blend`, makes all changes, and draws a plan with dimensions as PDF | every assistant that can run Python on your computer |
| `room-viewer` | The 3D viewer in your browser: orbit, top, walk, lens and height, hide, select, save views, render | the same |
| `room-photoreal` | A photorealistic picture of a view | ChatGPT and Codex only, they can generate images |
| `model-from-splat` | A Gaussian splat (3DGS) to polygons: asks what the object is and in what condition, rebuilds walls as clean planes, takes furniture and ornament from the scan, writes `.blend` and `.glb` | every assistant that can run Python on a computer with an NVIDIA graphics card |

## Start

**With a skill from a marketplace:** ask your assistant, for example "Make a clean model of my room", and give it the scan.

**From GitHub:** clone or download this project, open the folder in Codex (also in the ChatGPT app) or Claude Code and write "Set everything up".

You type nothing in a terminal. The assistant asks before it installs something.

## What it needs

- A computer with Python 3.9 or newer. Developed for the Mac.
- **Blender** 4.0 or newer, free, the main tool: it keeps every room as a `.blend` and makes exact pictures. The assistant installs it if you agree.
- numpy and Pillow, two Python packages, in a folder of their own.
- For the viewer the library three.js. The viewer downloads its public npm package once, in a fixed version, and compares the checksum. npm itself is not needed.

`model-from-splat` needs more: Windows or Linux, an NVIDIA graphics card, and about 6 GB for PyTorch, gsplat and Open3D, which go into a folder of their own. Its models do not open in `room-viewer` yet, only in Blender.

There is no server of ours, no account and no key.

## Your data

Everything stays in one folder on your computer. In a clone it is `data`, which git ignores:

    models/<room>/    room.json     the model: outline, openings, colors, every thing with its parts. This is what counts
                      room.glb, room.blend, plan.pdf, pictures/, renders/     made from it
                      aligned.npz, measured.json    the measured scan
    viewer/           the viewer, written anew every time it is opened; libraries/ stays; state/ has selection and saved views; viewer.log
    python/           numpy and Pillow

The viewer can be reached only from this computer, and its page loads nothing from the internet. What you write in the chat, and the pictures and room data that the assistant looks at, go to the company of that assistant.

## What to expect

A scan alone cannot tell a wall from a built-in wardrobe, and glass, mirrors and curtains confuse it. So the assistant shows you what it has found and asks. Scans of phones with LiDAR are usually right within 1 to 2 %; measure on site before you order or build. The plan says so as well: wall thickness and the way doors open are not in a scan. Furniture becomes simple shapes of the right size, not a copy of the original.

## Add-on

There is an optional iPhone app that scans a room and shows its model over the real one. It is a separate project with its own setup; ask the author for an invitation. Nothing here needs it.

## For developers

    skills/           what an assistant reads and runs. The Python files in it are made, do not edit them
    dev/roomlib.py, dev/planlib.py, dev/splatlib.py, dev/scripts/, dev/viewer/     their sources
    dev/make_scripts.py     makes them: every script gets what it needs, because an assistant runs each one alone from a temporary file
    dev/tests/        tests of the finished scripts

    python3 dev/make_scripts.py            # after every change; --check only compares
    python3 dev/tests/test_scripts.py      # needs numpy and Pillow; Blender for one test
    python3 dev/tests/test_plan.py         # the PDF; pdftotext of poppler reads it back
    python3 dev/tests/test_viewer.py       # needs playwright with Chromium for the page, and Blender for the picture
    python3 dev/tests/test_blender_setup.py
    python3 dev/tests/test_splat.py        # model-from-splat on an artificial room; needs torch, open3d, scipy, Blender; no graphics card

A script must stay below 20,000 bytes. The viewer is made of small files with one purpose each: `index.html`, `viewer.js` (lists, selection, views), `scene.js` (camera, light), `model.js` (the GLB), `server.py`, `rooms.py`, `render_view.py`. A skill that extends the viewer can carry its own copy of those that it changes. Raise `API` in `server.py` and `open_viewer.py` when page and server no longer fit an older counterpart.

## License

MIT, see [LICENSE](LICENSE): free to use, also commercially, as long as the copyright notice stays. three.js, which the viewer downloads, is MIT too.
