#!/usr/bin/env python3
"""Exports or renders a saved room without the phone:  python3 bridge/render.py --room demo_room --what image"""
import argparse
import logging
import os
import sys

from renders import Renderer
from rooms import RoomSpace
from storage import DATA


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--data', default=DATA)
    p.add_argument('--room', help='id of the room; without it the known rooms are listed')
    p.add_argument('--what', choices=('blend', 'image', 'video'), default='image')
    p.add_argument('--samples', type=int, default=96, help='quality of an image')
    a = p.parse_args()
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname).1s %(message)s')
    rooms = os.path.join(a.data, 'rooms')
    names = sorted(os.listdir(rooms)) if os.path.isdir(rooms) else []
    if a.room not in names:
        print('Rooms: ' + (', '.join(names) or 'none yet, open one on the phone while the bridge runs'))
        return 1
    space = RoomSpace.load(os.path.join(rooms, a.room))
    if space is None:
        print('Open this room on the phone once while the bridge runs, its geometry is still missing here.')
        return 1
    r = Renderer('renders')
    error = r.start(space, a.what, samples=a.samples)
    if error:
        print(error)
        return 1
    r.thread.join()
    print(r.job['text'])
    return 0 if r.job['state'] == 'done' else 1


if __name__ == '__main__':
    sys.exit(main())
