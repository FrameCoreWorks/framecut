"""An exact average and frame count do not imply evenly timed pictures."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills/framecut/assets/framecut'))
from fc_core import FrameCutError
from fc_media import ffmpeg, probe, run
from fc_render import verify_video


class DeliveryCadence(unittest.TestCase):
    def test_review_pictures_and_loudness_still_check_for_decode_errors(self):
        with tempfile.TemporaryDirectory() as folder:
            film = Path(folder) / 'film.mp4'
            seq = {'fps': {'num': 30, 'den': 1}, 'duration': 60}
            size = {'width': 160, 'height': 90}
            ffmpeg(['-f', 'lavfi', '-i', 'testsrc2=s=160x90:r=30:d=2', '-f', 'lavfi', '-i', 'sine=r=48000:d=2',
                    '-c:v', 'libx264', '-c:a', 'aac', str(film)])
            review = Path(folder) / 'review'
            review.mkdir()
            check = verify_video(film, seq, size, stills=[0, 59])
            self.assertEqual(len(list(review.glob('*.jpg'))), 2)
            self.assertEqual(check['loudness'], verify_video(film, seq, size)['loudness'])
            self.assertNotEqual(check['loudness']['input_i'], '-inf')
            for frame in review.glob('*.jpg'):
                frame.unlink()
            # Break a middle sound packet, leaving picture count, clocks and both stills intact.
            data, _ = run(['ffprobe', '-v', 'error', '-select_streams', 'a:0', '-show_entries', 'packet=pos,size', '-of', 'json', str(film)])
            packets = json.loads(data)['packets']
            packet = packets[len(packets) // 2]
            with film.open('r+b') as stream:
                stream.seek(int(packet['pos']))
                stream.write(b'\xff' * int(packet['size']))
            with self.assertRaises(FrameCutError):
                verify_video(film, seq, size, stills=[0, 59])

    def test_uniform_picture_delayed_against_sound(self):
        with tempfile.TemporaryDirectory() as folder:
            film = Path(folder) / 'shift.mp4'
            ffmpeg(['-f', 'lavfi', '-i', 'testsrc2=s=160x90:r=30:d=2',
                    '-f', 'lavfi', '-i', 'sine=r=48000:d=2', '-vf', 'setpts=PTS+6',
                    '-fps_mode', 'passthrough', '-c:v', 'libx264', '-bf', '0', '-c:a', 'aac', str(film)])
            with self.assertRaisesRegex(FrameCutError, 'start times'):
                verify_video(film, {'fps': {'num': 30, 'den': 1}, 'duration': 60}, {'width': 160, 'height': 90})

    def test_one_late_picture_among_sixty(self):
        with tempfile.TemporaryDirectory() as folder:
            for name, num, den in [('late', 30, 1), ('even', 30, 1), ('fraction', 30000, 1001)]:
                with self.subTest(name=name):
                    film = Path(folder) / (name + '.mp4')
                    timing = ['-vf', "settb=1/60,setpts='2*N+eq(N,29)'", '-enc_time_base', '1:60'] if name == 'late' else []
                    ffmpeg(['-f', 'lavfi', '-i', f'testsrc2=s=160x90:r={num}/{den}:d=2',
                            '-f', 'lavfi', '-i', 'sine=r=48000:d=2', *timing,
                            '-fps_mode', 'passthrough', '-c:v', 'libx264', '-bf', '0', '-c:a', 'aac', str(film)])
                    seq = {'fps': {'num': num, 'den': den}, 'duration': 60}
                    size = {'width': 160, 'height': 90}
                    self.assertEqual(probe(film)['fps'], f'{num}/{den}')
                    if name == 'late':
                        with self.assertRaisesRegex(FrameCutError, 'frame 29') as error:
                            verify_video(film, seq, size)
                        self.assertEqual(error.exception.code, 'qa_failed')
                    else:
                        self.assertEqual(verify_video(film, seq, size)['decoded_frames'], 60)


if __name__ == '__main__':
    unittest.main()
