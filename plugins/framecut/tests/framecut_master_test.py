"""The archive master: ProRes picture, a copy without words, and the sound in parts that add up to the mix."""
import array
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

RUNTIME = Path(__file__).resolve().parents[1] / 'skills/framecut/assets/framecut'
sys.path.insert(0, str(RUNTIME))
from fc_core import FrameCutError  # noqa: E402
from fc_media import ffmpeg, ingest  # noqa: E402
from fc_render import estimate_render_bytes, render, verify_delivery  # noqa: E402
from framecut import project_init  # noqa: E402

LIBASS = ' ass ' in subprocess.run(['ffmpeg', '-hide_banner', '-filters'], capture_output=True, text=True).stdout
FILTERS = {'talk': 'sine=f=300:r=48000:d=4', 'song': 'sine=f=1100:r=48000:d=4', 'hit': 'sine=f=5000:r=48000:d=4'}


def samples(path):
    raw = subprocess.run(['ffmpeg', '-v', 'error', '-i', str(path), '-f', 'f32le', '-'], capture_output=True, check=True).stdout
    return array.array('f', raw)


def streams(path):
    out = subprocess.run(['ffprobe', '-v', 'error', '-show_streams', '-of', 'json', str(path)], capture_output=True, check=True).stdout
    return {s['codec_type']: s for s in json.loads(out)['streams']}


def picture(path, frame, crop='iw:ih:0:0'):
    raw = subprocess.run(['ffmpeg', '-v', 'error', '-i', str(path), '-vf', f"select='eq(n,{frame})',crop={crop},format=gray", '-frames:v', '1',
                          '-f', 'rawvideo', '-'], capture_output=True, check=True).stdout
    return raw


class MasterTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.root = Path(temp.name)
        path = cls.root / 'project.json'
        project = project_init(path, 'film')
        ffmpeg(['-f', 'lavfi', '-i', 'color=c=0x406080:s=320x180:r=25:d=4', '-f', 'lavfi', '-i', FILTERS['talk'], '-shortest', '-pix_fmt', 'yuv420p', str(cls.root / 'talk.mp4')])
        for name in ('song', 'hit'):
            ffmpeg(['-f', 'lavfi', '-i', FILTERS[name], str(cls.root / f'{name}.wav')])
        for name in ('talk.mp4', 'song.wav', 'hit.wav'):
            project['assets'][name.split('.')[0]] = ingest(cls.root, name, name.split('.')[0])
        project['authorization'] = {'final': 'the user asked for it'}
        clip = {'id': 'c1', 'asset': 'talk', 'start': 0, 'duration': 100, 'source_in': 0}
        sequence = {'id': 'main', 'fps': {'num': 25, 'den': 1}, 'duration': 100, 'clips': [clip],
                    'audio': [{'id': 'm', 'asset': 'song', 'start': 0, 'duration': 100, 'source_in': 0, 'bus': 'music', 'gain_db': -6},
                              {'id': 's', 'asset': 'hit', 'start': 25, 'duration': 25, 'source_in': 0, 'bus': 'sfx', 'gain_db': -9}],
                    'texts': [{'id': 't', 'text': 'WORDS', 'start': 0, 'duration': 100, 'size': .2, 'position': 'center'}] if LIBASS else []}
        project['sequences'] = [sequence]
        project['deliverables'] = [{'id': 'wide', 'sequence': 'main', 'width': 320, 'height': 180, 'lufs': -16}]
        cls.project = project
        cls.result = render(project, cls.root, 'wide', 'out', 'master')
        cls.out = cls.root / 'out'

    def test_the_bundle_holds_the_film_and_its_master(self):
        self.assertTrue((self.out / 'video.mp4').is_file())
        found = streams(self.out / 'master.mov')
        self.assertEqual((found['video']['codec_name'], found['video']['profile'], found['video']['pix_fmt']), ('prores', 'HQ', 'yuv422p10le'))
        self.assertEqual((found['video']['nb_frames'], found['video']['color_space'], found['video']['color_transfer']), ('100', 'bt709', 'bt709'))
        self.assertEqual((found['audio']['codec_name'], found['audio']['sample_rate']), ('pcm_s24le', '48000'))

    @unittest.skipUnless(LIBASS, 'needs libass')
    def test_the_clean_copy_has_no_words(self):
        clean, dressed = picture(self.out / 'master-textless.mov', 50), picture(self.out / 'master.mov', 50)
        self.assertLess(max(clean) - min(clean), 6)
        self.assertGreater(max(dressed) - min(dressed), 60)

    def test_the_parts_add_up_to_the_mix(self):
        parts = [samples(self.out / 'stems' / f'{name}.wav') for name in ('dialogue', 'music', 'sfx')]
        mix = samples(self.out / 'master.mov')
        self.assertEqual({len(p) for p in parts}, {len(mix)})
        report = json.loads((self.out / 'receipt.json').read_text())['master']
        worst = max(abs(sum(p[i] for p in parts) - mix[i]) for i in range(0, len(mix), 7))
        self.assertLess(worst, .002 if not report['peaks_over_db'] else .3)
        self.assertGreater(max(parts[0]), .02)
        self.assertGreater(max(parts[1]), .02)

    def test_each_part_holds_only_its_own_sound(self):
        sfx = samples(self.out / 'stems' / 'sfx.wav')
        self.assertLess(max(map(abs, sfx[:48000])), .0001)          # the hit starts after one second
        self.assertGreater(max(sfx[2 * 60000:2 * 80000]), .01)
        self.assertLess(max(map(abs, sfx[2 * 100000:])), .0001)

    def test_a_master_passes_the_same_checks_as_a_final(self):
        checked = verify_delivery(self.project, self.root, 'out')
        self.assertEqual(checked['delivery_readiness']['status'], 'REVIEW_REQUIRED')
        self.assertEqual(checked['status'], 'PASS')
        listed = json.loads((self.out / 'receipt.json').read_text())['files']
        self.assertIn('master.mov', listed)
        self.assertIn('stems/music.wav', listed)

    def test_a_cached_mix_cannot_lose_the_gain_used_by_the_stems(self):
        import fc_render
        original = json.loads((self.out / 'receipt.json').read_text())
        cache = fc_render.Cache(self.root, 'film', original['environment'], 120)

        def mix():
            loudness = {}
            path = fc_render.soundtrack(self.root, self.project, self.project['sequences'][0], self.project['deliverables'][0],
                                        cache, loudness=loudness)
            self.assertEqual(loudness['gain_db'], original['master']['gain_db'])
            return path.with_suffix('.json')

        receipt = mix()
        self.assertEqual(cache.hits, ['mix'])
        for missing in (False, True):
            saved = json.loads(receipt.read_text())
            if missing:
                del saved['details']
            else:
                saved['details']['gain_db'] += 10
            receipt.write_text(json.dumps(saved))
            mix()
        self.assertEqual(cache.built, ['mix', 'mix'])

    def test_a_master_needs_the_same_permission_as_a_final(self):
        project = {**self.project, 'authorization': None}
        with self.assertRaises(FrameCutError) as caught:
            render(project, self.root, 'wide', 'other', 'master')
        self.assertEqual(caught.exception.code, 'authorization_missing')

    def test_the_disk_estimate_knows_about_prores(self):
        seq, d = self.project['sequences'][0], self.project['deliverables'][0]
        self.assertGreater(estimate_render_bytes(seq, d, None, 'master'), estimate_render_bytes(seq, d))


if __name__ == '__main__':
    unittest.main()
