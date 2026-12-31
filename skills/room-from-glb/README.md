# room-from-glb

A skill for AI assistants with code execution. Send a phone scan of a room as GLB, for example from Polycam, and get a clean model that can be edited by words: walls, doors, windows, and every piece of furniture on its own, as GLB and .blend.

**Claude:** pack the folder itself as a ZIP (`zip -r room-from-glb.zip room-from-glb`) and add it at https://claude.ai/customize/skills. Code execution must be on. Then send the scan and write "Make a clean model of my room".

**Other assistants with Python:** give them this folder and the scan, and ask them to read `SKILL.md` first.

It asks you to confirm walls, doors and furniture, because a scan alone cannot tell a wall from a built-in wardrobe.

Needs Python 3.9+, numpy and Pillow (`python3 scripts/prepare.py <folder>` installs both into a folder of their own); Blender 4 or newer, or the package `bpy`, only for the .blend.

    python3 tests/test_skill.py        # invented rooms, no scan needed
