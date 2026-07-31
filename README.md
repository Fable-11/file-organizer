# File Organizer

A desktop app built with CustomTkinter that sorts any folder into category subfolders, with a preview step before anything moves.

## My Review

i found this problem myself just by doing it manually, dragging files one by one into folders every time things got messy. so i asked myself how i can make this easier and just automate it. now it saves me a lot of time whenever i need it.

and it doesnt cascade into everything. it only organizes the files sitting in the folder i picked and leaves the folders inside it completely alone. if the folders inside are sorted in another way than the program does it, i want it to stay in that way, not the programs way. thats exactly what i wanted, its specific and its always predictable, you know exactly what its going to do before you even click it. if i want one of those folders sorted too then i just pick that one myself and do it my way.

## It Never Touches Your System Folders

This app only works inside the one folder you pick. It does not read, move, or change your Windows Documents, Downloads, Pictures, or any other system folder — unless that is the exact folder you chose yourself.

The category folders it creates are made **inside the folder you selected**. A folder named `Documents` that this app creates is just a plain subfolder of your chosen folder. It is **not** your Windows Documents library, and files are never moved into or out of the real one.

So if you pick your `Downloads` folder, everything stays inside `Downloads`:

```
Downloads/                     <- the folder you picked
├── Images/                    <- created inside Downloads
│   └── screenshot.png
├── Documents/                 <- created inside Downloads, NOT C:\Users\You\Documents
│   └── invoice.pdf
├── Archives/
│   └── backup.zip
└── Other/
    └── setup.exe
```

Nothing ever leaves the folder you chose, and nothing is deleted. Files are moved, never copied or rewritten, so the contents stay exactly as they were.

## Features

- Never cascades — only the loose files sitting in the folder you pick are organized. Subfolders and everything inside them are left untouched, so folders you already arranged your own way keep your names and your structure. To sort one of those, pick it as the folder instead
- 6 categories: Images, Documents, Videos, Audio, Archives, and Other for everything else
- Preview step that lists every file with the exact folder it's headed for — nothing moves until you confirm
- Colored destination badge per category so the list reads at a glance (blue images, purple documents, red videos, green audio, orange archives)
- Never overwrites: a name that already exists becomes `photo (1).jpg`, and the new name shows up in the preview before you commit
- Light / Dark theme toggle in the corner, every color checked to pass WCAG AA contrast in both modes
- Moves run on a background thread with a live per-file progress bar, so the window stays responsive instead of going "Not Responding"
- Files that can't be moved — usually open in another program — are skipped, listed in a summary at the end, and the rest of the run carries on
- Skips hidden and system files like `desktop.ini` and `Thumbs.db`, and skips the script itself if you organize the folder it lives in
- Refuses drive roots and system folders (`C:\`, `C:\Windows`, `Program Files`) since shuffling files there breaks Windows
- Category folders that end up empty get cleaned up instead of left behind as clutter
- Preview list draws in small batches and caps at 100 rows with a count of the rest, so a huge folder never locks the window — every file still gets organized
- Extension list lives in one dictionary at the top of the file, easy to edit
- Single file app

## How to Use

```
pip install customtkinter
python organizer.py
```

- **Browse** — pick the folder you want to sort
- **Preview** — see every file and where it's going, nothing has moved yet
- **Organize** — confirm, and watch the progress bar
- **Light / Dark** — switch the theme any time, top right

Needs Python 3.9 or newer. Written and tested on Windows — it runs on macOS and Linux too, but the hidden-file and system-folder checks are Windows-specific.

There is no undo, so read the preview before you click Organize. That's the whole reason the preview exists.

---

Built with Claude Opus 5

The file transfer logic is mine, and the GUI and the rest is Claude's. i love claude ❤️
