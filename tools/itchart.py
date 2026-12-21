#!/usr/bin/env python3
"""Make pictures from an itch.io collection, cropping each by hand.

    itchart.py [--batch N] [--nex-only] [--refresh] [--refetch-pages] [--port P] [--no-open]

Opens a page in your browser showing one game at a time: drag a 2:1 box over its picture, check the file name(s) read off the
game's page, and Save writes pictures/<name>.png. Skip means never ask again; Later means ask again next run. Games that already
have a picture (by Shelf's title key) are not shown. Stop whenever you like (Ctrl-C): what is done is remembered in out/itch/.

The list of games and each game's page are read once and kept in out/itch/. --refresh reads the list again, for games added
to the collection since; --refetch-pages reads the game pages again, for downloads renamed since.

Needs Pillow and curl. Nothing is committed to git.
"""
import argparse, io, json, os, re, secrets, subprocess, sys, threading, time, webbrowser
from html.parser import HTMLParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mkpack  # noqa: E402
from check import BAD_CHARS, MAX_BYTES  # noqa: E402
from PIL import Image  # noqa: E402

COLLECTION = 'https://itch.io/c/6539964/zx-spectrum-next-games'
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PICTURES = os.path.join(ROOT, 'pictures')
CACHE = os.path.join(ROOT, 'out', 'itch')
EXTS = ('.png', '.bmp', '.gif', '.jpg', '.jpeg')
MAX_WIDTH = 512  # plenty for a 72x36 result, and keeps the PNG under check.py's size limit
PAUSE = 1.5  # seconds between page requests: be polite to itch.io
AHEAD = 4  # pages fetched in advance

net_lock = threading.Lock()
state_lock = threading.Lock()
last_request = [0.0]


class NotFound(Exception):
    pass


def curl(url):
    """The bytes at an https itch.io URL."""
    u = urlsplit(url)
    host = u.hostname or ''
    if u.scheme != 'https' or not (host in ('itch.io', 'img.itch.zone') or host.endswith('.itch.io')):
        raise ValueError('not an itch.io address: ' + url)
    for attempt in range(4):
        r = subprocess.run(['curl', '-sS', '-L', '--proto', '=https', '-m', '60', '--max-filesize', '30000000',
                            '-A', 'shelf-art-fetch/1.0', '-w', '\n%{http_code}', '--', url], capture_output=True)
        body, _, code = r.stdout.rpartition(b'\n')
        if r.returncode == 0 and code == b'200':
            return body
        if code == b'404':
            raise NotFound(url)
        time.sleep(5 * (attempt + 1))  # 429 or a dropped connection
    raise IOError('could not fetch %s (%s)' % (url, code.decode() or r.stderr.decode(errors='replace').strip()))


def page(url):
    with net_lock:
        time.sleep(max(0.0, last_request[0] + PAUSE - time.time()))
        try:
            return curl(url).decode('utf-8', 'replace')
        finally:
            last_request[0] = time.time()


def load(name, default):
    try:
        with open(os.path.join(CACHE, name), encoding='utf-8') as f:
            return json.load(f)
    except FileNotFoundError:
        return default


def store(name, value):
    tmp = os.path.join(CACHE, name + '.tmp')
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(value, f, indent=1)
    os.replace(tmp, os.path.join(CACHE, name))


class Tags(HTMLParser):
    """The parts of itch.io's pages used here. It writes a tag's attributes in any order, so no regular expressions."""

    def __init__(self, text):
        super().__init__()
        self.games, self.uploads, self.og, self.shots = [], [], [], []
        self.titling = False
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        a = {k: v or '' for k, v in attrs}
        cls = a.get('class', '').split()
        if tag == 'div' and 'game_cell' in cls:
            self.games.append({'url': None, 'title': '', 'thumb': None})
        elif tag == 'a' and 'title' in cls and 'game_link' in cls and self.games:
            self.games[-1]['url'] = a.get('href')
            self.titling = True
        elif tag == 'img' and a.get('data-lazy_src') and self.games:
            self.games[-1]['thumb'] = a['data-lazy_src']
        elif tag == 'strong' and 'name' in cls and a.get('title'):
            self.uploads.append(a['title'])
        elif tag == 'meta' and a.get('property') == 'og:image':
            self.og.append(a.get('content'))
        elif tag == 'a' and 'data-image_lightbox' in a:
            self.shots.append(a.get('href'))

    def handle_data(self, data):
        if self.titling:
            self.games[-1]['title'] += data

    def handle_endtag(self, tag):
        if tag == 'a':
            self.titling = False


