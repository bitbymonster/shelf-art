#!/usr/bin/env python3
"""Turn an "Add a picture" issue into a file in pictures/.

    from_issue.py --pictures pictures --out OUTDIR      (the issue's body is in $ISSUE_BODY)

The body is what GitHub's issue form (.github/ISSUE_TEMPLATE/add-picture.yml) makes: "### NEX file name", then the name (a ".nex" on the end
is dropped: Shelf looks a picture up by the file's name), "### Picture", then
the uploaded image as a link to github.com/user-attachments. This reads the title and the first such link, downloads the picture (only
from GitHub's own hosts, at most 5 MB), re-saves it as a PNG (so nothing but pixels is kept, and a big one is reduced) as
pictures/<title>.png, and checks it as tools/check.py does.

Everything in the issue is untrusted: it is only ever read as text and as pixels, never run, and the file name is cleaned. On success it
prints the file name (OUTDIR/file) and exits 0; otherwise OUTDIR/error.md says what is wrong, for the comment on the issue, and the exit
status is 1.
"""
import argparse, io, os, re, sys, urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import check  # noqa: E402
import mkpack  # noqa: E402
from PIL import Image  # noqa: E402

Image.MAX_IMAGE_PIXELS = check.Image.MAX_IMAGE_PIXELS
URL_RE = re.compile(r'https://(?:github\.com/user-attachments/(?:assets|files)/[A-Za-z0-9_./%-]+|'
                    r'user-images\.githubusercontent\.com/[A-Za-z0-9_./%-]+)')
MAX_DOWNLOAD = 5_000_000
MAX_WIDTH = 576  # eight times Shelf's 72: plenty to choose a crop from
SECTIONS = {'nex file name': 'title', 'game title': 'title', 'picture': 'picture', "the game's full name": 'full'}


class Problem(Exception):
    pass


def sections(body):
    """{'title': ..., 'picture': ...} from the issue form's markdown."""
    out, key = {}, None
    for line in body.replace('\r', '').split('\n'):
        if line.startswith('### '):
            key = SECTIONS.get(line[4:].strip().lower())
        elif key:
            out[key] = out.get(key, '') + line + '\n'
    return out


def clean_title(raw):
    if raw.strip().lower().endswith('.nex'):
        raw = raw.strip()[:-4]
    t = ''.join(c for c in raw if ord(c) >= 32 and c not in check.BAD_CHARS)
    t = ' '.join(t.split()).strip('. ')
    if not any(c.isalnum() for c in t):
        raise Problem('The game title is empty (or has no letters or digits).')
    return t


def download(url):
    req = urllib.request.Request(url, headers={'User-Agent': 'shelf-art-issue-bot'})
    with urllib.request.urlopen(req, timeout=30) as r:
        data = r.read(MAX_DOWNLOAD + 1)
    if len(data) > MAX_DOWNLOAD:
        raise Problem('The picture is bigger than %d MB.' % (MAX_DOWNLOAD // 1_000_000))
    return data


def to_png(data):
    try:
        im = Image.open(io.BytesIO(data))
        im.load()
    except Exception as e:  # noqa: BLE001
        raise Problem('That is not a picture I can read (%s). Use a PNG, JPG, GIF or BMP.' % e.__class__.__name__)
    im = im.convert('RGB')
    if im.width > MAX_WIDTH:
        im = im.resize((MAX_WIDTH, max(1, im.height * MAX_WIDTH // im.width)), Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, 'PNG', optimize=True)
    return buf.getvalue()


def make(body, pictures, fetch=download, out=None):
    """Write the picture for this issue body into `pictures`; return its file name."""
    s = sections(body)
    title = clean_title(s.get('title', '').strip().split('\n')[0] if s.get('title', '').strip() else '')
    m = URL_RE.search(s.get('picture', ''))
    if not m:
        raise Problem('I could not find an uploaded picture in the issue. Drag the picture into the "Picture" box (wait for it to '
                      'finish uploading) and open a new issue.')
    name = title + '.png'
    full = ' '.join(s.get('full', '').split())
    if out and full and full != '_No response_':
        with open(os.path.join(out, 'full'), 'w') as f:
            f.write(''.join(c for c in full if c.isprintable())[:80])
    key = mkpack.tkey(title)
    for f in os.listdir(pictures):
        if mkpack.tkey(os.path.splitext(f)[0]) == key:
            raise Problem('There is already a picture for this game (`%s`). If yours is better, open a pull request that replaces it.' % f)
    png = to_png(fetch(m.group(0)))
    with open(os.path.join(pictures, name), 'wb') as f:
        f.write(png)
    return name


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--pictures', required=True)
    ap.add_argument('--out', required=True)
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    try:
        name = make(os.environ.get('ISSUE_BODY', ''), a.pictures, out=a.out)
        errs, _ = check.check_one(a.pictures, name)
        if errs:
            os.unlink(os.path.join(a.pictures, name))
            raise Problem('The picture has a problem: ' + '; '.join(errs) + '.')
    except Problem as e:
        open(os.path.join(a.out, 'error.md'), 'w').write(str(e) + '\n')
        print(e)
        return 1
    except Exception as e:  # noqa: BLE001  (a network error, say)
        open(os.path.join(a.out, 'error.md'), 'w').write('Something went wrong fetching the picture (%s). Please try again.\n'
                                                         % e.__class__.__name__)
        print(repr(e))
        return 1
    open(os.path.join(a.out, 'file'), 'w').write(name)
    print(name)
    return 0


if __name__ == '__main__':
    sys.exit(main())
