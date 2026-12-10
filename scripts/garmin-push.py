#!/usr/bin/env python3
"""Copy one converted book (a folder of .m4a chapters) to a Garmin watch's Audiobooks over MTP.

Usage: python3 scripts/garmin-push.py <chapter folder> [name on watch]

Requires `brew install libmtp` and Garmin Express fully quit (it holds the USB device).
Replaces Audiobooks/<name> on the watch: deletes that folder tree, recreates it, and sends
every chapter straight into it. The local files are only read.
"""
import ctypes
import os
import subprocess
import sys

M4A = 34  # LIBMTP_FILETYPE_M4A


class Folder(ctypes.Structure):
    pass


Folder._fields_ = [("folder_id", ctypes.c_uint32), ("parent_id", ctypes.c_uint32), ("storage_id", ctypes.c_uint32),
                   ("name", ctypes.c_char_p), ("sibling", ctypes.POINTER(Folder)), ("child", ctypes.POINTER(Folder))]


class File(ctypes.Structure):
    pass


File._fields_ = [("item_id", ctypes.c_uint32), ("parent_id", ctypes.c_uint32), ("storage_id", ctypes.c_uint32),
                 ("filename", ctypes.c_char_p), ("filesize", ctypes.c_uint64), ("modificationdate", ctypes.c_long),
                 ("filetype", ctypes.c_int), ("next", ctypes.POINTER(File))]

lib = ctypes.CDLL("/opt/homebrew/lib/libmtp.dylib")
lib.LIBMTP_Get_First_Device.restype = ctypes.c_void_p
lib.LIBMTP_Get_Folder_List.argtypes = [ctypes.c_void_p]
lib.LIBMTP_Get_Folder_List.restype = ctypes.POINTER(Folder)
lib.LIBMTP_Get_Filelisting_With_Callback.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
lib.LIBMTP_Get_Filelisting_With_Callback.restype = ctypes.POINTER(File)
lib.LIBMTP_Delete_Object.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
lib.LIBMTP_Create_Folder.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32, ctypes.c_uint32]
lib.LIBMTP_Create_Folder.restype = ctypes.c_uint32
lib.LIBMTP_Send_File_From_File.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.POINTER(File),
                                           ctypes.c_void_p, ctypes.c_void_p]
lib.LIBMTP_Release_Device.argtypes = [ctypes.c_void_p]


def children(node):
    while node:
        yield node.contents
        node = node.contents.sibling


def subtree(folder):
    ids = [folder.folder_id]
    for child in children(folder.child):
        ids += subtree(child)
    return ids


def files(dev):
    node, out = lib.LIBMTP_Get_Filelisting_With_Callback(dev, None, None), []
    while node:
        f = node.contents
        out.append((f.item_id, f.parent_id, f.filename.decode(), f.filesize))
        node = f.next
    return out


def main():
    if len(sys.argv) not in (2, 3):
        sys.exit(__doc__)
    local = os.path.abspath(os.path.expanduser(sys.argv[1]))
    name = sys.argv[2] if len(sys.argv) == 3 else os.path.basename(local)
    chapters = sorted(f for f in os.listdir(local) if f.lower().endswith(".m4a"))
    if not chapters:
        sys.exit(f"No .m4a chapters in {local}")
    if subprocess.run(["pgrep", "-f", "Garmin Express"], capture_output=True).returncode == 0:
        sys.exit('Garmin Express is running; quit it and run: pkill -f "Garmin Express"')

    lib.LIBMTP_Init()
    dev = lib.LIBMTP_Get_First_Device()
    if not dev:
        sys.exit("No MTP device found; check the cable and that the watch shows the computer icon.")
    try:
        root = next((f for f in children(lib.LIBMTP_Get_Folder_List(dev)) if f.name == b"Audiobooks"), None)
        if root is None:
            sys.exit("The device has no Audiobooks folder.")
        old = next((f for f in children(root.child) if f.name == name.encode()), None)
        if old:
            tree = subtree(old)
            for item_id, parent, _, _ in files(dev):
                if parent in tree and lib.LIBMTP_Delete_Object(dev, item_id):
                    sys.exit(f"Deleting file {item_id} failed")
            for folder_id in reversed(tree):
                if lib.LIBMTP_Delete_Object(dev, folder_id):
                    sys.exit(f"Deleting folder {folder_id} failed")
            print(f"Removed old Audiobooks/{name} ({len(tree)} folders)", flush=True)

        book = lib.LIBMTP_Create_Folder(dev, name.encode(), root.folder_id, root.storage_id)
        if not book:
            sys.exit(f"Creating Audiobooks/{name} failed")
        for i, chapter in enumerate(chapters, 1):
            path = os.path.join(local, chapter)
            meta = File(0, book, root.storage_id, chapter.encode(), os.path.getsize(path), 0, M4A, None)
            if lib.LIBMTP_Send_File_From_File(dev, path.encode(), ctypes.byref(meta), None, None):
                sys.exit(f"Sending {chapter} failed")
            print(f"Sent {i}/{len(chapters)}: {chapter}", flush=True)

        on_watch = {fname: size for _, parent, fname, size in files(dev) if parent == book}
        bad = [c for c in chapters if on_watch.get(c) != os.path.getsize(os.path.join(local, c))]
        if bad or len(on_watch) != len(chapters):
            sys.exit(f"Verification failed: {len(on_watch)} files on the watch, mismatched: {bad}")
        print(f"Done: {len(chapters)} chapters in Audiobooks/{name}. Unplug the watch to let it index.")
    finally:
        lib.LIBMTP_Release_Device(dev)


if __name__ == "__main__":
    main()