def parse_list(text):
    return [g for g in Tags(text).games if g['url']]


def fetch_list():
    games, seen = [], set()
    for n in range(1, 500):
        print('\rreading the collection, page %d...' % n, end='', flush=True)
        try:
            text = page('%s?page=%d' % (COLLECTION, n))
        except NotFound:  # the last page still links to one more
            break
        new = [g for g in parse_list(text) if g['url'] not in seen]
        if not new:
            break
        seen.update(g['url'] for g in new)
        games += new
    print(' %d games' % len(games))
    if not games:
        sys.exit('no games found: has itch.io changed its pages?')
    return games


def clean_stem(name):
    name = ''.join(c for c in name if c not in BAD_CHARS and ord(c) >= 32)
    return name.strip().lstrip('.')


def parse_game(text, game):
    """The names a game's download could have, and the pictures on its page."""
    tags = Tags(text)
    uploads = tags.uploads
    nex = [u[:-4] for u in uploads if u.lower().endswith('.nex')]
    if nex:
        names, guess = nex, ''
    else:  # only an archive, or nothing listed: suggest a name and say so
        arc = [u for u in uploads if u.lower().endswith(('.zip', '.7z', '.rar'))]
        arc.sort(key=lambda u: 'next' not in u.lower() and 'nex' not in u.lower())
        names = [os.path.splitext(arc[0])[0]] if arc else [game['title']]
        guess = 'No .nex file is listed; this name is guessed from %s. Check it.' % (arc[0] if arc else 'the game title')
    seen, stems = set(), []
    for s in map(clean_stem, names):
        if s and mkpack.tkey(s) not in seen:
            seen.add(mkpack.tkey(s))
            stems.append(s)
    images = [u for u in tags.og + tags.shots if u and u.startswith('https://img.itch.zone/')]
    if not images and game['thumb']:
        images.append(game['thumb'])
    return {'names': stems, 'nex': bool(nex), 'note': guess, 'uploads': uploads, 'images': list(dict.fromkeys(images))}


def existing():
    """title key -> file name in pictures/."""
    return {mkpack.tkey(os.path.splitext(f)[0]): f for f in sorted(os.listdir(PICTURES)) if f.lower().endswith(EXTS)}


class Session:
    def __init__(self, games, batch, nex_only):
        self.games, self.batch, self.nex_only = games, batch, nex_only
        self.done = load('done.json', {})  # game URL -> {'action': 'saved'|'skipped', 'files': [...]}
        self.info = load('pages.json', {})  # game URL -> parse_game()
        self.later = set()
        self.count = 0  # saved or skipped in this batch
        self.locks = {}
        self.wake = threading.Event()

    def details(self, game):
        url = game['url']
        with state_lock:
            lock = self.locks.setdefault(url, threading.Lock())
        with lock:
            if url not in self.info:
                d = parse_game(page(url), game)
                with state_lock:
                    self.info[url] = d
                    store('pages.json', self.info)
            return self.info[url]

    def pending(self):
        have = existing()
        for g in self.games:
            if g['url'] in self.done or g['url'] in self.later:
                continue
            d = self.info.get(g['url'])
            if d and (all(mkpack.tkey(n) in have for n in d['names']) or (self.nex_only and not d['nex'])):
                continue
            yield g

    def prefetch(self):
        while True:
            self.wake.clear()
            ready = 0
            for g in list(self.pending()):
                try:
                    d = self.details(g)
                    if g not in list(self.pending()):
                        continue
                    if d['images']:
                        image_file(d['images'][0])
                except Exception as e:  # noqa: BLE001  (shown when the game comes up)
                    print('  could not fetch ahead %s: %s' % (g['url'], e))
                ready += 1
                if ready >= AHEAD:
                    break
            self.wake.wait()

    def next_game(self):
        left = sum(1 for _ in self.pending())
        status = {'left': left, 'count': self.count, 'batch': self.batch,
                  'saved': sum(d['action'] == 'saved' for d in self.done.values())}
        if self.batch and self.count >= self.batch:
            return dict(status, state='batch')
        while True:
            game = next(self.pending(), None)
            if not game:
                return dict(status, state='end', left=0)
            try:
                d = self.details(game)
            except Exception as e:  # noqa: BLE001
                self.later.add(game['url'])
                print('  left for later: %s: %s' % (game['url'], e))
                continue
            if game in list(self.pending()):  # its names may show it needs nothing
                break
        self.wake.set()
        have = existing()
        return dict(status, state='game', url=game['url'], title=game['title'], note=d['note'], uploads=d['uploads'],
                    images=d['images'], names=[{'name': n, 'has': have.get(mkpack.tkey(n))} for n in d['names']])


