# Shelf art

The pictures Shelf (a game launcher for the ZX Spectrum Next) shows for games it has no picture of. Shelf asks this site for a picture by
the game's title; the pictures are here in a convenient form and a build turns them into the two small files Shelf downloads.

## Add a picture

There are two ways, and neither needs git on your computer. You need a GitHub account.

**The easy way: an issue.** [Open an "Add a picture" issue](../../issues/new?template=add-picture.yml), type the name of the game's `.nex` file and drag your
picture into the box (PNG, JPG or GIF; the form says what makes a good one). A workflow checks it, saves it as `pictures/<name>.png` and opens
the pull request for you, with a report of what it found. If something is wrong the issue gets a comment saying what; open a new issue with the fix.

**The other way: a pull request.** Put the picture in `pictures/` named like the game's `.nex` file, like `pictures/Manic Miner.png` for `Manic Miner.nex` (PNG, BMP, GIF or JPG,
under 500 KB). On the web, *Add file > Upload files* in `pictures/` makes the pull request for you; fill in its template.

Either way, choose a title card or a screenshot of the game itself, about twice as wide as tall. Shelf shows 72x36 pixels, so detail does
not matter; a recognisable scene does. A publisher's logo or ident is not much use.

Shelf looks a picture up by the name of the game's `.nex` file (`pbubnext.nex` is `pbubnext`, whatever the game is really called), so use the file
name people have on their card; a picture named after the game's proper title is only found by people whose file is named that.
Names do not have to match exactly: `Manic Miner`, `ManicMiner` and `manic_miner` are the same game to Shelf (only letters and digits
count, whatever the case), and only the first 30 characters of a name are looked at.

## How it works

- `tools/from_issue.py` (the "Picture from an issue" workflow) turns an issue form into a picture and a pull request; it only reads the issue as text and pixels,
  and runs from `main`. Pull requests made by a workflow don't trigger other workflows, so it puts the check's report in the pull request itself.
  `python3 -m unittest discover -s test` tests it.
- `tools/check.py` runs on every pull request and posts what it found (it never runs anything from the pull request but the pictures).
- When a pull request is merged, `tools/mkpack.py` rebuilds everything from `pictures/` into `art.idx` (a sorted list of title keys)
  and `art.pak` (the pictures as Shelf stores them) and publishes them with GitHub Pages. A title ending in digits ("Game 1.2") is also listed under its stem ("Game"), so Shelf finds a picture for another version of it. Format: Shelf's `docs/art-fetch.md`.
- `tools/mkpack.py` here is a copy of the one in Shelf's repo; its title key has to stay the same as Shelf's.

## Takedowns

The pictures are screenshots; if you are the owner of one and want it gone, open an issue and it will be removed.
