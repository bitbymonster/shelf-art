"""Tests for tools/from_issue.py (no network: the download is replaced). Run: python3 -m unittest discover -s test"""
import io, os, sys, tempfile, unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'tools'))
import from_issue as fi  # noqa: E402
from PIL import Image  # noqa: E402

URL = 'https://github.com/user-attachments/assets/12345678-aaaa-bbbb-cccc-1234567890ab'


def body(title='Manic Miner', pic='![shot](%s)' % URL):
    return '### NEX file name\n\n%s\n\n### Picture\n\n%s\n\n### Where is it from?\n\n_No response_\n' % (title, pic)


def img(w=400, h=200, fmt='PNG'):
    b = io.BytesIO()
    Image.new('RGB', (w, h), (200, 30, 30)).save(b, fmt)
    return b.getvalue()


class FromIssue(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.p = self.d.name

    def tearDown(self):
        self.d.cleanup()

    def make(self, b, data=None):
        return fi.make(b, self.p, fetch=lambda url: data if data is not None else img())

    def test_ok(self):
        self.assertEqual(self.make(body()), 'Manic Miner.png')
        self.assertEqual(Image.open(os.path.join(self.p, 'Manic Miner.png')).size, (400, 200))

    def test_jpeg_is_resaved_as_png_and_big_is_reduced(self):
        self.make(body(), img(1200, 600, 'JPEG'))
        im = Image.open(os.path.join(self.p, 'Manic Miner.png'))
        self.assertEqual((im.format, im.size), ('PNG', (576, 288)))

    def test_nex_extension_is_dropped(self):
        self.assertEqual(self.make(body(title='pbubnext.NEX')), 'pbubnext.png')

    def test_full_name_goes_to_a_note(self):
        b = body().replace('### Where', "### The game's full name\n\nBubble Bobble\n\n### Where")
        fi.make(b, self.p, fetch=lambda u: img(), out=self.p)
        self.assertEqual(open(os.path.join(self.p, 'full')).read(), 'Bubble Bobble')

    def test_html_img_tag(self):
        self.assertEqual(self.make(body(pic='<img width="9" src="%s" />' % URL)), 'Manic Miner.png')

    def test_title_is_cleaned(self):
        self.assertEqual(self.make(body(title='  ../Evil: "Game"?  ')), 'Evil Game.png')

    def test_other_hosts_are_refused(self):
        with self.assertRaises(fi.Problem):
            self.make(body(pic='![x](https://evil.example/x.png)'))

    def test_no_picture(self):
        with self.assertRaises(fi.Problem):
            self.make(body(pic='_No response_'))

    def test_empty_title(self):
        with self.assertRaises(fi.Problem):
            self.make(body(title='???'))

    def test_not_a_picture(self):
        with self.assertRaises(fi.Problem):
            self.make(body(), b'hello, this is not a picture')

    def test_same_game_already_there(self):
        open(os.path.join(self.p, 'ManicMiner.png'), 'wb').write(img())
        with self.assertRaises(fi.Problem):
            self.make(body())


if __name__ == '__main__':
    unittest.main()