def image_file(url):
    """The path of a PNG copy of the picture (its first frame, if it moves)."""
    path = os.path.join(CACHE, 'img', '%s.png' % re.sub(r'\W+', '_', urlsplit(url).path)[-150:])
    if not os.path.exists(path):
        im = Image.open(io.BytesIO(curl(url))).convert('RGBA')
        flat = Image.new('RGB', im.size, (0, 0, 0))
        flat.paste(im, mask=im.getchannel('A'))
        tmp = '%s.%d.tmp' % (path, threading.get_ident())
        flat.save(tmp, 'PNG')
        os.replace(tmp, path)
    return path


def save_crop(url, box, names, replace):
    """Write the box (x, y, height; 2:1) of the picture at url to pictures/ under each name."""
    x, y, h = (int(v) for v in box)
    stems = [clean_stem(n) for n in names]
    if not stems or not all(any(c.isalnum() for c in s) for s in stems):
        raise ValueError('tick at least one name, with letters or digits in it')
    if len({mkpack.tkey(s) for s in stems}) != len(stems):
        raise ValueError('two of those names are one game to Shelf: untick one')
    have = existing()
    clash = [have[mkpack.tkey(s)] for s in stems if mkpack.tkey(s) in have]
    if clash and not replace:
        raise ValueError('there is already a picture: %s (tick "replace" to overwrite)' % ', '.join(clash))
    with Image.open(image_file(url)) as im:
        if h < 1 or x < 0 or y < 0 or x + 2 * h > im.width or y + h > im.height:
            raise ValueError('the box is outside the picture')
        out = im.crop((x, y, x + 2 * h, y + h))
    if out.width > MAX_WIDTH:
        out = out.resize((MAX_WIDTH, MAX_WIDTH // 2), Image.LANCZOS)
    buf = io.BytesIO()
    out.save(buf, 'PNG', optimize=True)
    if buf.tell() > MAX_BYTES:
        raise ValueError('the picture is over %d KB' % (MAX_BYTES // 1000))
    for f in clash:
        os.remove(os.path.join(PICTURES, f))
    for s in stems:
        with open(os.path.join(PICTURES, s + '.png'), 'wb') as f:
            f.write(buf.getvalue())
    return [s + '.png' for s in stems]


PAGE = r'''<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>Shelf art cropper</title><style>
body{margin:0;background:#16161c;color:#ddd;font:14px system-ui,sans-serif;display:flex;gap:16px;padding:16px}
#left{flex:1;min-width:0}#side{width:340px;flex:none}h2{margin:0 0 4px}a{color:#8bf}
canvas{display:block;max-width:100%;cursor:crosshair;touch-action:none;background:#000}
#thumbs{display:flex;flex-wrap:wrap;gap:6px;margin-top:10px}#thumbs img{height:60px;cursor:pointer;border:2px solid transparent}
#thumbs img.on{border-color:#fc0}
#preview{width:288px;height:144px;image-rendering:pixelated}
.name{display:flex;gap:6px;align-items:center;margin:4px 0}.name input[type=text]{flex:1;font:inherit;padding:4px}
.warn{color:#fc0}#error{color:#f77;min-height:1.4em}button{font:inherit;padding:8px 14px;margin:0 6px 6px 0}
small{color:#999}
</style></head><body>
<div id="left"><canvas id="c" width="0" height="0"></canvas><div id="thumbs"></div></div>
<div id="side">
 <div id="progress"></div>
 <h2 id="title">Loading...</h2>
 <div id="form" hidden>
  <a id="link" target="_blank" rel="noreferrer">open the game's page</a>
  <p>Shelf will show:</p><canvas id="preview" width="72" height="36"></canvas>
  <p>Save as <small>(.png)</small>:</p><div id="names"></div>
  <button id="add">+ another name</button>
  <p class="warn" id="note"></p><p><small id="uploads"></small></p>
  <label><input type="checkbox" id="replace"> replace an existing picture</label>
  <p id="error"></p>
  <button id="save">Save (Enter)</button><button id="skip">Skip (S)</button><button id="later">Later (L)</button>
  <p><small>Drag to draw a box, drag inside it to move it, scroll to resize, arrow keys to nudge (Shift: 10x).</small></p>
 </div>
 <button id="more" hidden>Next batch</button>
</div>
<script>
const TOKEN = '__TOKEN__';
const $ = id => document.getElementById(id);
const c = $('c'), g = c.getContext('2d');
let game, img, src, box, drag, busy = false;

async function api(path, body) {
  const r = await fetch(path, {method: body ? 'POST' : 'GET', headers: {'X-Token': TOKEN},
                               body: body && JSON.stringify(body)});
  const j = await r.json();
  if (!r.ok) throw new Error(j.error);
  return j;
}

async function next() {
  $('form').hidden = $('more').hidden = true;
  $('title').textContent = 'Loading...';
  $('thumbs').replaceChildren();
  img = null; c.width = c.height = 0;
  try { game = await api('/next'); } catch (e) { $('title').textContent = e.message; return; }
  $('progress').textContent = `${game.left} to go, ${game.saved} saved` +
    (game.batch ? `, ${game.count}/${game.batch} of this batch` : '');
  if (game.state !== 'game') {
    $('title').textContent = game.state === 'batch' ? 'Batch done' : 'Nothing left';
    $('more').hidden = game.state !== 'batch';
    return;
  }
  $('title').textContent = game.title;
  $('link').href = game.url;
  $('note').textContent = game.note;
  $('uploads').textContent = game.uploads.length ? 'Downloads: ' + game.uploads.join(', ') : 'No downloads listed.';
  $('error').textContent = '';
  $('replace').checked = false;
  $('names').replaceChildren();
  game.names.forEach(n => addName(n.name, !n.has, n.has));
  for (const u of game.images) {
    const t = document.createElement('img');
    t.src = '/image?t=' + TOKEN + '&u=' + encodeURIComponent(u);
    t.loading = 'lazy';
    t.onclick = () => show(u, t);
    $('thumbs').append(t);
  }
  $('form').hidden = false;
  if (game.images.length) show(game.images[0], $('thumbs').firstChild);
  else $('error').textContent = 'This game has no picture.';
}

function addName(value, ticked, has) {
  const row = document.createElement('div'); row.className = 'name';
  const tick = document.createElement('input'); tick.type = 'checkbox'; tick.checked = ticked;
  const text = document.createElement('input'); text.type = 'text'; text.value = value;
  row.append(tick, text);
  if (has) { const s = document.createElement('small'); s.textContent = 'have ' + has; row.append(s); }
  $('names').append(row);
}

function show(u, thumb) {
  document.querySelectorAll('#thumbs img').forEach(t => t.classList.toggle('on', t === thumb));
  const i = new Image();
  src = u; img = null;
  i.onload = () => {
    if (src !== u) return;
    img = i; c.width = i.width; c.height = i.height;
    // shown at least 800 wide, so small pictures are still easy to work on
    c.style.width = Math.min(Math.max(i.width, 800), $('left').clientWidth, (innerHeight - 140) * i.width / i.height) + 'px';
    const h = Math.floor(Math.min(i.width / 2, i.height));
    box = {x: Math.floor((i.width - 2 * h) / 2), y: 0, h};  // at the top: titles are usually there
    draw();
  };
  i.onerror = () => $('error').textContent = 'Could not load that picture.';
  i.src = '/image?t=' + TOKEN + '&u=' + encodeURIComponent(u);
}

function clamp(v, lo, hi) { return Math.max(lo, Math.min(hi, v)); }
function fit() {
  box.h = clamp(Math.round(box.h), 1, Math.floor(Math.min(img.width / 2, img.height)));
  box.x = clamp(Math.round(box.x), 0, img.width - 2 * box.h);
  box.y = clamp(Math.round(box.y), 0, img.height - box.h);
}
function draw() {
  fit();
  const {x, y, h} = box, w = 2 * h;
  g.drawImage(img, 0, 0);
  g.fillStyle = 'rgba(0,0,0,.6)';
  g.fillRect(0, 0, c.width, y); g.fillRect(0, y + h, c.width, c.height - y - h);
  g.fillRect(0, y, x, h); g.fillRect(x + w, y, c.width - x - w, h);
  g.strokeStyle = '#fc0'; g.lineWidth = Math.max(1, 2 * c.width / c.clientWidth);
  g.strokeRect(x, y, w, h);
  const p = $('preview').getContext('2d');
  p.imageSmoothingQuality = 'high';
  p.drawImage(img, x, y, w, h, 0, 0, 72, 36);
  const d = p.getImageData(0, 0, 72, 36);  // to the Next's RRRGGGBB, without the build's dithering
  for (let i = 0; i < d.data.length; i += 4)
    [7, 7, 3].forEach((n, k) => d.data[i + k] = Math.round(d.data[i + k] * n / 255) * 255 / n);
  p.putImageData(d, 0, 0);
}

function at(e) {
  const r = c.getBoundingClientRect();
  return {x: clamp((e.clientX - r.left) * c.width / r.width, 0, c.width),
          y: clamp((e.clientY - r.top) * c.height / r.height, 0, c.height)};
}
c.onpointerdown = e => {
  if (!img) return;
  const p = at(e), w = 2 * box.h;
  const near = (a, b) => Math.abs(a - b) < 12 * c.width / c.clientWidth;
  const corners = [[box.x, box.y], [box.x + w, box.y], [box.x, box.y + box.h], [box.x + w, box.y + box.h]];
  const n = corners.findIndex(q => near(p.x, q[0]) && near(p.y, q[1]));
  if (n >= 0) drag = {anchor: corners[3 - n]};
  else if (p.x > box.x && p.x < box.x + w && p.y > box.y && p.y < box.y + box.h) drag = {dx: p.x - box.x, dy: p.y - box.y};
  else drag = {anchor: [p.x, p.y]};
  c.setPointerCapture(e.pointerId);
};
c.onpointermove = e => {
  if (!drag || !img) return;
  const p = at(e);
  if (drag.anchor) {
    const [ax, ay] = drag.anchor, right = p.x >= ax, down = p.y >= ay;
    const h = Math.floor(Math.max(1, Math.min(Math.max(Math.abs(p.x - ax) / 2, Math.abs(p.y - ay)),
                                               (right ? img.width - ax : ax) / 2, down ? img.height - ay : ay)));
    box = {x: right ? ax : ax - 2 * h, y: down ? ay : ay - h, h};
  } else { box.x = p.x - drag.dx; box.y = p.y - drag.dy; }
  draw();
};
c.onpointerup = c.onpointercancel = () => drag = null;
c.addEventListener('wheel', e => {
  if (!img) return;
  e.preventDefault();
  const h = clamp(Math.round(box.h * Math.exp(-e.deltaY * 0.002)), 8, Math.floor(Math.min(img.width / 2, img.height)));
  box.x += box.h - h; box.y += (box.h - h) / 2; box.h = h;  // about the centre
  draw();
}, {passive: false});

async function act(action) {
  if (busy || $('form').hidden || (action === 'save' && !img)) return;
  busy = true;
  const names = [...document.querySelectorAll('.name')].filter(r => r.children[0].checked).map(r => r.children[1].value);
  try {
    await api('/act', {action, url: game.url, image: src, box: box && [box.x, box.y, box.h], names,
                       replace: $('replace').checked});
    await next();
  } catch (e) { $('error').textContent = e.message; }
  busy = false;
}
$('save').onclick = () => act('save');
$('skip').onclick = () => act('skip');
$('later').onclick = () => act('later');
$('add').onclick = () => addName('', true);
$('more').onclick = async () => { await api('/more', {}); next(); };
onkeydown = e => {
  if (e.metaKey || e.ctrlKey || e.altKey) return;
  if (e.key === 'Enter') { e.preventDefault(); return act('save'); }
  if (e.target.type === 'text') return;
  if (e.key === 's') return act('skip');
  if (e.key === 'l') return act('later');
  const d = {ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1]}[e.key];
  if (d && img) {
    e.preventDefault();
    const n = e.shiftKey ? 10 : 1;
    box.x += d[0] * n; box.y += d[1] * n; draw();
  }
};
next();
</script></body></html>
'''


def make_handler(session, token, port):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def send(self, code, body, kind='application/json'):
            if kind == 'application/json':
                body = json.dumps(body).encode()
            self.send_response(code)
            self.send_header('Content-Type', kind)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def allowed(self, given):
            # only this machine, and only the page we served: other web sites must not be able to write files
            return self.headers.get('Host') == '127.0.0.1:%d' % port and secrets.compare_digest(given or '', token)

        def do_GET(self):
            u = urlsplit(self.path)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            try:
                if u.path == '/' and self.headers.get('Host') == '127.0.0.1:%d' % port:
                    self.send(200, PAGE.replace('__TOKEN__', token).encode(), 'text/html; charset=utf-8')
                elif u.path == '/image' and self.allowed(q.get('t')):
                    with open(image_file(q['u']), 'rb') as f:
                        self.send(200, f.read(), 'image/png')
                elif u.path == '/next' and self.allowed(self.headers.get('X-Token')):
                    self.send(200, session.next_game())
                else:
                    self.send(403, {'error': 'no (reload the page if the script was restarted)'})
            except Exception as e:  # noqa: BLE001
                self.send(500, {'error': str(e)})

        def do_POST(self):
            if not self.allowed(self.headers.get('X-Token')):
                return self.send(403, {'error': 'no (reload the page if the script was restarted)'})
            try:
                body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                if self.path == '/more':
                    session.count = 0
                elif self.path == '/act':
                    url, action = body['url'], body['action']
                    if action == 'later':
                        session.later.add(url)
                    else:
                        files = []
                        if action == 'save':
                            files = save_crop(body['image'], body['box'], body['names'], body['replace'])
                            print('saved %s' % ', '.join(files))
                        with state_lock:
                            session.done[url] = {'action': 'saved' if files else 'skipped', 'files': files}
                            store('done.json', session.done)
                        session.count += 1
                    session.wake.set()
                self.send(200, {})
            except Exception as e:  # noqa: BLE001
                self.send(400, {'error': str(e)})

    return Handler


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--batch', type=int, default=25, help='pause after this many games (0: never); default 25')
    ap.add_argument('--nex-only', action='store_true', help='leave out games whose page lists no .nex file')
    ap.add_argument('--refresh', action='store_true', help='read the list of games again, to find new ones')
    ap.add_argument('--refetch-pages', action='store_true', help='read each game\'s page again')
    ap.add_argument('--port', type=int, default=8765)
    ap.add_argument('--no-open', action='store_true', help='do not open the browser')
    a = ap.parse_args()
    os.makedirs(os.path.join(CACHE, 'img'), exist_ok=True)
    if a.refetch_pages and os.path.exists(os.path.join(CACHE, 'pages.json')):
        os.remove(os.path.join(CACHE, 'pages.json'))
    games = load('games.json', None)
    if games is None or a.refresh:
        games = fetch_list()
        store('games.json', games)
    session = Session(games, a.batch, a.nex_only)
    server = ThreadingHTTPServer(('127.0.0.1', a.port), None)
    port = server.server_address[1]
    server.RequestHandlerClass = make_handler(session, secrets.token_urlsafe(16), port)
    threading.Thread(target=session.prefetch, daemon=True).start()
    address = 'http://127.0.0.1:%d/' % port
    print('cropper at %s (Ctrl-C to stop)' % address)
    if not a.no_open:
        webbrowser.open(address)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print('\nstopped; run again to carry on')


if __name__ == '__main__':
    main()
