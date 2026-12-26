#!/usr/bin/env python3
"""Optional: keep a copy of the film next to the app, so it plays without the Internet Archive.

Item page: https://archive.org/details/RajaHarishchandra1913 (listed there as CC0).
"""
import pathlib
import urllib.request

URL = "https://archive.org/download/RajaHarishchandra1913/raja-harishchandra-1913.mp4"
target = pathlib.Path(__file__).resolve().parent / "public" / "film.mp4"

if target.exists():
    print("Already there:", target)
else:
    print("Downloading about 56 MB...")
    part = target.with_suffix(".part")
    urllib.request.urlretrieve(URL, part)
    part.rename(target)
    print("Saved:", target)
