# test.py
import yt_dlp

url = "https://youtu.be/SJli5exYeJo?si=F6sDUNogmk-EJbxP"

with yt_dlp.YoutubeDL() as ydl:
    info = ydl.extract_info(url, download=False)
    print("Title:", info["title"])
    print("Formats available:", len(info["formats"]))